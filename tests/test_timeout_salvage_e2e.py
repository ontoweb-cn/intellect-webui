"""End-to-end: a stalled backend must yield partial output, not a bare marker.

Drives the real ``_run_agent_streaming_rust`` timeout branch with a fake
bridge that streams some deltas and then goes silent forever. This is the
regression that matters — the unit tests above cover the helpers, this covers
the wiring: config-driven idle timeout, the liveness loop, salvage ordering,
and the events the frontend receives.
"""
import json
import queue
import threading
import time

import pytest

from api import streaming


class _StalledBridge:
    """Streams a few deltas, then never sends anything again."""

    def __init__(self, *, deltas, stop_after_deltas=True):
        self._deltas = list(deltas)
        self.is_running = True
        self.cancelled = False
        self.stopped = False
        self._on_event = None

    def set_clarify_handler(self, handler):
        self._handler = handler

    def get_result(self, method, params=None):
        return {"result": {}}

    def start_streaming(self, method, params=None, *, on_event, on_done=None):
        self._on_event = on_event
        self._on_done = on_done

        def _emit():
            for delta in self._deltas:
                on_event({"type": "message.delta", "text": delta})
                time.sleep(0.01)
            # Then: total silence. Never call on_done — the turn is stuck.

        threading.Thread(target=_emit, daemon=True).start()

    def cancel_streaming(self, session_id=None):
        self.cancelled = True

    def stop(self):
        self.stopped = True
        self.is_running = False


@pytest.fixture
def stalled_run(tmp_path, monkeypatch):
    """Wire a stalled bridge + 1s idle timeout into the real Rust path."""
    captured = {}

    def _run(deltas, stream_id):
        # 1s idle timeout keeps the test fast; the loop still polls at 5s
        # granularity so we allow generous wall-clock in the wait loop below.
        monkeypatch.setattr(
            "api.config.get_config",
            lambda: {"agent": {"rust_streaming_idle_timeout": 1}},
        )
        bridge = _StalledBridge(deltas=deltas)
        monkeypatch.setattr(
            "api.agent_bridge.RustAgentBridge", lambda: bridge,
        )

        # One stable cache dict for the whole run: the worker resolves the
        # cache once via this accessor, and the test inspects the same object
        # to prove the poisoned bridge was evicted rather than left for reuse.
        cache: dict = {}
        captured["cache"] = cache
        monkeypatch.setattr(
            streaming, "_rust_bridge_init_cache", lambda: cache,
        )
        monkeypatch.setattr(
            streaming, "_rust_bridge_init_lock", lambda: threading.Lock(),
        )
        monkeypatch.setattr(
            streaming, "_resolve_runtime_credentials", lambda *a, **k: {},
        )
        monkeypatch.setattr(
            streaming, "_resolve_python_src_root", lambda: None,
        )
        monkeypatch.setattr(
            streaming, "_resolve_session_rag_scope", lambda *a, **k: None,
        )
        monkeypatch.setattr(
            streaming, "_resolve_rag_service_credentials",
            lambda: (None, None, None),
        )
        monkeypatch.setattr(
            streaming, "_build_member_context", lambda *a, **k: None,
        )

        class _Session:
            session_id = "e2e_timeout_session"
            messages: list = []
            pending_user_message = None
            pending_attachments: list = []
            pending_started_at = None
            active_stream_id = "e2e_timeout_stream"

            def save(self):
                captured["saved"] = [dict(m) for m in self.messages]

            def compact(self):
                return {"session_id": self.session_id, "messages": []}

        session = _Session()
        monkeypatch.setattr(
            "api.models.get_session", lambda sid, *a, **k: session,
        )
        monkeypatch.setattr(
            "api.run_journal._default_session_dir", lambda: tmp_path,
        )

        q: queue.Queue = queue.Queue()
        streaming._run_agent_streaming_rust(
            "e2e_timeout_session",
            "please do the thing",
            "deepseek-flash",
            "deepseek",
            stream_id,
            q,
            ephemeral=False,
        )
        return q, session, bridge, captured

    return _run


def _drain(q):
    """Collect SSE events, normalizing legacy (name, data) tuples."""
    events = []
    while True:
        try:
            item = q.get_nowait()
        except queue.Empty:
            return events
        if isinstance(item, tuple):
            name, data = item
            events.append(dict(data, type=data.get("type", name)))
        else:
            events.append(item)


def test_stalled_run_salvages_output_and_reports_reason(stalled_run):
    stream_id = "e2e_timeout_stream"
    q, session, bridge, captured = stalled_run(
        ["Checking the KB service. ", "Upload accepted; verifying retrieval."],
        stream_id,
    )

    # The backend must have been cancelled, not left running.
    assert bridge.cancelled is True

    contents = "".join(
        m.get("content") or "" for m in session.messages
        if m.get("role") == "assistant"
    )

    # 1. Partial output survived.
    assert "Checking the KB service." in contents
    assert "verifying retrieval" in contents
    # 2. The timeout is still named, with its reason.
    assert "timed out" in contents
    assert "no event for 1s (idle timeout)" in contents
    # 3. Diagnostics distinguish "silent" from "dead".
    assert "`message.delta`" in contents
    assert "backend process is still running" in contents
    # 4. The marker is still flagged as an error for the frontend.
    last = session.messages[-1]
    assert last.get("_error") is True
    assert last.get("type") == "timeout"

    # 5. The frontend received a terminal done + error + stream_end.
    types = [e.get("type") for e in _drain(q)]
    assert "done" in types
    assert "error" in types
    assert "stream_end" in types


def test_stalled_run_with_no_output_still_reports_cleanly(stalled_run):
    stream_id = "e2e_timeout_stream"
    q, session, bridge, captured = stalled_run([], stream_id)

    assert bridge.cancelled is True
    last = session.messages[-1]
    assert last.get("type") == "timeout"
    assert "no events arrived at all for this turn" in last["content"]
    # No fabricated partial output.
    assert "recovered from the run journal" not in last["content"]

    types = [e.get("type") for e in _drain(q)]
    assert "done" in types and "stream_end" in types


def test_timed_out_bridge_is_evicted_not_left_for_reuse(stalled_run):
    """The whole point: the poisoned bridge must be gone from the cache.

    If it stayed, the next turn would reuse it and its stale reader thread —
    still blocked in readline() on the shared stdout pipe — would race the
    new reader, cross-writing events between run journals.
    """
    stream_id = "e2e_timeout_stream"
    q, session, bridge, captured = stalled_run(["partial output"], stream_id)

    assert bridge.stopped is True, (
        "a timed-out bridge must be stopped so its stale reader thread exits"
    )
    assert captured["cache"] == {}, (
        "the timed-out bridge must not remain in the reuse cache"
    )
