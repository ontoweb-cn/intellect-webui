"""Feishu /login OAuth E2E — status listing and authorize redirect."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import urlparse

import pytest

REPO = Path(__file__).resolve().parents[1]
AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", REPO.parent / "intellect-agent"))


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-agent not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


def _seed_feishu_provider(store, *, domain: str = "feishu") -> None:
    from agent.oauth.storage import encrypt_token

    secret = encrypt_token("feishu-secret-test")
    tenant_config = f'{{"domain":"{domain}"}}'
    store._conn.execute(
        "UPDATE oauth_providers SET enabled=1, client_id='feishu-app', "
        "client_secret_encrypted=?, tenant_config=? WHERE id='feishu'",
        (secret, tenant_config),
    )
    store._conn.commit()


def test_feishu_in_oauth_status_when_credentials_ready(tmp_path, monkeypatch):
    """Enabled Feishu with client_id + secret appears in login provider list."""
    _ensure_agent_on_path()
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    (tmp_path / "config.yaml").write_text(
        "members:\n  enabled: true\n  oauth:\n    enabled: true\n",
        encoding="utf-8",
    )
    from agent.membership import MembershipDB, run_bootstrap

    config = {"members": {"enabled": True, "oauth": {"enabled": True}}}
    run_bootstrap(config)
    store = MembershipDB(config=config)
    try:
        _seed_feishu_provider(store)
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        monkeypatch.setattr(members_api, "_store", lambda: store)
        class Parsed:
            pass

        fields = members_api._oauth_status_fields(
            MagicMock(headers={"Host": "127.0.0.1:9119"}, client_address=("127.0.0.1", 9119)),
            Parsed(),
            config,
        )
        ids = {p["id"] for p in fields.get("oauth_providers") or []}
        assert "feishu" in ids
        feishu = next(p for p in fields["oauth_providers"] if p["id"] == "feishu")
        assert feishu.get("auth_flow") == "oauth2_feishu"
    finally:
        store.close()


def test_feishu_authorize_url_uses_feishu_domain(tmp_path, monkeypatch):
    """build_authorization_url targets accounts.feishu.cn for default tenant."""
    _ensure_agent_on_path()
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    (tmp_path / "config.yaml").write_text(
        "members:\n  enabled: true\n  oauth:\n    enabled: true\n",
        encoding="utf-8",
    )
    from agent.membership import MembershipDB, run_bootstrap

    config = {"members": {"enabled": True, "oauth": {"enabled": True}}}
    run_bootstrap(config)
    store = MembershipDB(config=config)
    try:
        _seed_feishu_provider(store, domain="feishu")
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        url, err = members_api._oauth_build_authorize_url(
            config,
            "feishu",
            store=store,
            redirect_uri="http://127.0.0.1:9119/api/members/oauth/callback",
            state="feishu-state",
            code_challenge=None,
        )
        assert err is None, err
        assert url is not None
        parsed = urlparse(url)
        assert "feishu.cn" in parsed.netloc
        assert "client_id=feishu-app" in (parsed.query or "")
    finally:
        store.close()


def test_feishu_authorize_url_uses_lark_domain(tmp_path, monkeypatch):
    """tenant domain=lark switches authorize host to larksuite.com."""
    _ensure_agent_on_path()
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    (tmp_path / "config.yaml").write_text(
        "members:\n  enabled: true\n  oauth:\n    enabled: true\n",
        encoding="utf-8",
    )
    from agent.membership import MembershipDB, run_bootstrap

    config = {"members": {"enabled": True, "oauth": {"enabled": True}}}
    run_bootstrap(config)
    store = MembershipDB(config=config)
    try:
        _seed_feishu_provider(store, domain="lark")
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        url, err = members_api._oauth_build_authorize_url(
            config,
            "feishu",
            store=store,
            redirect_uri="http://127.0.0.1:9119/api/members/oauth/callback",
            state="lark-state",
            code_challenge=None,
        )
        assert err is None, err
        assert url is not None
        parsed = urlparse(url)
        assert "larksuite.com" in parsed.netloc
    finally:
        store.close()


def test_feishu_oauth_authorize_http_redirect(tmp_path, monkeypatch):
    """GET /api/members/oauth/authorize?provider=feishu redirects to Feishu IdP."""
    _ensure_agent_on_path()
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    (tmp_path / "config.yaml").write_text(
        "members:\n  enabled: true\n  oauth:\n    enabled: true\n",
        encoding="utf-8",
    )
    from agent.membership import MembershipDB, run_bootstrap

    config = {"members": {"enabled": True, "oauth": {"enabled": True}}}
    run_bootstrap(config)
    store = MembershipDB(config=config)
    try:
        _seed_feishu_provider(store)
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        monkeypatch.setattr(members_api, "_store", lambda: store)
        handler = MagicMock()
        handler.client_address = ("127.0.0.1", 9119)
        handler.headers = {"Host": "127.0.0.1:9119"}
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()

        parsed = urlparse("/api/members/oauth/authorize?provider=feishu&return_to=%2F")
        assert members_api._handle_oauth_authorize(handler, parsed) is True
        location = ""
        for call in handler.send_header.call_args_list:
            if call[0][0].lower() == "location":
                location = call[0][1]
                break
        assert "feishu.cn" in location
        assert "client_id=feishu-app" in location
    finally:
        store.close()
