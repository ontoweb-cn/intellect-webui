"""W2+ — CLI sidebar and state.db readers on PostgreSQL."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.agent_gate import requires_team

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


@pytest.fixture
def pg_home(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir()
    (home / "config.yaml").write_text(
        "storage:\n  backend: postgresql\n  postgresql:\n    dsn: postgresql://test@localhost/test\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(home / "config.yaml"))
    monkeypatch.setattr(
        "api.profiles.get_active_intellect_home",
        lambda: home,
    )
    monkeypatch.setattr(
        "api.profiles.get_active_profile_name",
        lambda: None,
    )
    return home


@requires_team
def test_state_storage_available_postgresql_with_dsn(pg_home, monkeypatch):
    from api.storage_bridge import state_storage_available

    assert state_storage_available() is True


def test_get_cli_sessions_uses_for_profile_on_pg(pg_home, monkeypatch):
    fake_rows = [
        {
            "id": "cli_sess_1",
            "title": "Test",
            "model": "gpt-test",
            "message_count": 2,
            "started_at": 1000.0,
            "last_activity": 2000.0,
            "source": "cli",
            "actual_message_count": 2,
        }
    ]
    monkeypatch.setattr(
        "api.models.read_importable_agent_session_rows_for_profile",
        lambda *a, **k: fake_rows,
    )
    monkeypatch.setattr(
        "api.storage_bridge.state_storage_available",
        lambda profile=None: True,
    )
    monkeypatch.setattr("api.models.get_claude_code_sessions", lambda: [])
    monkeypatch.setattr("api.models.ensure_cron_project", lambda: None)
    monkeypatch.setattr("api.models.is_cron_session", lambda *a, **k: False)

    from api.models import clear_cli_sessions_cache, get_cli_sessions

    clear_cli_sessions_cache()
    sessions = get_cli_sessions()
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "cli_sess_1"
    assert sessions[0]["is_cli_session"] is True


def test_get_state_db_session_messages_pg(pg_home, monkeypatch):
    fake_db = MagicMock()
    fake_db.get_session.return_value = {"id": "s1", "member_id": None}
    fake_db.get_messages.return_value = [
        {"role": "user", "content": "hi", "timestamp": 1.0},
        {"role": "assistant", "content": "yo", "timestamp": 2.0},
    ]

    monkeypatch.setattr("api.storage_bridge.get_session_db", lambda profile=None: fake_db)
    monkeypatch.setattr(
        "api.storage_bridge.resolve_storage_backend_name",
        lambda profile=None: "postgresql",
    )

    from api.models import get_state_db_session_messages

    msgs = get_state_db_session_messages("s1")
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user"
    fake_db.close.assert_called_once()


def test_delete_cli_session_pg(pg_home, monkeypatch):
    fake_db = MagicMock()
    fake_db.delete_session.return_value = True
    monkeypatch.setattr("api.storage_bridge.get_session_db", lambda profile=None: fake_db)
    monkeypatch.setattr(
        "api.storage_bridge.resolve_storage_backend_name",
        lambda profile=None: "postgresql",
    )

    from api.models import delete_cli_session

    assert delete_cli_session("s1") is True
    fake_db.delete_session.assert_called_once_with("s1")
    fake_db.close.assert_called_once()
