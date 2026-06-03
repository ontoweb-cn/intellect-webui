"""P2 session_visibility helpers: scope fallback DRY and parent_session_id stamp."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest


def test_members_enabled_without_scope_false_when_import_missing(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "agent.membership", None)
    from api.session_visibility import members_enabled_without_scope

    assert members_enabled_without_scope() is False


def test_check_session_access_uses_single_scope_resolution(monkeypatch):
    """check_session_access must not re-enter session_row_visible_for_request."""
    scope = MagicMock()
    scope.unrestricted = False
    scope.deny_all = False
    scope.actor_member_id = "alice"

    calls = {"n": 0}

    def _resolve(_scope=None):
        calls["n"] += 1
        return scope

    monkeypatch.setattr(
        "api.session_visibility.resolve_effective_session_scope",
        _resolve,
    )
    monkeypatch.setattr(
        "api.session_visibility._session_row_visible_with_scope",
        lambda _row, _scope: True,
    )

    from api.session_visibility import check_session_access

    assert check_session_access({"member_id": "alice", "session_id": "s1"}) is True
    assert calls["n"] == 1


def test_ensure_session_owner_inherits_via_parent_session_id(monkeypatch):
    parent = MagicMock()
    parent.member_id = "alice"
    parent.team_id = "team-1"

    monkeypatch.setattr(
        "api.session_visibility._load_parent_session_metadata",
        lambda sid: parent if sid == "parent-sid" else None,
    )
    monkeypatch.setattr(
        "api.session_visibility.stamp_session_member_context",
        lambda _s: None,
    )
    monkeypatch.setattr(
        "api.session_visibility.get_bound_runtime_context",
        lambda: None,
        raising=False,
    )

    class _Child:
        member_id = None
        team_id = None
        parent_session_id = "parent-sid"

    from api.session_visibility import ensure_session_owner

    child = _Child()
    ensure_session_owner(child)
    assert child.member_id == "alice"
    assert child.team_id == "team-1"
