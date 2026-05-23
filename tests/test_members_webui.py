"""WebUI members API (embedded intellect-agent stack, not dashboard proxy)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", Path.home() / "workspace" / "intellect-agent"))


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-agent not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


def _bootstrap_config(yaml_text: str) -> None:
    from tests.conftest import TEST_STATE_DIR

    _ensure_agent_on_path()
    (TEST_STATE_DIR / "config.yaml").write_text(yaml_text, encoding="utf-8")
    from agent.membership import run_bootstrap
    from intellect_cli.config import load_config

    run_bootstrap(load_config())


def _cookie_header(headers) -> str:
    if hasattr(headers, "get_all"):
        lines = headers.get_all("Set-Cookie") or []
    else:
        raw = headers.get("Set-Cookie", "")
        lines = [raw] if raw else []
    pairs = [line.split(";", 1)[0].strip() for line in lines if line]
    return "; ".join(pairs)


def _request_json(
    base_url: str,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[dict[str, Any], int, Any]:
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = Request(base_url + path, data=data, method=method, headers=hdrs)
    try:
        with urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode())
            return payload, resp.status, resp.headers
    except HTTPError as exc:
        payload = json.loads(exc.read().decode())
        return payload, exc.code, exc.headers


@pytest.fixture
def members_enabled_home(test_server):
    """Enable members on the isolated test_server INTELLECT_HOME."""
    from tests.conftest import TEST_STATE_DIR

    _bootstrap_config(
        "members:\n  enabled: true\n  teams:\n    enabled: true\n"
        "  profile_admins:\n    - alice\n"
        "  oauth:\n    enabled: false\n"
    )
    yield TEST_STATE_DIR
    _bootstrap_config("members:\n  enabled: false\n")


@pytest.fixture
def members_oauth_home(test_server):
    """Members + OAuth enabled (inline github client_secret for link URL tests)."""
    from tests.conftest import TEST_STATE_DIR

    _bootstrap_config(
        "members:\n"
        "  enabled: true\n"
        "  teams:\n"
        "    enabled: true\n"
        "  profile_admins:\n"
        "    - alice\n"
        "  oauth:\n"
        "    enabled: true\n"
        "    providers:\n"
        "      - id: github\n"
        "        client_id: test-client\n"
        "        client_secret: test-secret\n"
        "        enabled: true\n"
    )
    yield TEST_STATE_DIR
    _bootstrap_config("members:\n  enabled: false\n")


def test_members_status_without_members_config(test_server, base_url):
    with urlopen(f"{base_url}/api/members/status") as resp:
        data = json.loads(resp.read().decode())
    assert "enabled" in data
    assert data.get("agent_available") is True


def test_members_enabled_status(members_enabled_home, base_url):
    with urlopen(f"{base_url}/api/members/status") as resp:
        status = json.loads(resp.read().decode())
    assert status["enabled"] is True
    assert status["teams_enabled"] is True
    assert status.get("agent_available") is True


def test_login_context_legacy_mode(test_server, base_url):
    _bootstrap_config("members:\n  enabled: false\n")
    payload, status, _ = _request_json(base_url, "GET", "/api/auth/login-context")
    assert status == 200
    assert payload["mode"] == "legacy"
    assert payload["members"]["enabled"] is False


def test_login_context_multi_user(members_enabled_home, base_url):
    payload, status, _ = _request_json(base_url, "GET", "/api/auth/login-context")
    assert status == 200
    assert payload["mode"] == "multi_user"
    assert payload["show_local_dev_form"] is True


def test_login_context_includes_oauth_callback_uri(members_oauth_home, base_url):
    payload, status, _ = _request_json(base_url, "GET", "/api/auth/login-context")
    assert status == 200
    assert payload["mode"] == "multi_user"
    uri = payload["members"].get("oauth_callback_uri") or ""
    assert uri.endswith("/api/members/oauth/callback")


def test_members_localhost_picker_session(members_enabled_home, base_url):
    payload, status, headers = _request_json(
        base_url, "POST", "/api/members/session", {"member_id": "alice"}
    )
    assert status == 200
    assert payload.get("member_id") == "alice"
    cookie = _cookie_header(headers)
    assert "intellect_dashboard_member=alice" in cookie


def test_member_session_satisfies_login_context(members_enabled_home, base_url):
    _, status, headers = _request_json(
        base_url, "POST", "/api/members/session", {"member_id": "devuser"}
    )
    assert status == 200
    cookie = _cookie_header(headers)
    ctx, ctx_status, _ = _request_json(
        base_url, "GET", "/api/auth/login-context", headers={"Cookie": cookie}
    )
    assert ctx_status == 200
    assert ctx["login_complete"] is True
    assert ctx["member_logged_in"] is True


def test_members_redeem_invite_sets_session(members_enabled_home, base_url):
    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    store = MembershipStore()
    try:
        code = store.create_invite("alice", reserved_member_id="bob")
    finally:
        store.close()

    payload, status, headers = _request_json(
        base_url, "POST", "/api/members/redeem", {"code": code, "member_id": "bob"}
    )
    assert status == 200
    assert payload.get("member_id") == "bob"
    cookie = _cookie_header(headers)
    assert "intellect_dashboard_member=bob" in cookie
    assert "intellect_member_session=" in cookie

    authed, authed_status, _ = _request_json(
        base_url, "GET", "/api/members/status", headers={"Cookie": cookie}
    )
    assert authed_status == 200
    assert authed.get("actor_member_id") == "bob"


def test_members_redeem_missing_code(members_enabled_home, base_url):
    payload, status, _ = _request_json(base_url, "POST", "/api/members/redeem", {"code": ""})
    assert status == 400
    assert "error" in payload


def test_members_identity_link_requires_session(members_oauth_home, base_url):
    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/me/identities/link",
        {"provider": "github", "return_to": "/"},
    )
    assert status == 401
    assert "error" in payload


def test_webui_oauth_callback_uri_strips_duplicate_path(members_oauth_home):
    from tests.conftest import TEST_STATE_DIR
    from agent.membership import run_bootstrap
    from api.members import webui_oauth_callback_uri, _load_config
    from intellect_cli.config import load_config
    from urllib.parse import urlparse
    from types import SimpleNamespace

    (TEST_STATE_DIR / "config.yaml").write_text(
        "members:\n"
        "  enabled: true\n"
        "  teams:\n"
        "    enabled: true\n"
        "  profile_admins:\n"
        "    - alice\n"
        "  oauth:\n"
        "    enabled: true\n"
        "    callback_base_url: http://127.0.0.1:9191/api/members/oauth/callback\n"
        "    providers:\n"
        "      - id: gitee\n"
        "        client_id: test-client\n"
        "        client_secret: test-secret\n"
        "        enabled: true\n",
        encoding="utf-8",
    )
    run_bootstrap(load_config())
    config = _load_config()
    handler = SimpleNamespace(
        headers={"Host": "127.0.0.1:9191"},
        client_address=("127.0.0.1", 50000),
    )
    parsed = urlparse("/api/members/oauth/authorize?provider=gitee")
    uri = webui_oauth_callback_uri(config, handler, parsed)
    assert uri == "http://localhost:9191/api/members/oauth/callback"
    assert uri.count("/api/members/oauth/callback") == 1


def test_webui_oauth_callback_uri_canonicalizes_127_to_localhost(members_oauth_home):
    from tests.conftest import TEST_STATE_DIR
    from agent.membership import run_bootstrap
    from api.members import webui_oauth_callback_uri, _load_config
    from intellect_cli.config import load_config
    from urllib.parse import urlparse
    from types import SimpleNamespace

    (TEST_STATE_DIR / "config.yaml").write_text(
        "members:\n"
        "  enabled: true\n"
        "  teams:\n"
        "    enabled: true\n"
        "  profile_admins:\n"
        "    - alice\n"
        "  oauth:\n"
        "    enabled: true\n"
        "    providers:\n"
        "      - id: gitee\n"
        "        client_id: test-client\n"
        "        client_secret: test-secret\n"
        "        enabled: true\n",
        encoding="utf-8",
    )
    run_bootstrap(load_config())
    config = _load_config()
    handler = SimpleNamespace(
        headers={"Host": "127.0.0.1:9119"},
        client_address=("127.0.0.1", 50000),
    )
    parsed = urlparse("/api/members/oauth/authorize?provider=gitee")
    uri = webui_oauth_callback_uri(config, handler, parsed)
    assert uri == "http://localhost:9119/api/members/oauth/callback"


def test_webui_oauth_callback_uri_prefers_host_port_on_loopback(members_oauth_home):
    from tests.conftest import TEST_STATE_DIR
    from agent.membership import run_bootstrap
    from api.members import webui_oauth_callback_uri, _load_config
    from intellect_cli.config import load_config
    from urllib.parse import urlparse
    from types import SimpleNamespace

    (TEST_STATE_DIR / "config.yaml").write_text(
        "members:\n"
        "  enabled: true\n"
        "  teams:\n"
        "    enabled: true\n"
        "  profile_admins:\n"
        "    - alice\n"
        "  oauth:\n"
        "    enabled: true\n"
        "    callback_base_url: http://127.0.0.1:9191\n"
        "    providers:\n"
        "      - id: gitee\n"
        "        client_id: test-client\n"
        "        client_secret: test-secret\n"
        "        enabled: true\n",
        encoding="utf-8",
    )
    run_bootstrap(load_config())
    config = _load_config()
    handler = SimpleNamespace(
        headers={"Host": "localhost:9119"},
        client_address=("127.0.0.1", 50000),
    )
    parsed = urlparse("/api/members/oauth/authorize?provider=gitee")
    uri = webui_oauth_callback_uri(config, handler, parsed)
    assert uri == "http://localhost:9119/api/members/oauth/callback"


def test_members_status_includes_oauth_callback_uri(members_oauth_home, base_url):
    payload, status, _ = _request_json(base_url, "GET", "/api/members/status")
    assert status == 200
    assert payload.get("oauth_callback_uri", "").endswith("/api/members/oauth/callback")


def test_members_identity_link_returns_authorize_url(members_oauth_home, base_url):
    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    store = MembershipStore()
    try:
        code = store.create_invite("alice", reserved_member_id="carol")
    finally:
        store.close()

    _, redeem_status, redeem_headers = _request_json(
        base_url, "POST", "/api/members/redeem", {"code": code, "member_id": "carol"}
    )
    assert redeem_status == 200
    cookie = _cookie_header(redeem_headers)

    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/me/identities/link",
        {"provider": "github", "return_to": "/"},
        headers={"Cookie": cookie},
    )
    assert status == 200
    authorize_url = payload.get("authorize_url") or ""
    assert authorize_url
    assert "github.com" in authorize_url


def test_members_status_lists_feishu_oauth_provider(test_server, base_url):
    _bootstrap_config(
        "members:\n"
        "  enabled: true\n"
        "  teams:\n"
        "    enabled: true\n"
        "  profile_admins:\n"
        "    - alice\n"
        "  oauth:\n"
        "    enabled: true\n"
        "    providers:\n"
        "      - id: feishu\n"
        "        client_id: cli_test\n"
        "        client_secret: test-feishu-secret\n"
        "        domain: feishu\n"
        "        enabled: true\n"
    )
    payload, status, _ = _request_json(base_url, "GET", "/api/members/status")
    assert status == 200
    providers = payload.get("oauth_providers") or []
    feishu = next((p for p in providers if p.get("id") == "feishu"), None)
    assert feishu is not None
    assert feishu.get("display_name") == "飞书"
    assert feishu.get("type") == "feishu"
    _bootstrap_config("members:\n  enabled: false\n")
