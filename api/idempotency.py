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

Deployment note (R6-06): the in-memory store is process-local. For K8s
multi-replica / multi-worker deployments the store switches to a shared Redis
backend (``INTELLECT_WEBUI_IDEMPOTENCY_BACKEND=redis`` or automatically when
``events.backend=redis``), keyed by a digest of
``(principal, profile, session_id, key)``.  The shared backend keeps the same
claim/replay/conflict/wait contract, is bounded by ``max_entries`` via a Redis
sorted-set index, and wakes waiters through Redis pub/sub.  Startup validation
in ``agent.webui_ha`` blocks multi-worker deployments unless the shared backend
is active (see the Hermes improvement plan §CHAT-1).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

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


# ── Shared Redis backend (R6-06 / multi-worker) ──────────────────────────────

_CHAT_IDEM_PREFIX = "intellect:webui:idempotency:chat_start:"

# Atomic begin: inspect existing entry, enforce capacity (evicting only
# completed entries), and claim in-flight.  ARGV:
#   1 fingerprint, 2 token, 3 now_ms, 4 ttl_ms, 5 inflight_ms, 6 max_entries
_LUA_BEGIN = """
local raw = redis.call('GET', KEYS[1])
if raw then
  local ok, cur = pcall(cjson.decode, raw)
  if not ok or type(cur) ~= 'table' then
    redis.call('DEL', KEYS[1])
  elseif tostring(cur['fingerprint']) ~= ARGV[1] then
    return {'conflict'}
  elseif cur['state'] == 'done' then
    return {'done', raw}
  else
    return {'inflight'}
  end
end
local now_ms = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', now_ms)
local max_entries = tonumber(ARGV[6])
local count = redis.call('ZCARD', KEYS[2])
local evicted = 0
while count >= max_entries and evicted < 32 do
  local oldest = redis.call('ZRANGE', KEYS[2], 0, 0)[1]
  if not oldest then break end
  local oraw = redis.call('GET', oldest)
  local can_evict = false
  if not oraw then
    can_evict = true
  else
    local ok2, oentry = pcall(cjson.decode, oraw)
    if ok2 and type(oentry) == 'table' and oentry['state'] == 'done' then
      can_evict = true
    end
  end
  if not can_evict then break end
  redis.call('ZREM', KEYS[2], oldest)
  if oraw then redis.call('DEL', oldest) end
  evicted = evicted + 1
  count = redis.call('ZCARD', KEYS[2])
end
if count >= max_entries then
  return {'full'}
end
local ttl_ms = tonumber(ARGV[4])
local inflight_ms = tonumber(ARGV[5])
local entry = {
  ['fingerprint'] = ARGV[1],
  ['state'] = 'in_flight',
  ['token'] = ARGV[2],
  ['response'] = '',
  ['expires_at_ms'] = now_ms + ttl_ms,
  ['inflight_expires_at_ms'] = now_ms + inflight_ms,
}
redis.call('SET', KEYS[1], cjson.encode(entry), 'PX', inflight_ms)
redis.call('ZADD', KEYS[2], now_ms + inflight_ms, KEYS[1])
return {'claimed', ARGV[2]}
"""

# Atomic complete (token-checked): ARGV: 1 token, 2 response_json, 3 now_ms, 4 ttl_ms
_LUA_COMPLETE = """
local raw = redis.call('GET', KEYS[1])
if not raw then return 0 end
local ok, cur = pcall(cjson.decode, raw)
if not ok or type(cur) ~= 'table' then return 0 end
if tostring(cur['token']) ~= ARGV[1] or cur['state'] ~= 'in_flight' then return 0 end
local now_ms = tonumber(ARGV[3])
local ttl_ms = tonumber(ARGV[4])
cur['state'] = 'done'
cur['response'] = ARGV[2]
cur['expires_at_ms'] = now_ms + ttl_ms
redis.call('SET', KEYS[1], cjson.encode(cur), 'PX', ttl_ms)
redis.call('ZADD', KEYS[2], now_ms + ttl_ms, KEYS[1])
redis.call('PUBLISH', KEYS[3], 'done')
return 1
"""

# Atomic abort (token-checked): ARGV: 1 token
_LUA_ABORT = """
local raw = redis.call('GET', KEYS[1])
if not raw then return 0 end
local ok, cur = pcall(cjson.decode, raw)
if not ok or type(cur) ~= 'table' then return 0 end
if tostring(cur['token']) ~= ARGV[1] or cur['state'] ~= 'in_flight' then return 0 end
redis.call('DEL', KEYS[1])
redis.call('ZREM', KEYS[2], KEYS[1])
redis.call('PUBLISH', KEYS[3], 'aborted')
return 1
"""


def _scope_digest(scope: tuple[str, str, str, str]) -> str:
    raw = json.dumps(list(scope), separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _as_text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return "" if value is None else str(value)


class RedisChatStartIdempotencyStore:
    """Shared Redis-backed store with the same contract as the memory store.

    ``client_factory`` returns a redis-py client configured with
    ``decode_responses=True``.  Connection/command failures during ``begin``
    surface as ``503 idempotency_store_unavailable`` (fail closed instead of
    silently dropping cross-replica deduplication); failures during
    ``complete``/``abort`` are logged best-effort.
    """

    def __init__(
        self,
        *,
        client_factory,
        prefix: str = _CHAT_IDEM_PREFIX,
        max_entries: int = 1024,
        ttl_seconds: float = 900.0,
        wait_seconds: float = 10.0,
        max_waiters_per_key: int = 32,
        max_total_waiters: int = 256,
        inflight_ttl_seconds: float = 1800.0,
    ) -> None:
        self._client_factory = client_factory
        self._client = None
        self._client_lock = threading.Lock()
        self.prefix = prefix
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(0.01, float(ttl_seconds))
        self.wait_seconds = max(0.0, min(float(wait_seconds), 30.0))
        self.max_waiters_per_key = max(1, int(max_waiters_per_key))
        self.max_total_waiters = max(1, int(max_total_waiters))
        self.inflight_ttl_seconds = max(0.01, float(inflight_ttl_seconds))
        self._wait_lock = threading.Lock()
        self._total_waiters = 0
        self._waiters_by_key: dict[str, int] = {}

    validate_key = staticmethod(ChatStartIdempotencyStore.validate_key)

    def _get_client(self):
        client = self._client
        if client is not None:
            return client
        with self._client_lock:
            if self._client is None:
                try:
                    client = self._client_factory()
                except Exception as exc:
                    raise IdempotencyError(
                        "Chat idempotency store is unavailable; retry shortly",
                        code="idempotency_store_unavailable",
                        status=503,
                        retry_after=1,
                    ) from exc
                self._client = client
            return self._client

    def _keys(self, scope: tuple[str, str, str, str]) -> tuple[str, str, str]:
        digest = _scope_digest(scope)
        return (
            f"{self.prefix}{digest}",
            f"{self.prefix}index",
            f"{self.prefix}events:{digest}",
        )

    @staticmethod
    def _decode_done_entry(raw_entry: str) -> IdempotencyReplay:
        entry = json.loads(raw_entry)
        response_raw = entry.get("response") or "{}"
        if isinstance(response_raw, str):
            try:
                response = json.loads(response_raw)
            except (TypeError, ValueError):
                response = {}
        elif isinstance(response_raw, dict):
            response = response_raw
        else:
            response = {}
        return IdempotencyReplay(_sanitize_response(response))

    def _unavailable(self, exc: Exception) -> IdempotencyError:
        return IdempotencyError(
            "Chat idempotency store is unavailable; retry shortly",
            code="idempotency_store_unavailable",
            status=503,
            retry_after=1,
        )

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
        entry_key, index_key, event_channel = self._keys(scope)
        token = uuid.uuid4().hex
        now_ms = int(time.time() * 1000)
        ttl_ms = max(1, int(self.ttl_seconds * 1000))
        inflight_ms = max(1, int(self.inflight_ttl_seconds * 1000))
        try:
            client = self._get_client()
            result = client.eval(
                _LUA_BEGIN,
                2,
                entry_key,
                index_key,
                fingerprint,
                token,
                now_ms,
                ttl_ms,
                inflight_ms,
                self.max_entries,
            )
        except IdempotencyError:
            raise
        except Exception as exc:
            raise self._unavailable(exc) from exc

        status = _as_text(result[0]) if result else ""
        if status == "conflict":
            raise IdempotencyError(
                "Idempotency-Key was reused with different request content",
                code="idempotency_conflict",
                status=409,
            )
        if status == "full":
            raise IdempotencyError(
                "Idempotency store capacity reached; retry shortly",
                code="idempotency_store_full",
                status=429,
                retry_after=1,
            )
        if status == "done":
            try:
                return self._decode_done_entry(_as_text(result[1]))
            except Exception as exc:
                raise self._unavailable(exc) from exc
        if status == "claimed":
            return IdempotencyClaim(scope=scope, key=key, fingerprint=fingerprint, token=token)
        if status == "inflight":
            return self._wait_for_completion(
                client, entry_key, event_channel, key, fingerprint
            )
        raise IdempotencyError(
            "Chat idempotency store returned an unexpected reply",
            code="idempotency_store_unavailable",
            status=503,
            retry_after=1,
        )

    def _wait_for_completion(
        self,
        client,
        entry_key: str,
        event_channel: str,
        key: str,
        fingerprint: str,
    ) -> IdempotencyReplay:
        with self._wait_lock:
            if (
                self._total_waiters >= self.max_total_waiters
                or self._waiters_by_key.get(entry_key, 0) >= self.max_waiters_per_key
            ):
                raise IdempotencyError(
                    "Idempotency key is already in flight",
                    code="idempotency_in_flight",
                    status=409,
                    retry_after=1,
                )
            self._total_waiters += 1
            self._waiters_by_key[entry_key] = self._waiters_by_key.get(entry_key, 0) + 1

        deadline = time.monotonic() + self.wait_seconds
        pubsub = None
        try:
            # Subscribe before the first GET so a completion between the GET
            # and the wait cannot be missed.
            try:
                pubsub = client.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe(event_channel)
            except Exception:
                pubsub = None
            while True:
                try:
                    raw = client.get(entry_key)
                except Exception as exc:
                    raise self._unavailable(exc) from exc
                if not raw:
                    raise IdempotencyError(
                        "Idempotency key is already in flight",
                        code="idempotency_in_flight",
                        status=409,
                        retry_after=1,
                    )
                try:
                    entry = json.loads(_as_text(raw))
                except (TypeError, ValueError):
                    entry = {}
                if not hmac.compare_digest(
                    str(entry.get("fingerprint", "")), fingerprint
                ):
                    raise IdempotencyError(
                        "Idempotency-Key was reused with different request content",
                        code="idempotency_conflict",
                        status=409,
                    )
                if entry.get("state") == "done":
                    response_raw = entry.get("response") or "{}"
                    try:
                        response = (
                            json.loads(response_raw)
                            if isinstance(response_raw, str)
                            else response_raw
                        )
                    except (TypeError, ValueError):
                        response = {}
                    if not isinstance(response, dict):
                        response = {}
                    return IdempotencyReplay(_sanitize_response(response))
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise IdempotencyError(
                        "Idempotency key is already in flight",
                        code="idempotency_in_flight",
                        status=409,
                        retry_after=1,
                    )
                if pubsub is not None:
                    try:
                        # Blocking wait on the pub/sub connection; the short
                        # timeout is only a safety net, not a busy poll.
                        pubsub.get_message(timeout=min(remaining, 0.25))
                    except Exception:
                        pubsub = None
                else:
                    time.sleep(min(remaining, 0.02))
        finally:
            if pubsub is not None:
                try:
                    pubsub.close()
                except Exception:
                    pass
            with self._wait_lock:
                self._total_waiters = max(0, self._total_waiters - 1)
                count = self._waiters_by_key.get(entry_key, 0) - 1
                if count > 0:
                    self._waiters_by_key[entry_key] = count
                else:
                    self._waiters_by_key.pop(entry_key, None)

    def complete(self, claim: IdempotencyClaim, response: dict[str, Any]) -> None:
        entry_key, index_key, event_channel = self._keys(claim.scope)
        payload = json.dumps(
            _sanitize_response(response), separators=(",", ":"), ensure_ascii=False
        )
        ttl_ms = max(1, int(self.ttl_seconds * 1000))
        try:
            client = self._get_client()
            client.eval(
                _LUA_COMPLETE,
                3,
                entry_key,
                index_key,
                event_channel,
                claim.token,
                payload,
                int(time.time() * 1000),
                ttl_ms,
            )
        except Exception:
            logger.warning("Failed to complete Redis idempotency claim", exc_info=True)

    def abort(self, claim: IdempotencyClaim) -> None:
        entry_key, index_key, event_channel = self._keys(claim.scope)
        try:
            client = self._get_client()
            client.eval(
                _LUA_ABORT,
                3,
                entry_key,
                index_key,
                event_channel,
                claim.token,
            )
        except Exception:
            logger.warning("Failed to abort Redis idempotency claim", exc_info=True)

    def __len__(self) -> int:
        try:
            client = self._get_client()
            now_ms = int(time.time() * 1000)
            client.zremrangebyscore(f"{self.prefix}index", "-inf", now_ms)
            return int(client.zcard(f"{self.prefix}index") or 0)
        except Exception:
            return 0


_STORE_SINGLETON = None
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


def _load_idempotency_config() -> dict:
    try:
        from intellect_cli.config import load_config

        return load_config()
    except Exception:
        return {}


def resolve_chat_idempotency_backend(config: dict | None = None) -> str:
    """Resolve ``memory`` (process-local) vs ``redis`` (shared, R6-06).

    Precedence:
    1. ``INTELLECT_WEBUI_IDEMPOTENCY_BACKEND`` = ``memory``/``redis``/``auto``
       (``auto`` or empty defers to the rules below).
    2. ``INTELLECT_WEBUI_IDEMPOTENCY_REDIS_URL`` set → ``redis``.
    3. ``events.backend=redis`` (also required by the multi-worker HA gate)
       → ``redis`` so multi-worker/multi-replica deployments dedupe across
       processes automatically.
    4. Otherwise → ``memory`` (unchanged single-process default).
    """
    raw = os.environ.get("INTELLECT_WEBUI_IDEMPOTENCY_BACKEND", "").strip().lower()
    if raw in ("memory", "redis"):
        return raw
    if raw not in ("", "auto"):
        raise ValueError(
            "INTELLECT_WEBUI_IDEMPOTENCY_BACKEND must be one of: memory, redis, auto"
        )
    if os.environ.get("INTELLECT_WEBUI_IDEMPOTENCY_REDIS_URL", "").strip():
        return "redis"
    try:
        from agent.events.factory import get_events_backend_name

        cfg = _load_idempotency_config() if config is None else config
        if get_events_backend_name(cfg) == "redis":
            return "redis"
    except Exception:
        pass
    return "memory"


def _resolve_idempotency_redis_url(config: dict | None = None) -> str:
    url = os.environ.get("INTELLECT_WEBUI_IDEMPOTENCY_REDIS_URL", "").strip()
    if url:
        return url
    try:
        from agent.events.redis_url import resolve_events_redis_url

        cfg = _load_idempotency_config() if config is None else config
        return resolve_events_redis_url(cfg)
    except Exception:
        return "redis://localhost:6379/1"


def _idempotency_limit_kwargs() -> dict[str, Any]:
    return {
        "max_entries": _env_int("INTELLECT_WEBUI_IDEMPOTENCY_MAX_ENTRIES", 1024),
        "ttl_seconds": _env_float("INTELLECT_WEBUI_IDEMPOTENCY_TTL_SECONDS", 900.0),
        "wait_seconds": _env_float("INTELLECT_WEBUI_IDEMPOTENCY_WAIT_SECONDS", 10.0),
        "max_waiters_per_key": _env_int(
            "INTELLECT_WEBUI_IDEMPOTENCY_MAX_WAITERS_PER_KEY", 32
        ),
        "max_total_waiters": _env_int(
            "INTELLECT_WEBUI_IDEMPOTENCY_MAX_TOTAL_WAITERS", 256
        ),
        "inflight_ttl_seconds": _env_float(
            "INTELLECT_WEBUI_IDEMPOTENCY_INFLIGHT_TTL_SECONDS", 1800.0
        ),
    }


def _build_chat_idempotency_store():
    try:
        backend = resolve_chat_idempotency_backend()
    except ValueError as exc:
        raise IdempotencyError(
            str(exc),
            code="idempotency_store_unavailable",
            status=503,
            retry_after=1,
        ) from exc
    limits = _idempotency_limit_kwargs()
    if backend != "redis":
        return ChatStartIdempotencyStore(**limits)
    url = _resolve_idempotency_redis_url()

    def _client_factory():
        import redis

        return redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_timeout=2.0,
            socket_connect_timeout=2.0,
        )

    return RedisChatStartIdempotencyStore(client_factory=_client_factory, **limits)


def get_chat_idempotency_store():
    """Return the process-wide store, configured from environment once."""
    global _STORE_SINGLETON
    if _STORE_SINGLETON is None:
        with _STORE_LOCK:
            if _STORE_SINGLETON is None:
                _STORE_SINGLETON = _build_chat_idempotency_store()
    return _STORE_SINGLETON
