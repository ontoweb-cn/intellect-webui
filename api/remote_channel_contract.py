"""OPS-2: remote channel lifecycle contract helpers (WebUI side).

Scope owned by WebUI:
* explicit channel states (``open → streaming → cancelled|done|failed`` with
  idempotent terminal transitions);
* cancellation reconciliation: a cancel request is recorded once and later
  duplicate/delayed terminal events cannot resurrect the channel;
* stagnation watchdog predicate that does not mis-kill slow inference or long
  tool calls (progress/tool-activity events reset the clock; threshold is
  opt-in via ``INTELLECT_WEBUI_REMOTE_STAGNATION_SECONDS``, 0 = disabled);
* minimal wakeup payload (ids only — never credentials/tokens/prompt text).

Gateway-side channel lifecycle/auth contract is tracked in
docs/plans/2026-12-17-followup-status.md (cross-repo).
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

TERMINAL_STATES = frozenset({"cancelled", "done", "failed"})
_ALLOWED_TRANSITIONS = {
    "open": {"streaming", "cancelled", "done", "failed"},
    "streaming": {"cancelled", "done", "failed"},
    "cancelled": set(),
    "done": set(),
    "failed": set(),
}


def get_stagnation_threshold_seconds() -> float:
    raw = os.environ.get("INTELLECT_WEBUI_REMOTE_STAGNATION_SECONDS", "").strip()
    try:
        value = float(raw) if raw else 0.0
    except (TypeError, ValueError):
        value = 0.0
    return max(0.0, min(value, 24 * 3600.0))


def is_channel_stagnant(
    last_activity_ts: float,
    now_ts: float | None = None,
    *,
    state: str = "streaming",
    tool_in_progress: bool = False,
    tool_grace_seconds: float = 0.0,
    threshold_seconds: float | None = None,
) -> bool:
    """Return True only when an active channel shows no progress past threshold.

    Disabled by default (threshold <= 0) to avoid killing slow inference.
    While a tool call is in progress, the threshold is extended by
    ``tool_grace_seconds``; callers must pass ``last_activity_ts`` refreshed on
    every SSE event / heartbeat.
    """
    threshold = (
        get_stagnation_threshold_seconds()
        if threshold_seconds is None
        else max(0.0, float(threshold_seconds))
    )
    if threshold <= 0.0 or state in TERMINAL_STATES or state == "open":
        return False
    now = time.time() if now_ts is None else float(now_ts)
    allowed = threshold + (max(0.0, float(tool_grace_seconds)) if tool_in_progress else 0.0)
    return (now - float(last_activity_ts or 0.0)) > allowed


class RemoteChannelRegistry:
    """In-memory lifecycle tracker for remote channels (single WebUI process)."""

    def __init__(self, *, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._channels: dict[str, dict[str, Any]] = {}

    def open(self, channel_id: str, *, session_id: str = "", stream_id: str = "") -> dict:
        cid = str(channel_id or "").strip()
        if not cid:
            raise ValueError("channel_id is required")
        now = self._clock()
        with self._lock:
            existing = self._channels.get(cid)
            if existing is not None:
                return dict(existing)
            record = {
                "channel_id": cid,
                "session_id": str(session_id or ""),
                "stream_id": str(stream_id or channel_id),
                "state": "open",
                "created_at": now,
                "last_activity_at": now,
                "cancel_requested_at": None,
                "terminal_reason": None,
            }
            self._channels[cid] = record
            return dict(record)

    def touch(self, channel_id: str, *, state: str | None = None) -> dict | None:
        with self._lock:
            record = self._channels.get(str(channel_id))
            if record is None:
                return None
            if record["state"] in TERMINAL_STATES:
                return dict(record)
            if state and state in _ALLOWED_TRANSITIONS.get(record["state"], set()):
                record["state"] = state
            record["last_activity_at"] = self._clock()
            return dict(record)

    def cancel(self, channel_id: str, *, reason: str = "user_cancel") -> dict | None:
        with self._lock:
            record = self._channels.get(str(channel_id))
            if record is None:
                return None
            if record["state"] in TERMINAL_STATES:
                return dict(record)  # idempotent
            record["state"] = "cancelled"
            record["cancel_requested_at"] = self._clock()
            record["terminal_reason"] = str(reason or "user_cancel")[:120]
            return dict(record)

    def finish(self, channel_id: str, *, outcome: str) -> dict | None:
        outcome = str(outcome or "").strip().lower()
        if outcome not in TERMINAL_STATES:
            raise ValueError(f"invalid terminal outcome: {outcome}")
        with self._lock:
            record = self._channels.get(str(channel_id))
            if record is None:
                return None
            if record["state"] in TERMINAL_STATES:
                # Late/delayed terminal events never override an earlier
                # cancel/done/failed transition (cancellation reconciliation).
                return dict(record)
            record["state"] = outcome
            record["terminal_reason"] = outcome
            record["last_activity_at"] = self._clock()
            return dict(record)

    def get(self, channel_id: str) -> dict | None:
        with self._lock:
            record = self._channels.get(str(channel_id))
            return dict(record) if record else None

    def stagnant_channels(self, *, tool_grace_seconds: float = 0.0) -> list[str]:
        now = self._clock()
        with self._lock:
            return [
                cid
                for cid, record in self._channels.items()
                if is_channel_stagnant(
                    record["last_activity_at"],
                    now,
                    state=record["state"],
                    tool_grace_seconds=tool_grace_seconds,
                )
            ]


def minimal_wakeup_payload(session_id: str, stream_id: str, *, reason: str = "result") -> dict:
    """Build the smallest wakeup payload (no tokens/credentials/prompt text)."""
    return {
        "session_id": str(session_id or "")[:128],
        "stream_id": str(stream_id or "")[:128],
        "reason": str(reason or "")[:32],
    }
