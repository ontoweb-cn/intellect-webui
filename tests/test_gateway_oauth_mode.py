"""WebUI 网关代理登录模式（v1.5）单元测试。

验证：
1. ``members.oauth.mode`` / 环境变量的模式与网关地址解析；
2. 登录跳转 URL 的拼接与编码；
3. gateway 回调响应到 ``(tokens, claims)`` 的映射（含 IdP 令牌透传）。
"""

from __future__ import annotations

import io
import json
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


def test_gateway_settings_config_wins_over_env(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    monkeypatch.setenv("INTELLECT_OAUTH_MODE", "legacy")
    monkeypatch.setenv("INTELLECT_GATEWAY_URL", "https://env.example.com/gw/")
    config = {
        "members": {
            "oauth": {
                "mode": "gateway",
                "gateway_url": "https://cfg.example.com/intellect/",
            }
        }
    }
    settings = members_api._oauth_gateway_settings(config)
    assert settings == {
        "mode": "gateway",
        "gateway_url": "https://cfg.example.com/intellect",
        "require_member_token": False,
    }


def test_gateway_settings_defaults_to_legacy(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    monkeypatch.delenv("INTELLECT_OAUTH_MODE", raising=False)
    monkeypatch.delenv("INTELLECT_GATEWAY_URL", raising=False)
    monkeypatch.delenv("INTELLECT_REMOTE_AGENT_URL", raising=False)
    assert members_api._oauth_gateway_settings({}) == {
        "mode": "legacy",
        "gateway_url": "",
        "require_member_token": False,
    }


def test_gateway_settings_rejects_non_http_url(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    monkeypatch.setenv("INTELLECT_OAUTH_MODE", "gateway")
    monkeypatch.setenv("INTELLECT_GATEWAY_URL", "file:///etc/passwd")
    assert members_api._oauth_gateway_settings({}) == {
        "mode": "gateway",
        "gateway_url": "",
        "require_member_token": False,
    }


def test_gateway_login_url_encodes_redirect_and_invite():
    _ensure_agent_on_path()
    import api.members as members_api

    url = members_api._oauth_gateway_login_url(
        "https://gw.example.com/intellect",
        "wust-sso",
        "https://ai.example.com/intellect/api/members/oauth/callback",
        "invite 1",
    )
    assert url.startswith("https://gw.example.com/intellect/api/oauth/login/wust-sso?")
    assert "usage=login" in url
    assert "redirect_uri=https%3A%2F%2Fai.example.com" in url
    assert "invite_code=invite+1" in url


def _fake_urlopen(payload: dict):
    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return io.BytesIO(json.dumps(payload).encode("utf-8")).read()

    def _open(req, timeout=10):
        return _Resp()

    return _open


def test_gateway_exchange_maps_idp_tokens(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    payload = {
        "ok": True,
        "member_id": "m-1",
        "token": "imt_member_token",
        "claims": {"sub": "idp-sub", "email": "a@b.c", "name": "A"},
        "idp_tokens": {
            "access_token": "idp-access",
            "refresh_token": "idp-refresh",
            "expires_in": 900,
            "id_token": "x",
        },
    }
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen(payload))
    tokens, claims, error = members_api._oauth_gateway_exchange(
        "https://gw.example.com", "code-1", "state-1"
    )
    assert error == ""
    assert claims == payload["claims"]
    assert tokens == {
        "access_token": "idp-access",
        "refresh_token": "idp-refresh",
        "expires_in": 900,
        "id_token": "",
        "team_token": "imt_member_token",
    }


def test_gateway_exchange_without_idp_tokens_still_logs_in(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    payload = {
        "ok": True,
        "member_id": "m-1",
        "token": "imt_member_token",
        "claims": {"sub": "idp-sub"},
    }
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen(payload))
    tokens, claims, error = members_api._oauth_gateway_exchange(
        "https://gw.example.com", "code-1", "state-1"
    )
    assert error == ""
    assert claims == {"sub": "idp-sub"}
    assert tokens == {
        "access_token": "",
        "refresh_token": "",
        "expires_in": 0,
        "id_token": "",
        "team_token": "imt_member_token",
    }


def test_gateway_exchange_passes_groups_for_role_mapping(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    payload = {
        "ok": True,
        "member_id": "m-1",
        "token": "imt_member_token",
        "claims": {"sub": "idp-sub"},
        "groups": ["members", " admins "],
    }
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen(payload))
    _, claims, error = members_api._oauth_gateway_exchange(
        "https://gw.example.com", "code-1", "state-1"
    )
    assert error == ""
    assert claims["groups"] == ["members", "admins"]


def test_gateway_exchange_rejects_missing_sub(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    payload = {"ok": True, "member_id": "m-1", "claims": {"email": "a@b.c"}}
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen(payload))
    assert members_api._oauth_gateway_exchange(
        "https://gw.example.com", "code-1", "state-1"
    ) == (None, None, "missing_claims")


def test_gateway_exchange_requests_idp_tokens_and_rejects_oversize(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    seen = {}

    def _open(req, timeout=10):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        return _fake_urlopen({"ok": False})(req)

    monkeypatch.setattr("urllib.request.urlopen", _open)
    members_api._oauth_gateway_exchange("https://gw.example.com", "c", "s")
    assert "include_idp_tokens=1" in seen["url"]
    assert seen["auth"] is None

    # 超长 code/state 直接拒绝，不发起请求
    seen.clear()
    assert members_api._oauth_gateway_exchange(
        "https://gw.example.com", "c" * 4097, "s"
    ) == (None, None, "token_exchange_failed")
    assert seen == {}


def test_gateway_error_code_maps_provider_and_state(monkeypatch):
    _ensure_agent_on_path()
    import urllib.error

    import api.members as members_api

    class _HTTPError(urllib.error.HTTPError):
        def __init__(self, status, body):
            super().__init__("https://gw.example.com", status, "err", {}, None)
            self._body = body

        def read(self):
            return self._body

    def _raise(status, body):
        def _open(req, timeout=10):
            raise _HTTPError(status, body)

        return _open

    monkeypatch.setattr(
        "urllib.request.urlopen",
        _raise(404, b'{"error": {"message": "provider not found"}}'),
    )
    assert members_api._oauth_gateway_exchange(
        "https://gw.example.com", "c", "s"
    )[2] == "provider_not_found"

    monkeypatch.setattr(
        "urllib.request.urlopen",
        _raise(400, b'{"error": {"message": "invalid or expired state"}}'),
    )
    assert members_api._oauth_gateway_exchange(
        "https://gw.example.com", "c", "s"
    )[2] == "state_invalid"

    monkeypatch.setattr(
        "urllib.request.urlopen",
        _raise(400, b'{"error": {"message": "token exchange failed"}}'),
    )
    assert members_api._oauth_gateway_exchange(
        "https://gw.example.com", "c", "s"
    )[2] == "token_exchange_failed"


def test_load_member_team_token_handles_missing_and_expiry(monkeypatch):
    _ensure_agent_on_path()
    import time

    import agent.oauth.storage as storage
    import api.members as members_api

    rows: dict[str, dict] = {}
    monkeypatch.setattr(
        storage,
        "load_member_oauth_token",
        lambda provider_id, db, member_id: rows.get(member_id),
    )
    store = object()

    assert members_api.load_member_team_token(store, "") is None
    assert members_api.load_member_team_token(store, "m1") is None

    rows["m1"] = {"access_token": "imt_live", "expires_at": time.time() + 60}
    assert members_api.load_member_team_token(store, "m1") == "imt_live"

    rows["m1"] = {"access_token": "imt_stale", "expires_at": time.time() - 1}
    assert members_api.load_member_team_token(store, "m1") is None


def test_gateway_refresh_posts_and_rotates(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    seen = {}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return io.BytesIO(
                json.dumps(
                    {
                        "ok": True,
                        "access_token": "new",
                        "refresh_token": "rot",
                        "expires_in": 900,
                    }
                ).encode()
            ).read()

    def _open(req, timeout=10):
        seen["url"] = req.full_url
        seen["method"] = req.get_method()
        seen["body"] = json.loads(req.data)
        return _Resp()

    monkeypatch.setattr("urllib.request.urlopen", _open)
    payload, error = members_api._oauth_gateway_refresh(
        "https://gw.example.com", "wust-sso", "old"
    )
    assert error == ""
    assert payload == {
        "access_token": "new",
        "refresh_token": "rot",
        "expires_in": 900,
        "id_token": "",
    }
    assert seen["method"] == "POST"
    assert seen["url"].endswith("/api/oauth/refresh")
    assert seen["body"] == {"provider_id": "wust-sso", "refresh_token": "old"}


def test_gateway_refresh_maps_errors(monkeypatch):
    _ensure_agent_on_path()
    import urllib.error

    import api.members as members_api

    class _HTTPError(urllib.error.HTTPError):
        def __init__(self, status, body=b""):
            super().__init__("https://gw.example.com", status, "err", {}, io.BytesIO(body))

    def _raise(status, body=b""):
        def _open(req, timeout=10):
            raise _HTTPError(status, body)

        return _open

    monkeypatch.setattr(
        "urllib.request.urlopen",
        _raise(401, b'{"error":{"code":"invalid_grant","message":"refresh token rejected"}}'),
    )
    assert members_api._oauth_gateway_refresh(
        "https://gw.example.com", "p", "t"
    )[1] == "invalid_grant"

    # 鉴权层 401（未带服务令牌）不是令牌失效，不能删凭据。
    monkeypatch.setattr(
        "urllib.request.urlopen",
        _raise(401, b'{"error":"Authentication required"}'),
    )
    assert members_api._oauth_gateway_refresh(
        "https://gw.example.com", "p", "t"
    )[1] == "token_exchange_failed"

    # 限流是瞬时的，不能当作令牌失效而删除凭据。
    monkeypatch.setattr("urllib.request.urlopen", _raise(429))
    assert members_api._oauth_gateway_refresh(
        "https://gw.example.com", "p", "t"
    )[1] == "token_exchange_failed"

    monkeypatch.setattr("urllib.request.urlopen", _raise(502))
    assert members_api._oauth_gateway_refresh(
        "https://gw.example.com", "p", "t"
    )[1] == "token_exchange_failed"

    monkeypatch.setattr("urllib.request.urlopen", _raise(404))
    assert members_api._oauth_gateway_refresh(
        "https://gw.example.com", "p", "t"
    )[1] == "invalid_grant"

    assert members_api._oauth_gateway_refresh(
        "https://gw.example.com", "p", "x" * 4097
    ) == (None, "invalid_grant")


def test_gateway_settings_secure_url_and_member_token_flag(monkeypatch):
    _ensure_agent_on_path()
    import api.members as members_api

    monkeypatch.delenv("INTELLECT_ALLOW_INSECURE_GATEWAY", raising=False)
    public_http = members_api._oauth_gateway_settings(
        {"members": {"oauth": {"mode": "gateway", "gateway_url": "http://gw.example.com"}}}
    )
    assert public_http["gateway_url"] == ""

    internal_http = members_api._oauth_gateway_settings(
        {"members": {"oauth": {"mode": "gateway", "gateway_url": "http://intellect-gateway"}}}
    )
    assert internal_http["gateway_url"] == "http://intellect-gateway"

    opted_in = members_api._oauth_gateway_settings(
        {
            "members": {
                "oauth": {
                    "mode": "gateway",
                    "gateway_url": "http://gw.example.com",
                    "allow_insecure_gateway": True,
                    "require_member_token": True,
                }
            }
        }
    )
    assert opted_in["gateway_url"] == "http://gw.example.com"
    assert opted_in["require_member_token"] is True


def test_build_slo_logout_url_preserves_existing_query_and_fragment():
    _ensure_agent_on_path()
    import api.members as members_api

    url = members_api._build_slo_logout_url(
        "https://idp.example.com/logout?tenant=a#done",
        "ia-intellect-team",
        "https://ai.example.com/intellect/login?signed_out=1",
        "st-1",
    )
    assert url.startswith("https://idp.example.com/logout?")
    assert url.endswith("#done")
    assert "tenant=a" in url
    assert "client_id=ia-intellect-team" in url
    assert "state=st-1" in url


def test_oauth_slo_settings_parse_and_default():
    _ensure_agent_on_path()
    import api.members as members_api

    cfg = {
        "members": {
            "oauth": {
                "slo": {
                    "end_session_endpoint": "https://idp.example.com/logout",
                    "client_id": "ia-intellect-team",
                }
            }
        }
    }
    settings = members_api._oauth_slo_settings(cfg)
    assert settings["enabled"] is True
    assert settings["end_session_endpoint"] == "https://idp.example.com/logout"
    assert settings["client_id"] == "ia-intellect-team"
    assert settings["allow_private_network"] is False

    assert members_api._oauth_slo_settings({})["enabled"] is False
