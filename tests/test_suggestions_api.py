"""Unit tests for api/suggestions.py (LLM starter suggestions, P1).

All LLM/filesystem access is monkeypatched — no network, no real STATE_DIR.
"""

from __future__ import annotations

import json
import os
import sys
import time

import pytest

# Ensure the project root is on sys.path (same convention as other api.* tests).
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from api import suggestions as suggestions  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    """Fresh cache file and clean rate-limit state for every test."""
    cache_file = tmp_path / "suggestions_cache.json"
    monkeypatch.setattr(suggestions, "_cache_path", lambda: cache_file)
    monkeypatch.setattr(suggestions, "_REGEN_INFLIGHT", set())
    monkeypatch.setattr(suggestions, "_LAST_REGEN_ATTEMPT", {})
    monkeypatch.setattr(suggestions, "_LAST_FINGERPRINT_AT", {})
    monkeypatch.setattr(suggestions, "_wants_chinese", lambda: False)
    yield


def _wait_regen_done(timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not suggestions._REGEN_INFLIGHT:
            return True
        time.sleep(0.02)
    return False


# ── sanitize_suggestions ─────────────────────────────────────────────────────

VALID = [
    {"label": "How does auth work?", "prompt": "Explain how the auth flow works."},
    {"label": "Retry limits", "prompt": "What is the retry limit for streaming?"},
    {"label": "Export data", "prompt": "Help me export my sessions as JSON."},
]


def test_sanitize_accepts_valid_array():
    assert suggestions.sanitize_suggestions(json.dumps(VALID)) == VALID


def test_sanitize_strips_code_fences():
    fenced = "```json\n" + json.dumps(VALID) + "\n```"
    assert suggestions.sanitize_suggestions(fenced) == VALID


def test_sanitize_rejects_malformed_and_wrong_shapes():
    assert suggestions.sanitize_suggestions("not json at all") == []
    assert suggestions.sanitize_suggestions({"label": "x"}) == []
    assert suggestions.sanitize_suggestions([None, "string", 42]) == []
    assert suggestions.sanitize_suggestions([{"label": "no prompt"}]) == []


def test_sanitize_enforces_length_caps_and_dedupes():
    long_prompt = {"label": "ok", "prompt": "p" * 500}
    dup = {"label": "dup", "prompt": VALID[0]["prompt"]}
    out = suggestions.sanitize_suggestions([long_prompt, VALID[0], dup])
    assert out == [VALID[0]]


def test_sanitize_caps_at_three():
    many = [
        {"label": f"item {i}", "prompt": f"prompt number {i}"} for i in range(6)
    ]
    assert len(suggestions.sanitize_suggestions(many)) == 3


# ── material collection ──────────────────────────────────────────────────────

def test_collect_material_filters_and_dedupes(monkeypatch):
    rows = [
        {"title": "Fix login flow"},
        {"title": "fix login flow"},  # deduped (case-sensitive dup avoided, but same title)
        {"title": "New chat"},        # placeholder
        {"title": "  "},              # empty
        {"title": "Kanban triage"},
    ]
    monkeypatch.setattr("api.models.all_sessions", lambda **kw: rows)
    monkeypatch.setattr(
        "api.session_visibility.apply_member_scope_to_session_rows", lambda rows: rows
    )
    titles = suggestions._collect_material()
    assert titles == ["Fix login flow", "Kanban triage"]


# ── get/refresh flow ─────────────────────────────────────────────────────────

def test_get_returns_empty_and_kicks_background_on_first_call(monkeypatch):
    monkeypatch.setattr(suggestions, "_collect_material", lambda: ["Fix login flow"])
    called = []
    monkeypatch.setattr(suggestions, "_regenerate",
                        lambda key, titles: called.append((key, titles)))
    out = suggestions.get_suggestions()
    assert out == {"suggestions": [], "stale": False}
    assert _wait_regen_done()
    assert called == [("default", ["Fix login flow"])]


def test_get_returns_cached_and_not_stale_when_fingerprint_unchanged(monkeypatch):
    monkeypatch.setattr(suggestions, "_collect_material", lambda: ["Fix login flow"])
    suggestions._save_cache({
        "version": suggestions.CACHE_VERSION,
        "entries": {"default": {
            "fingerprint": suggestions._fingerprint(["Fix login flow"]),
            "generated_at": time.time(),
            "suggestions": VALID,
            "stale": False,
        }},
    })
    out = suggestions.get_suggestions()
    assert out["suggestions"] == VALID
    assert out["stale"] is False


def test_get_marks_stale_when_material_changed(monkeypatch):
    monkeypatch.setattr(suggestions, "_collect_material", lambda: ["A brand new topic"])
    suggestions._save_cache({
        "version": suggestions.CACHE_VERSION,
        "entries": {"default": {
            "fingerprint": suggestions._fingerprint(["Fix login flow"]),
            "generated_at": time.time(),
            "suggestions": VALID,
            "stale": False,
        }},
    })
    out = suggestions.get_suggestions()
    assert out["suggestions"] == VALID
    assert out["stale"] is True


def test_regenerate_persists_sanitized_llm_output(monkeypatch):
    monkeypatch.setattr(suggestions, "_collect_material", lambda: ["Fix login flow"])
    monkeypatch.setattr(suggestions, "_call_llm", lambda msgs: json.dumps(VALID))
    suggestions._regenerate("default", ["Fix login flow"])
    out = suggestions.get_suggestions()
    assert out["suggestions"] == VALID
    assert out["stale"] is False


def test_regenerate_uses_kick_time_titles_only(monkeypatch):
    # F1: the worker must never re-derive material — background threads have
    # no TLS member scope, so collecting there leaks across visibility.
    def _no_collect():
        raise AssertionError("background regenerate must not collect material")
    monkeypatch.setattr(suggestions, "_collect_material", _no_collect)
    monkeypatch.setattr(suggestions, "_call_llm", lambda msgs: json.dumps(VALID))
    suggestions._regenerate("default", ["Fix login flow"])
    cache = suggestions._load_cache()
    assert cache["entries"]["default"]["suggestions"] == VALID


def test_regenerate_handles_openai_response_dict(monkeypatch):
    # Track-B QA: the real bridge returns an OpenAI-shaped dict, not a string.
    monkeypatch.setattr(suggestions, "_call_llm", lambda msgs: {
        "choices": [{"message": {"content": json.dumps(VALID)}}]
    })
    suggestions._regenerate("default", ["Fix login flow"])
    cache = suggestions._load_cache()
    assert cache["entries"]["default"]["suggestions"] == VALID


def test_material_is_collected_in_the_caller_thread(monkeypatch):
    import threading

    collector_thread = []
    monkeypatch.setattr(suggestions, "_collect_material",
                        lambda: collector_thread.append(threading.current_thread()) or ["T"])
    seen_titles = []
    monkeypatch.setattr(suggestions, "_regenerate",
                        lambda key, titles: seen_titles.append(titles))
    assert suggestions.refresh_suggestions() == {"started": True}
    assert _wait_regen_done()
    assert collector_thread == [threading.current_thread()]
    assert seen_titles == [["T"]]


def test_regenerate_failure_keeps_old_cache(monkeypatch):
    suggestions._save_cache({
        "version": suggestions.CACHE_VERSION,
        "entries": {"default": {
            "fingerprint": suggestions._fingerprint(["Fix login flow"]),
            "generated_at": time.time(),
            "suggestions": VALID,
            "stale": False,
        }},
    })
    monkeypatch.setattr(suggestions, "_collect_material", lambda: ["New topic"])
    monkeypatch.setattr(suggestions, "_call_llm", lambda msgs: "garbage not json")
    suggestions._regenerate("default", ["New topic"])
    out = suggestions.get_suggestions()
    assert out["suggestions"] == VALID  # old batch survives


def test_regenerate_with_no_material_caches_empty_without_llm(monkeypatch):
    def _boom(msgs):
        raise AssertionError("LLM must not be called without material")
    monkeypatch.setattr(suggestions, "_call_llm", _boom)
    suggestions._regenerate("default", [])
    cache = suggestions._load_cache()
    assert cache["entries"]["default"]["suggestions"] == []


def test_refresh_forces_regeneration(monkeypatch):
    monkeypatch.setattr(suggestions, "_collect_material", lambda: ["Fix login flow"])
    called = []
    monkeypatch.setattr(suggestions, "_regenerate",
                        lambda key, titles: called.append(key))
    assert suggestions.refresh_suggestions() == {"started": True}
    assert _wait_regen_done()
    assert called == ["default"]
    # Immediate second refresh is allowed (force bypasses rate limit) but the
    # in-flight guard may reject it if the first is still running; wait first.
    assert suggestions.refresh_suggestions() == {"started": True}


def test_kick_regen_rate_limits_non_forced_calls(monkeypatch):
    monkeypatch.setattr(suggestions, "_collect_material", lambda: ["Fix login flow"])
    with suggestions._REGEN_LOCK:
        suggestions._LAST_REGEN_ATTEMPT["default"] = time.time()
    assert suggestions._kick_regen("default") is False
    assert suggestions._kick_regen("default", force=True) is True
    _wait_regen_done()


def test_fingerprint_recheck_is_throttled(monkeypatch):
    # F2: _collect_material is a full session scan — GET must not redo it on
    # every call within FINGERPRINT_CHECK_INTERVAL.
    calls = []
    def _counting_collect():
        calls.append(1)
        return ["Fix login flow"]
    monkeypatch.setattr(suggestions, "_collect_material", _counting_collect)
    suggestions._save_cache({
        "version": suggestions.CACHE_VERSION,
        "entries": {"default": {
            "fingerprint": suggestions._fingerprint(["Fix login flow"]),
            "generated_at": time.time(),
            "suggestions": VALID,
            "stale": False,
        }},
    })
    suggestions.get_suggestions()
    suggestions.get_suggestions()
    assert len(calls) == 1


def test_stale_recheck_runs_again_after_interval(monkeypatch):
    monkeypatch.setattr(suggestions, "_collect_material", lambda: ["Fix login flow"])
    suggestions._save_cache({
        "version": suggestions.CACHE_VERSION,
        "entries": {"default": {
            "fingerprint": suggestions._fingerprint(["Fix login flow"]),
            "generated_at": time.time(),
            "suggestions": VALID,
            "stale": False,
        }},
    })
    suggestions.get_suggestions()
    # Simulate the interval having passed.
    suggestions._LAST_FINGERPRINT_AT["default"] = time.time() - suggestions.FINGERPRINT_CHECK_INTERVAL - 1
    monkeypatch.setattr(suggestions, "_collect_material", lambda: ["A brand new topic"])
    out = suggestions.get_suggestions()
    assert out["stale"] is True


def test_cache_file_written_owner_only():
    # F9: the cache carries session-title-derived user data — 0600 like the
    # rest of this repo's state files.
    import stat as _stat
    suggestions._save_cache({"version": suggestions.CACHE_VERSION, "entries": {}})
    mode = suggestions._cache_path().stat().st_mode & _stat.S_IRWXU
    assert oct(mode) == "0o600"
