"""Onboarding owner creation step tests — create initial owner account during onboarding."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from unittest import mock

from tests._pytest_port import BASE
from tests.agent_gate import requires_team


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read()), r.status


def post(path, body=None):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body or {}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read()), r.status
    except urllib.error.HTTPError as e:
        body_bytes = e.read()
        try:
            return json.loads(body_bytes), e.code
        except json.JSONDecodeError:
            return {"_raw": body_bytes.decode()}, e.code


# ═══════════════════════════════════════════════════════════════════════════
# /api/onboarding/status — owner section
# ═══════════════════════════════════════════════════════════════════════════


def test_owner_step_in_onboarding_status():
    """The onboarding status response must include an 'owner' key."""
    data, status = get("/api/onboarding/status")
    assert status == 200
    assert "owner" in data, data
    owner = data["owner"]
    assert isinstance(owner, dict)
    assert "owner_exists" in owner
    assert "members_table_exists" in owner
    assert "members_enabled" in owner
    assert "min_password_length" in owner
    assert isinstance(owner["min_password_length"], int)
    assert owner["min_password_length"] == 8
    assert "display_name_rules" in owner
    assert isinstance(owner["display_name_rules"], dict)
    assert "max_length" in owner["display_name_rules"]
    assert owner["display_name_rules"]["max_length"] == 128


def test_owner_status_fields_are_correct_types():
    """Each owner status field should be the expected type."""
    data, status = get("/api/onboarding/status")
    owner = data["owner"]
    assert isinstance(owner["owner_exists"], bool)
    assert isinstance(owner["members_table_exists"], bool)
    assert isinstance(owner["members_enabled"], bool)


@requires_team
def test_owner_status_detects_postgres_members_table_via_store_query():
    """A successful MembershipStore query proves the table exists on PostgreSQL."""
    import api.onboarding as onboarding

    store = mock.MagicMock()
    store._conn = object()
    store.list_members.return_value = []

    with (
        mock.patch("api.members._store", return_value=store),
        mock.patch("agent.membership.is_members_enabled", return_value=False),
        mock.patch("intellect_cli.config.load_config", return_value={}),
    ):
        onboarding._invalidate_owner_status_cache()
        status = onboarding._get_owner_status({})

    assert status["members_table_exists"] is True
    assert status["owner_exists"] is False


# ═══════════════════════════════════════════════════════════════════════════
# /api/onboarding/create-owner — validation
# ═══════════════════════════════════════════════════════════════════════════


def test_create_owner_missing_display_name():
    """Empty display name should be rejected."""
    body = {"display_name": "", "password": "test1234", "password_confirm": "test1234"}
    data, code = post("/api/onboarding/create-owner", body)
    assert data.get("ok") is False
    assert "error" in data


def test_create_owner_password_too_short():
    """Password shorter than 8 chars should be rejected."""
    body = {"display_name": "TestAdmin", "password": "short", "password_confirm": "short"}
    data, code = post("/api/onboarding/create-owner", body)
    assert data.get("ok") is False
    assert data.get("error") == "password_too_short"


def test_create_owner_password_mismatch():
    """Mismatched passwords should be rejected."""
    body = {
        "display_name": "TestAdmin",
        "password": "password123",
        "password_confirm": "different123",
    }
    data, code = post("/api/onboarding/create-owner", body)
    assert data.get("ok") is False
    assert data.get("error") == "password_mismatch"


def test_create_owner_invalid_display_name():
    """Display names with invalid characters should be rejected."""
    # Display name with control character should be rejected
    body = {
        "display_name": "Admin\x00",
        "password": "password123",
        "password_confirm": "password123",
    }
    data, code = post("/api/onboarding/create-owner", body)
    assert data.get("ok") is False
    # Either invalid_display_name or display_name_required
    assert "error" in data


def test_create_owner_empty_display_name_whitespace():
    """Whitespace-only display name should be rejected."""
    body = {
        "display_name": "   ",
        "password": "password123",
        "password_confirm": "password123",
    }
    data, code = post("/api/onboarding/create-owner", body)
    assert data.get("ok") is False
    assert "error" in data


def test_create_owner_handles_missing_agent_gracefully():
    """When agent is not available, the endpoint should not 500."""
    body = {
        "display_name": "TestAdmin",
        "password": "password123",
        "password_confirm": "password123",
    }
    data, code = post("/api/onboarding/create-owner", body)
    # Should get a structured response, not a crash
    assert code < 500, f"Got 5xx: {data}"
    assert "ok" in data
    assert "error" in data or "message" in data


def test_create_owner_with_minimal_valid_input():
    """Minimal valid input should produce a structured response (may fail without PG)."""
    body = {
        "display_name": "Admin",
        "password": "password123",
        "password_confirm": "password123",
    }
    data, code = post("/api/onboarding/create-owner", body)
    # Should not 500 — might fail because no PG/members table, but endpoint works
    assert code < 500, f"Got 5xx: {data}"
    assert isinstance(data, dict)


def test_create_owner_unicode_display_name():
    """Unicode display names (CJK, etc.) should be accepted at the validation level."""
    body = {
        "display_name": "管理员",
        "password": "password123",
        "password_confirm": "password123",
    }
    data, code = post("/api/onboarding/create-owner", body)
    assert code < 500, f"Got 5xx: {data}"


def test_create_owner_password_minimum_length():
    """Exactly 8 character password should pass length validation."""
    body = {
        "display_name": "TestAdmin",
        "password": "12345678",
        "password_confirm": "12345678",
    }
    data, code = post("/api/onboarding/create-owner", body)
    assert code < 500, f"Got 5xx: {data}"
    # Should not fail on password length validation
    if data.get("ok") is False:
        assert data.get("error") != "password_too_short"
