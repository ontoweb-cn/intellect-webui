"""Type A tests: direct RustAgentBridge calls (no HTTP server).

Tests the bridge lifecycle, JSON-RPC protocol correctness, and basic RPC methods
(ping, session.create, session.close, cancel, get_usage).

Two fixture categories:
  - ``mock_bridge`` — synthetic Python responder, works without the Rust binary.
  - ``rust_bridge`` — real ``intellect-agent-rust`` binary, skipped when absent.

These are the "Type A" tests from the test plan:
    https://github.com/intellect-team/intellect-webui/blob/main/docs/plans/rust-agent-backend-plan.md
"""

import pytest

# ======================================================================
# Bridge lifecycle
# ======================================================================


class TestBridgeLifecycle:
    """start / stop / restart / is_running lifecycle."""

    def test_start_stop(self, mock_bridge):
        assert mock_bridge.is_running
        mock_bridge.stop()
        assert not mock_bridge.is_running

    def test_start_twice_is_safe(self, mock_bridge):
        """Calling start() on an already-running bridge should be a no-op."""
        mock_bridge.start()  # no error
        assert mock_bridge.is_running

    def test_stop_without_start(self):
        """Stopping a bridge that was never started must not raise."""
        from api.agent_bridge import RustAgentBridge

        bridge = RustAgentBridge()
        bridge.stop()  # should be safe

    def test_restart(self, mock_bridge):
        """Restart must stop then start cleanly."""
        mock_bridge.restart()
        assert mock_bridge.is_running
        # Ping after restart to confirm it works
        resp = mock_bridge.get_result("ping", {})
        assert resp["ok"] is True

    def test_is_running_property(self, mock_bridge):
        assert mock_bridge.is_running
        mock_bridge.stop()
        assert not mock_bridge.is_running

    def test_call_without_start(self):
        """Calling before start() must raise RuntimeError."""
        from api.agent_bridge import RustAgentBridge

        bridge = RustAgentBridge()
        with pytest.raises(RuntimeError, match="not running"):
            bridge.call("ping", {})

    def test_stderr_tail_accessible(self, mock_bridge):
        """The stderr_tail property should return a list (may be empty)."""
        tail = mock_bridge.stderr_tail
        assert isinstance(tail, list)


# ======================================================================
# Ping / health-check
# ======================================================================


class TestPing:
    """Health-check RPC."""

    def test_ping_returns_ok(self, mock_bridge):
        resp = mock_bridge.call("ping", {})
        assert "result" in resp
        assert resp["result"]["ok"] is True

    def test_ping_includes_version(self, mock_bridge):
        resp = mock_bridge.call("ping", {})
        assert "version" in resp["result"]

    def test_double_ping_increments_id(self, mock_bridge):
        r1 = mock_bridge.call("ping", {})
        r2 = mock_bridge.call("ping", {})
        assert r1["result"]["ok"]
        assert r2["result"]["ok"]
        # Each call must get a different JSON-RPC id
        assert r1["id"] != r2["id"]

    def test_get_result_ping(self, mock_bridge):
        """get_result() convenience must unwrap the result dict."""
        result = mock_bridge.get_result("ping", {})
        assert result["ok"] is True


# ======================================================================
# Session lifecycle
# ======================================================================


class TestSessionLifecycle:
    """session.create → run_turn → session.close."""

    def test_create_and_close_session(self, mock_bridge):
        resp = mock_bridge.call("session.create", {
            "session_id": "lifecycle-s1",
            "member_context": {"member_id": "alice", "role": "owner"},
        })
        assert resp["result"]["ok"] is True

        resp = mock_bridge.call("session.close", {
            "session_id": "lifecycle-s1",
        })
        assert resp["result"]["ok"] is True

    def test_create_session_with_team_and_project(self, mock_bridge):
        """session.create must accept optional team_id / project_id."""
        resp = mock_bridge.call("session.create", {
            "session_id": "lifecycle-s2",
            "member_context": {
                "member_id": "bob",
                "role": "member",
                "team_id": "engineering",
                "project_id": "intellect-core",
            },
        })
        assert resp["result"]["ok"] is True

    def test_session_create_with_model(self, mock_bridge):
        """session.create must accept an optional model field."""
        resp = mock_bridge.call("session.create", {
            "session_id": "lifecycle-s3",
            "model": "anthropic/claude-sonnet-4-20250514",
            "member_context": {"member_id": "alice", "role": "owner"},
        })
        assert resp["result"]["ok"] is True

    def test_close_nonexistent_session(self, mock_bridge):
        """Closing a session that was never created must not crash."""
        resp = mock_bridge.call("session.close", {
            "session_id": "nonexistent",
        })
        assert "result" in resp or "error" in resp


# ======================================================================
# Error handling and edge cases
# ======================================================================


class TestErrorHandling:
    """Bridge error propagation and edge-case robustness."""

    def test_unknown_method_returns_error(self, mock_bridge):
        resp = mock_bridge.call("nonexistent.method", {})
        assert "error" in resp
        assert resp["error"]["code"] == -32601

    def test_empty_params(self, mock_bridge):
        """Calling with empty params dict must not crash the bridge."""
        resp = mock_bridge.call("ping", {})
        assert resp["result"]["ok"]

    def test_get_result_with_error_raises(self, mock_bridge):
        """get_result() must raise RuntimeError when the response has an error."""
        with pytest.raises(RuntimeError, match="JSON-RPC error|unknown method"):
            mock_bridge.get_result("nonexistent.method", {})

    def test_call_after_stop_raises(self, mock_bridge):
        mock_bridge.stop()
        with pytest.raises(RuntimeError, match="not running"):
            mock_bridge.call("ping", {})

    def test_get_result_after_stop_raises(self, mock_bridge):
        mock_bridge.stop()
        with pytest.raises(RuntimeError, match="not running"):
            mock_bridge.get_result("ping", {})


# ======================================================================
# usage tracking
# ======================================================================


class TestUsage:
    """get_usage RPC."""

    def test_get_usage_returns_stats(self, mock_bridge):
        resp = mock_bridge.call("get_usage", {})
        assert "result" in resp
        usage = resp["result"]["usage"]
        assert usage["input_tokens"] >= 0
        assert usage["output_tokens"] >= 0

    def test_get_usage_via_get_result(self, mock_bridge):
        result = mock_bridge.get_result("get_usage", {})
        assert "usage" in result
        assert result["usage"]["input_tokens"] >= 0


# ======================================================================
# Integration tests with the real binary
# ======================================================================


class TestRealBinaryIntegration:
    """Tests requiring the actual ``intellect-agent-rust`` binary.

    These validate the real binary's behaviour end-to-end.  Skipped when
    the binary is not available.
    """

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def test_real_binary_starts_and_pings(self, rust_bridge):
        """Ping the real binary and check the version string is present."""
        result = rust_bridge.get_result("ping", {})
        assert result["ok"] is True
        assert isinstance(result.get("version"), str)
        assert len(result["version"]) > 0

    def test_real_binary_create_and_close(self, rust_bridge):
        """Create and close a session with the real binary."""
        result = rust_bridge.get_result("session.create", {
            "session_id": "real-test-s1",
            "model": "anthropic/claude-sonnet-4-20250514",
            "source": "webui",
            "member_context": {"member_id": "tester", "role": "owner"},
        })
        assert result["ok"] is True

        result = rust_bridge.get_result("session.close", {
            "session_id": "real-test-s1",
        })
        assert result["ok"] is True
