"""OPS-1: run admission fence and bounded graceful shutdown.

On SIGTERM/SIGINT the process:

1. closes run admission immediately (``begin_draining``) so new
   ``/api/chat/start``, goal continuation, cron and background runs are
   rejected with ``503 shutting_down``;
2. waits up to ``INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS`` (default 90s,
   clamped to 0..3600) for in-flight WebUI runs (``ACTIVE_RUNS`` / ``STREAMS``)
   to finish;
3. persists any remaining runs as interrupted (session marker + journal
   terminal event) before the process exits, so a restart never leaves a
   hanging ``active_stream_id``;
4. signal handlers are idempotent — a repeated signal does not re-run the
   shutdown flow.

Only WebUI-owned in-memory runs are counted; remote gateway runs are owned by
the gateway and are not drained here.
"""

from __future__ import annotations

import logging
import os
import signal
import threading
import time
from typing import Any, Callable

logger = logging.getLogger(__name__)

_DRAIN_ENV = "INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS"
_DEFAULT_DRAIN_SECONDS = 90.0
_MAX_DRAIN_SECONDS = 3600.0

_LOCK = threading.Lock()
_DRAINING = False
_SIGNAL_HANDLERS_INSTALLED = False
_SIGNAL_FIRED = False
_DRAIN_REPORT: dict[str, Any] | None = None


def is_draining() -> bool:
    with _LOCK:
        return _DRAINING


def begin_draining(reason: str = "") -> None:
    global _DRAINING
    with _LOCK:
        already = _DRAINING
        _DRAINING = True
    if not already:
        logger.info("Run admission closed (draining)%s", f": {reason}" if reason else "")


def reset_draining(reason: str = "") -> None:
    """Re-open run admission after an aborted drain (e.g. failed force update)."""
    global _DRAINING
    with _LOCK:
        was_draining = _DRAINING
        _DRAINING = False
    if was_draining:
        logger.warning(
            "Run admission re-opened after aborted drain%s",
            f": {reason}" if reason else "",
        )


def reset_draining_for_tests() -> None:
    """Test helper: reset the process-wide fence and drain report."""
    global _DRAINING, _SIGNAL_HANDLERS_INSTALLED, _SIGNAL_FIRED, _DRAIN_REPORT
    with _LOCK:
        _DRAINING = False
        _SIGNAL_HANDLERS_INSTALLED = False
        _SIGNAL_FIRED = False
        _DRAIN_REPORT = None


def admission_rejection() -> dict[str, Any] | None:
    """Return the 503 payload while draining, else ``None``."""
    if not is_draining():
        return None
    return {
        "error": "Server is shutting down; new runs are not accepted",
        "code": "shutting_down",
    }


def get_drain_timeout_seconds() -> float:
    raw = os.environ.get(_DRAIN_ENV, "").strip()
    try:
        value = float(raw) if raw else _DEFAULT_DRAIN_SECONDS
    except (TypeError, ValueError):
        value = _DEFAULT_DRAIN_SECONDS
    return max(0.0, min(value, _MAX_DRAIN_SECONDS))


def _active_run_ids() -> list[str]:
    from api import config as cfg

    ids: set[str] = set()
    try:
        with cfg.STREAMS_LOCK:
            ids.update(str(k) for k in cfg.STREAMS.keys())
    except Exception:
        logger.debug("Failed to read STREAMS during drain", exc_info=True)
    try:
        with cfg.ACTIVE_RUNS_LOCK:
            ids.update(str(k) for k in cfg.ACTIVE_RUNS.keys())
    except Exception:
        logger.debug("Failed to read ACTIVE_RUNS during drain", exc_info=True)
    return sorted(ids)


def _persist_interrupted_runs(stream_ids: list[str]) -> list[str]:
    """Persist remaining WebUI runs as interrupted (session + journal)."""
    if not stream_ids:
        return []
    remaining = set(stream_ids)
    interrupted: list[str] = []
    try:
        from api import config as cfg
        from api.models import (
            _append_journaled_partial_output,
            _apply_core_sync_or_error_marker,
            _get_profile_home,
            _interrupted_recovery_marker,
            all_sessions,
            get_session,
        )
    except Exception:
        logger.warning("Shutdown persistence unavailable: models import failed", exc_info=True)
        return interrupted

    try:
        # Include hidden sessions (cron / pre-compression snapshots) so their
        # active_stream_id is cleared too; sidebar listing filters them out.
        try:
            rows = list(all_sessions(include_hidden=True) or [])
        except TypeError:
            # Backwards-compatible with monkeypatched/fake all_sessions().
            rows = list(all_sessions() or [])
    except Exception:
        logger.warning("Shutdown persistence: all_sessions failed", exc_info=True)
        rows = []

    seen_sessions: set[str] = set()
    targets: list[tuple[str, str]] = []

    def _persist_one(sid: str, sid_stream: str) -> None:
        try:
            session = get_session(sid)
        except Exception:
            logger.debug("Shutdown persistence: session %s unavailable", sid, exc_info=True)
            return
        if session is None:
            return
        lock = cfg._get_session_agent_lock(sid)
        with lock:
            if str(getattr(session, "active_stream_id", "") or "") not in remaining:
                return
            try:
                # Append a terminal journal event first so a journal-derived
                # replay cannot treat the run as still active.
                try:
                    from api.run_journal import append_run_event, latest_run_summary

                    summary = latest_run_summary(sid, sid_stream)
                    if summary.get("event_count") and not summary.get("terminal"):
                        append_run_event(
                            sid,
                            sid_stream,
                            "apperror",
                            {
                                "type": "interrupted",
                                "message": "The WebUI server shut down before this run finished.",
                                "session_id": sid,
                                "stream_id": sid_stream,
                            },
                        )
                except Exception:
                    logger.debug(
                        "Shutdown persistence: journal event failed for %s", sid, exc_info=True
                    )

                repaired = False
                if getattr(session, "pending_user_message", None):
                    try:
                        profile_home = _get_profile_home(getattr(session, "profile", None))
                        core_path = profile_home / "sessions" / f"session_{sid}.json"
                        repaired = _apply_core_sync_or_error_marker(
                            session,
                            core_path,
                            stream_id_for_recheck=sid_stream,
                            require_stream_dead=False,
                            touch_updated_at=True,
                        )
                    except Exception:
                        logger.debug(
                            "Shutdown persistence: pending repair failed for %s", sid, exc_info=True
                        )
                        repaired = False
                if not repaired:
                    recovered = False
                    try:
                        recovered = bool(_append_journaled_partial_output(session, sid_stream))
                    except Exception:
                        recovered = False
                    session.messages = getattr(session, "messages", None) or []
                    session.messages.append(
                        _interrupted_recovery_marker(
                            recovered_output=recovered,
                            stream_id=sid_stream,
                            pending_started_at=getattr(session, "pending_started_at", None),
                        )
                    )
                    session.active_stream_id = None
                    if hasattr(session, "pending_user_message"):
                        session.pending_user_message = None
                    if hasattr(session, "pending_attachments"):
                        session.pending_attachments = []
                    if hasattr(session, "pending_started_at"):
                        session.pending_started_at = None
                    session.save()
                    repaired = True
                if repaired:
                    interrupted.append(sid)
                try:
                    cfg.PENDING_GOAL_CONTINUATION.discard(sid)
                except Exception:
                    pass
            except Exception:
                logger.warning(
                    "Shutdown persistence failed for session %s", sid, exc_info=True
                )

    for row in rows:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("session_id") or "")
        sid_stream = str(row.get("active_stream_id") or "")
        if not sid or sid in seen_sessions or sid_stream not in remaining:
            continue
        seen_sessions.add(sid)
        targets.append((sid, sid_stream))

    # Also resolve session ids from ACTIVE_RUNS metadata for runs whose session
    # was not returned by all_sessions (e.g. index lag or hidden rows).
    try:
        with cfg.ACTIVE_RUNS_LOCK:
            active_meta = {
                str(k): dict(v or {})
                for k, v in cfg.ACTIVE_RUNS.items()
                if str(k) in remaining
            }
    except Exception:
        active_meta = {}
    for sid_stream, meta in active_meta.items():
        sid = str(meta.get("session_id") or "")
        if sid and sid not in seen_sessions:
            seen_sessions.add(sid)
            targets.append((sid, sid_stream))

    for sid, sid_stream in targets:
        _persist_one(sid, sid_stream)
    return interrupted


def _request_remaining_cancellation(stream_ids: list[str]) -> None:
    """Best-effort cancel/interrupt for runs still alive after the drain deadline."""
    if not stream_ids:
        return
    try:
        from api import config as cfg

        with cfg.STREAMS_LOCK:
            for sid in stream_ids:
                flag = cfg.CANCEL_FLAGS.get(sid)
                if flag is not None:
                    try:
                        flag.set()
                    except Exception:
                        pass
                agent = cfg.AGENT_INSTANCES.get(sid)
                if agent is not None:
                    try:
                        if hasattr(agent, "interrupt"):
                            agent.interrupt("Server draining")
                        elif hasattr(agent, "cancel"):
                            agent.cancel(sid, "Server draining")
                    except Exception:
                        logger.debug(
                            "Failed to interrupt agent for %s during drain", sid, exc_info=True
                        )
    except Exception:
        logger.debug("Failed to cancel remaining runs during drain", exc_info=True)


def drain_active_runs(timeout: float | None = None, poll_interval: float = 0.2) -> dict[str, Any]:
    """Wait (bounded) for active WebUI runs, then persist leftovers as interrupted."""
    global _DRAIN_REPORT
    drain_timeout = get_drain_timeout_seconds() if timeout is None else max(
        0.0, min(float(timeout), _MAX_DRAIN_SECONDS)
    )
    started = time.monotonic()
    deadline = started + drain_timeout
    while True:
        remaining = _active_run_ids()
        if not remaining:
            break
        now = time.monotonic()
        if now >= deadline:
            break
        time.sleep(min(max(0.01, poll_interval), max(0.0, deadline - now)))
    remaining = _active_run_ids()
    if remaining:
        # Stop live writer threads before mutating sessions/journals, then give
        # them a short bounded grace to unwind so terminal events don't race.
        _request_remaining_cancellation(remaining)
        grace_deadline = time.monotonic() + min(1.0, max(0.05, poll_interval * 10))
        while remaining and time.monotonic() < grace_deadline:
            time.sleep(min(max(0.01, poll_interval), max(0.0, grace_deadline - time.monotonic())))
            remaining = [sid for sid in _active_run_ids() if sid in set(remaining)]
    interrupted = _persist_interrupted_runs(remaining) if remaining else []
    report = {
        "timed_out": bool(remaining),
        "drain_timeout_seconds": drain_timeout,
        "waited_seconds": round(time.monotonic() - started, 3),
        "remaining_stream_ids": remaining,
        "interrupted_sessions": interrupted,
    }
    with _LOCK:
        _DRAIN_REPORT = dict(report)
    if remaining:
        logger.warning(
            "Shutdown drain timed out after %.1fs with %d active run(s); persisted %d interrupted session(s)",
            drain_timeout,
            len(remaining),
            len(interrupted),
        )
    return report


def last_drain_report() -> dict[str, Any] | None:
    with _LOCK:
        return dict(_DRAIN_REPORT) if _DRAIN_REPORT else None


def install_signal_handlers(on_shutdown: Callable[[], None] | None = None) -> bool:
    """Install idempotent SIGTERM/SIGINT handlers (returns True if installed now)."""
    global _SIGNAL_HANDLERS_INSTALLED
    with _LOCK:
        if _SIGNAL_HANDLERS_INSTALLED:
            return False
        _SIGNAL_HANDLERS_INSTALLED = True

    def _handler(signum, _frame):
        global _SIGNAL_FIRED
        begin_draining(f"signal {signum}")
        with _LOCK:
            if _SIGNAL_FIRED:
                return
            _SIGNAL_FIRED = True
        logger.info("Received signal %s; closing admission and draining active runs", signum)
        if on_shutdown is not None:
            try:
                threading.Thread(
                    target=on_shutdown, name="webui-shutdown-signal", daemon=True
                ).start()
            except Exception:
                logger.debug("Failed to dispatch shutdown callback", exc_info=True)

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):  # non-main thread / unsupported platform
            logger.debug("Could not install handler for signal %s", sig, exc_info=True)
    return True
