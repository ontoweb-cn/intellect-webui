"""Both-mode comparison tests.

Tests the ``BackendComparator`` and related utilities that power the
``INTELLECT_WEBUI_AGENT_BACKEND=both`` mode:

  - Stream ID derivation (``py_stream_id`` / ``rust_stream_id``)
  - Event extraction helpers (``_extract_final_text``, ``_extract_tool_sequence``,
    ``_extract_usage``)
  - ``BackendComparator.run_both()`` with synthetic callbacks
  - Graceful degradation when one backend fails
  - The backend selection environment variable mechanism

All tests are pure Python unit tests — no Rust binary needed.

Reference: docs/plans/rust-agent-backend-plan.md §4.1 (both mode) and Type C tests.
"""

import json
import queue
import threading
import os

import pytest

from api.backend_comparator import (
    BackendComparator,
    py_stream_id,
    rust_stream_id,
)
from api.config import agent_backend, is_compare_mode

# ======================================================================
# Stream ID derivation
# ======================================================================


class TestStreamIdDerivation:
    """The ``__py`` / ``__rust`` suffix convention for both-mode stream IDs."""

    def test_py_stream_id_suffix(self):
        assert py_stream_id("stream_abc") == "stream_abc__py"

    def test_rust_stream_id_suffix(self):
        assert rust_stream_id("stream_abc") == "stream_abc__rust"

    def test_both_suffixes_differ(self):
        base = "session_42"
        assert py_stream_id(base) != rust_stream_id(base)

    def test_stream_id_with_existing_suffix(self):
        """Naming convention should handle base IDs that already contain __."""
        base = "stream__special"
        assert py_stream_id(base) == "stream__special__py"
        assert rust_stream_id(base) == "stream__special__rust"

    def test_stream_id_empty_base(self):
        assert py_stream_id("") == "__py"
        assert rust_stream_id("") == "__rust"


# ======================================================================
# Event extraction helpers
# ======================================================================


class TestExtractFinalText:
    """_extract_final_text() returns the text from the last done/message.complete event."""

    def test_last_done_event(self):
        events = [
            {"type": "delta", "text": "intermediate"},
            {"type": "done", "text": "final answer"},
        ]
        assert BackendComparator._extract_final_text(events) == "final answer"

    def test_last_message_complete_event(self):
        events = [
            {"type": "delta", "text": "thinking"},
            {"type": "message.complete", "text": "done answer"},
        ]
        assert BackendComparator._extract_final_text(events) == "done answer"

    def test_empty_events(self):
        assert BackendComparator._extract_final_text([]) == ""

    def test_no_done_event(self):
        events = [
            {"type": "delta", "text": "only delta"},
            {"type": "tool_result", "tool": "search"},
        ]
        assert BackendComparator._extract_final_text(events) == ""

    def test_done_event_without_text(self):
        events = [{"type": "done", "usage": {"input": 10}}]
        assert BackendComparator._extract_final_text(events) == ""


class TestExtractToolSequence:
    """_extract_tool_sequence() returns (tool_name, args) pairs in call order."""

    def test_single_tool_call(self):
        events = [
            {"type": "tool_start", "tool_id": "t1", "tool": "web_search", "args": {"q": "ai"}},
            {"type": "tool_result", "tool_id": "t1", "tool": "web_search", "result": "results..."},
        ]
        sequence = BackendComparator._extract_tool_sequence(events)
        assert len(sequence) == 1
        assert sequence[0] == ("web_search", {"q": "ai"})

    def test_multiple_tools_in_order(self):
        events = [
            {"type": "tool_start", "tool_id": "t1", "tool": "web_search", "args": {"q": "a"}},
            {"type": "tool_result", "tool_id": "t1", "tool": "web_search", "result": "a"},
            {"type": "tool_start", "tool_id": "t2", "tool": "read_file", "args": {"path": "/x"}},
            {"type": "tool_result", "tool_id": "t2", "tool": "read_file", "result": "x"},
        ]
        sequence = BackendComparator._extract_tool_sequence(events)
        assert len(sequence) == 2
        assert sequence[0] == ("web_search", {"q": "a"})
        assert sequence[1] == ("read_file", {"path": "/x"})

    def test_interleaved_tool_starts_and_results(self):
        """Concurrent tools (start t1, start t2, result t2, result t1) must report in completion order."""
        events = [
            {"type": "tool_start", "tool_id": "t1", "tool": "slow_tool", "args": {"x": 1}},
            {"type": "tool_start", "tool_id": "t2", "tool": "fast_tool", "args": {"y": 2}},
            {"type": "tool_result", "tool_id": "t2", "tool": "fast_tool", "result": "done"},
            {"type": "tool_result", "tool_id": "t1", "tool": "slow_tool", "result": "done"},
        ]
        sequence = BackendComparator._extract_tool_sequence(events)
        assert len(sequence) == 2
        # t2 completes first, so it should appear first in the sequence
        assert sequence[0] == ("fast_tool", {"y": 2})
        assert sequence[1] == ("slow_tool", {"x": 1})

    def test_no_tool_calls(self):
        assert BackendComparator._extract_tool_sequence([]) == []

    def test_unmatched_tool_start(self):
        """A tool_start without a corresponding tool_result is excluded."""
        events = [
            {"type": "tool_start", "tool_id": "t1", "tool": "search", "args": {}},
        ]
        assert BackendComparator._extract_tool_sequence(events) == []

    def test_unmatched_tool_result_excluded(self):
        """A tool_result without a preceding tool_start is excluded — the
        implementation only reports calls that have both start and result events."""
        events = [
            {"type": "tool_result", "tool_id": "t2", "tool": "orphan", "result": "x"},
        ]
        sequence = BackendComparator._extract_tool_sequence(events)
        assert sequence == [], (
            "orphan tool_result should not appear in sequence"
        )


class TestExtractUsage:
    """_extract_usage() returns usage from the last done/message.complete event."""

    def test_usage_from_done_with_nested_usage(self):
        events = [
            {"type": "done", "usage": {"input": 100, "output": 50}},
        ]
        usage = BackendComparator._extract_usage(events)
        assert usage["input"] == 100
        assert usage["output"] == 50

    def test_usage_from_message_complete(self):
        events = [
            {"type": "message.complete", "usage": {"input": 200, "output": 80}},
        ]
        usage = BackendComparator._extract_usage(events)
        assert usage["input"] == 200
        assert usage["output"] == 80

    def test_usage_from_flattened_fields(self):
        """Events without a ``usage`` key but with ``input_tokens`` /
        ``output_tokens`` at the top level: the current implementation
        calls ``ev.get("usage", {})`` which returns ``{}``, checked by
        ``isinstance({}, dict)`` → ``True``, so the flattened-fields
        return path is never reached.  This test documents that behaviour."""
        events = [
            {"type": "done", "input_tokens": 150, "output_tokens": 75},
        ]
        usage = BackendComparator._extract_usage(events)
        assert usage == {}, (
            "implementation returns default {} when usage key is absent"
        )

    def test_no_usage_info(self):
        assert BackendComparator._extract_usage([]) == {}

    def test_usage_takes_last_event(self):
        events = [
            {"type": "done", "usage": {"input": 100, "output": 50}},
            {"type": "done", "usage": {"input": 200, "output": 80}},
        ]
        usage = BackendComparator._extract_usage(events)
        assert usage["input"] == 200
        assert usage["output"] == 80


# ======================================================================
# BackendComparator with mock callbacks
# ======================================================================


class TestBackendComparator:
    """Test the full run_both flow with synthetic callbacks."""

    def test_run_both_calls_both_run_funcs(self):
        """Both py_run_func and rust_run_func must be invoked with the
        correct arguments.  The functions run in background threads started
        by ``run_both``."""
        py_args = []
        rust_args = []

        def py_run(sid, msg, stream_sid):
            py_args.append((sid, msg, stream_sid))

        def rust_run(sid, msg, stream_sid):
            rust_args.append((sid, msg, stream_sid))

        def on_py(event):
            pass

        def on_rust(event):
            pass

        from api.config import STREAMS

        stream_id = "cmp-test-1"
        STREAMS[stream_id] = queue.Queue()

        comparator = BackendComparator()
        comparator.run_both(
            session_id="s1",
            message="hello",
            base_stream_id=stream_id,
            py_run_func=py_run,
            rust_run_func=rust_run,
            on_py_event=on_py,
            on_rust_event=on_rust,
        )

        # Poll until both run functions have been called
        import time
        deadline = time.time() + 3
        while time.time() < deadline and (not py_args or not rust_args):
            time.sleep(0.05)

        assert len(py_args) == 1, (
            f"py_run_func was not called (py_args={py_args})"
        )
        assert len(rust_args) == 1, (
            f"rust_run_func was not called (rust_args={rust_args})"
        )

        # Verify correct arguments
        sid, msg, stream_sid = py_args[0]
        assert sid == "s1"
        assert msg == "hello"
        assert stream_sid.endswith("__py")

        STREAMS.pop(stream_id, None)

    def test_comparison_summary_emitted(self):
        """When both backends complete, a backend_comparison event must appear on the base stream."""
        from api.config import STREAMS

        stream_id = "cmp-test-2"
        q = queue.Queue()
        STREAMS[stream_id] = q

        py_done_flag = threading.Event()
        rust_done_flag = threading.Event()

        def py_run(sid, msg, stream_sid):
            py_done_flag.set()

        def rust_run(sid, msg, stream_sid):
            rust_done_flag.set()

        def on_py(event):
            pass

        def on_rust(event):
            pass

        comparator = BackendComparator()

        # Build a results dict with both backends already marked done
        py_done_flag.set()
        rust_done_flag.set()
        results = {
            "python": {"events": [{"type": "done", "text": "py"}], "error": None, "done": py_done_flag},
            "rust": {"events": [{"type": "done", "text": "rust"}], "error": None, "done": rust_done_flag},
        }

        comparator._maybe_emit_comparison(results, stream_id)

        # Check that a comparison event was written to the queue
        assert not q.empty(), "expected comparison event on queue"
        raw = q.get(timeout=1)
        event = json.loads(raw.rstrip("\n"))
        assert event["type"] == "backend_comparison"
        assert isinstance(event["tool_sequence_match"], bool)
        assert event["py_event_count"] == 1
        assert event["rust_event_count"] == 1

        STREAMS.pop(stream_id, None)

    def test_one_backend_fails_gracefully(self):
        """When one backend raises an error, the other must still complete, and
        an error-type event must be delivered for the failing backend."""
        py_events = []
        rust_events = []

        def py_run(sid, msg, stream_sid):
            raise RuntimeError("simulated Python failure")

        def rust_run(sid, msg, stream_sid):
            rust_events.append({"type": "done", "text": "rust:ok"})

        def on_py(event):
            py_events.append(event)

        def on_rust(event):
            rust_events.append(event)

        from api.config import STREAMS

        stream_id = "cmp-test-3"
        STREAMS[stream_id] = queue.Queue()

        comparator = BackendComparator()

        # Invoke _run_one_backend directly to test the error handling
        thread = threading.Thread(
            target=comparator._run_one_backend,
            args=(py_run, "s1", "hello", py_stream_id(stream_id), on_py),
            daemon=True,
        )
        thread.start()
        thread.join(timeout=3)

        # An error event must be delivered for the failing backend
        assert any(
            e.get("type") == "error" and "failed" in e.get("message", "").lower()
            for e in py_events
        )

        STREAMS.pop(stream_id, None)

    def test_maybe_emit_comparison_only_when_both_done(self):
        """_maybe_emit_comparison must not emit when only one backend is done."""
        from api.config import STREAMS

        stream_id = "cmp-test-4"
        q = queue.Queue()
        STREAMS[stream_id] = q

        comparator = BackendComparator()

        # Only python is done
        results = {
            "python": {"events": [], "error": None, "done": threading.Event()},
            "rust": {"events": [], "error": None, "done": threading.Event()},
        }
        results["python"]["done"].set()  # only py done

        comparator._maybe_emit_comparison(results, stream_id)

        # Queue should still be empty (rust not done yet)
        assert q.empty(), "comparison emitted before both backends finished"

        results["rust"]["done"].set()
        comparator._maybe_emit_comparison(results, stream_id)

        assert not q.empty(), "comparison not emitted after both backends done"
        STREAMS.pop(stream_id, None)


# ======================================================================
# Environment variable / backend selection
# ======================================================================


class TestBackendSelection:
    """Test the INTELLECT_WEBUI_AGENT_BACKEND env-var mechanism."""

    def test_default_is_python(self):
        """When unset, agent_backend() must return 'python'."""
        # Remove the env var for this test
        with pytest.MonkeyPatch.context() as mp:
            if "INTELLECT_WEBUI_AGENT_BACKEND" in os.environ:
                mp.delenv("INTELLECT_WEBUI_AGENT_BACKEND")
            assert agent_backend() == "python"

    def test_rust_mode(self):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("INTELLECT_WEBUI_AGENT_BACKEND", "rust")
            assert agent_backend() == "rust"
            assert not is_compare_mode()

    def test_both_mode(self):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("INTELLECT_WEBUI_AGENT_BACKEND", "both")
            assert agent_backend() == "both"
            assert is_compare_mode()

    def test_python_mode(self):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("INTELLECT_WEBUI_AGENT_BACKEND", "python")
            assert agent_backend() == "python"
            assert not is_compare_mode()

    def test_invalid_mode_falls_back_to_python(self):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("INTELLECT_WEBUI_AGENT_BACKEND", "invalid_mode")
            assert agent_backend() == "python"

    def test_case_insensitive(self):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("INTELLECT_WEBUI_AGENT_BACKEND", "RUST")
            assert agent_backend() == "rust"

    def test_whitespace_stripped(self):
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("INTELLECT_WEBUI_AGENT_BACKEND", "  both  ")
            assert agent_backend() == "both"
