"""Members OAuth provider list — DB-enabled providers vs legacy YAML overlay."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", Path.home() / "workspace" / "intellect-team"))


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-team not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


def test_oauth_status_fields_includes_login_ready_gitee(tmp_path, monkeypatch):
    _ensure_agent_on_path()
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))

    from agent.membership import MembershipDB
    from agent.oauth.storage import encrypt_token

    config = {
        "members": {
            "enabled": True,
            "oauth": {
                "enabled": True,
                "providers": [{"id": "gitee", "enabled": False}],
            },
        },
    }
    db = MembershipDB(config=config)
    try:
        secret = encrypt_token("gitee-secret-test")
        db._conn.execute(
            "UPDATE oauth_providers SET enabled=1, client_id='gitee-app', "
            "client_secret_encrypted=? WHERE id='gitee'",
            (secret,),
        )
        db._conn.commit()
    finally:
        db.close()

    from api.members import _oauth_status_fields

    class Handler:
        headers = {"Host": "localhost:9119"}

        client_address = ("127.0.0.1", 1234)

    class Parsed:
        pass

    fields = _oauth_status_fields(Handler(), Parsed(), config)
    by_id = {p["id"]: p for p in fields.get("oauth_providers") or []}
    assert "gitee" in by_id
    assert by_id["gitee"]["is_ready"] is True


def test_oauth_status_fields_includes_enabled_but_not_ready_provider(tmp_path, monkeypatch):
    _ensure_agent_on_path()
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))

    from agent.membership import MembershipDB

    config = {
        "members": {
            "enabled": True,
            "oauth": {
                "enabled": True,
                "providers": [],
            },
        },
    }
    db = MembershipDB(config=config)
    try:
        db._conn.execute("UPDATE oauth_providers SET enabled=1 WHERE id='gitee'")
        db._conn.commit()
    finally:
        db.close()

    from api.members import _oauth_status_fields

    class Handler:
        headers = {"Host": "localhost:9119"}

        client_address = ("127.0.0.1", 1234)

    class Parsed:
        pass

    fields = _oauth_status_fields(Handler(), Parsed(), config)
    by_id = {p["id"]: p for p in fields.get("oauth_providers") or []}
    assert "gitee" in by_id
    assert by_id["gitee"]["is_ready"] is False
