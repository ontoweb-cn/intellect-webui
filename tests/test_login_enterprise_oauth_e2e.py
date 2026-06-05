"""WeCom / DingTalk /login OAuth E2E — DB-backed status + authorize redirect."""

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


def _bootstrap_store(tmp_path, monkeypatch):
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    (tmp_path / "config.yaml").write_text(
        "members:\n  enabled: true\n  oauth:\n    enabled: true\n",
        encoding="utf-8",
    )
    from agent.membership import MembershipDB, run_bootstrap

    config = {"members": {"enabled": True, "oauth": {"enabled": True}}}
    run_bootstrap(config)
    return config, MembershipDB(config=config)


def _seed_wecom(store) -> None:
    from agent.oauth.storage import encrypt_token

    secret = encrypt_token("wecom-secret-test")
    tenant = '{"corp_id":"ww-test-corp","agent_id":"1000001"}'
    store._conn.execute(
        "UPDATE oauth_providers SET enabled=1, client_secret_encrypted=?, "
        "tenant_config=? WHERE id='wecom'",
        (secret, tenant),
    )
    store._conn.commit()


def _seed_dingtalk(store) -> None:
    from agent.oauth.storage import encrypt_token

    secret = encrypt_token("dingtalk-secret-test")
    store._conn.execute(
        "UPDATE oauth_providers SET enabled=1, client_id='ding-app-key', "
        "client_secret_encrypted=? WHERE id='dingtalk'",
        (secret,),
    )
    store._conn.commit()


def test_wecom_in_oauth_status_when_credentials_ready(tmp_path, monkeypatch):
    _ensure_agent_on_path()
    config, store = _bootstrap_store(tmp_path, monkeypatch)
    try:
        _seed_wecom(store)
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
        assert "wecom" in ids
        wecom = next(p for p in fields["oauth_providers"] if p["id"] == "wecom")
        assert wecom.get("auth_flow") == "oauth2_wecom"
    finally:
        store.close()


def test_wecom_authorize_url_uses_weixin_domain(tmp_path, monkeypatch):
    _ensure_agent_on_path()
    config, store = _bootstrap_store(tmp_path, monkeypatch)
    try:
        _seed_wecom(store)
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        url, err = members_api._oauth_build_authorize_url(
            config,
            "wecom",
            store=store,
            redirect_uri="http://127.0.0.1:9119/api/members/oauth/callback",
            state="wecom-state",
            code_challenge=None,
        )
        assert err is None, err
        assert url is not None
        parsed = urlparse(url)
        assert "open.weixin.qq.com" in parsed.netloc
        assert "appid=ww-test-corp" in (parsed.query or "")
        assert "agentid=1000001" in (parsed.query or "")
    finally:
        store.close()


def test_wecom_oauth_authorize_http_redirect(tmp_path, monkeypatch):
    _ensure_agent_on_path()
    config, store = _bootstrap_store(tmp_path, monkeypatch)
    try:
        _seed_wecom(store)
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        monkeypatch.setattr(members_api, "_store", lambda: store)
        handler = MagicMock()
        handler.client_address = ("127.0.0.1", 9119)
        handler.headers = {"Host": "127.0.0.1:9119"}
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()

        parsed = urlparse("/api/members/oauth/authorize?provider=wecom&return_to=%2F")
        assert members_api._handle_oauth_authorize(handler, parsed) is True
        location = ""
        for call in handler.send_header.call_args_list:
            if call[0][0].lower() == "location":
                location = call[0][1]
                break
        assert "open.weixin.qq.com/connect/oauth2/authorize" in location
        assert "appid=ww-test-corp" in location
    finally:
        store.close()


def test_dingtalk_in_oauth_status_when_credentials_ready(tmp_path, monkeypatch):
    _ensure_agent_on_path()
    config, store = _bootstrap_store(tmp_path, monkeypatch)
    try:
        _seed_dingtalk(store)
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
        assert "dingtalk" in ids
        ding = next(p for p in fields["oauth_providers"] if p["id"] == "dingtalk")
        assert ding.get("auth_flow") == "oauth2_dingtalk"
    finally:
        store.close()


def test_dingtalk_authorize_url_uses_dingtalk_domain(tmp_path, monkeypatch):
    _ensure_agent_on_path()
    config, store = _bootstrap_store(tmp_path, monkeypatch)
    try:
        _seed_dingtalk(store)
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        url, err = members_api._oauth_build_authorize_url(
            config,
            "dingtalk",
            store=store,
            redirect_uri="http://127.0.0.1:9119/api/members/oauth/callback",
            state="ding-state",
            code_challenge=None,
        )
        assert err is None, err
        assert url is not None
        parsed = urlparse(url)
        assert "login.dingtalk.com" in parsed.netloc
        assert "client_id=ding-app-key" in (parsed.query or "")
    finally:
        store.close()


def test_dingtalk_oauth_authorize_http_redirect(tmp_path, monkeypatch):
    _ensure_agent_on_path()
    config, store = _bootstrap_store(tmp_path, monkeypatch)
    try:
        _seed_dingtalk(store)
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        monkeypatch.setattr(members_api, "_store", lambda: store)
        handler = MagicMock()
        handler.client_address = ("127.0.0.1", 9119)
        handler.headers = {"Host": "127.0.0.1:9119"}
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()

        parsed = urlparse("/api/members/oauth/authorize?provider=dingtalk&return_to=%2F")
        assert members_api._handle_oauth_authorize(handler, parsed) is True
        location = ""
        for call in handler.send_header.call_args_list:
            if call[0][0].lower() == "location":
                location = call[0][1]
                break
        assert "login.dingtalk.com/oauth2/auth" in location
        assert "client_id=ding-app-key" in location
    finally:
        store.close()
