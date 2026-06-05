"""W7 — storage migration API (loopback gate + dry-run)."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

AGENT_ROOT = Path(os.environ.get("INTELLECT_WEBUI_AGENT_DIR", Path(__file__).resolve().parents[2] / "intellect-agent"))
_REPO = Path(__file__).resolve().parents[1]
_LOOPBACK = ("127.0.0.1", 54321)
_REMOTE = ("203.0.113.50", 54321)


@pytest.fixture(autouse=True)
def _agent_path(monkeypatch, tmp_path):
    if not (AGENT_ROOT / "run_agent.py").exists():
        pytest.skip("intellect-agent not available")
    if str(AGENT_ROOT) not in sys.path:
        sys.path.insert(0, str(AGENT_ROOT))
    if str(_REPO) not in sys.path:
        sys.path.insert(0, str(_REPO))
    home = tmp_path / ".intellect"
    home.mkdir()
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    (home / "config.yaml").write_text("storage:\n  backend: sqlite\n", encoding="utf-8")
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(home / "config.yaml"))
    monkeypatch.setenv("INTELLECT_WEBUI_AGENT_DIR", str(AGENT_ROOT))
    import api.config as webui_config

    monkeypatch.setattr(webui_config, "_INTELLECT_FOUND", True)
    monkeypatch.setattr(webui_config, "_AGENT_DIR", AGENT_ROOT)


class _FakeHandler:
    def __init__(self, *, client_address=_LOOPBACK, body=None, path="/"):
        payload = json.dumps(body or {}).encode("utf-8")
        self.client_address = client_address
        self.path = path
        self.headers = {"Host": "127.0.0.1:8787", "Content-Length": str(len(payload))}
        self.rfile = io.BytesIO(payload)
        self.status = None
        self.body = bytearray()
        self.wfile = self

    def send_response(self, code):
        self.status = code

    def send_header(self, key, value):
        pass

    def end_headers(self):
        pass

    def write(self, data):
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.body.extend(data)

    def json(self):
        return json.loads(self.body.decode("utf-8"))


def test_storage_status_loopback_only():
    from api.helpers import bad
    from api import storage_api

    h = _FakeHandler(client_address=_REMOTE, path="/api/storage/status")
    parsed = urlparse(h.path)
    assert storage_api.handle_get(h, parsed) is True
    assert h.status == 403


def test_storage_status_payload():
    from intellect_state import SessionDB
    from api import storage_api

    home = Path(os.environ["INTELLECT_HOME"])
    db_path = home / "state.db"
    SessionDB(db_path=db_path).close()

    h = _FakeHandler(path="/api/storage/status")
    parsed = urlparse(h.path)
    storage_api.handle_get(h, parsed)
    assert h.status == 200
    data = h.json()
    assert data["agent_available"] is True
    assert data["sqlite_exists"] is True
    assert data["dual_write_risk"] == "none"
    assert data["active_sqlite_on_pg"] is False


def test_migrate_dry_run_via_api():
    from intellect_state import SessionDB
    from api import storage_api

    home = Path(os.environ["INTELLECT_HOME"])
    db_path = home / "state.db"
    db = SessionDB(db_path=db_path)
    db.create_session(session_id="api-mig", source="cli", model="m")
    db.close()

    body = {
        "dry_run": True,
        "dsn": "postgresql://u:p@localhost:5432/test",
        "sqlite_path": str(db_path),
    }
    h = _FakeHandler(body=body, path="/api/storage/migrate-sqlite-to-pg")
    parsed = urlparse(h.path)
    storage_api.handle_post(h, parsed, body)
    assert h.status == 200
    data = h.json()
    assert data["dry_run"] is True
    assert "sessions" in data.get("checksum", {})


def test_init_pg_schema_verify_only(monkeypatch):
    from api import storage_api

    calls: list[dict] = []

    def _fake_init(**kwargs):
        calls.append(kwargs)
        return {"ok": True, "verify_only": True, "schema_initialized": False}

    monkeypatch.setattr(
        "agent.storage.migrate_sqlite_to_pg.init_postgresql_schema",
        _fake_init,
    )

    body = {"verify_only": True, "dsn": "postgresql://u:p@localhost:5432/test"}
    h = _FakeHandler(body=body, path="/api/storage/init-pg-schema")
    parsed = urlparse(h.path)
    storage_api.handle_post(h, parsed, body)
    assert h.status == 200
    data = h.json()
    assert data["ok"] is True
    assert calls and calls[0]["verify_only"] is True


def test_storage_status_reports_fresh_pg_install():
    from api import storage_api

    h = _FakeHandler(path="/api/storage/status")
    parsed = urlparse(h.path)
    storage_api.handle_get(h, parsed)
    data = h.json()
    assert data["sqlite_exists"] is False
    assert data.get("fresh_pg_install") is True
