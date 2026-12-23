"""R6-06: CHAT-1 shared Redis idempotency backend contract tests.

Uses a small in-memory fake Redis implementing the exact Lua commands issued
by ``api.idempotency`` so the store logic is testable without a live Redis.
"""

from __future__ import annotations

import json
import queue
import threading
import time

import pytest

from tests.agent_gate import requires_team


class FakePubSub:
    def __init__(self, client, ignore_subscribe_messages=False):
        self._client = client
        self._messages: queue.Queue = queue.Queue()
        self._channels: set[str] = set()
        self.closed = False

    def subscribe(self, channel):
        self._channels.add(channel)
        self._client._pubsubs.setdefault(channel, []).append(self)

    def get_message(self, timeout=None):
        try:
            return self._messages.get(timeout=min(timeout or 0.01, 0.25))
        except queue.Empty:
            return None

    def close(self):
        self.closed = True


class FakeRedis:
    def __init__(self):
        self._lock = threading.RLock()
        self._data: dict[str, str] = {}
        self._expires: dict[str, float] = {}
        self._index: dict[str, float] = {}
        self._pubsubs: dict[str, list[FakePubSub]] = {}
        self.calls: list[str] = []

    # ── helpers ────────────────────────────────────────────────
    def _now_ms(self) -> float:
        return time.time() * 1000

    def _purge_key(self, key: str):
        exp = self._expires.get(key)
        if exp is not None and exp <= self._now_ms():
            self._data.pop(key, None)
            self._expires.pop(key, None)

    def _purge_index(self, now_ms: float):
        stale = [k for k, score in self._index.items() if score <= now_ms]
        for k in stale:
            self._index.pop(k, None)
            self._data.pop(k, None)
            self._expires.pop(k, None)

    def _publish(self, channel: str, message: str):
        for sub in list(self._pubsubs.get(channel, [])):
            sub._messages.put({"type": "message", "channel": channel, "data": message})

    # ── redis surface ──────────────────────────────────────────
    def get(self, key):
        with self._lock:
            self._purge_key(key)
            return self._data.get(key)

    def zremrangebyscore(self, key, low, high):
        with self._lock:
            now = float(high)
            stale = [k for k, score in self._index.items() if score <= now]
            for k in stale:
                self._index.pop(k, None)
                self._data.pop(k, None)
                self._expires.pop(k, None)
            return len(stale)

    def zcard(self, key):
        with self._lock:
            self._purge_index(self._now_ms())
            return len(self._index)

    def pubsub(self, ignore_subscribe_messages=False):
        return FakePubSub(self, ignore_subscribe_messages=ignore_subscribe_messages)

    def eval(self, script, numkeys, *args):
        from api import idempotency as idem

        keys = list(args[:numkeys])
        argv = [str(a) for a in args[numkeys:]]
        with self._lock:
            if script == idem._LUA_BEGIN:
                self.calls.append("begin")
                return self._eval_begin(keys, argv)
            if script == idem._LUA_COMPLETE:
                self.calls.append("complete")
                return self._eval_complete(keys, argv)
            if script == idem._LUA_ABORT:
                self.calls.append("abort")
                return self._eval_abort(keys, argv)
        raise AssertionError("unexpected Lua script")

    def _eval_begin(self, keys, argv):
        entry_key, index_key = keys
        fingerprint, token, now_ms, ttl_ms, inflight_ms, max_entries = (
            argv[0],
            argv[1],
            float(argv[2]),
            float(argv[3]),
            float(argv[4]),
            int(argv[5]),
        )
        self._purge_key(entry_key)
        raw = self._data.get(entry_key)
        if raw is not None:
            cur = json.loads(raw)
            if cur["fingerprint"] != fingerprint:
                return ["conflict"]
            if cur["state"] == "done":
                return ["done", raw]
            return ["inflight"]
        self._purge_index(now_ms)
        evicted = 0
        while len(self._index) >= max_entries and evicted < 32:
            oldest = min(self._index, key=self._index.get) if self._index else None
            if oldest is None:
                break
            oraw = self._data.get(oldest)
            if oraw is not None and json.loads(oraw)["state"] != "done":
                break
            self._index.pop(oldest, None)
            self._data.pop(oldest, None)
            self._expires.pop(oldest, None)
            evicted += 1
        if len(self._index) >= max_entries:
            return ["full"]
        entry = {
            "fingerprint": fingerprint,
            "state": "in_flight",
            "token": token,
            "response": "",
            "expires_at_ms": now_ms + ttl_ms,
            "inflight_expires_at_ms": now_ms + inflight_ms,
        }
        self._data[entry_key] = json.dumps(entry)
        self._expires[entry_key] = now_ms + inflight_ms
        self._index[entry_key] = now_ms + inflight_ms
        return ["claimed", token]

    def _eval_complete(self, keys, argv):
        entry_key, index_key, channel = keys
        token, response_json, now_ms, ttl_ms = (
            argv[0],
            argv[1],
            float(argv[2]),
            float(argv[3]),
        )
        self._purge_key(entry_key)
        raw = self._data.get(entry_key)
        if raw is None:
            return 0
        cur = json.loads(raw)
        if cur["token"] != token or cur["state"] != "in_flight":
            return 0
        cur["state"] = "done"
        cur["response"] = response_json
        cur["expires_at_ms"] = now_ms + ttl_ms
        self._data[entry_key] = json.dumps(cur)
        self._expires[entry_key] = now_ms + ttl_ms
        self._index[entry_key] = now_ms + ttl_ms
        self._publish(channel, "done")
        return 1

    def _eval_abort(self, keys, argv):
        entry_key, index_key, channel = keys
        token = argv[0]
        self._purge_key(entry_key)
        raw = self._data.get(entry_key)
        if raw is None:
            return 0
        cur = json.loads(raw)
        if cur["token"] != token or cur["state"] != "in_flight":
            return 0
        self._data.pop(entry_key, None)
        self._expires.pop(entry_key, None)
        self._index.pop(entry_key, None)
        self._publish(channel, "aborted")
        return 1


def _store(fake, **kwargs):
    from api.idempotency import RedisChatStartIdempotencyStore

    params = dict(
        client_factory=lambda: fake,
        ttl_seconds=60.0,
        wait_seconds=2.0,
        inflight_ttl_seconds=120.0,
    )
    params.update(kwargs)
    return RedisChatStartIdempotencyStore(**params)


# ── contract ────────────────────────────────────────────────────────────────


def test_redis_store_claim_complete_replay_conflict_and_abort():
    from api.idempotency import IdempotencyClaim, IdempotencyError, IdempotencyReplay

    fake = FakeRedis()
    store = _store(fake)
    claim = store.begin("member:1", "default", "sess-1", "key-1", "sha256:aaa")
    assert isinstance(claim, IdempotencyClaim)
    assert claim.token and claim.scope == ("member:1", "default", "sess-1", "key-1")

    store.complete(
        claim,
        {
            "stream_id": "st-1",
            "session_id": "sess-1",
            "title": "hello",
            "assistant_message": "must not be cached",
            "access_token": "secret",
        },
    )
    replay = store.begin("member:1", "default", "sess-1", "key-1", "sha256:aaa")
    assert isinstance(replay, IdempotencyReplay)
    assert replay.response["stream_id"] == "st-1"
    assert replay.response["title"] == "hello"
    assert "assistant_message" not in replay.response
    assert "access_token" not in replay.response

    with pytest.raises(IdempotencyError) as excinfo:
        store.begin("member:1", "default", "sess-1", "key-1", "sha256:bbb")
    assert excinfo.value.code == "idempotency_conflict"

    # Principal/profile isolation: same key in another scope is a fresh claim.
    other = store.begin("member:2", "default", "sess-1", "key-1", "sha256:aaa")
    assert isinstance(other, IdempotencyClaim)
    assert other.token != claim.token

    # Abort releases the claim; a retry can claim again with a new token.
    store.abort(other)
    retried = store.begin("member:2", "default", "sess-1", "key-1", "sha256:aaa")
    assert isinstance(retried, IdempotencyClaim)
    assert retried.token != other.token


def test_redis_store_waiter_wakes_on_complete_without_busy_polling():
    from api.idempotency import IdempotencyClaim, IdempotencyReplay

    fake = FakeRedis()
    store = _store(fake, wait_seconds=3.0)
    claim = store.begin("member:1", "default", "sess-1", "key-wait", "sha256:xyz")
    assert isinstance(claim, IdempotencyClaim)

    result = {}

    def waiter():
        t0 = time.monotonic()
        try:
            result["value"] = store.begin("member:1", "default", "sess-1", "key-wait", "sha256:xyz")
            result["elapsed"] = time.monotonic() - t0
        except Exception as exc:  # pragma: no cover - assertion below surfaces it
            result["error"] = exc

    thread = threading.Thread(target=waiter)
    thread.start()
    time.sleep(0.05)
    store.complete(claim, {"stream_id": "st-2", "session_id": "sess-1"})
    thread.join(timeout=2.5)
    assert not thread.is_alive()
    assert "error" not in result, result.get("error")
    assert isinstance(result["value"], IdempotencyReplay)
    assert result["value"].response["stream_id"] == "st-2"
    assert result["elapsed"] < 1.5


def test_redis_store_inflight_wait_timeout_and_abort_wakeup():
    from api.idempotency import IdempotencyClaim, IdempotencyError

    fake = FakeRedis()
    store = _store(fake, wait_seconds=0.08)
    claim = store.begin("local", "default", "sess-2", "key-inflight", "sha256:111")
    assert isinstance(claim, IdempotencyClaim)
    with pytest.raises(IdempotencyError) as excinfo:
        store.begin("local", "default", "sess-2", "key-inflight", "sha256:111")
    assert excinfo.value.code == "idempotency_in_flight"
    assert excinfo.value.retry_after == 1

    # Abort wakes a waiting caller immediately with in_flight (not a timeout).
    store2 = _store(fake, wait_seconds=3.0)
    claim2 = store2.begin("local", "default", "sess-3", "key-abort", "sha256:222")
    result = {}

    def waiter():
        try:
            store2.begin("local", "default", "sess-3", "key-abort", "sha256:222")
        except Exception as exc:
            result["error"] = exc

    thread = threading.Thread(target=waiter)
    thread.start()
    time.sleep(0.05)
    store2.abort(claim2)
    thread.join(timeout=2.5)
    assert not thread.is_alive()
    assert result["error"].code == "idempotency_in_flight"


def test_redis_store_capacity_evicts_only_completed_and_rejects_when_full():
    from api.idempotency import IdempotencyClaim, IdempotencyError

    fake = FakeRedis()
    store = _store(fake, max_entries=1)
    done = store.begin("local", "p", "s", "key-done", "sha256:d1")
    assert isinstance(done, IdempotencyClaim)
    store.complete(done, {"stream_id": "st-done"})
    # Completed entry may be evicted to admit a new claim.
    fresh = store.begin("local", "p", "s", "key-fresh", "sha256:d2")
    assert isinstance(fresh, IdempotencyClaim)
    # In-flight entry must not be evicted; store reports capacity full (429).
    with pytest.raises(IdempotencyError) as excinfo:
        store.begin("local", "p", "s", "key-third", "sha256:d3")
    assert excinfo.value.code == "idempotency_store_full"
    assert excinfo.value.status == 429


def test_redis_store_unavailable_fails_closed_on_begin_but_not_complete_abort():
    from api.idempotency import IdempotencyClaim, IdempotencyError

    def boom():
        raise ConnectionError("redis down")

    store = _store(boom)
    with pytest.raises(IdempotencyError) as excinfo:
        store.begin("local", "p", "s", "k", "sha256:x")
    assert excinfo.value.code == "idempotency_store_unavailable"
    assert excinfo.value.status == 503
    # Best-effort paths must not raise.
    claim = IdempotencyClaim(scope=("local", "p", "s", "k"), key="k", fingerprint="sha256:x")
    store.complete(claim, {"stream_id": "x"})
    store.abort(claim)
    assert len(store) == 0


# ── backend resolution / singleton wiring ──────────────────────────────────


@requires_team
def test_resolve_chat_idempotency_backend_matrix(monkeypatch):
    from api import idempotency as idem

    monkeypatch.delenv("INTELLECT_WEBUI_IDEMPOTENCY_BACKEND", raising=False)
    monkeypatch.delenv("INTELLECT_WEBUI_IDEMPOTENCY_REDIS_URL", raising=False)
    monkeypatch.setattr(idem, "_load_idempotency_config", lambda: {})
    assert idem.resolve_chat_idempotency_backend() == "memory"
    monkeypatch.setattr(idem, "_load_idempotency_config", lambda: {"events": {"backend": "redis"}})
    assert idem.resolve_chat_idempotency_backend() == "redis"
    monkeypatch.setenv("INTELLECT_WEBUI_IDEMPOTENCY_BACKEND", "memory")
    assert idem.resolve_chat_idempotency_backend() == "memory"
    monkeypatch.setenv("INTELLECT_WEBUI_IDEMPOTENCY_BACKEND", "auto")
    monkeypatch.setenv("INTELLECT_WEBUI_IDEMPOTENCY_REDIS_URL", "redis://localhost:6379/2")
    assert idem.resolve_chat_idempotency_backend() == "redis"
    monkeypatch.setenv("INTELLECT_WEBUI_IDEMPOTENCY_BACKEND", "bogus")
    with pytest.raises(ValueError, match="memory, redis, auto"):
        idem.resolve_chat_idempotency_backend()
    monkeypatch.setenv("INTELLECT_WEBUI_IDEMPOTENCY_BACKEND", "bogus")
    idem._STORE_SINGLETON = None
    with pytest.raises(idem.IdempotencyError) as excinfo:
        idem.get_chat_idempotency_store()
    assert excinfo.value.code == "idempotency_store_unavailable"


def test_get_chat_idempotency_store_builds_redis_when_configured(monkeypatch):
    from api import idempotency as idem

    monkeypatch.setenv("INTELLECT_WEBUI_IDEMPOTENCY_BACKEND", "redis")
    monkeypatch.setenv("INTELLECT_WEBUI_IDEMPOTENCY_REDIS_URL", "redis://127.0.0.1:6379/3")
    monkeypatch.setattr(idem, "_STORE_SINGLETON", None)
    try:
        store = idem.get_chat_idempotency_store()
        assert isinstance(store, idem.RedisChatStartIdempotencyStore)
    finally:
        monkeypatch.setattr(idem, "_STORE_SINGLETON", None)
