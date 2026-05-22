"""Member/team session list visibility for WebUI (agent session_visibility parity)."""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)


def agent_session_visibility_available() -> bool:
    try:
        from agent.session_visibility import SessionListScope  # noqa: F401

        return True
    except ImportError:
        return False


def get_request_session_scope():
    """Return thread-local SessionListScope for the active HTTP request, if any."""
    try:
        from api.members import get_request_session_scope as _get

        return _get()
    except ImportError:
        return None


def resolve_scope_for_handler(handler, parsed):
    """Build SessionListScope from the current WebUI request."""
    try:
        from agent.session_visibility import SessionListScope, resolve_session_list_scope
    except ImportError:
        return None

    from api.members import (
        _store,
        agent_membership_available,
        load_members_config,
        resolve_member_id,
        resolve_team_id,
    )

    if not agent_membership_available():
        return SessionListScope(unrestricted=True)

    from agent.membership import is_members_enabled, is_teams_enabled
    from agent.members_team import TeamRequiredError, resolve_member_team_id

    config = load_members_config()
    if not is_members_enabled(config):
        return SessionListScope(unrestricted=True)

    mid = resolve_member_id(handler, parsed)
    if not mid:
        return SessionListScope(deny_all=True)

    tid = resolve_team_id(handler, parsed, member_id=mid)
    if tid is None and is_teams_enabled(config):
        store = _store()
        try:
            try:
                tid = resolve_member_team_id(mid, config, store=store, for_dashboard=True)
            except TeamRequiredError:
                tid = None
        finally:
            store.close()

    store = _store()
    try:
        return resolve_session_list_scope(
            config=config,
            store=store,
            actor_member_id=mid,
            active_team_id=tid,
        )
    finally:
        store.close()


def _session_row_from_obj(session_or_row: Any) -> Mapping[str, Any]:
    if isinstance(session_or_row, dict):
        return session_or_row
    return {
        "member_id": getattr(session_or_row, "member_id", None),
        "team_id": getattr(session_or_row, "team_id", None),
    }


def session_row_visible_for_request(session_or_row: Any, scope=None) -> bool:
    if scope is None:
        scope = get_request_session_scope()
    if scope is None:
        return True
    from agent.session_visibility import session_row_visible

    return session_row_visible(_session_row_from_obj(session_or_row), scope)


def filter_session_rows(rows: list[dict], scope=None) -> list[dict]:
    if scope is None:
        scope = get_request_session_scope()
    if scope is None:
        return rows
    from agent.session_visibility import session_row_visible

    return [row for row in rows if session_row_visible(row, scope)]


def check_session_access(session_or_row: Any, scope=None) -> bool:
    if scope is None:
        scope = get_request_session_scope()
    if scope is None:
        return True
    return session_row_visible_for_request(session_or_row, scope=scope)


def enforce_session_access(session_or_row: Any, sid: Optional[str] = None) -> None:
    """Raise KeyError(sid) when the session is outside the request scope."""
    session_id = sid or getattr(session_or_row, "session_id", None) or (
        session_or_row.get("session_id") if isinstance(session_or_row, dict) else None
    )
    if not check_session_access(session_or_row):
        raise KeyError(session_id or "session")


def stamp_session_member_context(session) -> None:
    """Tag a new/edited session with the bound member/team runtime context."""
    try:
        from api.members import (
            agent_membership_available,
            get_bound_runtime_context,
            load_members_config,
        )
    except ImportError:
        return
    if not agent_membership_available():
        return
    from agent.membership import is_members_enabled

    if not is_members_enabled(load_members_config()):
        return
    ctx = get_bound_runtime_context()
    if not ctx or not ctx.member_id:
        return
    session.member_id = str(ctx.member_id)
    session.team_id = str(ctx.team_id) if ctx.team_id else None


def apply_member_scope_to_session_rows(rows: list[dict]) -> list[dict]:
    return filter_session_rows(rows, get_request_session_scope())
