"""W2 — gateway watcher lists agent sessions via SessionDB on PostgreSQL."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def test_gateway_watcher_uses_list_sessions_rich_on_postgresql(monkeypatch):
    fake_db = MagicMock()
    fake_db.list_sessions_rich.return_value = [
        {
            "id": "cli-sess-1",
            "title": "CLI run",
            "model": "gpt-test",
            "message_count": 3,
            "started_at": 1.0,
            "last_active": 2.0,
            "source": "cli",
        }
    ]

    monkeypatch.setattr(
        "api.storage_bridge.resolve_storage_backend_name",
        lambda profile=None: "postgresql",
    )
    monkeypatch.setattr("api.storage_bridge.get_session_db", lambda profile=None: fake_db)

    from api.gateway_watcher import _get_agent_sessions_from_db

    sessions = _get_agent_sessions_from_db()
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "cli-sess-1"
    assert sessions[0]["source"] == "cli"
    fake_db.list_sessions_rich.assert_called_once()
    call_kw = fake_db.list_sessions_rich.call_args.kwargs
    assert call_kw.get("exclude_sources") == ["cron", "webui"]
    assert call_kw.get("member_id") is None
    fake_db.close.assert_called_once()
