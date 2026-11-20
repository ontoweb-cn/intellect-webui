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


def test_validate_oidc_body_success(idp):
    _ensure_agent_on_path()
    from api.oauth_providers import _validate_oidc_body

    body = {
        "id": "corp-idp",
        "name": "Corp",
        "issuer": f"{idp}/auth",
        "client_id": "ia-intellect-webui",
        "client_secret": "secret",
        "scopes": ["openid", "profile", "email"],
        "enabled": True,
    }
    updates, err = _validate_oidc_body(body)
    assert err is None
    assert updates["client_id"] == "ia-intellect-webui"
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

    def sync_role_from_idp(self, member_id, role, *, actor, groups, provider_id):
        self.calls.append(
            {
                "member_id": member_id,
                "role": role,
                "actor": actor,
                "groups": groups,
                "provider_id": provider_id,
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
