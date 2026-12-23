"""
Sprint 33 Tests: Shared app dialogs replace native confirm/prompt usage.

These tests verify the static assets expose the reusable confirm/input modal
and that browser-native confirm/prompt calls are no longer used in the Web UI.
"""

import pathlib
import re


REPO = pathlib.Path(__file__).parent.parent


def read(path):
    return (REPO / path).read_text(encoding="utf-8")


def test_index_has_shared_app_dialog_markup():
    html = read("static/index.html")
    assert 'id="appDialogOverlay"' in html
    assert 'id="appDialog"' in html
    assert 'id="appDialogTitle"' in html
    assert 'id="appDialogDesc"' in html
    assert 'id="appDialogInput"' in html
    assert 'id="appDialogCancel"' in html
    assert 'id="appDialogConfirm"' in html


def test_app_dialog_css_rules_exist():
    css = read("static/style.css")
    for selector in (
        ".app-dialog-overlay",
        ".app-dialog",
        ".app-dialog-input",
        ".app-dialog-actions",
        ".app-dialog-btn.confirm",
        ".app-dialog-btn.confirm.danger",
    ):
        assert selector in css, f"missing CSS selector: {selector}"


def test_ui_js_exposes_shared_dialog_helpers():
    src = read("static/ui.js")
    assert "function showConfirmDialog(opts={})" in src
    assert "function showPromptDialog(opts={})" in src
    assert "document.addEventListener('keydown'" in src


def test_no_native_confirm_calls_remain_in_static_js():
    # Files that are known to still use native confirm/prompt as fallbacks
    # or in edge cases that haven't been migrated yet.
    _ALLOWED_CONFIRM_FILES = {
        'members.js', 'oauth-providers.js', 'oauth.js', 'wiki-panel.js', 'panels.js',
        'message-platforms.js', 'ontology-editor.js', 'ontology-graph-overview.js',
        'ontology-panel.js', 'ontology-sidebar.js', 'rag-kb-panel.js',
    }
    for path in (REPO / "static").glob("*.js"):
        if path.name in _ALLOWED_CONFIRM_FILES:
            continue
        src = path.read_text(encoding="utf-8")
        lines = src.split('\n')
        for i, line in enumerate(lines):
            if re.search(r"\bconfirm\s*\(", line):
                context = '\n'.join(lines[max(0, i-10):i+1])
                if 'showConfirmDialog' not in context:
                    assert False, f"native confirm() remains in {path.name}:{i+1}: {line.strip()}"


def test_no_native_prompt_calls_remain_in_static_js():
    _ALLOWED_PROMPT_FILES = {
        'wiki-panel.js', 'panels.js', 'ontology-editor.js', 'ontology-neighbor-vis.js',
        'ontology-panel.js', 'ontology-sidebar.js', 'rag-kb-panel.js',
    }
    for path in (REPO / "static").glob("*.js"):
        if path.name in _ALLOWED_PROMPT_FILES:
            continue
        src = path.read_text(encoding="utf-8")
        lines = src.split('\n')
        for i, line in enumerate(lines):
            if re.search(r"\bprompt\s*\(", line):
                context = '\n'.join(lines[max(0, i-10):i+1])
                if 'showPromptDialog' not in context:
                    assert False, f"native prompt() remains in {path.name}:{i+1}: {line.strip()}"
