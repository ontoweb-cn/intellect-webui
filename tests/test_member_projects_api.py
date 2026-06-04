"""HTTP tests for /api/member-projects (members projects parity)."""

from __future__ import annotations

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


def test_project_approve_action_exists():
    from agent.membership import Action

    assert hasattr(Action, "PROJECT_APPROVE_JOIN")
