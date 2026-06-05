"""Sidebar FTS Option B tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", Path.home() / "workspace" / "intellect-agent"))


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-agent not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


def test_session_search_helpers():
    _ensure_agent_on_path()
    from api.routes import _session_search_message_text, _session_search_preview

    assert _session_search_message_text({"content": "Hello world"}) == "Hello world"
    preview = _session_search_preview("Intro Psalm study notes", "psalm")
    assert "Psalm" in preview or "psalm" in preview.lower()


def test_handle_sessions_search_fts_mode(monkeypatch):
    _ensure_agent_on_path()
    from api import routes as mod

    class Handler:
        def __init__(self):
            self.headers = {}
            self.wfile = MagicMock()

        def send_response(self, code):
            self.status = code

        def send_header(self, *args):
            pass

        def end_headers(self):
            pass

    handler = Handler()
    parsed = type("P", (), {"query": "q=docker&mode=fts&limit=5"})()

    monkeypatch.setattr(mod, "all_sessions", lambda: [{"session_id": "s1", "title": "Deploy"}])
    monkeypatch.setattr(
        "api.session_visibility.apply_member_scope_to_session_rows",
        lambda rows: rows,
    )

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

    cm = MagicMock()
    cm.__enter__.return_value = FakeDb()
    cm.__exit__.return_value = False
    monkeypatch.setattr("api.storage_bridge.open_session_db", lambda: cm)
    monkeypatch.setattr(
        mod,
        "_handle_sessions_search_substring_rows",
        lambda *a, **k: [],
    )

    mod._handle_sessions_search_fts(handler, parsed, "docker")
    assert handler.wfile.write.called
