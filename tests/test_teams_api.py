"""HTTP tests for /api/teams (Phase 0–2 team management)."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from tests.agent_gate import requires_team
from tests.fixtures_members_scope import ensure_member_in_default, members_scope_home  # noqa: F401
from tests.test_session_member_scope import _member_session, _request_json


def test_create_join_approve_team_flow(members_scope_home, test_server, base_url):
    owner_cookie, alice_id = _member_session(base_url, "alice")
    bob_cookie, bob_id = _member_session(base_url, "bob")
    assert alice_id and bob_id

    payload, st, _ = _request_json(
        base_url,
        "POST",
        "/api/teams",
        {"team_id": "webui-kitchen", "display_name": "WebUI Kitchen"},
        headers={"Cookie": owner_cookie},
    )
    assert st == 200, (st, payload)

    payload, st, _ = _request_json(
        base_url,
        "POST",
        "/api/teams/webui-kitchen/join",
        {},
        headers={"Cookie": bob_cookie},
    )
    assert st == 200, (st, payload)

    detail, st, _ = _request_json(
        base_url, "GET", "/api/teams/webui-kitchen", headers={"Cookie": owner_cookie}
    )
    assert st == 200, detail
    assert detail.get("can_approve") is True
    pending = detail.get("pending") or []
    assert pending, detail
    assert any(
        p.get("member_id") == bob_id
        or p.get("login_name") == "bob"
        for p in pending
    ), pending

    out, st, _ = _request_json(
        base_url,
        "POST",
        "/api/teams/webui-kitchen/approve",
        {"member_id": bob_id},
        headers={"Cookie": owner_cookie},
    )
    assert st == 200, out

    me, st, _ = _request_json(
        base_url, "GET", "/api/members/me/teams", headers={"Cookie": bob_cookie}
    )
    assert st == 200, me
    teams = me.get("teams") or []
    row = next((t for t in teams if t.get("id") == "webui-kitchen"), None)
    assert row is not None
    assert row.get("status") == "active"


@requires_team
def test_team_approve_join_action_exists():
    from agent.membership import Action

    assert hasattr(Action, "TEAM_APPROVE_JOIN")


def test_team_admin_remove_member(members_scope_home, test_server, base_url):
    owner_cookie, alice_id = _member_session(base_url, "alice")
    bob_cookie, bob_id = _member_session(base_url, "bob")
    assert alice_id and bob_id

    _request_json(
        base_url,
        "POST",
        "/api/teams",
        {"team_id": "kick-team", "display_name": "Kick Team"},
        headers={"Cookie": owner_cookie},
    )
    _request_json(
        base_url,
        "POST",
        "/api/teams/kick-team/join",
        {},
        headers={"Cookie": bob_cookie},
    )
    _request_json(
        base_url,
        "POST",
        "/api/teams/kick-team/approve",
        {"member_id": bob_id},
        headers={"Cookie": owner_cookie},
    )

    out, st, _ = _request_json(
        base_url,
        "POST",
        "/api/teams/kick-team/remove",
        {"member_id": bob_id},
        headers={"Cookie": owner_cookie},
    )
    assert st == 200, out
    assert out.get("ok") is True

    me, st, _ = _request_json(
        base_url, "GET", "/api/members/me/teams", headers={"Cookie": bob_cookie}
    )
    assert st == 200, me
    row = next((t for t in (me.get("teams") or []) if t.get("id") == "kick-team"), None)
    assert row is None or row.get("status") != "active"

    denied, st, _ = _request_json(
        base_url,
        "POST",
        "/api/teams/kick-team/remove",
        {"member_id": alice_id},
        headers={"Cookie": bob_cookie},
    )
    assert st == 403, denied
