from pathlib import Path


def _put_blocks(src: str):
    """Yield each per-backend `_put` closure body up to the next sibling def."""
    lines = src.splitlines(keepends=True)
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip(" ")
        if stripped.startswith("def _put("):
            indent = len(line) - len(stripped)
            block = [line]
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                if nxt.strip() and (len(nxt) - len(nxt.lstrip(" "))) <= indent:
                    if nxt.lstrip(" ").startswith(("def ", "class ", "return ")):
                        break
                block.append(nxt)
                j += 1
            yield "".join(block)
            i = j
            continue
        i += 1


def test_streaming_initializes_one_run_journal_writer_per_stream():
    src = Path("api/streaming.py").read_text(encoding="utf-8")
    assert "from api.run_journal import RunJournalWriter" in src
    writer_sites = src.count("run_journal = RunJournalWriter(session_id, stream_id)")
    # W-4 removed the in-process Python backend; active streaming backends are
    # remote_worker / rust / remote.
    assert writer_sites >= 3, (
        "each streaming backend must create one RunJournalWriter per stream; "
        f"found {writer_sites} creation sites"
    )
    # The writers are created once per stream at backend entry; the per-event
    # `_put` closures only append to the existing writer.
    puts = list(_put_blocks(src))
    assert len(puts) >= 3
    for block in puts:
        assert "run_journal.append_sse_event(event_name, data)" in block
        assert "RunJournalWriter(" not in block, (
            "_put must reuse the per-stream writer, not construct one per event"
        )


def test_streaming_journals_sse_events_before_queue_delivery():
    src = Path("api/streaming.py").read_text(encoding="utf-8")
    for block in _put_blocks(src):
        journal_idx = block.index("run_journal.append_sse_event(event_name, data)")
        queue_idx = min(
            i for i in (
                block.find("_write_to_queue(q, data)"),
                block.find("_write_named_to_queue(q, sse_event_name, data)"),
            ) if i != -1
        )
        assert journal_idx < queue_idx, (
            "run journal append must happen before the event is delivered to the queue"
        )
        assert "Failed to append run journal event" in block
