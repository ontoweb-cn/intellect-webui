"""SEARCH-1 regression tests: search hit message index, jump and highlight."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

REPO = Path(__file__).resolve().parent.parent


def _handler():
    class Handler:
        def __init__(self):
            self.headers = {}
            self.wfile = MagicMock()
            self.status = None

        def send_response(self, code):
            self.status = code

        def send_header(self, *args):
            pass

        def end_headers(self):
            pass

    return Handler()


def test_message_index_matches_by_id_then_query():
    from api import routes as mod

    session = SimpleNamespace(
        messages=[
            {"role": "user", "content": "alpha"},
            {"role": "assistant", "id": 42, "content": "needle here"},
            {"role": "user", "content": "another needle"},
        ]
    )
    assert mod._session_search_message_index(session, message_id=42) == 1
    assert mod._session_search_message_index(session, message_id="42") == 1
    assert mod._session_search_message_index(session, message_id=999, query="needle") == 1
    assert mod._session_search_message_index(session, query="absent") is None


def test_substring_search_scans_full_history_and_returns_index(monkeypatch):
    from api import routes as mod

    class Session:
        messages = [
            {"role": "user", "content": f"filler {i}"} for i in range(7)
        ] + [{"role": "assistant", "content": "deep match token"}]

    monkeypatch.setattr(mod, "get_session", lambda sid: Session())
    results = mod._handle_sessions_search_substring_rows(
        "deep match",
        content_search=True,
        depth=3,
        scoped_rows=[{"session_id": "s1", "title": "T"}],
    )
    assert len(results) == 1
    assert results[0]["match_type"] == "content"
    assert results[0]["match_message_idx"] == 7, (
        "substring search must scan the full history and return the message index"
    )
    assert "deep match" in results[0]["match_preview"]


def test_fts_result_carries_message_index(monkeypatch):
    from api import routes as mod

    class FakeDb:
        _fts_enabled = True

        def search_messages(self, *args, **kwargs):
            return [
                {
                    "session_id": "s1",
                    "snippet": ">>>docker<<< deploy",
                    "id": 99,
                    "role": "user",
                }
            ]

    class CM:
        def __enter__(self):
            return FakeDb()

        def __exit__(self, *a):
            return False

    session = SimpleNamespace(
        messages=[
            {"role": "user", "content": "hello"},
            {"role": "assistant", "id": 99, "content": "docker deploy"},
        ]
    )
    monkeypatch.setattr(mod, "all_sessions", lambda: [{"session_id": "s1", "title": "Deploy"}])
    monkeypatch.setattr(
        "api.session_visibility.apply_member_scope_to_session_rows", lambda rows: rows
    )
    monkeypatch.setattr("api.storage_bridge.open_session_db", lambda: CM())
    monkeypatch.setattr(mod, "get_session", lambda sid: session)
    monkeypatch.setattr(mod, "_handle_sessions_search_substring_rows", lambda *a, **k: [])

    handler = _handler()
    parsed = SimpleNamespace(query="q=docker&mode=fts&limit=5")
    mod._handle_sessions_search_fts(handler, parsed, "docker")
    # Decode the JSON written via j(): capture through helper instead of wfile.
    body = handler.wfile.write.call_args[0][0].decode("utf-8")
    import json

    payload = json.loads(body)
    item = payload["sessions"][0]
    assert item["match_message_id"] == 99
    assert item["match_message_idx"] == 1
    assert item["match_type"] == "content"


def test_frontend_maps_index_jumps_and_guards_stale_query():
    sessions = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
    ui = (REPO / "static" / "ui.js").read_text(encoding="utf-8")
    css = (REPO / "static" / "style.css").read_text(encoding="utf-8")

    assert "match_message_idx" in sessions
    assert "_pendingSearchJump" in sessions
    assert "jumpToMessageIndex(" in sessions
    assert "_curQuery===_jump.query" in sessions
    assert "function jumpToMessageIndex(" in ui
    assert "data-msg-idx" in ui
    assert "msg-search-jump-hit" in ui
    assert ".msg-search-jump-target" in css
    assert ".msg-search-jump-hit" in css
