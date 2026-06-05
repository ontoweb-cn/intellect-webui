"""Unit tests for WebUI ↔ state.db member_sessions parity (P1)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.requires_agent

AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", Path.home() / "workspace" / "intellect-agent"))


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-agent not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


def test_record_and_end_db_member_session_helpers():
    _ensure_agent_on_path()
    from api.members import _end_db_member_session, _record_db_member_session

    store = MagicMock()
    _record_db_member_session(store, "alice", "file-token-1")
    store.record_session.assert_called_once_with(
        "alice",
        "webui",
        session_type="login",
        external_id="file-token-1",
    )

    store.reset_mock()
    _end_db_member_session(store, "alice", "file-token-1")
    store.end_session.assert_called_once_with("alice", "webui", external_id="file-token-1")


def test_session_cookie_lines_records_db_presence(monkeypatch):
    _ensure_agent_on_path()
    from api import members as mod

    recorded: list[tuple[str, str]] = []

    class FakeStore:
        def record_session(self, member_id, platform, session_type="login", external_id="", metadata=""):
            recorded.append((member_id, external_id))
            return "db-sid"

        def close(self):
            return None

    monkeypatch.setattr(mod, "_store", lambda: FakeStore())
    monkeypatch.setattr(
        "agent.member_session.create_member_session",
        lambda member_id, **kwargs: "opaque-file-token",
    )

    lines = mod._session_cookie_lines("alice", ttl_hours=1)
    assert recorded == [("alice", "opaque-file-token")]
    assert any("opaque-file-token" in line for line in lines)


def test_clear_session_cookie_lines_ends_db_presence(monkeypatch):
    _ensure_agent_on_path()
    from api import members as mod

    ended: list[tuple[str, str]] = []

    class FakeStore:
        def end_session(self, member_id, platform, external_id=""):
            ended.append((member_id, external_id))

        def close(self):
            return None

    class FakeHandler:
        client_address = ("127.0.0.1", 1234)
        path = "/api/members/session"
        headers = {
            "Cookie": (
                "intellect_member=alice; "
                "intellect_member_session=opaque-file-token"
            ),
        }

    monkeypatch.setattr(mod, "_store", lambda: FakeStore())
    monkeypatch.setattr(
        "agent.member_session.resolve_member_session",
        lambda token: {"member_id": "alice"} if token == "opaque-file-token" else None,
    )
    monkeypatch.setattr(
        "agent.member_session.delete_member_session",
        lambda token: None,
    )

    lines = mod._clear_session_cookie_lines(FakeHandler())
    assert ended == [("alice", "opaque-file-token")]
    assert lines


def test_touch_db_member_activity_throttles(monkeypatch):
    _ensure_agent_on_path()
    from api import members as mod

    mod._activity_touch_at.clear()
    calls: list[str] = []

    class FakeStore:
        def update_activity(self, member_id, platform, external_id=""):
            calls.append(member_id)

    store = FakeStore()
    monkeypatch.setattr(mod.time, "time", lambda: 1000.0)
    mod._touch_db_member_activity(store, "alice", "tok")
    mod._touch_db_member_activity(store, "alice", "tok")
    assert calls == ["alice"]

    monkeypatch.setattr(mod.time, "time", lambda: 1000.0 + mod._ACTIVITY_TOUCH_INTERVAL + 1)
    mod._touch_db_member_activity(store, "alice", "tok")
    assert calls == ["alice", "alice"]


def test_multi_worker_resolve_browser_session_db_first(monkeypatch):
    _ensure_agent_on_path()
    from api import members as mod

    monkeypatch.setattr(mod, "_webui_worker_count", lambda: 2)

    class FakeStore:
        def resolve_member_id_by_external_id(self, platform, external_id):
            if platform == "webui" and external_id == "tok-abc":
                return "member-hex"
            return None

        def close(self):
            return None

    monkeypatch.setattr(mod, "_store", lambda: FakeStore())

    assert mod._resolve_browser_session_token("tok-abc") == {
        "member_id": "member-hex",
        "session_id": "tok-abc",
    }

    file_resolve = MagicMock(return_value={"member_id": "from-file"})
    monkeypatch.setattr("agent.member_session.resolve_member_session", file_resolve)
    assert mod._resolve_browser_session_token("unknown") is None
    file_resolve.assert_not_called()


def test_member_authorize_uses_scoped_authorize():
    _ensure_agent_on_path()
    from api.members import _member_authorize

    store = MagicMock()
    store.get_member.return_value = {"role": "member"}
    action = object()
    with patch("agent.membership.authorize", return_value=True) as authz:
        assert _member_authorize(store, "alice", action) is True
        authz.assert_called_once()
        kwargs = authz.call_args.kwargs
        assert kwargs["store"] is store
        assert kwargs["actor_member_id"] == "alice"
        assert kwargs["resource"] is None
