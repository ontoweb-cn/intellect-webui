"""CHAT-1: bounded in-process idempotency for ``POST /api/chat/start``.

Contract (aligned with the Intellect Team gateway ``Idempotency-Key`` semantics):

* Scope = ``(principal, effective_profile, session_id, idempotency_key)``.
  ``principal`` resolves from the authenticated request (member id when members
  are enabled, otherwise ``local``); clients cannot choose it.
* Fingerprint = ``sha256:<hex>`` over canonical JSON of a **whitelist** of
  request fields that affect execution (never headers such as
  ``X-Request-Id`` or trace ids).
* Same scope + same key + same fingerprint:
  - completed -> replay the original minimal admission response with
    ``replayed_from_idempotency_key: true`` (no second turn / stream);
  - in flight -> bounded wait (default 10s, configurable, clamped), then
    replay; on expiry -> ``409 idempotency_in_flight`` with ``Retry-After``.
* Same scope + same key + different fingerprint -> ``409 idempotency_conflict``.
* Capacity is bounded (default 1024, TTL 15 min). Completed entries may be
  expired/evicted; in-flight entries are never silently evicted.
* Only successful admissions (2xx with a ``stream_id``) are recorded; failures
  and business rejections are not cached, so retries can proceed.

Deployment note: this store is process-local. Cross-replica deduplication for
K8s multi-replica / multi-worker deployments requires a shared store (e.g.
Redis/PG with a UNIQUE(principal, profile, session_id, key) claim row); see the
Hermes improvement plan §CHAT-1.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

_IDEM_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_MAX_FINGERPRINT_BYTES = 1024 * 1024  # 1 MiB canonical payload ceiling

# Only these fields influence execution; headers/trace ids are ignored.
_WHITELIST_FIELDS = (
    "session_id",
    "message",
    "profile",
    "model",
    "model_provider",
    "reasoning_effort",
    "workspace",
    "attachments",
    "knowledge_base_ids",
    "rag_scope",
    "toolsets",
)

# Semantic sets: order-insensitive for fingerprinting.
_SET_FIELDS = ("knowledge_base_ids", "toolsets")

_RESPONSE_WHITELIST = (
    "stream_id",
    "session_id",
    "pending_started_at",
    "title",
    "effective_model",
    "effective_model_provider",
)


class IdempotencyError(Exception):
    """Client-facing idempotency rejection (message/code/status/retry_after)."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        status: int = 409,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.retry_after = retry_after


@dataclass
class IdempotencyClaim:
    """Exclusive in-flight claim returned to the request that will execute."""

    scope: tuple[str, str, str, str]
    key: str
    fingerprint: str
    token: str = field(default_factory=lambda: uuid.uuid4().hex)


@dataclass
class IdempotencyReplay:
    """Completed response to replay for a duplicate request."""

    response: dict[str, Any]


def _sanitize_response(response: dict[str, Any]) -> dict[str, Any]:
    """Keep only minimal admission metadata (no bodies, tokens or errors)."""
    return {
        k: response[k]
        for k in _RESPONSE_WHITELIST
        if k in response and response[k] is not None
    }


def _normalize_for_fingerprint(payload: dict[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for key in _WHITELIST_FIELDS:
        if key not in payload:
            continue
        value = payload[key]
        if value is None:
            continue
        if key in _SET_FIELDS and isinstance(value, (list, tuple, set)):
            items = [str(v) for v in value if v is not None and str(v) != ""]
            normalized[key] = sorted(set(items))
        else:
            normalized[key] = value
    return normalized


def build_chat_start_fingerprint(payload: dict[str, Any]) -> str:
    """Compute ``sha256:<hex>`` over the canonical whitelist JSON payload."""
    normalized = _normalize_for_fingerprint(payload)
    canonical = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    if len(canonical) > _MAX_FINGERPRINT_BYTES:
        raise IdempotencyError(
            "Request payload too large for idempotency fingerprint",
            code="idempotency_payload_too_large",
            status=400,
        )
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


class ChatStartIdempotencyStore:
    """Thread-safe bounded LRU idempotency store with bounded in-flight waits."""

    def __init__(
        self,
        *,
        max_entries: int = 1024,
        ttl_seconds: float = 900.0,
        wait_seconds: float = 10.0,
        max_waiters_per_key: int = 32,
        max_total_waiters: int = 256,
        inflight_ttl_seconds: float = 1800.0,
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(0.01, float(ttl_seconds))
        self.wait_seconds = max(0.0, min(float(wait_seconds), 30.0))
        self.max_waiters_per_key = max(1, int(max_waiters_per_key))
        self.max_total_waiters = max(1, int(max_total_waiters))
        self.inflight_ttl_seconds = max(0.01, float(inflight_ttl_seconds))
        self._cond = threading.Condition()
        self._entries: OrderedDict[tuple[str, str, str, str], dict[str, Any]] = OrderedDict()
        self._total_waiters = 0

    @staticmethod
    def validate_key(key: str) -> str:
        value = "" if key is None else str(key)
        if not _IDEM_KEY_RE.fullmatch(value):
            raise IdempotencyError(
                "Invalid Idempotency-Key (expected 1-128 chars of [A-Za-z0-9_.:-])",
                code="idempotency_key_invalid",
                status=400,
            )
        return value

    def _purge_locked(self, now: float) -> None:
        expired_done = []
        expired_inflight = []
        for scope, entry in self._entries.items():
            if entry["state"] == "done" and entry["expires_at"] <= now:
                expired_done.append(scope)
            elif (
                entry["state"] == "in_flight"
                and float(entry.get("inflight_expires_at", float("inf"))) <= now
            ):
                expired_inflight.append(scope)
        for scope in expired_done:
            self._entries.pop(scope, None)
        if expired_inflight:
            for scope in expired_inflight:
                entry = self._entries.pop(scope, None)
                if entry is not None:
                    # Wake any waiters immediately instead of letting them sleep
                    # until their own deadline against a leaked claim.
                    entry["state"] = "aborted"
            self._cond.notify_all()

    def begin(
        self,
        principal: str,
        profile: str,
        session_id: str,
        key: str,
        fingerprint: str,
    ) -> IdempotencyClaim | IdempotencyReplay:
        key = self.validate_key(key)
        scope = (str(principal), str(profile), str(session_id), key)
        with self._cond:
            now = time.monotonic()
            self._purge_locked(now)
            entry = self._entries.get(scope)
            if entry is not None:
                if not hmac.compare_digest(entry["fingerprint"], fingerprint):
                    raise IdempotencyError(
                        "Idempotency-Key was reused with different request content",
                        code="idempotency_conflict",
                        status=409,
                    )
                if entry["state"] == "done":
                    self._entries.move_to_end(scope)
                    return IdempotencyReplay(dict(entry["response"]))
                return self._wait_for_completion_locked(scope, entry, fingerprint)

            if len(self._entries) >= self.max_entries:
                # Evict only completed entries; never silently drop in-flight.
                for candidate in list(self._entries):
                    if self._entries[candidate]["state"] == "done":
                        self._entries.pop(candidate, None)
                        if len(self._entries) < self.max_entries:
                            break
                if len(self._entries) >= self.max_entries:
                    raise IdempotencyError(
                        "Idempotency store capacity reached; retry shortly",
                        code="idempotency_store_full",
                        status=429,
                        retry_after=1,
                    )

            claim = IdempotencyClaim(scope=scope, key=key, fingerprint=fingerprint)
            self._entries[scope] = {
                "fingerprint": fingerprint,
                "state": "in_flight",
                "response": None,
                "expires_at": now + self.ttl_seconds,
                "inflight_expires_at": now + self.inflight_ttl_seconds,
                "token": claim.token,
                "waiters": 0,
            }
            return claim

    def _wait_for_completion_locked(
        self,
        scope: tuple[str, str, str, str],
        entry: dict[str, Any],
        fingerprint: str,
    ) -> IdempotencyReplay:
        if (
            self._total_waiters >= self.max_total_waiters
            or entry["waiters"] >= self.max_waiters_per_key
        ):
            raise IdempotencyError(
                "Idempotency key is already in flight",
                code="idempotency_in_flight",
                status=409,
                retry_after=1,
            )
        entry["waiters"] += 1
        self._total_waiters += 1
        deadline = time.monotonic() + self.wait_seconds
        try:
            while (
                entry["state"] == "in_flight"
                and self._entries.get(scope) is entry
            ):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise IdempotencyError(
                        "Idempotency key is already in flight",
                        code="idempotency_in_flight",
                        status=409,
                        retry_after=1,
                    )
                self._cond.wait(remaining)
        finally:
            entry["waiters"] -= 1
            self._total_waiters -= 1

        if self._entries.get(scope) is not entry:
            raise IdempotencyError(
                "Idempotency key is already in flight",
                code="idempotency_in_flight",
                status=409,
                retry_after=1,
            )
        if not hmac.compare_digest(entry["fingerprint"], fingerprint):
            raise IdempotencyError(
                "Idempotency-Key was reused with different request content",
                code="idempotency_conflict",
                status=409,
            )
        if entry["state"] != "done" or entry["response"] is None:
            raise IdempotencyError(
                "Idempotency key is already in flight",
                code="idempotency_in_flight",
                status=409,
                retry_after=1,
            )
        self._entries.move_to_end(scope)
        return IdempotencyReplay(dict(entry["response"]))

    def complete(self, claim: IdempotencyClaim, response: dict[str, Any]) -> None:
        with self._cond:
            entry = self._entries.get(claim.scope)
            if (
                entry is None
                or entry["token"] != claim.token
                or entry["state"] != "in_flight"
            ):
                return
            entry["state"] = "done"
            entry["response"] = _sanitize_response(response)
            entry["expires_at"] = time.monotonic() + self.ttl_seconds
            self._cond.notify_all()

    def abort(self, claim: IdempotencyClaim) -> None:
        with self._cond:
            entry = self._entries.get(claim.scope)
            if (
                entry is None
                or entry["token"] != claim.token
                or entry["state"] != "in_flight"
            ):
                return
            # Mark aborted before notifying so waiters exit promptly and observe
            # the in-flight rejection instead of sleeping to their deadline.
            entry["state"] = "aborted"
            self._entries.pop(claim.scope, None)
            self._cond.notify_all()

    def __len__(self) -> int:
        with self._cond:
            return len(self._entries)


_STORE_SINGLETON: ChatStartIdempotencyStore | None = None
_STORE_LOCK = threading.Lock()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def get_chat_idempotency_store() -> ChatStartIdempotencyStore:
    """Return the process-wide store, configured from environment once."""
    global _STORE_SINGLETON
    if _STORE_SINGLETON is None:
        with _STORE_LOCK:
            if _STORE_SINGLETON is None:
                _STORE_SINGLETON = ChatStartIdempotencyStore(
                    max_entries=_env_int("INTELLECT_WEBUI_IDEMPOTENCY_MAX_ENTRIES", 1024),
                    ttl_seconds=_env_float("INTELLECT_WEBUI_IDEMPOTENCY_TTL_SECONDS", 900.0),
                    wait_seconds=_env_float("INTELLECT_WEBUI_IDEMPOTENCY_WAIT_SECONDS", 10.0),
                    max_waiters_per_key=_env_int(
                        "INTELLECT_WEBUI_IDEMPOTENCY_MAX_WAITERS_PER_KEY", 32
                    ),
                    max_total_waiters=_env_int(
                        "INTELLECT_WEBUI_IDEMPOTENCY_MAX_TOTAL_WAITERS", 256
                    ),
                    inflight_ttl_seconds=_env_float(
                        "INTELLECT_WEBUI_IDEMPOTENCY_INFLIGHT_TTL_SECONDS", 1800.0
                    ),
                )
    return _STORE_SINGLETON
