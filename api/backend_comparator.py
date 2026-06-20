"""BackendComparator — both-mode dual-backend comparison engine.

When ``INTELLECT_WEBUI_AGENT_BACKEND=both``, the comparator simultaneously
invokes the Python AIAgent *and* the RustAgentBridge for the same prompt,
writing events into separate stream queues (``{stream_id}__py`` and
``{stream_id}__rust``), then emits a comparison summary event after both
complete.

Usage::

    comparator = BackendComparator()
    comparator.run_both(session_id="...", message="...", stream_id="...", ...)
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable

from api.config import STREAMS  # noqa: PLC2701 — shared stream queue

logger = logging.getLogger(__name__)

# Stream ID suffix convention for both mode.
_PY_SUFFIX = "__py"
_RUST_SUFFIX = "__rust"
_PY_STREAM_TEMPLATE = "{base}" + _PY_SUFFIX
_RUST_STREAM_TEMPLATE = "{base}" + _RUST_SUFFIX


def py_stream_id(base: str) -> str:
    """Return the Python backend's stream id for a given base stream id."""
    return _PY_STREAM_TEMPLATE.format(base=base)


def rust_stream_id(base: str) -> str:
    """Return the Rust backend's stream id for a given base stream id."""
    return _RUST_STREAM_TEMPLATE.format(base=base)


class BackendComparator:
    """Run both backends in parallel and collect comparison data.

    Thread-safe: each ``run_both`` call creates independent state.

    Example::

        def on_py_event(sse_event: dict):
            STREAMS[py_sid].put(json.dumps(sse_event) + "\\n")

        def on_rust_event(sse_event: dict):
            STREAMS[rust_sid].put(json.dumps(sse_event) + "\\n")

        cmp = BackendComparator()
        cmp.run_both(
            session_id="s1",
            message="Hello",
            base_stream_id="stream_abc",
            py_run_func=lambda sid, msg, sid2: some_python_run(sid, msg, sid2),
            rust_run_func=lambda sid, msg, sid2: some_rust_run(sid, msg, sid2),
            on_py_event=on_py_event,
            on_rust_event=on_rust_event,
        )
    """

    def __init__(self):
        self._lock = threading.Lock()

    # ── Public API ────────────────────────────────────────────────────

    def run_both(
        self,
        *,
        session_id: str,
        message: str,
        base_stream_id: str,
        py_run_func: Callable[[str, str, str], None],
        rust_run_func: Callable[[str, str, str], None],
        on_py_event: Callable[[dict], None],
        on_rust_event: Callable[[dict], None],
    ) -> None:
        """Invoke both backends concurrently for the same prompt.

        Parameters:
            session_id:   The canonical session ID.
            message:      The user message text.
            base_stream_id: The original stream ID — used to derive
                            ``{base}__py`` and ``{base}__rust`` streams.
            py_run_func:  Callable(session_id, message, stream_id) that
                          starts the Python backend and pushes SSE events
                          into ``STREAMS[stream_id]``.
            rust_run_func: Same for the Rust backend.
            on_py_event:  Called for each SSE event from the Python backend.
                          Receives the raw SSE dict.
            on_rust_event: Same for Rust.
        """
        py_sid = py_stream_id(base_stream_id)
        rust_sid = rust_stream_id(base_stream_id)

        results: dict[str, Any] = {
            "python": {"events": [], "error": None, "done": threading.Event()},
            "rust": {"events": [], "error": None, "done": threading.Event()},
        }

        def _py_event_wrapper(event: dict) -> None:
            results["python"]["events"].append(event)
            try:
                on_py_event(event)
            except Exception:
                logger.exception("BackendComparator: on_py_event failed")

        def _rust_event_wrapper(event: dict) -> None:
            results["rust"]["events"].append(event)
            try:
                on_rust_event(event)
            except Exception:
                logger.exception("BackendComparator: on_rust_event failed")

        def _py_done_wrapper() -> None:
            results["python"]["done"].set()
            self._maybe_emit_comparison(results, base_stream_id)

        def _rust_done_wrapper() -> None:
            results["rust"]["done"].set()
            self._maybe_emit_comparison(results, base_stream_id)

        # Launch both backends concurrently
        py_thread = threading.Thread(
            target=self._run_one_backend,
            args=(py_run_func, session_id, message, py_sid, _py_event_wrapper),
            name="cmp-py",
            daemon=True,
        )
        rust_thread = threading.Thread(
            target=self._run_one_backend,
            args=(rust_run_func, session_id, message, rust_sid, _rust_event_wrapper),
            name="cmp-rust",
            daemon=True,
        )

        py_thread.start()
        rust_thread.start()

        logger.info(
            "BackendComparator: started both backends for stream=%s "
            "(py=%s, rust=%s)",
            base_stream_id, py_sid, rust_sid,
        )

    # ── Internal ──────────────────────────────────────────────────────

    def _run_one_backend(
        self,
        run_func: Callable[[str, str, str], None],
        session_id: str,
        message: str,
        stream_id: str,
        on_event: Callable[[dict], None],
    ) -> None:
        """Run a single backend with event capture."""
        try:
            run_func(session_id, message, stream_id)
        except Exception as e:
            logger.exception("BackendComparator: backend failed for stream=%s", stream_id)
            on_event({"type": "error", "message": f"backend failed: {e}"})

    def _maybe_emit_comparison(
        self,
        results: dict[str, Any],
        base_stream_id: str,
    ) -> None:
        """Emit a ``backend_comparison`` event when both backends complete."""
        py_done = results["python"]["done"].is_set()
        rust_done = results["rust"]["done"].is_set()

        if not (py_done and rust_done):
            return

        with self._lock:
            self._emit_comparison(results, base_stream_id)

    def _emit_comparison(
        self,
        results: dict[str, Any],
        base_stream_id: str,
    ) -> None:
        """Build and emit the comparison summary event."""
        py_events = results["python"]["events"]
        rust_events = results["rust"]["events"]

        # Extract final texts
        py_final = self._extract_final_text(py_events)
        rust_final = self._extract_final_text(rust_events)

        # Extract tool sequences
        py_tools = self._extract_tool_sequence(py_events)
        rust_tools = self._extract_tool_sequence(rust_events)

        # Extract usage
        py_usage = self._extract_usage(py_events)
        rust_usage = self._extract_usage(rust_events)

        comparison = {
            "type": "backend_comparison",
            "py_final": py_final,
            "rust_final": rust_final,
            "py_tool_count": len(py_tools),
            "rust_tool_count": len(rust_tools),
            "tool_sequence_match": py_tools == rust_tools,
            "py_usage": py_usage,
            "rust_usage": rust_usage,
            "py_event_count": len(py_events),
            "rust_event_count": len(rust_events),
        }

        q = STREAMS.get(base_stream_id)
        if q:
            q.put(json.dumps(comparison) + "\n")

        logger.info(
            "BackendComparator: comparison ready for stream=%s "
            "(tools match=%s, py_events=%d, rust_events=%d)",
            base_stream_id,
            comparison["tool_sequence_match"],
            len(py_events),
            len(rust_events),
        )

    @staticmethod
    def _extract_final_text(events: list[dict]) -> str:
        """Return the final text from the last ``done`` or ``message.complete`` event."""
        for ev in reversed(events):
            if ev.get("type") in ("done", "message.complete"):
                return str(ev.get("text", ""))
        return ""

    @staticmethod
    def _extract_tool_sequence(events: list[dict]) -> list[tuple[str, Any]]:
        """Return a list of (tool_name, args) in call order."""
        seen_starts: dict[str, tuple[str, Any]] = {}
        sequence: list[tuple[str, Any]] = []

        for ev in events:
            t = ev.get("type", "")
            if t == "tool_start":
                tid = ev.get("tool_id", "")
                seen_starts[tid] = (ev.get("tool", ""), ev.get("args"))
            elif t == "tool_result":
                tid = ev.get("tool_id", "")
                if tid in seen_starts:
                    sequence.append(seen_starts.pop(tid))

        return sequence

    @staticmethod
    def _extract_usage(events: list[dict]) -> dict:
        """Return the usage dict from the last ``done`` or ``message.complete`` event."""
        for ev in reversed(events):
            if ev.get("type") in ("done", "message.complete"):
                usage = ev.get("usage", {})
                if isinstance(usage, dict):
                    return usage
                # Flattened fields (pre-usage-object format)
                return {
                    "input": ev.get("input_tokens", 0),
                    "output": ev.get("output_tokens", 0),
                }
        return {}
