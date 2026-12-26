"""Regression test for stage-364 Opus-caught SHOULD-FIX (side-channel approach):

When the live SSE stream errors mid-stream and the frontend falls back to
journal replay, live frames must carry an `id:` field so the frontend's
`_lastRunJournalSeq` cursor advances during the live phase. Otherwise replay
arrives with `after_seq=0` and the server replays every journaled event from
seq 1, double-rendering tokens against the live-phase `assistantText`
accumulator.

Implementation (stage-364 — side-channel approach to avoid breaking the
queue tuple contract used by 4 existing tests):

  - api/config.py adds `STREAM_LAST_EVENT_ID: dict = {}` module-level dict.
  - api/streaming.py `put()` captures `journaled["event_id"]` from
    `RunJournalWriter.append_sse_event()` return and writes it to
    `STREAM_LAST_EVENT_ID[stream_id]`.
  - api/routes.py `_handle_sse_stream` reads `STREAM_LAST_EVENT_ID[stream_id]`
    at SSE emit time and uses `_sse_with_id` when set.
  - api/streaming.py finally-block cleanup pops STREAM_LAST_EVENT_ID.

The queue tuple shape is preserved as (event, data), so existing tests like
test_cancel_puts_sentinel_in_queue still work.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STREAMING_PY = (REPO_ROOT / "api" / "streaming.py").read_text(encoding="utf-8")
ROUTES_PY = (REPO_ROOT / "api" / "routes.py").read_text(encoding="utf-8")
CONFIG_PY = (REPO_ROOT / "api" / "config.py").read_text(encoding="utf-8")


def test_stream_last_event_id_dict_exists_in_config():
    """`STREAM_LAST_EVENT_ID` must be declared as a module-level dict in
    api/config.py alongside the other STREAM_* registries."""
    assert "STREAM_LAST_EVENT_ID: dict = {}" in CONFIG_PY, (
        "STREAM_LAST_EVENT_ID dict missing from api/config.py — needed as "
        "the side-channel that lets SSE consumers emit `id:` on live frames"
    )


def test_put_writes_event_id_to_side_channel_dict():
    """Every backend's per-stream `_put()` helper must capture the event_id
    from the journal and write it to STREAM_LAST_EVENT_ID[stream_id]."""
    assert "journaled = run_journal.append_sse_event(event_name, data)" in STREAMING_PY, (
        "_put() must capture append_sse_event return value"
    )
    assert "STREAM_LAST_EVENT_ID[stream_id] = event_id" in STREAMING_PY, (
        "_put() must write event_id to STREAM_LAST_EVENT_ID[stream_id] — "
        "this is the side-channel the SSE consumer reads at emit time"
    )
    # Each `_put` closure body must wire the side-channel.
    cursor = 0
    puts = 0
    while True:
        idx = STREAMING_PY.find("def _put(", cursor)
        if idx == -1:
            break
        puts += 1
        body = STREAMING_PY[idx:idx + 1200]
        assert "append_sse_event(event_name, data)" in body
        assert "STREAM_LAST_EVENT_ID[stream_id] = event_id" in body
        cursor = idx + 1
    # W-4 removed the in-process Python backend; 3 active backends remain
    # (remote_worker / rust / remote).
    assert puts >= 3, f"expected a per-backend _put helper; found {puts}"


def test_queue_tuple_shape_preserved_as_two_tuple():
    """The queue still uses 2-tuples (event_type, data) so existing consumers
    that unpack `event, data = q.get()` are not broken."""
    assert 'q.put_nowait((event.get("type", "message"), event))' in STREAMING_PY, (
        "Queue tuple shape must remain (event_type, data) — changing to 3-tuple "
        "breaks consumers that unpack two values"
    )
    assert "q.put_nowait((event_name, event))" in STREAMING_PY, (
        "Named SSE events must keep the same (event_type, data) two-tuple shape"
    )


def test_sse_handler_reads_event_id_from_side_channel():
    """The SSE consumer in _handle_sse_stream must read STREAM_LAST_EVENT_ID
    and pass it to _sse_with_id when present."""
    handler_idx = ROUTES_PY.find("def _handle_sse_stream(handler, parsed):")
    assert handler_idx != -1, "_handle_sse_stream not found"
    handler_body = ROUTES_PY[handler_idx:handler_idx + 4000]
    assert "STREAM_LAST_EVENT_ID.get(stream_id)" in handler_body, (
        "_handle_sse_stream must read STREAM_LAST_EVENT_ID[stream_id] to "
        "get the event_id for emit"
    )
    assert "_sse_with_id(handler, event, data, event_id)" in handler_body, (
        "_handle_sse_stream must call _sse_with_id when event_id is set"
    )


def test_cleanup_pops_stream_last_event_id():
    """Each backend worker's finally block must pop STREAM_LAST_EVENT_ID
    alongside the other STREAM_* dicts to prevent memory leak."""
    pop_count = STREAMING_PY.count("STREAM_LAST_EVENT_ID.pop(stream_id, None)")
    assert pop_count >= 4, (
        "STREAM_LAST_EVENT_ID must be popped on every backend worker exit to "
        f"prevent unbounded memory growth across streams; found {pop_count} pops"
    )
    # Cleanup is co-located with the STREAMS registry pop.
    cleanup_idx = STREAMING_PY.find("STREAM_LAST_EVENT_ID.pop(stream_id, None)")
    cleanup_block = STREAMING_PY[cleanup_idx:cleanup_idx + 500]
    assert "STREAMS.pop(stream_id, None)" in cleanup_block, (
        "STREAM_LAST_EVENT_ID cleanup should sit next to the STREAMS pop"
    )


def test_imports_present():
    """STREAM_LAST_EVENT_ID must be imported in both streaming.py (writer)
    and routes.py (reader)."""
    assert "STREAM_LAST_EVENT_ID," in STREAMING_PY, "streaming.py must import"
    assert "STREAM_LAST_EVENT_ID," in ROUTES_PY, "routes.py must import"
