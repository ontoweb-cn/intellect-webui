"""Append-only WebUI run event journal helpers.

This is the first #1925 journal/replay slice.  It mirrors SSE events emitted by
the existing in-process streaming path without changing execution ownership.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Iterable

RUN_JOURNAL_DIR_NAME = "_run_journal"
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_WRITER_LOCKS: dict[tuple[str, str, str], threading.Lock] = {}
_WRITER_LOCKS_GUARD = threading.Lock()
_TERMINAL_SSE_EVENTS = {"done", "cancel", "apperror", "error", "stream_end"}
_FSYNC_MODE_ENV = "INTELLECT_WEBUI_RUN_JOURNAL_FSYNC"
_FSYNC_MODE_EAGER = "eager"
_FSYNC_MODE_TERMINAL_ONLY = "terminal-only"
_RETENTION_TTL_ENV = "INTELLECT_WEBUI_RUN_JOURNAL_TTL_SECONDS"
_RETENTION_MAX_RUNS_ENV = "INTELLECT_WEBUI_RUN_JOURNAL_MAX_PER_SESSION"
_RETENTION_MAX_BYTES_ENV = "INTELLECT_WEBUI_RUN_JOURNAL_MAX_BYTES_PER_SESSION"
_DEFAULT_RETENTION_TTL_SECONDS = 7 * 24 * 3600.0
_DEFAULT_MAX_RUNS_PER_SESSION = 40
_DEFAULT_MAX_BYTES_PER_SESSION = 256 * 1024 * 1024
_ARCHIVE_DIR_NAME = "_archive"
_PRUNE_INTERVAL_SECONDS = 60.0
_LAST_PRUNE_BY_ROOT: dict[str, float] = {}
_PRUNE_GUARD = threading.Lock()
_OFFSET_INDEX: dict[str, dict] = {}
_OFFSET_INDEX_GUARD = threading.Lock()


def _default_session_dir() -> Path:
    from api.models import SESSION_DIR

    return Path(SESSION_DIR)


def _validate_id(value: str, field: str) -> str:
    cleaned = str(value or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or not _SAFE_ID_RE.fullmatch(cleaned):
        raise ValueError(f"invalid {field}")
    return cleaned


def _run_path(session_id: str, run_id: str, session_dir: Path | None = None) -> Path:
    sid = _validate_id(session_id, "session_id")
    rid = _validate_id(run_id, "run_id")
    root = Path(session_dir) if session_dir is not None else _default_session_dir()
    return root / RUN_JOURNAL_DIR_NAME / sid / f"{rid}.jsonl"


def _lock_for(path: Path) -> threading.Lock:
    key = (str(path.parent), path.name, str(os.getpid()))
    with _WRITER_LOCKS_GUARD:
        lock = _WRITER_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _WRITER_LOCKS[key] = lock
        return lock


def _read_jsonl(path: Path) -> tuple[list[dict], list[dict]]:
    events: list[dict] = []
    malformed: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return events, malformed
    for line_no, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            malformed.append({"line": line_no, "raw": raw})
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
        else:
            malformed.append({"line": line_no, "raw": raw})
    return events, malformed


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return float(default)
    try:
        return float(raw)
    except (TypeError, ValueError):
        return float(default)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return int(default)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return int(default)


def run_journal_retention_config() -> dict:
    """PERF-1 retention settings; ``<= 0`` disables that dimension."""
    return {
        "ttl_seconds": _env_float(_RETENTION_TTL_ENV, _DEFAULT_RETENTION_TTL_SECONDS),
        "max_runs_per_session": _env_int(
            _RETENTION_MAX_RUNS_ENV, _DEFAULT_MAX_RUNS_PER_SESSION
        ),
        "max_bytes_per_session": _env_int(
            _RETENTION_MAX_BYTES_ENV, _DEFAULT_MAX_BYTES_PER_SESSION
        ),
    }


def _drop_offset_index(path: Path) -> None:
    with _OFFSET_INDEX_GUARD:
        _OFFSET_INDEX.pop(str(path), None)


def _build_or_update_offset_index(path: Path) -> dict:
    """Maintain a byte-offset index for a live JSONL journal.

    Only complete newline-terminated lines are indexed; a partially written
    trailing line is left unscanned so the next call re-reads it once the
    writer finishes. The index is refreshed incrementally when the file grows
    in place and rebuilt when the inode changes.
    """
    key = str(path)
    st = path.stat()
    with _OFFSET_INDEX_GUARD:
        cached = _OFFSET_INDEX.get(key)
    if (
        cached
        and cached.get("ino") == st.st_ino
        and cached.get("file_size") == st.st_size
        and cached.get("mtime_ns") == st.st_mtime_ns
    ):
        return cached

    offsets: list[tuple[int, int]] = []
    last_seq = 0
    scanned_size = 0
    malformed_count = 0
    if (
        cached
        and cached.get("ino") == st.st_ino
        and cached.get("scanned_size", 0) <= st.st_size
        and not (
            cached.get("file_size") == st.st_size
            and cached.get("mtime_ns") != st.st_mtime_ns
        )
    ):
        offsets = list(cached.get("offsets") or [])
        last_seq = int(cached.get("last_seq") or 0)
        scanned_size = int(cached.get("scanned_size") or 0)
        malformed_count = int(cached.get("malformed_count") or 0)

    with path.open("rb") as fh:
        fh.seek(scanned_size)
        while True:
            line_start = fh.tell()
            raw = fh.readline()
            if not raw:
                break
            if not raw.endswith(b"\n"):
                # Partial trailing line: do not advance scanned_size.
                break
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception:
                malformed_count += 1
            else:
                if isinstance(parsed, dict):
                    seq = parsed.get("seq")
                    if isinstance(seq, int):
                        offsets.append((seq, line_start))
                        last_seq = max(last_seq, seq)
                else:
                    malformed_count += 1
            scanned_size = fh.tell()

    index = {
        "ino": st.st_ino,
        "file_size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "scanned_size": scanned_size,
        "offsets": offsets,
        "last_seq": last_seq,
        "malformed_count": malformed_count,
    }
    with _OFFSET_INDEX_GUARD:
        _OFFSET_INDEX[key] = index
    return index


def _next_seq(path: Path) -> int:
    try:
        index = _build_or_update_offset_index(path)
    except FileNotFoundError:
        return 1
    return (index["last_seq"] + 1) if index["last_seq"] else 1


def _terminal_state_for_event(event_name: str, payload) -> str | None:
    name = str(event_name or "")
    if name == "done" or name == "stream_end":
        return "completed"
    if name == "cancel":
        return "interrupted-by-user"
    if name in {"apperror", "error"}:
        err_type = str((payload or {}).get("type") or "").strip().lower() if isinstance(payload, dict) else ""
        if err_type in {"cancelled", "canceled"}:
            return "interrupted-by-user"
        if err_type == "interrupted":
            return "interrupted-by-crash"
        return "errored"
    return None


def _run_journal_fsync_mode() -> str:
    raw = os.environ.get(_FSYNC_MODE_ENV, _FSYNC_MODE_TERMINAL_ONLY)
    mode = str(raw or "").strip().lower()
    if mode in {_FSYNC_MODE_EAGER, _FSYNC_MODE_TERMINAL_ONLY}:
        return mode
    return _FSYNC_MODE_TERMINAL_ONLY


def _should_fsync_event(terminal_state: str | None) -> bool:
    if _run_journal_fsync_mode() == _FSYNC_MODE_EAGER:
        return True
    return bool(terminal_state)


def _fsync_parent_dir(path: Path) -> None:
    try:
        dir_fd = os.open(path.parent, getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def append_run_event(
    session_id: str,
    run_id: str,
    event_name: str,
    payload=None,
    *,
    session_dir: Path | None = None,
    seq: int | None = None,
    created_at: float | None = None,
) -> dict:
    """Append one durable run event and fsync it according to the journal policy."""
    path = _run_path(session_id, run_id, session_dir=session_dir)
    payload = payload if payload is not None else {}
    event_name = str(event_name or "").strip()
    if not event_name:
        raise ValueError("event_name is required")
    with _lock_for(path):
        assigned_seq = int(seq) if seq is not None else _next_seq(path)
        event, terminal_state = _append_event_file(
            path,
            session_id=session_id,
            run_id=run_id,
            event_name=event_name,
            payload=payload,
            assigned_seq=assigned_seq,
            created_at=created_at,
        )
    if terminal_state:
        _maybe_prune_after_terminal(path)
    return event


def _append_event_file(
    path: Path,
    *,
    session_id: str,
    run_id: str,
    event_name: str,
    payload,
    assigned_seq: int,
    created_at: float | None = None,
) -> tuple[dict, str | None]:
    """Write one journal event line; caller must hold the per-file lock."""
    terminal_state = _terminal_state_for_event(event_name, payload)
    event = {
        "version": 1,
        "event_id": f"{run_id}:{assigned_seq}",
        "seq": assigned_seq,
        "run_id": str(run_id),
        "session_id": str(session_id),
        "event": event_name,
        "type": event_name,
        "created_at": float(created_at if created_at is not None else time.time()),
        "terminal": bool(terminal_state),
        "terminal_state": terminal_state,
        "payload": payload,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    created_file = not path.exists()
    line = json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n"
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        if _should_fsync_event(terminal_state):
            os.fsync(fh.fileno())
    if created_file:
        _fsync_parent_dir(path)
    _drop_offset_index(path)
    return event, terminal_state


def _is_run_active(run_id: str, path: Path) -> bool:
    lock = _lock_for(path)
    if not lock.acquire(blocking=False):
        return True
    lock.release()
    try:
        from api import config as cfg

        with cfg.ACTIVE_RUNS_LOCK:
            active = set(cfg.ACTIVE_RUNS.keys())
        with cfg.STREAMS_LOCK:
            active.update(cfg.STREAMS.keys())
        if run_id in active:
            return True
    except Exception:
        pass
    return False


def _archive_journal_file(path: Path, root: Path) -> Path:
    archive_dir = root / RUN_JOURNAL_DIR_NAME / _ARCHIVE_DIR_NAME / path.parent.name
    archive_dir.mkdir(parents=True, exist_ok=True)
    dest = archive_dir / path.name
    if dest.exists():
        dest = archive_dir / f"{path.stem}.{int(time.time() * 1000)}{path.suffix}"
    os.replace(path, dest)
    _drop_offset_index(path)
    return dest


def prune_run_journals(
    session_id: str | None = None,
    *,
    session_dir: Path | None = None,
    now: float | None = None,
) -> dict:
    """Apply TTL / per-session run count / byte budgets to run journals.

    Only completed (terminal) journals are archived; journals with an active
    writer (held lock or registered in ACTIVE_RUNS/STREAMS) and non-terminal
    journals (needed for crash bookkeeping) are always retained. Archived
    files are moved to ``_run_journal/_archive/<session_id>/`` instead of
    being deleted so operators can still inspect them.
    """
    root = Path(session_dir) if session_dir is not None else _default_session_dir()
    config = run_journal_retention_config()
    now_ts = time.time() if now is None else float(now)
    report: dict = {
        "archived": [],
        "scanned": 0,
        "skipped_active": [],
        "skipped_non_terminal": [],
        "config": config,
    }
    journal_root = root / RUN_JOURNAL_DIR_NAME
    try:
        if session_id is not None:
            session_dirs = [journal_root / _validate_id(session_id, "session_id")]
        else:
            session_dirs = sorted(
                p
                for p in journal_root.iterdir()
                if p.is_dir() and p.name != _ARCHIVE_DIR_NAME
            ) if journal_root.exists() else []
    except OSError:
        return report

    for sdir in session_dirs:
        if not sdir.is_dir():
            continue
        files = sorted(p for p in sdir.glob("*.jsonl") if p.is_file())
        entries = []
        active_sizes = 0
        for path in files:
            report["scanned"] += 1
            if _is_run_active(path.stem, path):
                report["skipped_active"].append(f"{sdir.name}/{path.name}")
                try:
                    active_sizes += path.stat().st_size
                except OSError:
                    pass
                continue
            try:
                stat = path.stat()
                events, _malformed = _read_jsonl(path)
            except OSError:
                continue
            summary = _summary_from_events(sdir.name, path.stem, events)
            entry = {
                "path": path,
                "name": f"{sdir.name}/{path.name}",
                "mtime": stat.st_mtime,
                "size": stat.st_size,
                "terminal": bool(summary.get("terminal")),
            }
            if not entry["terminal"]:
                report["skipped_non_terminal"].append(entry["name"])
            entries.append(entry)

        terminal = []
        for entry in entries:
            # TTL applies only to completed journals.
            if (
                entry["terminal"]
                and config["ttl_seconds"] > 0
                and (now_ts - entry["mtime"]) > config["ttl_seconds"]
            ):
                _archive_journal_file(entry["path"], root)
                report["archived"].append(entry["name"])
            else:
                terminal.append(entry)

        terminal_candidates = sorted(
            (e for e in terminal if e["terminal"]),
            key=lambda e: e["mtime"],
            reverse=True,
        )
        non_terminal = [e for e in terminal if not e["terminal"]]
        total_bytes = (
            active_sizes
            + sum(e["size"] for e in non_terminal)
            + sum(e["size"] for e in terminal_candidates)
        )
        kept_terminal = []
        for entry in terminal_candidates:
            over_count = (
                config["max_runs_per_session"] > 0
                and len(kept_terminal) >= config["max_runs_per_session"]
            )
            over_bytes = (
                config["max_bytes_per_session"] > 0
                and total_bytes > config["max_bytes_per_session"]
                and len(kept_terminal) > 0
            )
            if over_count or over_bytes:
                _archive_journal_file(entry["path"], root)
                report["archived"].append(entry["name"])
                total_bytes -= entry["size"]
            else:
                kept_terminal.append(entry)
    return report


def _maybe_prune_after_terminal(path: Path) -> None:
    """Throttled opportunistic retention pass after a terminal event.

    Pruning scans and may rewrite/archive journals on disk, so it must not run
    synchronously on the streaming thread that just closed a run.  Dispatch a
    daemon worker after recording the throttle timestamp atomically.
    """
    try:
        root = path.parent.parent.parent
        key = str(root)
        now = time.monotonic()
        with _PRUNE_GUARD:
            last = _LAST_PRUNE_BY_ROOT.get(key)
            if last is not None and (now - last) < _PRUNE_INTERVAL_SECONDS:
                return
            _LAST_PRUNE_BY_ROOT[key] = now

        def _prune() -> None:
            try:
                prune_run_journals(None, session_dir=root)
            except Exception:
                pass

        threading.Thread(
            target=_prune,
            name="run-journal-prune",
            daemon=True,
        ).start()
    except Exception:
        pass


class RunJournalWriter:
    """Stateful writer for one WebUI stream/run."""

    def __init__(self, session_id: str, run_id: str, *, session_dir: Path | None = None):
        self.session_id = _validate_id(session_id, "session_id")
        self.run_id = _validate_id(run_id, "run_id")
        self.session_dir = Path(session_dir) if session_dir is not None else None
        self._path = _run_path(self.session_id, self.run_id, session_dir=self.session_dir)
        self._lock = _lock_for(self._path)
        with self._lock:
            self._next_seq = _next_seq(self._path)

    def append_sse_event(self, event_name: str, payload=None) -> dict:
        # Allocate the next seq atomically under the shared per-file lock by
        # re-reading the offset index instead of trusting a cached counter:
        # external writers (shutdown persistence, repairs) may append to the
        # same journal between two stream events.
        name = str(event_name or "").strip()
        if not name:
            raise ValueError("event_name is required")
        body = payload if payload is not None else {}
        with self._lock:
            seq = _next_seq(self._path)
            self._next_seq = seq + 1
            event, terminal_state = _append_event_file(
                self._path,
                session_id=self.session_id,
                run_id=self.run_id,
                event_name=name,
                payload=body,
                assigned_seq=seq,
            )
        if terminal_state:
            _maybe_prune_after_terminal(self._path)
        return event


def read_run_events(
    session_id: str,
    run_id: str,
    *,
    after_seq: int | None = None,
    session_dir: Path | None = None,
) -> dict:
    path = _run_path(session_id, run_id, session_dir=session_dir)
    if after_seq is None:
        events, malformed = _read_jsonl(path)
        return {
            "session_id": str(session_id),
            "run_id": str(run_id),
            "events": events,
            "malformed": malformed,
        }
    try:
        path.stat()
    except FileNotFoundError:
        return {
            "session_id": str(session_id),
            "run_id": str(run_id),
            "events": [],
            "malformed": [],
        }
    try:
        index = _build_or_update_offset_index(path)
    except Exception:
        events, malformed = _read_jsonl(path)
        cursor = int(after_seq)
        events = [event for event in events if int(event.get("seq") or 0) > cursor]
        return {
            "session_id": str(session_id),
            "run_id": str(run_id),
            "events": events,
            "malformed": malformed,
        }
    cursor = int(after_seq)
    start_offset = None
    for seq, offset in index["offsets"]:
        if seq > cursor:
            start_offset = offset
            break
    events: list[dict] = []
    malformed: list[dict] = []
    if start_offset is not None:
        try:
            with path.open("r", encoding="utf-8") as fh:
                fh.seek(start_offset)
                for line_no, raw in enumerate(fh, start=1):
                    if not raw.strip():
                        continue
                    try:
                        parsed = json.loads(raw)
                    except json.JSONDecodeError:
                        malformed.append({"line": line_no, "raw": raw.rstrip("\n")})
                        continue
                    if isinstance(parsed, dict):
                        if int(parsed.get("seq") or 0) > cursor:
                            events.append(parsed)
                    else:
                        malformed.append({"line": line_no, "raw": raw.rstrip("\n")})
        except OSError:
            pass
    return {
        "session_id": str(session_id),
        "run_id": str(run_id),
        "events": events,
        "malformed": malformed,
    }


def _summary_from_events(session_id: str, run_id: str, events: Iterable[dict]) -> dict:
    ordered = [event for event in events if isinstance(event, dict)]
    last = ordered[-1] if ordered else None
    terminal_events = [event for event in ordered if event.get("terminal")]
    terminal = next(
        (event for event in reversed(terminal_events) if event.get("event") != "stream_end"),
        terminal_events[-1] if terminal_events else None,
    )
    status = terminal.get("terminal_state") if terminal else ("running" if ordered else "unknown")
    return {
        "session_id": str(session_id),
        "run_id": str(run_id),
        "stream_id": str(run_id),
        "event_count": len(ordered),
        "last_seq": int((last or {}).get("seq") or 0),
        "last_event_id": (last or {}).get("event_id"),
        "terminal": bool(terminal),
        "terminal_state": status,
        "last_event": (last or {}).get("event"),
    }


def latest_run_summary(session_id: str, run_id: str, *, session_dir: Path | None = None) -> dict:
    journal = read_run_events(session_id, run_id, session_dir=session_dir)
    return _summary_from_events(session_id, run_id, journal.get("events") or [])


def find_run_summary(run_id: str, *, session_dir: Path | None = None) -> dict | None:
    rid = _validate_id(run_id, "run_id")
    root = Path(session_dir) if session_dir is not None else _default_session_dir()
    journal_root = root / RUN_JOURNAL_DIR_NAME
    for path in journal_root.glob(f"*/{rid}.jsonl"):
        session_id = path.parent.name
        events, _malformed = _read_jsonl(path)
        summary = _summary_from_events(session_id, rid, events)
        summary["path"] = str(path)
        return summary
    return None


def stale_interrupted_event(session_id: str, run_id: str, *, after_seq: int | None = None) -> dict | None:
    summary = latest_run_summary(session_id, run_id)
    if summary.get("terminal") or not summary.get("event_count"):
        return None
    seq = int(summary.get("last_seq") or 0) + 1
    if after_seq is not None and seq <= int(after_seq):
        return None
    payload = {
        "type": "interrupted",
        "message": "The live worker stopped before this run finished.",
        "hint": "The transcript was restored to the last journaled event. Start a new turn if you still need the task to continue.",
        "session_id": session_id,
        "stream_id": run_id,
        "journal_last_seq": summary.get("last_seq"),
    }
    return {
        "version": 1,
        "event_id": f"{run_id}:{seq}",
        "seq": seq,
        "run_id": run_id,
        "session_id": session_id,
        "event": "apperror",
        "type": "apperror",
        "created_at": time.time(),
        "terminal": True,
        "terminal_state": "lost-worker-bookkeeping",
        "payload": payload,
        "synthetic": True,
    }
