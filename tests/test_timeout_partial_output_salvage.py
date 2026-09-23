"""Timed-out turns must surface what they already produced.

Before this, the WebUI timeout path appended a bare
"backend did not respond within the time limit" marker and dropped
everything the turn had streamed.  Observed incidents lost thousands of
tokens of streamed output this way — including, in one case, a complete
answer the backend emitted shortly after the WebUI gave up.

These tests pin the salvage contract:

* a timed-out turn keeps the visible output its run journal holds,
* the marker still names the timeout and its reason,
* the marker says how to tell a hung backend from a merely silent one,
* runs with no recoverable output degrade to the plain reason wording.
"""
import json
import threading

import pytest

from api import streaming
from api.run_journal import RunJournalWriter


def _session_stub():
    class Session:
        session_id = "session_timeout"
        messages: list = []
        tool_calls: list = []

    return Session()


def _journal(tmp_path, stream_id, events):
    """Write a run journal whose events mirror real captured incidents."""
    writer = RunJournalWriter("session_timeout", stream_id, session_dir=tmp_path)
    for name, payload in events:
        writer.append_sse_event(name, payload)
    return stream_id


@pytest.fixture
def journal_dir(tmp_path, monkeypatch):
    def _default():
        return tmp_path

    monkeypatch.setattr("api.run_journal._default_session_dir", _default)
    return tmp_path


def test_timed_out_turn_keeps_streamed_output_before_the_marker(journal_dir):
    session = _session_stub()
    stream_id = _journal(journal_dir, "run_with_output", [
        ("token", {"text": "Reading the KB ingestion path. "}),
        ("token", {"text": "Upload accepted; verifying retrieval now."}),
    ])

    salvaged = streaming._salvage_partial_output_for_timeout(session, stream_id)

    assert salvaged is True
    text = "".join(m.get("content") or "" for m in session.messages)
    assert "Reading the KB ingestion path." in text
    assert "verifying retrieval now" in text
    # Recovered rows are tagged so the repair paths can dedupe them later.
    assert any(m.get("_recovered_from_run_journal") for m in session.messages)


def test_marker_names_reason_and_keeps_original_wording(journal_dir):
    session = _session_stub()
    stream_id = _journal(journal_dir, "run_marker", [
        ("token", {"text": "partial"}),
    ])

    salvaged = streaming._salvage_partial_output_for_timeout(session, stream_id)
    content = streaming._timeout_marker_content(
        agent_label="Rust agent",
        reason="no event for 300s (idle timeout)",
        salvaged=salvaged,
        last_event_type="message.delta",
        last_event_age=301.0,
        elapsed_total=1258.0,
        backend_alive=True,
    )

    # The original headline + reason sentence stay byte-identical so existing
    # frontends, logs and greps keep matching.
    assert content.startswith("**Rust agent timed out.**")
    assert ("The backend did not respond within the time limit "
            "(no event for 300s (idle timeout)).") in content
    assert "recovered from the run journal" in content
    # Diagnostics make "hung" distinguishable from "still working".
    assert "`message.delta`" in content
    assert "backend process is still running" in content


def test_idle_timeout_marker_explains_silent_reasoning_phase():
    content = streaming._timeout_marker_content(
        agent_label="Rust agent",
        reason="no event for 300s (idle timeout)",
        salvaged=False,
        last_event_type="tool.start",
        last_event_age=300.5,
        elapsed_total=640.0,
        backend_alive=True,
    )

    assert "not forwarded as stream events" in content


def test_total_cap_timeout_is_labelled_as_such():
    content = streaming._timeout_marker_content(
        agent_label="Rust agent",
        reason="total wall-clock exceeded 1800s",
        salvaged=True,
        last_event_type="tool.complete",
        last_event_age=2.0,
        elapsed_total=1800.4,
        backend_alive=True,
    )

    assert "absolute wall-clock cap" in content
    # A total-cap timeout is not a silence problem, so it must not claim one.
    assert "not forwarded as stream events" not in content


def test_no_events_at_all_reports_honest_diagnostics():
    content = streaming._timeout_marker_content(
        agent_label="Python agent",
        reason="no event for 300s (idle timeout)",
        salvaged=False,
        last_event_type="",
        last_event_age=None,
        elapsed_total=10.0,
        backend_alive=False,
    )

    assert content.startswith("**Python agent timed out.**")
    assert "no events arrived at all for this turn" in content
    assert "backend process is no longer running" in content
    assert "recovered from the run journal" not in content


def test_missing_journal_is_graceful(journal_dir):
    session = _session_stub()

    assert streaming._salvage_partial_output_for_timeout(session, None) is False
    assert streaming._salvage_partial_output_for_timeout(
        session, "run_that_never_wrote_a_journal"
    ) is False
    assert session.messages == []


def test_salvage_failure_never_breaks_the_timeout_path(journal_dir, monkeypatch):
    """A broken journal must degrade to no-salvage, not raise."""
    session = _session_stub()

    def _boom(*_args, **_kwargs):
        raise OSError("journal unreadable")

    monkeypatch.setattr("api.models._append_journaled_partial_output", _boom)

    assert streaming._salvage_partial_output_for_timeout(
        session, "run_broken"
    ) is False


def test_recovered_text_round_trips_through_the_session_store(journal_dir):
    """The salvaged turn must survive a save/load cycle intact."""
    session = _session_stub()
    stream_id = _journal(journal_dir, "run_roundtrip", [
        ("token", {"text": "step one "}),
        ("token", {"text": "step two"}),
    ])

    streaming._salvage_partial_output_for_timeout(session, stream_id)
    session.messages.append({
        "role": "assistant",
        "content": streaming._timeout_marker_content(
            agent_label="Rust agent",
            reason="no event for 300s (idle timeout)",
            salvaged=True,
            last_event_type="message.delta",
            last_event_age=300.0,
            elapsed_total=900.0,
            backend_alive=True,
        ),
        "_error": True,
        "type": "timeout",
    })

    reloaded = json.loads(json.dumps(session.messages))
    visible = "".join(m.get("content") or "" for m in reloaded)

    assert "step one step two" in visible
    assert reloaded[-1]["type"] == "timeout"
    assert reloaded[-1]["_error"] is True


def test_salvage_is_idempotent_across_repeated_timeout_repairs(journal_dir):
    """Re-running salvage must not duplicate the partial output."""
    session = _session_stub()
    stream_id = _journal(journal_dir, "run_idem", [
        ("token", {"text": "only once"}),
    ])

    first = streaming._salvage_partial_output_for_timeout(session, stream_id)
    before = [m.get("content") for m in session.messages if m.get("content")]
    second = streaming._salvage_partial_output_for_timeout(session, stream_id)
    after = [m.get("content") for m in session.messages if m.get("content")]

    assert first is True
    assert after == before, "second salvage must reuse the recovered rows"
    joined = "".join(after)
    assert joined.count("only once") == 1


# ── Bridge poisoning: a timed-out bridge must never be reused ─────────
#
# A bridge whose turn was abandoned still has a reader thread blocked in
# readline() on the shared stdout pipe.  Reusing it lets two readers race for
# the same lines, so events land in the wrong run journal (observed in
# production as two turns' journals sharing tool ids and one holding the
# other's final answer).  The timeout path must evict it.


class _FakeBridge:
    def __init__(self, name):
        self.name = name
        self.stopped = False

    def stop(self):
        self.stopped = True


def test_evict_session_bridges_stops_only_that_session():
    from collections import OrderedDict

    cache = OrderedDict([
        ("sess_a:model:prov", _FakeBridge("a")),
        ("sess_a:other:prov", _FakeBridge("a2")),
        ("sess_b:model:prov", _FakeBridge("b")),
    ])
    lock = threading.Lock()

    stopped = streaming._evict_session_bridges(cache, lock, "sess_a")

    assert stopped == 2
    assert list(cache.keys()) == ["sess_b:model:prov"]
    assert not cache["sess_b:model:prov"].stopped, "other sessions must survive"
    # A prefix match must not catch a different session that merely shares
    # a leading substring (sess_a vs sess_ab).
    assert streaming._evict_session_bridges(
        OrderedDict([("sess_ab:m:p", _FakeBridge("ab"))]), lock, "sess_a"
    ) == 0


def test_evict_session_bridges_survives_stop_failure():
    from collections import OrderedDict

    class _Broken:
        def stop(self):
            raise RuntimeError("already dead")

    cache = OrderedDict([("sess_x:m:p", _Broken())])
    assert streaming._evict_session_bridges(cache, threading.Lock(), "sess_x") == 1
    assert cache == {}


def test_evict_session_bridges_is_safe_with_no_match():
    from collections import OrderedDict

    cache = OrderedDict([("other:m:p", _FakeBridge("o"))])
    assert streaming._evict_session_bridges(cache, threading.Lock(), "absent") == 0
