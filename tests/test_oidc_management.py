"""OIDC management validation and role mapping tests."""

from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

AGENT_ROOT = Path(
    os.environ.get("INTELLECT_AGENT_ROOT", Path.home() / "workspace" / "intellect-team")
)


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-team not available")
    if str(AGENT_ROOT) not in sys.path:
        sys.path.insert(0, str(AGENT_ROOT))


class _Handler(BaseHTTPRequestHandler):
    payload: dict = {}

    def do_GET(self):  # noqa: N802
        body = json.dumps(self.payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: D401
        return


@pytest.fixture()
def idp():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    _Handler.payload = {
        "issuer": f"{base}/auth",
        "authorization_endpoint": f"{base}/auth/login/oauth/authorize",
        "token_endpoint": f"{base}/auth/api/login/oauth/access_token",
        "userinfo_endpoint": f"{base}/auth/api/userinfo",
        "jwks_uri": f"{base}/auth/.well-known/jwks",
        "end_session_endpoint": f"{base}/auth/api/logout",
        "code_challenge_methods_supported": ["S256"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }
    yield base
    server.shutdown()
    server.server_close()


def test_validate_oidc_body_success(idp, monkeypatch):
    _ensure_agent_on_path()
    # provider secret 的加密已改为「与 Rust gateway 兼容」的 AES-GCM 格式
    # （enc:v1: + INTELLECT_SECRET_KEY），无主密钥时 fail-closed。
    monkeypatch.setenv(
        "INTELLECT_SECRET_KEY", "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
    )
    from api.oauth_providers import _validate_oidc_body

    body = {
        "id": "corp-idp",
        "name": "Corp",
        "issuer": f"{idp}/auth",
        "client_id": "ia-intellect-team",
        "client_secret": "secret",
        "scopes": ["openid", "profile", "email"],
        "enabled": True,
    }
    updates, err = _validate_oidc_body(body)
    assert err is None
    assert updates["client_id"] == "ia-intellect-team"
    assert updates["authorize_url"].endswith("/authorize")
    assert updates["token_url"].endswith("/access_token")
    assert updates["tenant_config"]["issuer"] == f"{idp}/auth"
    assert updates["client_secret_encrypted"]


def test_validate_requires_openid_scope(idp):
    _ensure_agent_on_path()
    from api.oauth_providers import _validate_oidc_body

    _, err = _validate_oidc_body(
        {
            "id": "corp-idp",
            "issuer": f"{idp}/auth",
            "client_id": "x",
            "client_secret": "y",
            "scopes": ["profile"],
        }
    )
    assert err == "missing_openid_scope"


def test_validate_rejects_issuer_mismatch(idp):
    _ensure_agent_on_path()
    from api.oauth_providers import _validate_oidc_body

    _, err = _validate_oidc_body(
        {
            "id": "corp-idp",
            "issuer": "https://other.example.com/auth",
            "discovery_url": f"{idp}/auth/.well-known/openid-configuration",
            "client_id": "x",
            "client_secret": "y",
            "scopes": ["openid"],
        }
    )
    assert err == "issuer_mismatch"


def _cfg(role_mapping):
    return SimpleNamespace(
        id="corp-idp",
        tenant_config={"role_mapping": role_mapping},
    )


class _Store:
    def __init__(self):
        self.calls = []

    def sync_role_from_idp(
        self, member_id, role, *, actor, groups, provider_id, lock_manual=True
    ):
        self.calls.append(
            {
                "member_id": member_id,
                "role": role,
                "actor": actor,
                "groups": groups,
                "provider_id": provider_id,
                "lock_manual": lock_manual,
            }
        )


def test_role_mapping_prefers_highest_role():
    _ensure_agent_on_path()
    from api.members import _apply_oidc_role_mapping

    store = _Store()
    cfg = _cfg(
        {
            "enabled": True,
            "default_role": "member",
            "allow_owner": False,
            "rules": [
                {"group": "members", "role": "member"},
                {"group": "admins", "role": "admin"},
            ],
        }
    )
    _apply_oidc_role_mapping(cfg, {"groups": ["members", "admins"]}, "m1", store)
    assert store.calls[0]["role"] == "admin"
    assert store.calls[0]["groups"] == ["members", "admins"]


def test_role_mapping_owner_guard():
    _ensure_agent_on_path()
    from api.members import _apply_oidc_role_mapping

    store = _Store()
    cfg = _cfg(
        {
            "enabled": True,
            "default_role": "member",
            "allow_owner": False,
            "rules": [{"group": "owners", "role": "owner"}],
        }
    )
    _apply_oidc_role_mapping(cfg, {"groups": ["owners"]}, "m1", store)
    assert store.calls[0]["role"] == "admin"


def test_role_mapping_keep_when_missing():
    _ensure_agent_on_path()
    from api.members import _apply_oidc_role_mapping

    store = _Store()
    cfg = _cfg(
        {
            "enabled": True,
            "default_role": "member",
            "on_missing_groups": "keep",
            "rules": [{"group": "admins", "role": "admin"}],
        }
    )
    _apply_oidc_role_mapping(cfg, {"groups": []}, "m1", store)
    assert store.calls == []


class TestSecretCryptoCompat:
    """provider client_secret 的加密格式必须与 Rust gateway 兼容。

    背景：webui 与 gateway 共用同一个 DB。gateway 用
    intellect-storage::secret_crypto（enc:v1: + AES-256-GCM +
    INTELLECT_SECRET_KEY）解密；此前 webui 用 Fernet（另一套密钥），
    gateway 会把 Fernet 密文当明文 → IdP 收到密文 → invalid_client。
    """

    KEY = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="  # 32 bytes, test-only

    def test_format_has_enc_v1_prefix(self, monkeypatch):
        _ensure_agent_on_path()
        monkeypatch.setenv("INTELLECT_SECRET_KEY", self.KEY)
        from api.oauth_providers import _persist_client_secret

        out = _persist_client_secret("s3cr3t-value")
        assert out.startswith("enc:v1:"), out[:16]
        assert "s3cr3t-value" not in out

    def test_roundtrip(self, monkeypatch):
        _ensure_agent_on_path()
        monkeypatch.setenv("INTELLECT_SECRET_KEY", self.KEY)
        from api.oauth_providers import _persist_client_secret, _secret_decrypt

        plain = "492a2dd9ab452704fb5569aa62f4772db8e3f246"
        assert _secret_decrypt(_persist_client_secret(plain)) == plain

    def test_idempotent(self, monkeypatch):
        _ensure_agent_on_path()
        monkeypatch.setenv("INTELLECT_SECRET_KEY", self.KEY)
        from api.oauth_providers import _persist_client_secret

        once = _persist_client_secret("x")
        assert _persist_client_secret(once) == once

    def test_fail_closed_without_key(self, monkeypatch):
        _ensure_agent_on_path()
        monkeypatch.delenv("INTELLECT_SECRET_KEY", raising=False)
        monkeypatch.delenv("INTELLECT_ALLOW_PLAINTEXT_SECRETS", raising=False)
        from api.oauth_providers import _persist_client_secret

        try:
            _persist_client_secret("x")
        except Exception:
            pass
        else:
            raise AssertionError("无主密钥时必须 fail-closed，不能回退明文")

    def test_empty_secret_returns_empty(self, monkeypatch):
        _ensure_agent_on_path()
        monkeypatch.setenv("INTELLECT_SECRET_KEY", self.KEY)
        from api.oauth_providers import _persist_client_secret

        assert _persist_client_secret("") == ""
        assert _persist_client_secret("   ") == ""


def test_validate_redirect_uris_accepts_http_and_https():
    _ensure_agent_on_path()
    from api.oauth_providers import _validate_redirect_uris

    uris = [
        "https://ai.wust.edu.cn/api/bff/auth/oauth/callback",
        "http://localhost:9391/api/bff/auth/oauth/callback",
    ]
    cleaned, err = _validate_redirect_uris(uris)
    assert err is None
    assert cleaned == uris


def test_validate_redirect_uris_rejects_invalid_entries():
    _ensure_agent_on_path()
    from api.oauth_providers import _validate_redirect_uris

    for bad in (["javascript:alert(1)"], ["/relative/callback"], ["https://"], "not-a-list", [123]):
        cleaned, err = _validate_redirect_uris(bad)
        assert err, f"should reject {bad!r}"
        assert cleaned is None


def test_validate_redirect_uris_none_means_unchanged():
    _ensure_agent_on_path()
    from api.oauth_providers import _validate_redirect_uris

    assert _validate_redirect_uris(None) == (None, None)


def test_validate_oidc_body_includes_redirect_uris(idp, monkeypatch):
    _ensure_agent_on_path()
    monkeypatch.setenv(
        "INTELLECT_SECRET_KEY", "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
    )
    from api.oauth_providers import _validate_oidc_body

    body = {
        "id": "corp-idp",
        "name": "Corp",
        "issuer": f"{idp}/auth",
        "client_id": "ia-intellect-team",
        "client_secret": "secret",
        "scopes": ["openid", "profile"],
        "enabled": True,
        "redirect_uris": ["http://localhost:9391/api/bff/auth/oauth/callback"],
    }
    updates, err = _validate_oidc_body(body)
    assert err is None
    meta = updates["extra_metadata"]
    assert meta["redirect_uris"] == ["http://localhost:9391/api/bff/auth/oauth/callback"]
    assert meta["oidc"]["issuer_checked"] is True


def test_attach_redirect_uris_defaults_and_preserves_remote_values():
    _ensure_agent_on_path()
    from api.oauth_providers import _attach_redirect_uris

    providers = [{"id": "a"}, {"id": "b", "redirect_uris": ["https://idp/cb"]}]
    _attach_redirect_uris(providers)
    assert providers[0]["redirect_uris"] == []
    assert providers[1]["redirect_uris"] == ["https://idp/cb"]
