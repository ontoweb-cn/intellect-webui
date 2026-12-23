"""
Intellect WebUI memory-provider session lifecycle.

Batch-extraction memory providers (OpenViking, Holographic) only extract memories
when AIAgent.commit_memory_session() invokes provider on_session_end(). WebUI
sessions can be reopened and continued many times, so the lifecycle must guarantee:

1. Only completed, non-ephemeral turns are committable.
2. A commit finishing late must not erase work completed while it was in flight.
3. A failed commit preserves the uncommitted generation and owning agent handle.
4. Replacement/reopened agents cannot steal older dirty generations.
5. Overlapping commits are serialised via a per-session in-flight guard.

CLI-parity semantics — post-turn marking, boundary extraction/commit:

- Completed turn: Intellect core still mirrors the exchange through
  run_agent.py::_sync_external_memory_for_turn(), MemoryManager sync_all(), and
  provider sync_turn() WITHOUT triggering extraction.  WebUI then calls
  mark_turn_completed() after the saved/completed-turn boundary so later drains
  know the synced session has uncommitted work and which agent owns it.

- Session boundary: commit_session_memory() triggers
  AIAgent.commit_memory_session(), which calls provider on_session_end(),
  posting /api/v1/sessions/<sid>/commit and triggering extraction. This is
  called only at boundaries — /api/session/new with prev_session_id, explicit
  agent eviction, LRU cache eviction, and shutdown drain — matching the CLI's
  AIAgent.commit_memory_session()/shutdown_memory_provider() boundary.

The design uses a monotonic generation counter per session plus per-generation
agent ownership segments. mark_turn_completed() records which agent owns the new
generation. commit_session_memory() commits the earliest uncommitted segment and
compare-and-clears only that captured segment after success.
"""

from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_condition = threading.Condition(_lock)

_sessions: dict[str, dict] = {}


def _new_entry() -> dict:
    return {
        "generation": 0,
        "committed_generation": 0,
        "agent": None,
        "in_flight": False,
        "segments": [],
    }


def _reset_for_tests() -> None:
    with _condition:
        _sessions.clear()
        _condition.notify_all()


def register_agent(session_id: str, agent) -> None:
    """Register the current agent handle for future completed generations.

    Existing dirty generations keep their original segment owner. This prevents
    a rebuilt/reopened agent from overwriting the handle needed to retry older
    failed memory-provider work.
    """
    if not session_id:
        return
    with _condition:
        entry = _sessions.setdefault(session_id, _new_entry())
        entry["agent"] = agent
        _condition.notify_all()


def unregister_agent(session_id: str) -> None:
    """Clear the current future-generation agent handle.

    Dirty segment owners are intentionally preserved so failed work remains
    retryable even if the cache drops the current agent reference.
    """
    if not session_id:
        return
    with _condition:
        entry = _sessions.get(session_id)
        if entry is not None:
            entry["agent"] = None
        _condition.notify_all()


def mark_turn_completed(session_id: str, *, agent=None) -> int:
    if not session_id:
        return 0
    with _condition:
        entry = _sessions.setdefault(session_id, _new_entry())
        if agent is not None:
            entry["agent"] = agent
        owner = agent if agent is not None else entry.get("agent")
        entry["generation"] += 1
        generation = entry["generation"]
        segments = entry["segments"]
        if segments and not entry["in_flight"] and segments[-1].get("agent") is owner:
            segments[-1]["end"] = generation
        else:
            segments.append({"start": generation, "end": generation, "agent": owner})
        _condition.notify_all()
        return generation


def has_uncommitted_work(session_id: str) -> bool:
    if not session_id:
        return False
    with _lock:
        entry = _sessions.get(session_id)
        if entry is None:
            return False
        return entry["generation"] > entry["committed_generation"]


def _first_uncommitted_segment(entry: dict) -> dict | None:
    committed = entry["committed_generation"]
    for segment in entry["segments"]:
        if segment["end"] > committed:
            return segment
    return None


def commit_session_memory(session_id: str, agent=None, *, wait: bool = False, timeout: float | None = None) -> bool:
    if not session_id:
        return False
    deadline = time.monotonic() + timeout if timeout is not None else None
    with _condition:
        entry = _sessions.get(session_id)
        if entry is None:
            return False
        while entry["in_flight"]:
            if not wait:
                return False
            if deadline is None:
                _condition.wait()
            else:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                _condition.wait(remaining)
            entry = _sessions.get(session_id)
            if entry is None:
                return False
        if entry["generation"] <= entry["committed_generation"]:
            return False
        segment = _first_uncommitted_segment(entry)
        if segment is None:
            return False
        effective_agent = segment.get("agent")
        if effective_agent is None:
            effective_agent = agent if agent is not None else entry.get("agent")
            if effective_agent is not None:
                segment["agent"] = effective_agent
        if effective_agent is None:
            # ── Remote mode commit ──────────────────────────────────
            # In remote mode there is no in-process AIAgent.  Use the
            # HTTP client to trigger memory extraction on the Gateway.
            try:
                from api.config import is_remote_mode as _is_remote
            except ImportError:
                _is_remote = lambda: False  # noqa: E731

            if not _is_remote():
                return False

        # Capture generation under the lock before releasing it for
        # the I/O round-trip (mirrors the local-agent path where
        # commit_memory_session() runs outside the lock).
        captured_generation = segment["end"]
        entry["in_flight"] = True

    # ── Lock released — perform I/O ─────────────────────────────────

    if effective_agent is None:
        # Remote mode: HTTP call to Gateway
        _remote_ok = False
        try:
            from api.config import build_remote_client
            _rc = build_remote_client()
            if _rc is None:
                logger.warning(
                    "Remote commit_session_memory skipped for %s: "
                    "INTELLECT_REMOTE_AGENT_URL not configured",
                    session_id,
                )
            else:
                try:
                    # W-5 batch 3 (K-1): 携带 WebUI 持有的会话历史——gateway
                    # 合约要求 commit 携带 messages（≥2，user+assistant with
                    # content）；远端形态网关不持久化 user 消息，DB 回退不可用。
                    commit_msgs = _load_commit_messages(session_id)
                    if commit_msgs is None:
                        logger.info(
                            "Remote commit skipped for %s: no usable user/assistant "
                            "messages in sidecar transcript (nothing to extract)",
                            session_id,
                        )
                        return False
                    _rc.session_commit(session_id, messages=commit_msgs)
                    _remote_ok = True
                finally:
                    _rc.close()
        except Exception:
            logger.exception(
                "Remote commit_session_memory failed for %s",
                session_id,
            )
        _advance_committed_generation(session_id, captured_generation, _remote_ok)
        return _remote_ok

    # ── Local agent path (original) ────────────────────────────────

    try:
        effective_agent.commit_memory_session()
    except Exception:
        logger.exception("commit_memory_session() failed for session %s", session_id)
        with _condition:
            re_entry = _sessions.get(session_id)
            if re_entry is not None:
                re_entry["in_flight"] = False
            _condition.notify_all()
        return False

    _advance_committed_generation(session_id, captured_generation, True)
    return True


def _advance_committed_generation(session_id: str, generation: int, success: bool) -> None:
    """Update ``committed_generation`` and prune completed segments under lock.

    Called after a memory commit attempt (local or remote).  When *success*
    is ``True`` the generation counter is advanced; otherwise only
    ``in_flight`` is cleared so the segment remains retryable.
    """
    with _condition:
        re_entry = _sessions.get(session_id)
        if re_entry is not None:
            re_entry["in_flight"] = False
            if success and generation > re_entry["committed_generation"]:
                re_entry["committed_generation"] = generation
            committed = re_entry["committed_generation"]
            segs = re_entry["segments"]
            while segs and segs[0]["end"] <= committed:
                segs.pop(0)
            if segs and segs[0]["start"] <= committed:
                segs[0]["start"] = committed + 1
        _condition.notify_all()


def drain_all_on_shutdown() -> None:
    while True:
        with _lock:
            snapshot = [sid for sid, entry in _sessions.items() if entry["generation"] > entry["committed_generation"]]
        if not snapshot:
            return

        made_progress = False
        for sid in snapshot:
            if commit_session_memory(sid, wait=True):
                made_progress = True
        if not made_progress:
            logger.debug("drain_all_on_shutdown: stopped with uncommitted sessions: %s", sorted(snapshot))
            return


def _load_commit_messages(session_id: str) -> list[dict] | None:
    """从 WebUI sidecar 会话提取 commit 所需消息（user+assistant，含内容）。

    返回 None 表示无可提交内容（全部跳过或无 user+assistant 对）。
    """
    try:
        from api.models import get_session

        session = get_session(session_id)
        msgs = list(getattr(session, "messages", None) or [])
    except Exception:
        logger.debug("commit message load failed for %s", session_id, exc_info=True)
        return None
    commit_msgs = [
        {"role": str(m.get("role") or ""), "content": str(m.get("content") or "")}
        for m in msgs
        if isinstance(m, dict)
        and str(m.get("role") or "") in ("user", "assistant")
        and str(m.get("content") or "").strip()
    ]
    has_user = any(m["role"] == "user" for m in commit_msgs)
    has_assistant = any(m["role"] == "assistant" for m in commit_msgs)
    if not commit_msgs or not (has_user and has_assistant):
        return None
    return commit_msgs
