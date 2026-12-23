"""WebUI members API (embedded intellect-team stack, not dashboard proxy)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from tests.agent_gate import requires_team

AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", Path.home() / "workspace" / "intellect-team"))


@pytest.fixture(autouse=True)
def _reset_members_config_after_test():
    """每个用例后恢复 legacy 配置，避免 members.enabled=true 泄漏到后续测试文件。"""
    yield
    try:
        from tests.conftest import TEST_STATE_DIR

        (TEST_STATE_DIR / "config.yaml").write_text(
            "members:\n  enabled: false\n", encoding="utf-8"
        )
    except OSError:
        pass


def _fresh_hex_id() -> str:
    _ensure_agent_on_path()
    from agent.membership import MembershipDB

    return MembershipDB._new_id()


def _owner_member_id(store) -> str:
    row = store.get_member_by_login("alice")
    if row and row.get("id"):
        return str(row["id"])
    for m in store.list_members(enabled_only=False):
        if str(m.get("role") or "") == "owner" and m.get("id"):
            return str(m["id"])
    raise AssertionError("bootstrap owner member missing")


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-team not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


def _members_store():
    _ensure_agent_on_path()
    from agent.membership import MembershipStore
    from intellect_cli.config import load_config

    return MembershipStore(config=load_config())


def _bootstrap_config(yaml_text: str) -> None:
    from tests.conftest import TEST_STATE_DIR

    _ensure_agent_on_path()
    (TEST_STATE_DIR / "config.yaml").write_text(yaml_text, encoding="utf-8")
    from intellect_cli.config import load_config

    cfg = load_config()
    if not (cfg.get("members") or {}).get("enabled"):
        return
    from agent.membership import run_bootstrap

    run_bootstrap(cfg)


def _cookie_header(headers) -> str:
    if hasattr(headers, "get_all"):
        lines = headers.get_all("Set-Cookie") or []
    else:
        raw = headers.get("Set-Cookie", "")
        lines = [raw] if raw else []
    pairs = [line.split(";", 1)[0].strip() for line in lines if line]
    return "; ".join(pairs)


def _admin_session_cookie(base_url: str, *, password: str = "password123") -> str:
    """Bootstrap owner (alice) session with password on file (avoids force-change gate)."""
    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    store = _members_store()
    try:
        row = store.get_member_by_login("alice")
        alice_id = row["id"] if row else None
        if alice_id and not store.member_has_password(alice_id):
            store.set_member_password(alice_id, password)
    finally:
        store.close()

    _, status, headers = _request_json(
        base_url, "POST", "/api/members/session", {"member_id": "alice"}
    )
    assert status == 200
    return _cookie_header(headers)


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
        "  bootstrap:\n    default_admin_login: alice\n"
        "  oauth:\n    enabled: false\n"
    )
    yield TEST_STATE_DIR
    from tests.conftest import TEST_STATE_DIR

    (TEST_STATE_DIR / "config.yaml").write_text(
        "members:\n  enabled: false\n", encoding="utf-8"
    )


@pytest.fixture
def members_oauth_home(test_server):
    """Members + OAuth enabled (inline github client_secret for link URL tests)."""
    from tests.conftest import TEST_STATE_DIR

    _bootstrap_config(
        "members:\n"
        "  enabled: true\n"
        "  teams:\n"
        "    enabled: true\n"
        "  bootstrap:\n    default_admin_login: alice\n"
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


@requires_team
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
    # Local dev picker UI is no longer surfaced in multi-user mode.
    assert payload["show_local_dev_form"] is False


def test_login_context_includes_oauth_callback_uri(members_oauth_home, base_url):
    payload, status, _ = _request_json(base_url, "GET", "/api/auth/login-context")
    assert status == 200
    assert payload["mode"] == "multi_user"
    uri = payload["members"].get("oauth_callback_uri") or ""
    assert uri.endswith("/api/members/oauth/callback")


def test_members_localhost_picker_session(members_enabled_home, base_url):
    _ensure_agent_on_path()
    store = _members_store()
    try:
        row = store.get_member_by_login("alice")
        alice_id = row["id"]
    finally:
        store.close()

    payload, status, headers = _request_json(
        base_url, "POST", "/api/members/session", {"member_id": "alice"}
    )
    assert status == 200
    assert payload.get("member_id") == alice_id
    cookie = _cookie_header(headers)
    assert f"intellect_member={alice_id}" in cookie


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


def test_members_register_invite_sets_session(members_enabled_home, base_url):
    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    reserved = _fresh_hex_id()
    store = _members_store()
    try:
        code = store.create_invite(_owner_member_id(store), reserved_member_id=reserved)
        assert code
    finally:
        store.close()

    payload, status, headers = _request_json(
        base_url,
        "POST",
        "/api/members/register",
        {
            "code": code,
            "display_name": "Bob",
            "password": "password123",
            "password_confirm": "password123",
        },
    )
    assert status == 200, payload.get("error")
    assert payload.get("member_id") == reserved
    cookie = _cookie_header(headers)
    assert f"intellect_member={reserved}" in cookie
    assert "intellect_member_session=" in cookie

    authed, authed_status, _ = _request_json(
        base_url, "GET", "/api/members/status", headers={"Cookie": cookie}
    )
    assert authed_status == 200
    assert authed.get("actor_member_id") == reserved


def test_members_register_check_availability(members_enabled_home, base_url):
    _ensure_agent_on_path()
    import uuid

    from agent.membership import MembershipStore

    label = f"Taken-{uuid.uuid4().hex[:6]}"
    store = _members_store()
    try:
        mid = store.create_member(label, login_name=f"taken-{uuid.uuid4().hex[:6]}")
        assert mid
    finally:
        store.close()

    from urllib.parse import quote

    payload, status, _ = _request_json(
        base_url,
        "GET",
        f"/api/members/register/check?display_name={quote(label)}",
    )
    assert status == 200
    assert payload.get("member_id_auto_assigned") is True
    assert payload.get("display_name_available") is False


def test_members_register_rejects_client_member_id(members_enabled_home, base_url):
    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/register/local",
        {
            "member_id": "customslug",
            "display_name": "Custom",
            "password": "password123",
            "password_confirm": "password123",
        },
    )
    assert status == 400
    assert "assigned automatically" in (payload.get("error") or "").lower()


def test_members_login_with_password(members_enabled_home, base_url):
    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    login_hex = _fresh_hex_id()
    store = _members_store()
    try:
        code = store.create_invite(_owner_member_id(store), reserved_member_id=login_hex)
        store.register_from_invite(
            code,
            display_name="Dave",
            password="password123",
        )
    finally:
        store.close()

    payload, status, headers = _request_json(
        base_url,
        "POST",
        "/api/members/login",
        {"member_id": login_hex, "password": "password123"},
    )
    assert status == 200
    assert payload.get("member_id") == login_hex
    cookie = _cookie_header(headers)
    ctx, ctx_status, _ = _request_json(
        base_url, "GET", "/api/auth/login-context", headers={"Cookie": cookie}
    )
    assert ctx_status == 200
    assert ctx["login_complete"] is True
    assert ctx["member_logged_in"] is True


def test_register_context_includes_local_registration(members_enabled_home, base_url):
    payload, status, _ = _request_json(base_url, "GET", "/api/auth/register-context")
    assert status == 200
    assert payload.get("registration_open") is True
    assert payload.get("local_registration_requires_approval") is True
    assert payload.get("register_default_tab") == "local"


def test_members_register_local_pending_approval(members_enabled_home, base_url):
    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/register/local",
        {
            "display_name": "Frank",
            "password": "password123",
            "password_confirm": "password123",
        },
    )
    assert status == 200
    frank_id = payload.get("member_id")
    assert frank_id and len(frank_id) == 12
    assert payload.get("pending_approval") is True
    assert payload.get("status") == "invited"

    login_payload, login_status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/login",
        {"member_id": frank_id, "password": "password123"},
    )
    assert login_status == 403
    assert login_payload.get("error_code") == "pending_approval"


def test_members_approve_local_registration(members_enabled_home, base_url):
    reg_payload, _, _ = _request_json(
        base_url,
        "POST",
        "/api/members/register/local",
        {
            "display_name": "Grace",
            "password": "password123",
            "password_confirm": "password123",
        },
    )
    grace_id = reg_payload.get("member_id")
    assert grace_id and len(grace_id) == 12
    admin_cookie = _admin_session_cookie(base_url)

    pending, pending_status, _ = _request_json(
        base_url,
        "GET",
        "/api/members/registrations/pending",
        headers={"Cookie": admin_cookie},
    )
    assert pending_status == 200
    assert any(row.get("id") == grace_id for row in pending.get("registrations") or [])

    approved, approve_status, _ = _request_json(
        base_url,
        "POST",
        f"/api/members/registrations/{grace_id}/approve",
        headers={"Cookie": admin_cookie},
    )
    assert approve_status == 200
    assert approved.get("status") == "active"

    login_payload, login_status, login_headers = _request_json(
        base_url,
        "POST",
        "/api/members/login",
        {"member_id": grace_id, "password": "password123"},
    )
    assert login_status == 200
    assert login_payload.get("member_id") == grace_id
    assert "intellect_member_session=" in _cookie_header(login_headers)


def test_admin_cannot_deactivate_owner(members_enabled_home, base_url):
    """Global admin must not lifecycle-manage owner accounts."""
    _ensure_agent_on_path()
    from agent.membership import MembershipStore
    from intellect_cli.config import load_config

    store = MembershipStore(config=load_config())
    try:
        owner_row = store.get_member_by_login("alice")
        assert owner_row and owner_row.get("role") == "owner"
        admin_id = store.create_member("Bob Admin", login_name="bobadmin", actor_role="owner")
        store.set_member_role(admin_id, "admin")
        store.set_member_password(admin_id, "password123")
    finally:
        store.close()

    _, admin_status, admin_headers = _request_json(
        base_url,
        "POST",
        "/api/members/session",
        {"member_id": "bobadmin"},
    )
    assert admin_status == 200
    admin_cookie = _cookie_header(admin_headers)

    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/alice/deactivate",
        headers={"Cookie": admin_cookie},
    )
    assert status == 403
    assert "owner" in (payload.get("error") or "").lower()


def test_members_reject_local_registration(members_enabled_home, base_url):
    reg_payload, _, _ = _request_json(
        base_url,
        "POST",
        "/api/members/register/local",
        {
            "display_name": "Helen",
            "password": "password123",
            "password_confirm": "password123",
        },
    )
    helen_id = reg_payload.get("member_id")
    assert helen_id
    admin_cookie = _admin_session_cookie(base_url)

    rejected, reject_status, _ = _request_json(
        base_url,
        "POST",
        f"/api/members/registrations/{helen_id}/reject",
        headers={"Cookie": admin_cookie},
    )
    assert reject_status == 200
    assert rejected.get("status") == "deleted"


def test_members_redeem_deprecated(members_enabled_home, base_url):
    payload, status, _ = _request_json(base_url, "POST", "/api/members/redeem", {"code": "NOPE"})
    assert status == 410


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
        "  bootstrap:\n    default_admin_login: alice\n"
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
    assert uri == "http://127.0.0.1:9191/api/members/oauth/callback"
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
        "  bootstrap:\n    default_admin_login: alice\n"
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
        "  bootstrap:\n    default_admin_login: alice\n"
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
    assert uri == "http://127.0.0.1:9191/api/members/oauth/callback"


def test_oauth_link_callback_uses_stored_redirect_uri(tmp_path, monkeypatch):
    """Token exchange must reuse the redirect_uri from the link step (not recompute)."""
    _ensure_agent_on_path()
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    from agent.membership import run_bootstrap, MembershipStore
    from agent.members_oauth import create_oauth_state
    from api.members import _handle_oauth_callback
    from intellect_cli.config import load_config
    from urllib.parse import urlparse
    import api.members as members_api

    (tmp_path / "config.yaml").write_text(
        "members:\n"
        "  enabled: true\n"
        "  teams:\n"
        "    enabled: true\n"
        "  bootstrap:\n"
        "    default_admin_login: alice\n"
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
    result = run_bootstrap(load_config())
    admin_id = result.admin_member_id
    # The OAuth engine's legacy YAML overlay does not carry client_secret into
    # the provider config, so supply it via the environment (get_provider_secret
    # falls back to ``<PID>_OAUTH_CLIENT_SECRET``).
    monkeypatch.setenv("GITEE_OAUTH_CLIENT_SECRET", "test-secret")
    store = _members_store()
    try:
        store.set_member_password(admin_id, "password123")
    finally:
        store.close()

    link_uri = "http://127.0.0.1:9191/api/members/oauth/callback"
    state = create_oauth_state(
        "gitee",
        "",
        return_to="/members",
        link_member_id=admin_id,
        redirect_uri=link_uri,
    )

    captured: dict[str, str] = {}

    def _fake_exchange(config, provider_id, *, store, code, redirect_uri, code_verifier):
        captured["redirect_uri"] = redirect_uri
        return {"access_token": "tok"}, {"sub": "gitee-user-1", "email": "a@b.c", "name": "alice"}

    members_api._oauth_exchange_and_claims = _fake_exchange

    class Handler:
        command = "GET"
        headers = {"Host": "localhost:9119"}
        client_address = ("127.0.0.1", 50000)
        response_code = None
        response_headers: list[tuple[str, str]] = []
        response_body = b""

        def send_response(self, code, message=None):
            self.response_code = code

        def send_header(self, key, value):
            self.response_headers.append((key, value))

        def end_headers(self):
            pass

        def send_redirect(self, url):
            self.response_code = 302
            self.response_headers.append(("Location", url))

    handler = Handler()
    parsed = urlparse(f"/api/members/oauth/callback?code=abc&state={state}")
    assert _handle_oauth_callback(handler, parsed) is True
    assert captured.get("redirect_uri") == link_uri

    loc = dict(handler.response_headers).get("Location", "")
    assert "panel=members" in loc
    assert "membersSection=identities" in loc
    assert "oauth=linked" in loc

    store = _members_store()
    try:
        identities = store.list_identities(admin_id)
        assert any(
            i.get("provider") == "oauth:gitee"
            and i.get("provider_id") == "gitee-user-1"
            for i in identities
        )
    finally:
        store.close()


def test_members_status_includes_oauth_callback_uri(members_oauth_home, base_url):
    payload, status, _ = _request_json(base_url, "GET", "/api/members/status")
    assert status == 200
    assert payload.get("oauth_callback_uri", "").endswith("/api/members/oauth/callback")


def test_members_oauth_link_authorize_get_redirects_to_idp(members_oauth_home, base_url):
    """Identity bind uses GET authorize?link=1 (not POST) so browser cookies apply."""
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    cookie = _admin_session_cookie(base_url)
    req = Request(
        base_url
        + "/api/members/oauth/authorize?provider=github&link=1&return_to=%2F",
        method="GET",
        headers={"Cookie": cookie},
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=15) as resp:
            location = resp.headers.get("Location") or resp.url
    except HTTPError as exc:
        assert exc.code in (302, 303, 307, 308)
        location = exc.headers.get("Location") or ""
    assert "github.com" in location
    assert "code_challenge" not in location


def test_members_identity_link_returns_authorize_url(members_oauth_home, base_url):
    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    store = _members_store()
    try:
        code = store.create_invite(_owner_member_id(store), reserved_member_id="c0a1b2c3d4e5")
    finally:
        store.close()

    _, redeem_status, redeem_headers = _request_json(
        base_url,
        "POST",
        "/api/members/register",
        {
            "code": code,
            "display_name": "Carol",
            "password": "password123",
            "password_confirm": "password123",
        },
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
        "  bootstrap:\n    default_admin_login: alice\n"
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
    assert feishu.get("icon") == "feishu"
    assert feishu.get("icon_url") is None
    _bootstrap_config("members:\n  enabled: false\n")


def test_members_status_lists_gitee_and_feishu_with_app_secret(test_server, base_url):
    _bootstrap_config(
        "members:\n"
        "  enabled: true\n"
        "  teams:\n"
        "    enabled: true\n"
        "  bootstrap:\n    default_admin_login: alice\n"
        "  oauth:\n"
        "    enabled: true\n"
        "    providers:\n"
        "      - id: gitee\n"
        "        client_id: gitee-client\n"
        "        client_secret: gitee-secret\n"
        "        enabled: true\n"
        "      - id: feishu\n"
        "        client_id: feishu-client\n"
        "        app_secret: feishu-secret\n"
        "        enabled: true\n"
    )
    payload, status, _ = _request_json(base_url, "GET", "/api/members/status")
    assert status == 200
    providers = payload.get("oauth_providers") or []
    ids = {p.get("id") for p in providers}
    assert ids == {"gitee", "feishu"}
    _bootstrap_config("members:\n  enabled: false\n")


def test_members_password_change_required_after_session_login(members_enabled_home, base_url):
    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    store = _members_store()
    try:
        store.create_member(display_name="OAuth Only", login_name="oauth_only", platform="webui")
    finally:
        store.close()

    payload, status, headers = _request_json(
        base_url,
        "POST",
        "/api/members/session",
        {"member_id": "oauth_only"},
    )
    assert status == 200
    cookie = _cookie_header(headers)

    status_payload, status_code, _ = _request_json(
        base_url,
        "GET",
        "/api/members/status",
        headers={"Cookie": cookie},
    )
    assert status_code == 200
    assert status_payload.get("password_change_required") is True
    assert status_payload.get("member_has_password") is False

    blocked, blocked_status, _ = _request_json(
        base_url,
        "GET",
        "/api/members/tokens",
        headers={"Cookie": cookie},
    )
    assert blocked_status == 403
    assert blocked.get("error_code") == "password_change_required"

    saved, save_status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/me/password",
        {
            "new_password": "password123",
            "new_password_confirm": "password123",
        },
        headers={"Cookie": cookie},
    )
    assert save_status == 200
    assert saved.get("password_change_required") is False

    status_payload2, status_code2, _ = _request_json(
        base_url,
        "GET",
        "/api/members/status",
        headers={"Cookie": cookie},
    )
    assert status_code2 == 200
    assert status_payload2.get("password_change_required") is False
    assert status_payload2.get("member_has_password") is True

    tokens, tokens_status, _ = _request_json(
        base_url,
        "GET",
        "/api/members/tokens",
        headers={"Cookie": cookie},
    )
    assert tokens_status == 200
    assert isinstance(tokens.get("tokens"), list)


def test_member_can_create_and_revoke_own_api_token(members_enabled_home, base_url):
    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    tok_mid = _fresh_hex_id()
    store = _members_store()
    try:
        code = store.create_invite(_owner_member_id(store), reserved_member_id=tok_mid)
        store.register_from_invite(
            code,
            display_name="Token Member",
            password="password123",
        )
        row = store.get_member(tok_mid)
        assert row and row.get("role") == "member"
    finally:
        store.close()

    _, status, headers = _request_json(
        base_url,
        "POST",
        "/api/members/login",
        {"member_id": tok_mid, "password": "password123"},
    )
    assert status == 200
    cookie = _cookie_header(headers)

    created, create_status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/tokens",
        {"label": "cli"},
        headers={"Cookie": cookie},
    )
    assert create_status == 200
    assert str(created.get("bearer") or "").startswith("imt_")
    token_id = created.get("token_id")
    bearer = created.get("bearer")

    listed, list_status, _ = _request_json(
        base_url, "GET", "/api/members/tokens", headers={"Cookie": cookie},
    )
    assert list_status == 200
    assert token_id in [t.get("id") for t in listed.get("tokens", [])]

    # The list must surface the human-readable label and the raw bearer so the
    # owner can view/copy the token again after creation (WebUI plaintext
    # sidecar — the membership store itself only keeps the SHA-256 hash).
    row = next(t for t in listed.get("tokens", []) if t.get("id") == token_id)
    assert row.get("label") == "cli"
    assert row.get("token") == bearer
    assert str(row.get("token_preview")).endswith(bearer[-4:])
    assert row.get("status") == "active"

    from tests.conftest import TEST_STATE_DIR

    sidecars = list(TEST_STATE_DIR.rglob("api_tokens.json"))
    assert sidecars, "plaintext sidecar file not written"
    sidecar = json.loads(sidecars[0].read_text(encoding="utf-8"))
    assert sidecar.get(token_id) == bearer

    _, revoke_status, _ = _request_json(
        base_url,
        "DELETE",
        f"/api/members/tokens/{token_id}",
        headers={"Cookie": cookie},
    )
    assert revoke_status == 200

    listed2, _, _ = _request_json(
        base_url, "GET", "/api/members/tokens", headers={"Cookie": cookie},
    )
    assert token_id not in [t.get("id") for t in listed2.get("tokens", [])]

    sidecar2 = json.loads(sidecars[0].read_text(encoding="utf-8"))
    assert token_id not in sidecar2


def test_members_change_password_requires_current(members_enabled_home, base_url):
    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    pwd_mid = "f1e2d3c4b5a6"
    store = _members_store()
    try:
        code = store.create_invite(_owner_member_id(store), reserved_member_id=pwd_mid)
        store.register_from_invite(
            code,
            display_name="Pwd User",
            password="password123",
        )
    finally:
        store.close()

    _, status, headers = _request_json(
        base_url,
        "POST",
        "/api/members/login",
        {"member_id": pwd_mid, "password": "password123"},
    )
    assert status == 200
    cookie = _cookie_header(headers)

    bad, bad_status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/me/password",
        {
            "current_password": "wrong-password",
            "new_password": "newpassword99",
            "new_password_confirm": "newpassword99",
        },
        headers={"Cookie": cookie},
    )
    assert bad_status == 401

    ok, ok_status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/me/password",
        {
            "current_password": "password123",
            "new_password": "newpassword99",
            "new_password_confirm": "newpassword99",
        },
        headers={"Cookie": cookie},
    )
    assert ok_status == 200

    login_ok, login_status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/login",
        {"member_id": pwd_mid, "password": "newpassword99"},
    )
    assert login_status == 200
    assert login_ok.get("member_id") == pwd_mid


def test_locked_member_reports_lock_not_invalid_credentials(members_enabled_home, base_url):
    """Regression: a locked account rejected the CORRECT password with
    "Invalid member id or password" — the exact 'changed my password and the
    new one cannot log in' report. Lockout must surface as 423
    account_locked (with retry_after_seconds) on both the login and the
    change-password endpoints, and a rejected change must not touch the hash.

    The lock is created directly at store level so the test consumes no
    shared per-IP login-rate-limit budget.
    """
    import uuid

    _ensure_agent_on_path()
    from agent.membership import MembershipStore

    display = f"LockRepro{uuid.uuid4().hex[:6]}"
    store = _members_store()
    try:
        code = store.create_invite(_owner_member_id(store))
        mid = store.register_from_invite(
            code, display_name=display, password="password123",
        )
        hash_before = store.get_member(mid)["password_hash"]
    finally:
        store.close()

    store = _members_store()
    try:
        for _ in range(5):
            store.verify_member_password(mid, "wrong-guess")
        failed, locked_until = store.get_member_lock_status(mid)
    finally:
        store.close()
    assert failed >= 5
    assert locked_until is not None

    # Login with the CORRECT password while locked → 423 account_locked.
    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/login",
        {"member_id": mid, "password": "password123"},
    )
    assert status == 423, (
        f"locked account with correct password must return 423, got {status}: {payload}"
    )
    assert payload.get("error_code") == "account_locked"
    assert payload.get("retry_after_seconds", 0) > 0

    # Change-password with the correct CURRENT password while locked → 423
    # (each failed verify would otherwise silently extend the lock).
    # NOTE: /api/members/session resolves by display_name and auto-creates
    # missing members — pass the display name, not the hex id.
    _, sess_status, sess_headers = _request_json(
        base_url,
        "POST",
        "/api/members/session",
        {"member_id": display},
    )
    assert sess_status == 200
    cookie = _cookie_header(sess_headers)

    payload2, ch_status, _ = _request_json(
        base_url,
        "POST",
        "/api/members/me/password",
        {
            "current_password": "password123",
            "new_password": "newpassword99",
            "new_password_confirm": "newpassword99",
        },
        headers={"Cookie": cookie},
    )
    assert ch_status == 423, (
        f"locked change-password attempt must return 423, got {ch_status}: {payload2}"
    )
    assert payload2.get("error_code") == "account_locked"

    # A 423-rejected change must not modify the stored hash.
    store = _members_store()
    try:
        assert store.get_member(mid)["password_hash"] == hash_before
    finally:
        store.close()


def test_oauth_canonical_redirect_localhost_host_header(test_server, base_url):
    """localhost and 127.0.0.1 are different origins — redirect GET to callback host."""
    from urllib.parse import urlparse

    parsed = urlparse(base_url)
    port = parsed.port or 80
    _bootstrap_config(
        f"members:\n"
        f"  enabled: true\n"
        f"  oauth:\n"
        f"    enabled: true\n"
        f"    callback_base_url: http://127.0.0.1:{port}\n"
    )
    req = Request(
        base_url + "/login",
        method="GET",
        headers={"Host": f"localhost:{port}"},
    )
    try:
        urlopen(req, timeout=15)
        pytest.fail("expected redirect")
    except HTTPError as exc:
        assert exc.code == 302
        loc = exc.headers.get("Location", "")
        assert loc.startswith(f"http://127.0.0.1:{port}")


def test_members_identity_link_form_post_redirects_to_idp(test_server, base_url):
    """HTML form POST to identities/link should 302 to the IdP authorize URL."""
    from urllib.error import HTTPError
    from urllib.parse import urlparse
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    port = urlparse(base_url).port or 80
    _bootstrap_config(
        f"members:\n"
        f"  enabled: true\n"
        f"  teams:\n"
        f"    enabled: true\n"
        f"  bootstrap:\n    default_admin_login: alice\n"
        f"  oauth:\n"
        f"    enabled: true\n"
        f"    callback_base_url: http://127.0.0.1:{port}\n"
        f"    providers:\n"
        f"      - id: gitee\n"
        f"        client_id: test-client\n"
        f"        client_secret: test-secret\n"
        f"        enabled: true\n"
    )
    cookie = _admin_session_cookie(base_url)
    body = b"provider=gitee&return_to=%2F"

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = build_opener(NoRedirect)
    req = Request(
        base_url + "/api/members/me/identities/link",
        data=body,
        method="POST",
        headers={
            "Cookie": cookie,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "text/html",
        },
    )
    try:
        opener.open(req, timeout=15)
        pytest.fail("expected redirect")
    except HTTPError as exc:
        assert exc.code == 302
        loc = exc.headers.get("Location", "")
        assert "gitee.com/oauth/authorize" in loc


def test_members_identity_link_get_redirects_to_idp(test_server, base_url):
    """GET identities/link?provider=… should 302 to the IdP (browser-friendly bind)."""
    from urllib.error import HTTPError
    from urllib.parse import urlparse
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    port = urlparse(base_url).port or 80
    _bootstrap_config(
        f"members:\n"
        f"  enabled: true\n"
        f"  teams:\n"
        f"    enabled: true\n"
        f"  bootstrap:\n    default_admin_login: alice\n"
        f"  oauth:\n"
        f"    enabled: true\n"
        f"    callback_base_url: http://127.0.0.1:{port}\n"
        f"    providers:\n"
        f"      - id: gitee\n"
        f"        client_id: test-client\n"
        f"        client_secret: test-secret\n"
        f"        enabled: true\n"
    )
    cookie = _admin_session_cookie(base_url)

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = build_opener(NoRedirect)
    req = Request(
        base_url + "/api/members/me/identities/link?provider=gitee&return_to=%2F",
        method="GET",
        headers={"Cookie": cookie, "Accept": "text/html"},
    )
    try:
        opener.open(req, timeout=15)
        pytest.fail("expected redirect")
    except HTTPError as exc:
        assert exc.code == 302
        loc = exc.headers.get("Location", "")
        assert "gitee.com/oauth/authorize" in loc


def test_members_identity_link_form_post_without_content_type(test_server, base_url):
    """Form POST without Content-Type should still parse provider=gitee."""
    from urllib.error import HTTPError
    from urllib.parse import urlparse
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    port = urlparse(base_url).port or 80
    _bootstrap_config(
        f"members:\n"
        f"  enabled: true\n"
        f"  teams:\n"
        f"    enabled: true\n"
        f"  bootstrap:\n    default_admin_login: alice\n"
        f"  oauth:\n"
        f"    enabled: true\n"
        f"    callback_base_url: http://127.0.0.1:{port}\n"
        f"    providers:\n"
        f"      - id: gitee\n"
        f"        client_id: test-client\n"
        f"        client_secret: test-secret\n"
        f"        enabled: true\n"
    )
    cookie = _admin_session_cookie(base_url)
    body = b"provider=gitee&return_to=%2F"

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = build_opener(NoRedirect)
    req = Request(
        base_url + "/api/members/me/identities/link",
        data=body,
        method="POST",
        headers={"Cookie": cookie, "Accept": "text/html"},
    )
    try:
        opener.open(req, timeout=15)
        pytest.fail("expected redirect")
    except HTTPError as exc:
        assert exc.code == 302
        loc = exc.headers.get("Location", "")
        assert "gitee.com/oauth/authorize" in loc
