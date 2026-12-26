"""HTTP tests for /api/member-projects (members projects parity)."""

from __future__ import annotations

from tests.agent_gate import requires_team
from tests.fixtures_members_scope import ensure_member_in_default, members_scope_home  # noqa: F401
from tests.test_session_member_scope import _member_session, _request_json


def test_create_join_approve_project_flow(members_scope_home, test_server, base_url):
    owner_cookie, alice_id = _member_session(base_url, "alice")
    bob_cookie, bob_id = _member_session(base_url, "bob")
    assert alice_id and bob_id

    payload, st, _ = _request_json(
        base_url,
        "POST",
        "/api/member-projects",
        {"project_id": "webui-lab", "display_name": "WebUI Lab"},
        headers={"Cookie": owner_cookie},
    )
    assert st == 200, (st, payload)

    payload, st, _ = _request_json(
        base_url,
        "POST",
        "/api/member-projects/webui-lab/join",
        {},
        headers={"Cookie": bob_cookie},
    )
    assert st == 200, (st, payload)

    detail, st, _ = _request_json(
        base_url, "GET", "/api/member-projects/webui-lab", headers={"Cookie": owner_cookie}
    )
    assert st == 200, detail
    assert detail.get("can_approve") is True
    pending = detail.get("pending") or []
    assert pending, detail
    assert any(
        p.get("member_id") == bob_id or p.get("login_name") == "bob" for p in pending
    ), pending

    out, st, _ = _request_json(
        base_url,
        "POST",
        "/api/member-projects/webui-lab/approve",
        {"member_id": bob_id},
        headers={"Cookie": owner_cookie},
    )
    assert st == 200, out

    me, st, _ = _request_json(
        base_url, "GET", "/api/members/me/projects", headers={"Cookie": bob_cookie}
    )
    assert st == 200, me
    projects = me.get("projects") or []
    row = next((p for p in projects if p.get("id") == "webui-lab"), None)
    assert row is not None
    assert row.get("status") == "active"


def test_active_project_cookie_and_status(members_scope_home, test_server, base_url):
    owner_cookie, _ = _member_session(base_url, "alice")
    _request_json(
        base_url,
        "POST",
        "/api/member-projects",
        {"project_id": "active-cookie", "display_name": "Active Cookie"},
        headers={"Cookie": owner_cookie},
    )
    out, st, headers = _request_json(
        base_url,
        "POST",
        "/api/members/active-project",
        {"project_id": "active-cookie"},
        headers={"Cookie": owner_cookie},
    )
    assert st == 200, out
    set_cookie = headers.get("Set-Cookie") or headers.get("set-cookie") or ""
    assert "intellect_member_project=active-cookie" in set_cookie.replace(" ", "")

    status, st, _ = _request_json(
        base_url,
        "GET",
        "/api/members/status",
        headers={"Cookie": owner_cookie + "; intellect_member_project=active-cookie"},
    )
    assert st == 200, status
    assert status.get("active_project_id") == "active-cookie"


def test_project_soul_roundtrip(members_scope_home, test_server, base_url):
    owner_cookie, _ = _member_session(base_url, "alice")
    _request_json(
        base_url,
        "POST",
        "/api/member-projects",
        {"project_id": "soul-proj", "display_name": "Soul"},
        headers={"Cookie": owner_cookie},
    )
    body = "# Project soul\n"
    out, st, _ = _request_json(
        base_url,
        "POST",
        "/api/member-projects/soul-proj/soul",
        {"content": body},
        headers={"Cookie": owner_cookie},
    )
    assert st == 200, out
    got, st, _ = _request_json(
        base_url,
        "GET",
        "/api/member-projects/soul-proj/soul",
        headers={"Cookie": owner_cookie},
    )
    assert st == 200, got
    assert got.get("content") == body


@requires_team
def test_project_approve_action_exists():
    from agent.membership import Action

    assert hasattr(Action, "PROJECT_APPROVE_JOIN")


def test_project_admin_remove_member(members_scope_home, test_server, base_url):
    owner_cookie, alice_id = _member_session(base_url, "alice")
    bob_cookie, bob_id = _member_session(base_url, "bob")
    assert alice_id and bob_id

    _request_json(
        base_url,
        "POST",
        "/api/member-projects",
        {"project_id": "kick-proj", "display_name": "Kick Proj"},
        headers={"Cookie": owner_cookie},
    )
    _request_json(
        base_url,
        "POST",
        "/api/member-projects/kick-proj/join",
        {},
        headers={"Cookie": bob_cookie},
    )
    _request_json(
        base_url,
        "POST",
        "/api/member-projects/kick-proj/approve",
        {"member_id": bob_id},
        headers={"Cookie": owner_cookie},
    )

    out, st, _ = _request_json(
        base_url,
        "POST",
        "/api/member-projects/kick-proj/remove",
        {"member_id": bob_id},
        headers={"Cookie": owner_cookie},
    )
    assert st == 200, out
    assert out.get("ok") is True

    me, st, _ = _request_json(
        base_url, "GET", "/api/members/me/projects", headers={"Cookie": bob_cookie}
    )
    assert st == 200, me
    row = next((p for p in (me.get("projects") or []) if p.get("id") == "kick-proj"), None)
    assert row is None or row.get("status") != "active"

    denied, st, _ = _request_json(
        base_url,
        "POST",
        "/api/member-projects/kick-proj/remove",
        {"member_id": alice_id},
        headers={"Cookie": bob_cookie},
    )
    assert st == 403, denied
