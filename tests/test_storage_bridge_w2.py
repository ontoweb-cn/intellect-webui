"""W2 — storage_bridge uses agent factory for PostgreSQL."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.conftest import requires_agent_modules

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def test_resolve_storage_backend_name_reads_config(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir()
    (home / "config.yaml").write_text(
        "storage:\n  backend: postgresql\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(home / "config.yaml"))
    monkeypatch.setattr(
        "api.profiles.get_active_intellect_home",
        lambda: str(home),
    )

    from api.storage_bridge import resolve_storage_backend_name

    assert resolve_storage_backend_name() == "postgresql"


# Opening SessionDB goes through _scoped_intellect_home(), which imports
# intellect_constants from the agent source tree — skip when it is unavailable.
@requires_agent_modules
def test_get_session_db_postgresql_uses_factory_sessiondb(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir()
    (home / "config.yaml").write_text(
        "storage:\n  backend: postgresql\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(home / "config.yaml"))
    monkeypatch.setattr(
        "api.profiles.get_active_intellect_home",
        lambda: str(home),
    )

    created = []

    class FakeSessionDB:
        def __init__(self, db_path=None):
            created.append(db_path)

        def close(self):
            pass

    monkeypatch.setattr("intellect_state.SessionDB", FakeSessionDB)

    from api.storage_bridge import get_session_db

    db = get_session_db()
    assert db is not None
    assert created == [None]
    db.close()


@requires_agent_modules
def test_get_session_db_sqlite_opens_existing_file(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir()
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    monkeypatch.setattr(
        "api.profiles.get_active_intellect_home",
        lambda: str(home),
    )
    monkeypatch.setattr(
        "api.storage_bridge.resolve_storage_backend_name",
        lambda profile=None: "sqlite",
    )
    monkeypatch.setattr(
        "api.storage_bridge.resolve_state_db_path",
        lambda profile=None: home / "state.db",
    )

    from api.storage_bridge import get_session_db

    assert not (home / "state.db").exists()
    assert get_session_db() is None

    _session_db_module = pytest.importorskip("intellect_state").SessionDB
    _session_db_module(home / "state.db").close()

    db2 = get_session_db()
    assert db2 is not None
    db2.close()


def test_sync_session_start_opens_pg_backend(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir()
    (home / "config.yaml").write_text(
        "storage:\n  backend: postgresql\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(home / "config.yaml"))
    monkeypatch.setattr(
        "api.profiles.get_active_intellect_home",
        lambda: str(home),
    )

    fake_db = MagicMock()

    def fake_get_session_db(profile=None):
        return fake_db

    monkeypatch.setattr("api.storage_bridge.get_session_db", fake_get_session_db)

    from api.state_sync import sync_session_start

    sync_session_start("w2-sync", model="test-model", member_id="abc123def456")
    fake_db.ensure_session.assert_called_once()
    fake_db.close.assert_called_once()


def test_state_storage_available_sqlite_missing_file(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir()
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    monkeypatch.setattr(
        "api.profiles.get_active_intellect_home",
        lambda: str(home),
    )
    monkeypatch.setattr(
        "api.storage_bridge.resolve_storage_backend_name",
        lambda profile=None: "sqlite",
    )
    monkeypatch.setattr(
        "api.storage_bridge.resolve_state_db_path",
        lambda profile=None: home / "state.db",
    )

    from api.storage_bridge import state_storage_available

    assert state_storage_available() is False


def test_state_storage_available_postgresql_requires_dsn(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    home.mkdir()
    (home / "config.yaml").write_text(
        "storage:\n  backend: postgresql\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(home / "config.yaml"))
    monkeypatch.delenv("INTELLECT_PG_DSN", raising=False)
    monkeypatch.setattr(
        "api.profiles.get_active_intellect_home",
        lambda: str(home),
    )

    from api.storage_bridge import state_storage_available

    assert state_storage_available() is False
