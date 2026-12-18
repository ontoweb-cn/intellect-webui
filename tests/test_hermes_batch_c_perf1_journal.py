"""PERF-1 regression tests: run-journal retention and after_seq offset index."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from api import run_journal as rj


def _write_run(tmp_path: Path, session: str, run: str, count: int, terminal: bool = True):
    events = []
    for i in range(count):
        name = "token"
        if terminal and i == count - 1:
            name = "done"
        ev = rj.append_run_event(
            session, run, name, {"text": f"e{i}"} if name == "token" else {}, session_dir=tmp_path
        )
        events.append(ev)
    return events


def test_after_seq_uses_offset_index_and_returns_tail(tmp_path):
    writer = rj.RunJournalWriter("session_1", "run_1", session_dir=tmp_path)
    for i in range(5):
        writer.append_sse_event("token", {"text": f"t{i}"})
    writer.append_sse_event("done", {"session": {}})

    tail = rj.read_run_events("session_1", "run_1", after_seq=3, session_dir=tmp_path)
    assert [e["seq"] for e in tail["events"]] == [4, 5, 6]
    assert tail["malformed"] == []

    # Append more events; index is refreshed incrementally and cursor still works.
    rj.append_run_event("session_1", "run_1", "stream_end", {}, session_dir=tmp_path, seq=7)
    tail2 = rj.read_run_events("session_1", "run_1", after_seq=6, session_dir=tmp_path)
    assert [e["seq"] for e in tail2["events"]] == [7]
    assert rj.read_run_events("session_1", "run_1", after_seq=7, session_dir=tmp_path)["events"] == []

    path = tmp_path / "_run_journal" / "session_1" / "run_1.jsonl"
    idx = rj._build_or_update_offset_index(path)
    assert [seq for seq, _off in idx["offsets"]] == [1, 2, 3, 4, 5, 6, 7]
    offsets = [off for _seq, off in idx["offsets"]]
    assert offsets == sorted(offsets)


def test_partial_trailing_line_is_not_returned_until_completed(tmp_path):
    rj.append_run_event("session_1", "run_p", "token", {"text": "a"}, session_dir=tmp_path)
    path = tmp_path / "_run_journal" / "session_1" / "run_p.jsonl"
    partial = json.dumps({"seq": 2, "event": "token", "payload": {"text": "b"}})[:20]
    with path.open("a", encoding="utf-8") as fh:
        fh.write(partial)
    tail = rj.read_run_events("session_1", "run_p", after_seq=0, session_dir=tmp_path)
    assert [e["seq"] for e in tail["events"]] == [1]
    # Completing the line makes it visible on the next read.
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"seq": 2, "event": "token", "payload": {"text": "b"}})[20:] + "\n")
    tail2 = rj.read_run_events("session_1", "run_p", after_seq=0, session_dir=tmp_path)
    assert [e["seq"] for e in tail2["events"]] == [1, 2]


def test_ttl_archives_completed_but_keeps_non_terminal_and_active(tmp_path, monkeypatch):
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_TTL_SECONDS", "10")
    _write_run(tmp_path, "session_1", "run_done", 2, terminal=True)
    rj.append_run_event("session_1", "run_live", "token", {"text": "x"}, session_dir=tmp_path)
    _write_run(tmp_path, "session_1", "run_active", 2, terminal=True)

    from api import config as cfg

    with cfg.ACTIVE_RUNS_LOCK:
        cfg.ACTIVE_RUNS["run_active"] = time.time()
    try:
        base = tmp_path / "_run_journal" / "session_1"
        for name in ("run_done.jsonl", "run_live.jsonl", "run_active.jsonl"):
            old = time.time() - 1000
            os.utime(base / name, (old, old))
        report = rj.prune_run_journals("session_1", session_dir=tmp_path, now=time.time())
    finally:
        with cfg.ACTIVE_RUNS_LOCK:
            cfg.ACTIVE_RUNS.pop("run_active", None)

    assert "session_1/run_done.jsonl" in report["archived"]
    assert "session_1/run_active.jsonl" in report["skipped_active"]
    assert "session_1/run_live.jsonl" in report["skipped_non_terminal"]
    assert not (base / "run_done.jsonl").exists()
    assert (tmp_path / "_run_journal" / "_archive" / "session_1" / "run_done.jsonl").exists()
    assert (base / "run_live.jsonl").exists()
    assert (base / "run_active.jsonl").exists()


def test_held_writer_lock_prevents_pruning(tmp_path):
    rj.append_run_event("session_1", "run_lock", "done", {}, session_dir=tmp_path)
    path = tmp_path / "_run_journal" / "session_1" / "run_lock.jsonl"
    lock = rj._lock_for(path)
    with lock:
        report = rj.prune_run_journals(
            "session_1", session_dir=tmp_path, now=time.time() + 10**9
        )
    assert "session_1/run_lock.jsonl" in report["skipped_active"]
    assert path.exists()


def test_count_budget_archives_oldest_terminal_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_TTL_SECONDS", "0")
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_MAX_PER_SESSION", "2")
    now = time.time()
    base = tmp_path / "_run_journal" / "session_1"
    for i in range(5):
        _write_run(tmp_path, "session_1", f"run_{i}", 2, terminal=True)
        ts = now - (10 - i)
        os.utime(base / f"run_{i}.jsonl", (ts, ts))
    report = rj.prune_run_journals("session_1", session_dir=tmp_path, now=now)
    assert len(report["archived"]) == 3
    assert (base / "run_4.jsonl").exists() and (base / "run_3.jsonl").exists()
    assert not (base / "run_0.jsonl").exists()
    assert (tmp_path / "_run_journal" / "_archive" / "session_1" / "run_0.jsonl").exists()


def test_byte_budget_archives_until_under_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_TTL_SECONDS", "0")
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_MAX_PER_SESSION", "0")
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_MAX_BYTES_PER_SESSION", "1200")
    now = time.time()
    base = tmp_path / "_run_journal" / "session_1"
    for i in range(2):
        # two ~800 byte journals
        for j in range(2):
            rj.append_run_event(
                "session_1", f"run_b{i}", "token", {"text": "x" * 300}, session_dir=tmp_path, seq=j + 1
            )
        rj.append_run_event("session_1", f"run_b{i}", "done", {}, session_dir=tmp_path, seq=3)
        ts = now - (10 - i)
        os.utime(base / f"run_b{i}.jsonl", (ts, ts))
    report = rj.prune_run_journals("session_1", session_dir=tmp_path, now=now)
    assert "session_1/run_b0.jsonl" in report["archived"]
    assert (base / "run_b1.jsonl").exists()


def test_retention_config_env_parsing(monkeypatch):
    monkeypatch.delenv("INTELLECT_WEBUI_RUN_JOURNAL_TTL_SECONDS", raising=False)
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_MAX_PER_SESSION", "not-int")
    cfg = rj.run_journal_retention_config()
    assert cfg["ttl_seconds"] == rj._DEFAULT_RETENTION_TTL_SECONDS
    assert cfg["max_runs_per_session"] == rj._DEFAULT_MAX_RUNS_PER_SESSION
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_TTL_SECONDS", "42")
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_MAX_PER_SESSION", "7")
    monkeypatch.setenv("INTELLECT_WEBUI_RUN_JOURNAL_MAX_BYTES_PER_SESSION", "1234")
    cfg = rj.run_journal_retention_config()
    assert cfg == {"ttl_seconds": 42.0, "max_runs_per_session": 7, "max_bytes_per_session": 1234}
