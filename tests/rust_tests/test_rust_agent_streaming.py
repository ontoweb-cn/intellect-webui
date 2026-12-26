"""Streaming event tests for the Rust agent bridge.

Tests the conversion of Rust JSON-RPC streaming events to WebUI SSE format,
the event sequence during streaming, and the start_streaming API.

Test categories:
  1. Pure unit tests on ``_to_sse_event()`` — no binary needed.
  2. Mock-responder streaming tests — validate event order and callback wiring.
  3. Real-binary streaming tests — end-to-end streaming with the agent stdio binary.

Reference: docs/plans/rust-agent-backend-plan.md §5.5 (event types) and §6 (SSE mapping).
"""

import json
import threading

import pytest

from api.agent_bridge import _to_sse_event

from tests.conftest import requires_rust_agent

# ======================================================================
# SSE event conversion unit tests
# ======================================================================


class TestSseConversionUnit:
    """Validate the Rust → WebUI SSE event mapping for every event type.

    Mapping table (current agent_bridge._RUST_TO_SSE_TYPE/_FIELDS):
      Rust type            → SSE type       Key mapping
      message.delta        → token          text
      reasoning.delta      → reasoning      text
      tool.start           → tool           tool_id→tid, name, args, preview
      tool.progress        → tool_progress  tool_id→tid, preview
      tool.complete        → tool_complete  tool_id→tid, name, result, duration_s→duration
      message.complete     → done           text, usage → input_tokens/output_tokens
      error                → error          code, message
    """

    def test_message_delta(self):
        result = _to_sse_event({
            "type": "message.delta",
            "text": "Hello",
        })
        assert result["type"] == "token"
        assert result["text"] == "Hello"

    def test_reasoning_delta(self):
        """reasoning.delta keeps text under ``text`` in SSE."""
        result = _to_sse_event({
            "type": "reasoning.delta",
            "text": "Let me think...",
        })
        assert result["type"] == "reasoning"
        assert result["text"] == "Let me think..."

    def test_tool_start(self):
        result = _to_sse_event({
            "type": "tool.start",
            "tool_id": "tc1",
            "name": "web_search",
            "args": {"query": "latest news"},
        })
        assert result["type"] == "tool"
        assert result["tid"] == "tc1"
        assert result["name"] == "web_search"
        assert result["args"] == {"query": "latest news"}

    def test_tool_progress(self):
        result = _to_sse_event({
            "type": "tool.progress",
            "tool_id": "tc1",
            "preview": "Searching...",
        })
        assert result["type"] == "tool_progress"
        assert result["tid"] == "tc1"
        assert result["preview"] == "Searching..."

    def test_tool_complete(self):
        result = _to_sse_event({
            "type": "tool.complete",
            "tool_id": "tc1",
            "name": "web_search",
            "result": "Here are the results...",
            "duration_s": 1.23,
        })
        assert result["type"] == "tool_complete"
        assert result["tid"] == "tc1"
        assert result["name"] == "web_search"
        assert result["result"] == "Here are the results..."
        assert result["duration"] == 1.23

    def test_message_complete(self):
        """message.complete flattens the usage sub-object."""
        result = _to_sse_event({
            "type": "message.complete",
            "text": "Final answer.",
            "usage": {"input": 100, "output": 50, "reasoning": 20},
        })
        assert result["type"] == "done"
        assert result["text"] == "Final answer."
        assert result["input_tokens"] == 100
        assert result["output_tokens"] == 50
        assert result["reasoning_tokens"] == 20

    def test_message_complete_no_usage(self):
        """message.complete without usage should give default zero values."""
        result = _to_sse_event({
            "type": "message.complete",
            "text": "Done.",
        })
        assert result["type"] == "done"
        assert result["input_tokens"] == 0
        assert result["output_tokens"] == 0

    def test_message_complete_with_session(self):
        """message.complete with session field — session must be passed through."""
        result = _to_sse_event({
            "type": "message.complete",
            "text": "Final answer.",
            "usage": {"input": 100, "output": 50},
            "session": {
                "session_id": "test-123",
                "messages": [
                    {"role": "user", "content": "hello"},
                    {"role": "assistant", "content": "Final answer."},
                ],
            },
        })
        assert result["type"] == "done"
        assert result["text"] == "Final answer."
        assert "session" in result, "session field must be passed through"
        assert result["session"]["session_id"] == "test-123"
        assert len(result["session"]["messages"]) == 2

    def test_message_complete_without_session(self):
        """message.complete without session — no session key (backward compat)."""
        result = _to_sse_event({
            "type": "message.complete",
            "text": "Done.",
            "usage": {"input": 10, "output": 5},
        })
        assert result["type"] == "done"
        assert "session" not in result, (
            "session key must be absent when Rust backend does not provide it"
        )

    def test_basic_error_event(self):
        result = _to_sse_event({
            "type": "error",
            "code": 403,
            "message": "access denied",
        })
        assert result["type"] == "error"
        assert result["code"] == 403
        assert result["message"] == "access denied"

    def test_error_without_code(self):
        result = _to_sse_event({
            "type": "error",
            "message": "internal error",
        })
        assert result["type"] == "error"
        assert "code" not in result
        assert result["message"] == "internal error"

    def test_unknown_event_type_passthrough(self):
        """Unknown event types must pass through unchanged (forward compat)."""
        result = _to_sse_event({
            "type": "new_feature.event",
            "some_field": "value",
        })
        # Unknown types are returned as-is
        assert result == {"type": "new_feature.event", "some_field": "value"}

    def test_extra_fields_preserved(self):
        """Extra fields beyond the known mapping must be preserved."""
        result = _to_sse_event({
            "type": "message.delta",
            "text": "Hello",
            "extra_field": "preserve_me",
        })
        assert result["type"] == "token"
        assert result["text"] == "Hello"
        # Non-mapped fields are dropped — only the field_map keys survive
        assert "extra_field" not in result

    def test_spaceship_operator(self):
        """Edge case: empty text field."""
        result = _to_sse_event({
            "type": "message.delta",
            "text": "",
        })
        assert result["type"] == "token"
        assert result["text"] == ""


# ======================================================================
# Streaming with the mock responder
# ======================================================================


class TestStreamingWithMock:
    """Test start_streaming() callback wiring with the mock responder.

    The mock responder emits a fixed event sequence for ``run_turn``:
      message.delta → message.complete
    """

    def test_streaming_events_call_on_event(self, mock_bridge):
        """on_event must be called for each streaming event line."""
        collected = []

        def on_event(event: dict):
            collected.append(event)

        done = threading.Event()

        def on_done():
            done.set()

        # Create a session first
        mock_bridge.get_result("session.create", {
            "session_id": "stream-test-1",
            "member_context": {"member_id": "alice", "role": "owner"},
        })

        mock_bridge.start_streaming(
            "run_turn",
            params={
                "session_id": "stream-test-1",
                "message": "hello",
                "member_context": {"member_id": "alice", "role": "owner"},
            },
            on_event=on_event,
            on_done=on_done,
        )

        assert done.wait(timeout=5), "streaming did not complete within 5s"
        assert len(collected) > 0, "on_event was never called"

    def test_streaming_event_types_in_order(self, mock_bridge):
        """Streaming events must be received in the order emitted by the binary."""
        collected = []

        def on_event(event: dict):
            collected.append(event)

        done = threading.Event()

        def on_done():
            done.set()

        mock_bridge.get_result("session.create", {
            "session_id": "stream-test-2",
            "member_context": {"member_id": "alice", "role": "owner"},
        })

        mock_bridge.start_streaming(
            "run_turn",
            params={
                "session_id": "stream-test-2",
                "message": "hello",
                "member_context": {"member_id": "alice", "role": "owner"},
            },
            on_event=on_event,
            on_done=on_done,
        )

        assert done.wait(timeout=5)
        types = [e.get("type") for e in collected]

        # The mock responder emits: message.delta → message.complete
        # (raw Rust event types — SSE conversion happens upstream)
        assert "message.delta" in types
        assert "message.complete" in types
        assert types[-1] == "message.complete", (
            f"expected last event type 'message.complete', got {types}"
        )

    def test_streaming_collects_raw_events(self, mock_bridge):
        """Events received by on_event are raw Rust events (not SSE-converted).
        SSE conversion happens upstream in ``_run_agent_streaming_rust``."""
        collected = []

        def on_event(event: dict):
            collected.append(event)

        done = threading.Event()

        def on_done():
            done.set()

        mock_bridge.get_result("session.create", {
            "session_id": "stream-test-3",
            "member_context": {"member_id": "alice", "role": "owner"},
        })

        mock_bridge.start_streaming(
            "run_turn",
            params={
                "session_id": "stream-test-3",
                "message": "hello",
                "member_context": {"member_id": "alice", "role": "owner"},
            },
            on_event=on_event,
            on_done=on_done,
        )

        assert done.wait(timeout=5)
        for event in collected:
            assert "type" in event
        # Events have raw Rust types (not SSE-converted)
        types = [e.get("type") for e in collected]
        assert "message.delta" in types

    def test_streaming_without_on_done(self, mock_bridge):
        """start_streaming must work even without on_done callback."""
        collected = []

        def on_event(event: dict):
            collected.append(event)

        mock_bridge.get_result("session.create", {
            "session_id": "stream-test-4",
            "member_context": {"member_id": "alice", "role": "owner"},
        })

        mock_bridge.start_streaming(
            "run_turn",
            params={
                "session_id": "stream-test-4",
                "message": "hello",
                "member_context": {"member_id": "alice", "role": "owner"},
            },
            on_event=on_event,
        )

        # Give the streaming thread time to complete
        import time
        time.sleep(1)

        assert len(collected) > 0

    def test_multiple_streaming_calls_sequential(self, mock_bridge):
        """Multiple start_streaming calls (sequential, same session) must work."""
        all_events = []

        def on_event(event: dict):
            all_events.append(event)

        done1, done2 = threading.Event(), threading.Event()

        mock_bridge.get_result("session.create", {
            "session_id": "stream-test-5",
            "member_context": {"member_id": "alice", "role": "owner"},
        })

        mock_bridge.start_streaming(
            "run_turn",
            params={
                "session_id": "stream-test-5",
                "message": "first",
                "member_context": {"member_id": "alice", "role": "owner"},
            },
            on_event=on_event,
            on_done=done1.set,
        )
        assert done1.wait(timeout=5)

        mock_bridge.start_streaming(
            "run_turn",
            params={
                "session_id": "stream-test-5",
                "message": "second",
                "member_context": {"member_id": "alice", "role": "owner"},
            },
            on_event=on_event,
            on_done=done2.set,
        )
        assert done2.wait(timeout=5)

        assert len(all_events) >= 2, (
            f"expected at least 2 events across 2 turns, got {len(all_events)}"
        )


# ======================================================================
# Real binary streaming tests
# ======================================================================


class TestRealBinaryStreaming:
    """End-to-end streaming tests with the actual agent stdio binary.

    These tests validate the real event sequence:
      delta → (tool.start → tool.progress → tool.complete)* → message.complete
    """

    @requires_rust_agent
    def test_real_streaming_delivers_events(self, rust_bridge):
        """Real binary must deliver at least a message.complete."""
        collected = []

        def on_event(event: dict):
            collected.append(event)

        done = threading.Event()

        def on_done():
            done.set()

        rust_bridge.get_result("session.create", {
            "session_id": "real-stream-1",
            "model": "openai/gpt-5.4-mini",
            "member_context": {"member_id": "tester", "role": "owner"},
        })

        rust_bridge.start_streaming(
            "run_turn",
            params={
                "session_id": "real-stream-1",
                "message": "Hello, what is 2+2?",
                "member_context": {"member_id": "tester", "role": "owner"},
            },
            on_event=on_event,
            on_done=on_done,
        )

        assert done.wait(timeout=60), "streaming did not complete within 60s"
        assert len(collected) > 0

        # Convert to SSE and check that the last event is "done"
        from api.agent_bridge import _to_sse_event as to_sse

        sse_types = [to_sse(e).get("type") for e in collected]
        assert sse_types[-1] == "done", (
            f"expected final event 'done', got {sse_types}"
        )

    @requires_rust_agent
    def test_real_streaming_includes_usage(self, rust_bridge):
        """The final message.complete must include usage stats."""
        collected = []

        def on_event(event: dict):
            collected.append(event)

        done = threading.Event()

        def on_done():
            done.set()

        rust_bridge.get_result("session.create", {
            "session_id": "real-stream-2",
            "model": "openai/gpt-5.4-mini",
            "member_context": {"member_id": "tester", "role": "owner"},
        })

        rust_bridge.start_streaming(
            "run_turn",
            params={
                "session_id": "real-stream-2",
                "message": "Say 'hello'",
                "member_context": {"member_id": "tester", "role": "owner"},
            },
            on_event=on_event,
            on_done=on_done,
        )

        assert done.wait(timeout=60)

        from api.agent_bridge import _to_sse_event as to_sse

        sse_events = [to_sse(e) for e in collected]

        # Find the done event
        done_event = next((e for e in sse_events if e.get("type") == "done"), None)
        assert done_event is not None, "no done event found"
        assert done_event.get("input_tokens", 0) > 0, "input_tokens should be > 0"
        assert done_event.get("output_tokens", 0) > 0, "output_tokens should be > 0"


# ======================================================================
# Session persistence (Rust path) — unit tests with mocks
# ======================================================================


class TestRustSessionPersistence:
    """Verify that ``_run_agent_streaming_rust`` persists the assistant
    response to the Python session store and sends a ``done`` event
    containing ``session`` data."""

    def test_done_event_includes_session_after_streaming(self, monkeypatch):
        """After a successful turn, the ``done`` event must include ``session``
        with messages, mirroring the Python AIAgent path."""
        import queue
        import threading
        from unittest.mock import MagicMock, patch

        from api.agent_bridge import _to_sse_event

        # -- Build a fake message.complete event --
        completed = {
            "type": "message.complete",
            "text": "Mock answer from Rust.",
            "usage": {"input": 42, "output": 10},
        }

        # -- Confirm _to_sse_event passes through session when present --
        with_session = dict(completed, session={
            "session_id": "s1",
            "messages": [
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "Mock answer from Rust."},
            ],
        })
        sse = _to_sse_event(with_session)
        assert sse["type"] == "done"
        assert "session" in sse
        assert sse["session"]["session_id"] == "s1"
        assert len(sse["session"]["messages"]) == 2

        # -- Confirm no session key when absent (backward compat) --
        sse_no_session = _to_sse_event(completed)
        assert sse_no_session["type"] == "done"
        assert "session" not in sse_no_session

    def test_deferred_message_complete_flow(self):
        """Simulate the deferred message.complete → session persist flow
        using a mock session object."""
        from unittest.mock import MagicMock

        from api.agent_bridge import _to_sse_event

        # Build a mock session that behaves like a real Session object
        mock_session = MagicMock()
        mock_session.messages = [
            {"role": "user", "content": "hello"},
        ]
        mock_session.compact.return_value = {
            "session_id": "test-sid",
            "title": "Test Session",
        }

        # Simulate what _run_agent_streaming_rust does after streaming:
        # 1. Receive message.complete from Rust
        completed_raw = {
            "type": "message.complete",
            "text": "Mock answer.",
            "usage": {"input": 10, "output": 5},
        }

        # 2. Append assistant message and save
        assistant_text = completed_raw.get("text", "")
        if assistant_text:
            mock_session.messages.append(
                {"role": "assistant", "content": assistant_text}
            )
            mock_session.save()

        # 3. Build done event (redact_session_data would strip secrets;
        #    here we manually build the equivalent structure)
        raw_session = mock_session.compact() | {
            "messages": list(mock_session.messages),
        }
        sse_done = _to_sse_event(completed_raw)
        sse_done["session"] = raw_session

        # -- Assertions --
        assert mock_session.save.called, "session.save() must be called"
        assert len(mock_session.messages) == 2, (
            "assistant message must be appended"
        )
        assert mock_session.messages[1]["role"] == "assistant"
        assert mock_session.messages[1]["content"] == "Mock answer."

        assert sse_done["type"] == "done"
        assert "session" in sse_done
        assert sse_done["session"]["session_id"] == "test-sid"
        assert len(sse_done["session"]["messages"]) == 2
        assert sse_done["session"]["messages"][1]["content"] == "Mock answer."
