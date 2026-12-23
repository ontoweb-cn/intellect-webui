"""Session isolation write path + worker scope helpers."""

from __future__ import annotations

import json

import pytest

from tests.agent_gate import requires_team


def test_ensure_session_owner_from_env(monkeypatch):
    from api.session_visibility import ensure_session_owner

    class _Session:
        member_id = None
        team_id = None

    s = _Session()
    monkeypatch.delenv("INTELLECT_MEMBER_ID", raising=False)
    monkeypatch.delenv("INTELLECT_TEAM", raising=False)
    ensure_session_owner(s)
    assert s.member_id is None

    monkeypatch.setenv("INTELLECT_MEMBER_ID", "bob")
    monkeypatch.setenv("INTELLECT_TEAM", "default")
    ensure_session_owner(s)
    assert s.member_id == "bob"
    assert s.team_id == "default"


@requires_team
def test_capture_worker_session_scope_from_env(monkeypatch):
    from api.session_visibility import capture_worker_session_scope

    try:
        from tests.conftest import TEST_STATE_DIR
    except ImportError:
        pytest.skip("test_server fixture config unavailable")

    (TEST_STATE_DIR / "config.yaml").write_text(
        "members:\n  enabled: true\n  teams:\n    enabled: true\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("INTELLECT_HOME", str(TEST_STATE_DIR))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(TEST_STATE_DIR / "config.yaml"))

    monkeypatch.setenv("INTELLECT_MEMBER_ID", "bob")
    monkeypatch.setenv("INTELLECT_TEAM", "default")
    scope = capture_worker_session_scope()
    assert scope is not None
    assert not scope.unrestricted
    assert scope.actor_member_id == "bob"
    assert scope.active_team_id == "default"


@requires_team
def test_capture_worker_session_scope_deny_without_actor(monkeypatch):
    from api.session_visibility import capture_worker_session_scope

    monkeypatch.delenv("INTELLECT_MEMBER_ID", raising=False)
    try:
        from tests.conftest import TEST_STATE_DIR

        cfg = TEST_STATE_DIR / "config.yaml"
        if not cfg.exists() or "enabled: true" not in cfg.read_text():
            pytest.skip("members not enabled")
    except ImportError:
        pytest.skip("test_server config unavailable")

    scope = capture_worker_session_scope()
    assert scope is not None
    assert scope.deny_all is True


def test_ensure_session_owner_inherits_parent():
    from api.session_visibility import ensure_session_owner

    class _Session:
        def __init__(self, mid=None, tid=None):
            self.member_id = mid
            self.team_id = tid

    child = _Session()
    parent = _Session(mid="alice", tid="team-a")
    ensure_session_owner(child, parent_session=parent)
    assert child.member_id == "alice"
    assert child.team_id == "team-a"


def test_chat_start_stamps_member_id_on_legacy_session(members_scope_home, base_url):
    """chat/start on an owned session with NULL member_id on disk stamps actor."""
    from test_session_member_scope import _member_session, _new_named_session, _request_json

    alice_cookie, alice_id = _member_session(base_url, "alice")
    sid = _new_named_session(base_url, alice_cookie, "stamp-on-chat-start", member_id=alice_id)
    path = members_scope_home / "sessions" / f"{sid}.json"
    assert path.exists(), path
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("member_id", None)
    path.write_text(json.dumps(data), encoding="utf-8")

    ws = str(members_scope_home / "workspace")
    (members_scope_home / "workspace").mkdir(parents=True, exist_ok=True)

    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/chat/start",
        {
            "session_id": sid,
            "message": "hello stamp test",
            "workspace": ws,
            "model": "openai/gpt-4o-mini",
        },
        headers={"Cookie": alice_cookie},
    )
    assert status == 200, payload
    stamped = json.loads(path.read_text(encoding="utf-8"))
    assert stamped.get("member_id") == alice_id
