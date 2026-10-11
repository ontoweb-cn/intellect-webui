"""Unit tests for api/ask_hint.py (composer hint, P2).

LLM, session store and cache are monkeypatched — no network, no real state.
"""

from __future__ import annotations

import os
import sys

import pytest

# Ensure the project root is on sys.path (same convention as other api.* tests).
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from api import ask_hint as ask_hint  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    monkeypatch.setattr(ask_hint, "_CACHE", {})
    monkeypatch.setattr(ask_hint, "_INFLIGHT", set())
    monkeypatch.setattr(ask_hint, "_wants_chinese", lambda: False)
    yield


def _session_with(messages):
    # NOTE: class bodies do not close over enclosing function scope, so the
    # attribute must be assigned after the class statement, not inside it.
    class _S:
        pass
    _S.messages = messages
    return _S()


# ── history collection ───────────────────────────────────────────────────────

def test_collect_history_filters_roles_and_keeps_tail():
    messages = [
        {"role": "tool", "content": "noise"},
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "q2"},
        {"role": "assistant", "content": "a2"},
        {"role": "user", "content": "q3"},
    ]
    history = ask_hint._collect_history(messages)
    assert [t["content"] for t in history] == ["a1", "q2", "a2", "q3"]
    assert all(t["role"] in ("user", "assistant") for t in history)


def test_collect_history_truncates_long_content():
    history = ask_hint._collect_history([{"role": "user", "content": "x" * 900}])
    assert len(history[0]["content"]) == ask_hint.HISTORY_SNIPPET_LIMIT


# ── sanitize_hint ────────────────────────────────────────────────────────────

def test_sanitize_keeps_clean_single_line():
    assert ask_hint.sanitize_hint("How do I retry a failed stream?", "q") == \
        "How do I retry a failed stream?"


def test_sanitize_rejects_multiline_and_overlong():
    assert ask_hint.sanitize_hint("line one\nline two") == ""
    assert ask_hint.sanitize_hint("h" * 200) == ""


def test_sanitize_rejects_meta_descriptions():
    assert ask_hint.sanitize_hint("You could ask about retry limits") == ""
    assert ask_hint.sanitize_hint("你可以问问重试上限") == ""


def test_sanitize_rejects_assistant_tone():
    assert ask_hint.sanitize_hint("Sure, here's how it works") == ""
    assert ask_hint.sanitize_hint("好的，我来解释一下") == ""


def test_sanitize_rejects_echo_of_last_user_message():
    last = "What is the retry limit?"
    assert ask_hint.sanitize_hint(last, last) == ""
    assert ask_hint.sanitize_hint("what is the retry limit", last) == ""


def test_sanitize_strips_fences_and_quotes():
    assert ask_hint.sanitize_hint('```"How does caching work?"```') == \
        "How does caching work?"


# ── get_ask_hint flow ────────────────────────────────────────────────────────

HISTORY_OK = [
    {"role": "user", "content": "What is the retry limit?"},
    {"role": "assistant", "content": "Three retries per stream."},
]


def test_empty_history_returns_empty_without_llm(monkeypatch):
    monkeypatch.setattr("api.models.get_session", lambda sid: _session_with(
        [{"role": "tool", "content": "only noise"}]))

    def _boom(msgs):
        raise AssertionError("LLM must not be called for an empty transcript")
    monkeypatch.setattr(ask_hint, "_call_llm", _boom)
    assert ask_hint.get_ask_hint("sid") == {"hint": ""}


def test_missing_session_returns_empty(monkeypatch):
    monkeypatch.setattr("api.models.get_session", lambda sid: None)
    assert ask_hint.get_ask_hint("sid") == {"hint": ""}


def test_hint_is_generated_and_cached(monkeypatch):
    monkeypatch.setattr("api.models.get_session", lambda sid: _session_with(HISTORY_OK))
    calls = []
    monkeypatch.setattr(ask_hint, "_call_llm", lambda msgs: calls.append(msgs) or {
        "choices": [{"message": {"content": "How do retries interact with steers?"}}]
    })
    first = ask_hint.get_ask_hint("sid")
    assert first == {"hint": "How do retries interact with steers?"}
    second = ask_hint.get_ask_hint("sid")
    assert second == {"hint": "How do retries interact with steers?"}
    assert len(calls) == 1  # second call served from cache


def test_llm_failure_degrades_to_empty(monkeypatch):
    monkeypatch.setattr("api.models.get_session", lambda sid: _session_with(HISTORY_OK))

    def _boom(msgs):
        raise RuntimeError("gateway down")
    monkeypatch.setattr(ask_hint, "_call_llm", _boom)
    assert ask_hint.get_ask_hint("sid") == {"hint": ""}


def test_hint_changes_when_transcript_grows(monkeypatch):
    replies = iter(["hint one", "hint two"])
    # Work on a private copy: mutating module-level HISTORY_OK here would leak
    # into later tests (class bodies do not close over function scope either).
    messages = [dict(m) for m in HISTORY_OK]
    monkeypatch.setattr("api.models.get_session", lambda sid: _session_with(messages))
    monkeypatch.setattr(ask_hint, "_call_llm", lambda msgs: {
        "choices": [{"message": {"content": next(replies)}}]
    })
    assert ask_hint.get_ask_hint("sid")["hint"] == "hint one"
    messages.append({"role": "user", "content": "and steering?"})
    assert ask_hint.get_ask_hint("sid")["hint"] == "hint two"
