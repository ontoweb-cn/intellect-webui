"""SSO 自动跳转：WebUI 网关模式就绪判定与登录上下文字段。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", REPO.parent / "intellect-team"))


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-team not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


def _config(*, auto_redirect: bool = True, default_provider: str = "wust-sso", slo: bool = True):
    oauth = {
        "mode": "gateway",
        "gateway_url": "https://gw.example.com",
        "auto_redirect": auto_redirect,
        "default_provider": default_provider,
    }
    if slo:
        oauth["slo"] = {
            "enabled": True,
            "end_session_endpoint": "https://idp.example.com/logout",
            "client_id": "ia-agentui",
            "post_logout_redirect_uri": "https://webui.example.com/intellect/login?signed_out=1",
        }
    return {"members": {"oauth": oauth}}


def test_provider_ready_requires_has_token(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    monkeypatch.setattr(
        members_api,
        "_gateway_provider_readiness",
        lambda config: {"wust-sso": False, "ok": True},
    )
    config = _config()
    assert members_api._oauth_provider_ready(config, {"id": "wust-sso", "enabled": True}, True) is False
    assert members_api._oauth_provider_ready(config, {"id": "ok", "enabled": True}, True) is True
    assert members_api._oauth_provider_ready(config, {"id": "ok", "enabled": False}, True) is False


def test_provider_ready_unknown_keeps_buttons_but_blocks_auto(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    monkeypatch.setattr(members_api, "_gateway_provider_readiness", lambda config: None)
    config = _config()
    provider = {"id": "wust-sso", "enabled": True}
    assert members_api._oauth_provider_ready(config, provider, True) is True
    fields = members_api._oauth_auto_redirect_fields(
        config, [{"id": "wust-sso", "is_ready": True}]
    )
    assert fields["oauth_auto_ready"] is False


def test_auto_fields_disabled_skips_gateway(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    calls: list[object] = []

    def _boom(config):
        calls.append(config)
        raise AssertionError("auto_redirect=false must not query gateway")

    monkeypatch.setattr(members_api, "_gateway_provider_readiness", _boom)
    fields = members_api._oauth_auto_redirect_fields(
        _config(auto_redirect=False), [{"id": "wust-sso", "is_ready": True}]
    )
    assert fields["oauth_auto_redirect"] is False
    assert fields["oauth_auto_ready"] is False
    assert calls == []


def test_auto_fields_oauth_disabled_skips_gateway(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    calls: list[object] = []

    def _boom(config):
        calls.append(config)
        raise AssertionError("oauth disabled must not query gateway")

    monkeypatch.setattr(members_api, "_gateway_provider_readiness", _boom)
    fields = members_api._oauth_auto_redirect_fields(
        _config(), [{"id": "wust-sso", "is_ready": True}], oauth_on=False
    )
    assert fields["oauth_auto_ready"] is False
    assert calls == []


def test_auto_fields_ready(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    monkeypatch.setattr(
        members_api,
        "_gateway_provider_readiness",
        lambda config: {"wust-sso": True},
    )
    fields = members_api._oauth_auto_redirect_fields(
        _config(), [{"id": "wust-sso", "is_ready": True}]
    )
    assert fields == {
        "oauth_auto_redirect": True,
        "oauth_default_provider": "wust-sso",
        "oauth_auto_ready": True,
    }


def test_auto_fields_requires_slo(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    monkeypatch.setattr(
        members_api,
        "_gateway_provider_readiness",
        lambda config: {"wust-sso": True},
    )
    fields = members_api._oauth_auto_redirect_fields(
        _config(slo=False), [{"id": "wust-sso", "is_ready": True}]
    )
    assert fields["oauth_auto_ready"] is False


def test_auto_fields_multiple_without_default(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    monkeypatch.setattr(
        members_api,
        "_gateway_provider_readiness",
        lambda config: {"a": True, "b": True},
    )
    fields = members_api._oauth_auto_redirect_fields(
        _config(default_provider=""),
        [{"id": "a", "is_ready": True}, {"id": "b", "is_ready": True}],
    )
    assert fields["oauth_auto_ready"] is False


def test_login_context_propagates_auto_fields(monkeypatch):
    """登录页上下文必须透传自动跳转字段，否则 login.js 永远不跳转。"""
    _ensure_agent_on_path()
    import api.auth as auth_api
    import api.members as members_api
    import agent.membership as membership

    status = {
        "teams_enabled": False,
        "oauth_enabled": True,
        "oauth_required": False,
        "oauth_providers": [{"id": "wust-sso", "is_ready": True}],
        "oauth_callback_uri": "https://webui.example.com/intellect/api/members/oauth/callback",
        "oauth_auto_redirect": True,
        "oauth_default_provider": "wust-sso",
        "oauth_auto_ready": True,
    }
    monkeypatch.setattr(auth_api, "is_auth_enabled", lambda: False)
    monkeypatch.setattr(members_api, "agent_membership_available", lambda: True)
    monkeypatch.setattr(members_api, "get_status", lambda handler, parsed: status)
    monkeypatch.setattr(
        members_api,
        "load_members_config",
        lambda: {"members": {"enabled": True}},
    )
    monkeypatch.setattr(membership, "is_members_enabled", lambda config: True)

    ctx = auth_api.build_login_context(object(), object())
    members = ctx["members"]
    assert members["oauth_auto_redirect"] is True
    assert members["oauth_default_provider"] == "wust-sso"
    assert members["oauth_auto_ready"] is True


def test_legacy_authorize_url_forwards_prompt(monkeypatch):
    """legacy 分支必须把 prompt=login 透传到 IdP 授权 URL。"""
    _ensure_agent_on_path()
    import agent.oauth.login_flow as login_flow
    import api.members as members_api

    captured = {}

    def fake_build(cfg, redirect_uri, state, code_challenge=None, nonce=None, prompt=None):
        captured["prompt"] = prompt
        return "https://idp.example/authorize"

    monkeypatch.setattr(
        members_api,
        "_oauth_get_login_provider",
        lambda config, pid, store: type("Cfg", (), {"enabled": True})(),
    )
    monkeypatch.setattr(login_flow, "build_authorization_url", fake_build)
    monkeypatch.setattr(login_flow, "provider_login_ready", lambda cfg: True)

    url, err = members_api._oauth_build_authorize_url(
        {},
        "wust-sso",
        store=object(),
        redirect_uri="https://webui.example.com/cb",
        state="s",
        code_challenge=None,
        prompt="login",
    )
    assert err is None
    assert url == "https://idp.example/authorize"
    assert captured["prompt"] == "login"
