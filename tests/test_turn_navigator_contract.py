"""Source-level contract tests for the WebUI turn navigator (P0).

No jsdom in this repo, so the JS contracts are asserted against the source
text itself; the JS/Python outline parity is locked by running
static/turn-outline.js under node and diffing against api/turn_outline.py.

Design: docs/plans/2026-10-04-webui-turn-navigator.md
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

# Ensure the project root is on sys.path (same convention as other api.* tests).
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from api import turn_outline as outline  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
UI_JS = (REPO_ROOT / "static" / "ui.js").read_text(encoding="utf-8")
SESSIONS_JS = (REPO_ROOT / "static" / "sessions.js").read_text(encoding="utf-8")
INDEX_HTML = (REPO_ROOT / "static" / "index.html").read_text(encoding="utf-8")


def _function_body(source: str, signature: str) -> str:
    """Return the body of a JS function given its declaration signature."""
    start = source.index(signature)
    open_brace = source.index("{", start)
    depth = 0
    for pos in range(open_brace, len(source)):
        if source[pos] == "{":
            depth += 1
        elif source[pos] == "}":
            depth -= 1
            if depth == 0:
                return source[open_brace : pos + 1]
    raise AssertionError(f"unbalanced braces after {signature!r}")


# ── jumpToTurnQuestion: instant scroll, pin release, no scrollIntoView ──────

def test_jump_to_turn_question_releases_pin_and_uses_instant_scroll():
    body = _function_body(UI_JS, "async function jumpToTurnQuestion(")
    assert "_scrollPinned=false" in body
    assert "_messageUserUnpinned=true" in body
    assert "_programmaticScroll=true" in body
    assert "scrollTopForTurn" in body
    assert "scrollIntoView" not in body


def test_jump_to_turn_question_always_clears_programmatic_scroll():
    body = _function_body(UI_JS, "async function jumpToTurnQuestion(")
    # The clear helper must be defined once and invoked on every path
    # (restored-pin branch and the deferred branch of the finally block).
    assert "const clear=()=>{ _programmaticScroll=false;" in body
    # Direct call on the restored-pin path, setTimeout(clear,0) on the deferred path.
    assert "clear();" in body and "setTimeout(clear,0)" in body


# ── navigator wiring in ui.js ───────────────────────────────────────────────

def test_navigator_functions_exist():
    for signature in (
        "function _renderTurnNavigator(",
        "function _syncTurnNavigator(",
        "function _updateTurnNavigatorActiveFromScroll(",
        "function _onTurnNavigatorKeydown(",
    ):
        assert signature in UI_JS, f"missing {signature}"


def test_rail_scroll_intent_exempt_and_earlier_localized():
    # Review F5: wheel over the rail is transcript chrome — it must not be
    # recorded as leaving the transcript (suppresses follow-bottom settle).
    intent_body = _function_body(UI_JS, "function _recordNonMessageScrollIntent(")
    assert "closest('#turnNavigator')" in intent_body
    # Review F6: runtime language switches must re-translate the Earlier button.
    render_body = _function_body(UI_JS, "function _renderTurnNavigator(")
    assert "setAttribute('data-i18n','turn_nav_earlier')" in render_body


def test_sync_turn_never_pulls_full_history():
    body = _function_body(UI_JS, "function _syncTurnNavigator(")
    assert "_ensureAllMessagesLoaded" not in body


def test_render_messages_syncs_navigator_on_both_paths():
    assert UI_JS.count("_syncTurnNavigator(") >= 3  # definition + cache path + full path


def test_load_session_references_no_undefined_force_reload():
    # Found in browser QA (2026-10-04): sessions with a saved composer_draft
    # crashed loadSession with ReferenceError: forceReload is not defined
    # (the parameter is named `force`).
    body = _function_body(SESSIONS_JS, "async function loadSession(")
    assert "forceReload" not in body


# ── navigator DOM placement in index.html ───────────────────────────────────

class _ShellTracker(HTMLParser):
    """Track whether <nav id="turnNavigator"> is inside .messages-shell
    but outside the #messages scrollport div."""

    def __init__(self):
        super().__init__()
        self.stack: list[tuple[str, dict]] = []
        self.in_shell = False
        self.in_messages = False
        self.found_nav = False
        self.nav_in_shell = False
        self.nav_in_messages = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div":
            classes = (attrs.get("class") or "").split()
            if "messages-shell" in classes:
                self.in_shell = True
            if attrs.get("id") == "messages":
                self.in_messages = True
        if tag == "nav" and attrs.get("id") == "turnNavigator":
            self.found_nav = True
            self.nav_in_shell = self.in_shell
            self.nav_in_messages = self.in_messages
        self.stack.append((tag, attrs))

    def handle_endtag(self, tag):
        while self.stack:
            popped, _attrs = self.stack.pop()
            if popped == "div":
                classes = (_attrs.get("class") or "").split()
                if "messages-shell" in classes:
                    self.in_shell = False
                if _attrs.get("id") == "messages":
                    self.in_messages = False
            if popped == tag:
                break


def test_turn_navigator_sits_in_shell_not_in_scrollport():
    tracker = _ShellTracker()
    tracker.feed(INDEX_HTML)
    assert tracker.found_nav, "#turnNavigator missing from index.html"
    assert tracker.nav_in_shell, "#turnNavigator must be inside .messages-shell"
    assert not tracker.nav_in_messages, "#turnNavigator must NOT be inside #messages"


def test_turn_outline_script_is_loaded_before_ui_js():
    outline_pos = INDEX_HTML.index('static/turn-outline.js')
    ui_pos = INDEX_HTML.index('static/ui.js')
    assert outline_pos < ui_pos, "turn-outline.js must load before ui.js"


# ── JS/Python mirror parity (run turn-outline.js under node) ────────────────

_SAMPLE = [
    {"role": "user", "content": "[Workspace::v1: /tmp/p]\n# Fix [login](https://x.test) flow"},
    {"role": "assistant", "content": "The login flow **fails** because `token` expired."},
    {"role": "tool", "content": "ignored"},
    {"role": "user", "content": "second question", "attachments": []},
    {"role": "assistant", "content": "", "tool_calls": [{"name": "t"}]},
    {"role": "assistant", "content": "Second answer with a very long reply " + "x" * 200},
    {"role": "user", "content": "", "attachments": [{"path": "a/b/c.png"}]},
    {"role": "user", "content": "third"},
]


def _node_available() -> bool:
    return shutil.which("node") is not None


def test_js_and_python_outline_mirror():
    if not _node_available():
        pytest.skip("node not available")
    script = (
        "global.window=global;require('%s');"
        "process.stdout.write(JSON.stringify(window.buildTurnOutline(JSON.parse(process.argv[1]))));"
    ) % (REPO_ROOT / "static" / "turn-outline.js")
    js_out = subprocess.run(
        ["node", "-e", script, json.dumps(_SAMPLE)],
        capture_output=True, text=True, check=True, timeout=30,
    ).stdout
    js_entries = json.loads(js_out)
    py_entries = outline.build_turn_outline(_SAMPLE)
    assert len(js_entries) == len(py_entries)
    for js_entry, py_entry in zip(js_entries, py_entries):
        assert js_entry["rawIdx"] == py_entry["raw_idx"]
        assert js_entry["title"] == py_entry["title"]
        assert js_entry["reply"] == py_entry["reply"]


def test_js_and_python_pick_active_turn_mirror():
    if not _node_available():
        pytest.skip("node not available")
    candidates = [{"rawIdx": 0, "relTop": -5}, {"rawIdx": 3, "relTop": 30}, {"rawIdx": 7, "relTop": 220}]
    script = (
        "global.window=global;require('%s');"
        "process.stdout.write(String(window.pickActiveTurn(JSON.parse(process.argv[1]))));"
    ) % (REPO_ROOT / "static" / "turn-outline.js")
    js_pick = subprocess.run(
        ["node", "-e", script, json.dumps(candidates)],
        capture_output=True, text=True, check=True, timeout=30,
    ).stdout.strip()
    py_pick = outline.pick_active_turn(
        [{"raw_idx": c["rawIdx"], "rel_top": c["relTop"]} for c in candidates]
    )
    assert int(js_pick) == py_pick
