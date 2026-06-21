"""RBAC tests for the Rust agent bridge.

Tests that the bridge correctly propagates RBAC-related JSON-RPC error
responses.  Two layers:

1. **Protocol-level tests** (mock responder) — validate that the bridge
   correctly passes through error codes and messages for RBAC-denied
   scenarios (viewer role → 403, etc.).

2. **Real binary tests** (``@requires_rust_agent``) — exercise the actual
   RBAC logic in the Rust binary: session visibility, team isolation, role
   matrix checks, and member directory access control.

Mock responder RBAC simulation:
  - ``viewer``  → 403 on ``session.create`` and ``run_turn``
  - ``owner`` / ``member`` → allowed on all operations

Reference: docs/plans/rust-agent-backend-plan.md §7.3 (test scenarios table).
"""

import pytest

from tests.conftest import requires_rust_agent

# ======================================================================
# Protocol-level RBAC tests (mock responder)
# ======================================================================


class TestRbacProtocol:
    """Verify the bridge correctly surfaces RBAC error responses.

    These tests validate the *protocol layer* only — they confirm the
    bridge passes through error codes and messages from the subprocess
    without swallowing or mis-mapping them.
    """

    # ── Viewer role ──────────────────────────────────────────────────

    def test_viewer_denied_on_session_create(self, mock_bridge):
        """Viewer role must be rejected with 403 at session creation."""
        resp = mock_bridge.call("session.create", {
            "session_id": "rbac-viewer-create",
            "member_context": {"member_id": "guest1", "role": "viewer"},
        })
        assert "error" in resp, "expected error response"
        assert resp["error"]["code"] == 403, (
            f"expected code 403, got {resp['error']['code']}"
        )

    def test_viewer_denied_on_run_turn(self, mock_bridge):
        """Viewer role must receive a streaming error event on run_turn.

        ``run_turn`` is a streaming method — ``call()`` reads the first
        stdout line, which is the streaming error event
        ``{"type":"error","code":403,...}``.
        """
        resp = mock_bridge.call("run_turn", {
            "session_id": "rbac-viewer-turn",
            "message": "hello",
            "member_context": {"member_id": "guest2", "role": "viewer"},
        })
        # The streaming error event has ``"type"`` = ``"error"``
        # (not a top-level ``"error"`` key).
        assert resp.get("type") == "error", (
            f"expected streaming error event, got {resp}"
        )
        assert resp.get("code") == 403, (
            f"expected code 403, got {resp.get('code')}"
        )

    def test_get_result_propagates_rbac_error(self, mock_bridge):
        """get_result() must propagate 403 from synchronous RPCs like
        ``session.create``.  For streaming methods (``run_turn``),
        ``call()`` reads the streaming event, so ``get_result`` returns
        it as a dict rather than raising an error."""
        # session.create is synchronous — proper JSON-RPC error response
        with pytest.raises(RuntimeError) as exc_info:
            mock_bridge.get_result("session.create", {
                "session_id": "rbac-viewer-create",
                "member_context": {"member_id": "guest1", "role": "viewer"},
            })
        err_msg = str(exc_info.value)
        assert "403" in err_msg or "insufficient" in err_msg.lower()

    # ── Owner role ───────────────────────────────────────────────────

    def test_owner_create_session_allowed(self, mock_bridge):
        """Owner role must be allowed to create a session."""
        resp = mock_bridge.call("session.create", {
            "session_id": "rbac-owner-create",
            "member_context": {"member_id": "alice", "role": "owner"},
        })
        assert resp.get("result", {}).get("ok") is True

    def test_owner_run_turn_allowed(self, mock_bridge):
        """Owner role must be allowed to run a turn."""
        resp = mock_bridge.call("run_turn", {
            "session_id": "rbac-owner-turn",
            "message": "hello",
            "member_context": {"member_id": "alice", "role": "owner"},
        })
        assert "error" not in resp, (
            f"unexpected error: {resp.get('error', {})}"
        )

    # ── Member role ──────────────────────────────────────────────────

    def test_member_create_session_allowed(self, mock_bridge):
        """Member role must be allowed to create a session."""
        resp = mock_bridge.call("session.create", {
            "session_id": "rbac-member-create",
            "member_context": {
                "member_id": "bob",
                "role": "member",
                "team_id": "engineering",
            },
        })
        assert resp.get("result", {}).get("ok") is True

    def test_member_run_turn_allowed(self, mock_bridge):
        """Member role must be allowed to run a turn."""
        resp = mock_bridge.call("run_turn", {
            "session_id": "rbac-member-turn",
            "message": "hello",
            "member_context": {"member_id": "bob", "role": "member"},
        })
        assert "error" not in resp

    # ── Error propagation details ────────────────────────────────────

    def test_rbac_error_includes_message(self, mock_bridge):
        """RBAC error responses must include a readable message.

        For streaming methods (``run_turn``), the message is in the
        streaming error event.  For synchronous methods (``session.create``),
        it is in the JSON-RPC error response.
        """
        # Test with session.create (synchronous — proper JSON-RPC error)
        resp = mock_bridge.call("session.create", {
            "session_id": "rbac-msg-1",
            "member_context": {"member_id": "guest4", "role": "viewer"},
        })
        err = resp.get("error", {})
        message = err.get("message", "")
        assert message, "session.create RBAC error must include a message"
        assert "insufficient" in message.lower(), (
            f"expected 'insufficient' in message, got: {message}"
        )

        # Test with run_turn (streaming — message is on the event itself)
        resp2 = mock_bridge.call("run_turn", {
            "session_id": "rbac-msg-2",
            "message": "hello",
            "member_context": {"member_id": "guest5", "role": "viewer"},
        })
        message2 = resp2.get("message", "")
        assert message2, "run_turn RBAC error must include a message"
        assert "insufficient" in message2.lower() or "viewer" in message2.lower()


# ======================================================================
# Integration tests with the real binary
# ======================================================================


class TestRbacWithRealBinary:
    """RBAC integration tests against the real intellect-agent-rust binary.

    These tests validate the Rust binary's actual RBAC logic:
      - Role hierarchy (owner > admin > member > viewer)
      - Session visibility (private / team / project)
      - Team and project isolation
      - Action-based authorisation (Chat, Read, Admin, etc.)

    All tests are skipped when the binary is not available.
    """

    # ── Session visibility ───────────────────────────────────────────

    @requires_rust_agent
    def test_owner_can_access_own_private_session(self, rust_bridge):
        """Owner can run a turn on their own private session."""
        rust_bridge.get_result("session.create", {
            "session_id": "rbac-real-1",
            "member_context": {"member_id": "alice", "role": "owner"},
        })
        resp = rust_bridge.call("run_turn", {
            "session_id": "rbac-real-1",
            "message": "hello",
            "member_context": {"member_id": "alice", "role": "owner"},
        })
        assert "error" not in resp, (
            f"owner was denied access to own session: {resp.get('error', {})}"
        )

    @requires_rust_agent
    def test_intruder_denied_private_session(self, rust_bridge):
        """Non-owner must be denied access to a private session."""
        rust_bridge.get_result("session.create", {
            "session_id": "rbac-real-2",
            "member_context": {"member_id": "alice", "role": "owner"},
        })
        resp = rust_bridge.call("run_turn", {
            "session_id": "rbac-real-2",
            "message": "hello",
            "member_context": {"member_id": "bob", "role": "member"},
        })
        assert resp.get("error", {}).get("code") == 403, (
            "intruder was not denied access to private session"
        )

    @requires_rust_agent
    def test_team_member_can_access_team_session(self, rust_bridge):
        """A team member should be able to chat in a team-scoped session."""
        rust_bridge.get_result("session.create", {
            "session_id": "rbac-real-3",
            "member_context": {
                "member_id": "alice", "role": "member", "team_id": "eng",
            },
            "visibility": "team",
        })
        resp = rust_bridge.call("run_turn", {
            "session_id": "rbac-real-3",
            "message": "hello",
            "member_context": {
                "member_id": "bob", "role": "member", "team_id": "eng",
            },
        })
        assert "error" not in resp, (
            f"team member denied: {resp.get('error', {})}"
        )

    @requires_rust_agent
    def test_other_team_member_denied_team_session(self, rust_bridge):
        """A member from a different team must be denied a team session."""
        rust_bridge.get_result("session.create", {
            "session_id": "rbac-real-4",
            "member_context": {
                "member_id": "alice", "role": "member", "team_id": "eng",
            },
            "visibility": "team",
        })
        resp = rust_bridge.call("run_turn", {
            "session_id": "rbac-real-4",
            "message": "hello",
            "member_context": {
                "member_id": "mallory", "role": "member", "team_id": "sales",
            },
        })
        assert resp.get("error", {}).get("code") == 403, (
            "cross-team member was not denied"
        )

    # ── Role matrix ──────────────────────────────────────────────────

    @requires_rust_agent
    def test_viewer_cannot_chat(self, rust_bridge):
        """Viewer role must be denied the Chat action."""
        rust_bridge.get_result("session.create", {
            "session_id": "rbac-real-5",
            "member_context": {"member_id": "guest1", "role": "viewer"},
        })
        resp = rust_bridge.call("run_turn", {
            "session_id": "rbac-real-5",
            "message": "hello",
            "member_context": {"member_id": "guest1", "role": "viewer"},
        })
        assert resp.get("error", {}).get("code") == 403, (
            "viewer was not denied chat"
        )

    # ── Member directory access ───────────────────────────────────────

    @requires_rust_agent
    def test_member_can_write_own_directory(self, rust_bridge):
        """Member writing to their own members/ directory should be allowed."""
        rust_bridge.get_result("session.create", {
            "session_id": "rbac-real-6",
            "member_context": {"member_id": "alice", "role": "member"},
        })
        # This is a session-level check — the actual tool-level RBAC is
        # validated via the read/write tool calls within run_turn.
        resp = rust_bridge.call("run_turn", {
            "session_id": "rbac-real-6",
            "message": "write a note in members/alice/notes.txt",
            "member_context": {"member_id": "alice", "role": "member"},
        })
        # If the binary processes the turn without 403, the RBAC check
        # allowed the action (tools may still fail for other reasons).
        error_code = resp.get("error", {}).get("code")
        assert error_code != 403, (
            "member was denied writing to own directory"
        )
