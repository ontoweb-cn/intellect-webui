"""CHAT-1 regression tests: /api/chat/start idempotency contract.

Covers the idempotency store (scope, canonical fingerprint, replay, conflict,
bounded in-flight wait, waiter limits, TTL/capacity, sanitization) and the
static wiring in routes.py / messages.js / workspace.js.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture()
def idem():
    from api import idempotency

    return idempotency


@pytest.fixture()
def store(idem):
    return idem.ChatStartIdempotencyStore(
        max_entries=16,
        ttl_seconds=60,
        wait_seconds=0.5,
        max_waiters_per_key=4,
        max_total_waiters=8,
    )


def _fp(idem, **overrides):
    payload = {
        "session_id": "sid-1",
        "message": "hello",
        "profile": "default",
        "model": "m1",
        "model_provider": "p1",
        "workspace": "/tmp/ws",
        "attachments": [],
        "knowledge_base_ids": ["kb-b", "kb-a"],
        "rag_scope": "auto",
    }
    payload.update(overrides)
    return idem.build_chat_start_fingerprint(payload)


def test_same_key_same_body_replays_once(idem, store):
    fp = _fp(idem)
    claim = store.begin("local", "default", "sid-1", "key-1", fp)
    assert isinstance(claim, idem.IdempotencyClaim)
    store.complete(claim, {"stream_id": "st-1", "session_id": "sid-1"})

    replay = store.begin("local", "default", "sid-1", "key-1", fp)
    assert isinstance(replay, idem.IdempotencyReplay)
    assert replay.response["stream_id"] == "st-1"


def test_same_key_different_body_conflicts(idem, store):
    store.begin("local", "default", "sid-1", "key-1", _fp(idem))
    with pytest.raises(idem.IdempotencyError) as exc:
        store.begin("local", "default", "sid-1", "key-1", _fp(idem, message="other"))
    assert exc.value.status == 409
    assert exc.value.code == "idempotency_conflict"


def test_canonical_fingerprint_ignores_key_order_and_set_order(idem):
    fp1 = _fp(idem, knowledge_base_ids=["kb-a", "kb-b"])
    fp2 = _fp(idem, knowledge_base_ids=["kb-b", "kb-a", "kb-a"])
    assert fp1 == fp2
    assert _fp(idem, message="hello") != _fp(idem, message="hello ")
    # Array order is semantic for attachments.
    assert _fp(idem, attachments=[{"name": "a"}, {"name": "b"}]) != _fp(
        idem, attachments=[{"name": "b"}, {"name": "a"}]
    )


def test_principal_profile_session_namespaces_are_isolated(idem, store):
    fp = _fp(idem)
    c1 = store.begin("member:a", "default", "sid-1", "same-key", fp)
    c2 = store.begin("member:b", "default", "sid-1", "same-key", fp)
    c3 = store.begin("member:a", "other", "sid-1", "same-key", fp)
    c4 = store.begin("member:a", "default", "sid-2", "same-key", fp)
    for claim in (c1, c2, c3, c4):
        assert isinstance(claim, idem.IdempotencyClaim)
        store.complete(claim, {"stream_id": claim.token[:8]})


def test_concurrent_same_key_only_one_executes(idem):
    store = idem.ChatStartIdempotencyStore(wait_seconds=2.0)
    fp = _fp(idem)
    claim = store.begin("local", "default", "sid-1", "key-c", fp)
    assert isinstance(claim, idem.IdempotencyClaim)

    results = []
    started = threading.Event()

    def waiter():
        started.set()
        results.append(store.begin("local", "default", "sid-1", "key-c", fp))

    t = threading.Thread(target=waiter)
    t.start()
    started.wait(timeout=1)
    time.sleep(0.05)
    assert t.is_alive(), "second request should wait for the in-flight claim"
    store.complete(claim, {"stream_id": "st-concurrent"})
    t.join(timeout=2)
    assert not t.is_alive()
    assert len(results) == 1 and isinstance(results[0], idem.IdempotencyReplay)
    assert results[0].response["stream_id"] == "st-concurrent"


def test_in_flight_wait_times_out_with_retry_after(idem):
    store = idem.ChatStartIdempotencyStore(wait_seconds=0.05)
    fp = _fp(idem)
    store.begin("local", "default", "sid-1", "key-t", fp)
    started = time.monotonic()
    with pytest.raises(idem.IdempotencyError) as exc:
        store.begin("local", "default", "sid-1", "key-t", fp)
    elapsed = time.monotonic() - started
    assert exc.value.code == "idempotency_in_flight"
    assert exc.value.status == 409 and exc.value.retry_after == 1
    assert elapsed < 1.0, "wait must stay bounded"


def test_waiter_limits_reject_excess_waiters(idem):
    store = idem.ChatStartIdempotencyStore(wait_seconds=2.0, max_waiters_per_key=1)
    fp = _fp(idem)
    first_claim = store.begin("local", "default", "sid-1", "key-w", fp)
    entered = threading.Event()

    def waiter():
        entered.set()
        try:
            store.begin("local", "default", "sid-1", "key-w", fp)
        except idem.IdempotencyError:
            pass

    t1 = threading.Thread(target=waiter)
    t1.start()
    entered.wait(timeout=1)
    time.sleep(0.05)
    with pytest.raises(idem.IdempotencyError) as exc:
        store.begin("local", "default", "sid-1", "key-w", fp)
    assert exc.value.code == "idempotency_in_flight"
    store.complete(first_claim, {"stream_id": "x"})
    t1.join(timeout=2)


def test_abort_releases_in_flight_claim_for_retry(idem, store):
    fp = _fp(idem)
    claim = store.begin("local", "default", "sid-1", "key-a", fp)
    store.abort(claim)
    # A retry may now proceed even with a different body.
    retry = store.begin("local", "default", "sid-1", "key-a", _fp(idem, message="changed"))
    assert isinstance(retry, idem.IdempotencyClaim)


def test_only_completed_admission_is_replayed_and_sanitized(idem, store):
    fp = _fp(idem)
    claim = store.begin("local", "default", "sid-1", "key-s", fp)
    store.complete(
        claim,
        {
            "stream_id": "st-s",
            "session_id": "sid-1",
            "title": "T",
            "message": "SECRET BODY",
            "api_key": "sk-secret",
            "error": "should not be cached",
        },
    )
    replay = store.begin("local", "default", "sid-1", "key-s", fp)
    assert "message" not in replay.response
    assert "api_key" not in replay.response
    assert "error" not in replay.response
    assert replay.response["stream_id"] == "st-s"


def test_invalid_and_oversized_keys_and_payloads(idem, store):
    for bad in ("", "has space", "x" * 129, "semi;colon"):
        with pytest.raises(idem.IdempotencyError) as exc:
            store.validate_key(bad)
        assert exc.value.status == 400 and exc.value.code == "idempotency_key_invalid"
    with pytest.raises(idem.IdempotencyError) as exc:
        idem.build_chat_start_fingerprint({"message": "x" * (1024 * 1024 + 10)})
    assert exc.value.status == 400
    assert exc.value.code == "idempotency_payload_too_large"


def test_ttl_expiry_evicts_completed_entries(idem):
    store = idem.ChatStartIdempotencyStore(ttl_seconds=0.05)
    fp = _fp(idem)
    claim = store.begin("local", "default", "sid-1", "key-ttl", fp)
    store.complete(claim, {"stream_id": "st-old"})
    time.sleep(0.08)
    fresh = store.begin("local", "default", "sid-1", "key-ttl", _fp(idem, message="new"))
    assert isinstance(fresh, idem.IdempotencyClaim), "expired entry should not conflict"


def test_capacity_evicts_completed_but_never_in_flight(idem):
    store = idem.ChatStartIdempotencyStore(max_entries=2)
    fp = _fp(idem)
    c1 = store.begin("local", "default", "sid-1", "k1", fp)
    store.complete(c1, {"stream_id": "s1"})
    c2 = store.begin("local", "default", "sid-1", "k2", fp)
    store.complete(c2, {"stream_id": "s2"})
    c3 = store.begin("local", "default", "sid-1", "k3", fp)
    assert isinstance(c3, idem.IdempotencyClaim), "completed entry should be evicted for new key"
    store.abort(c3)

    # Fill capacity with in-flight entries: new key must be rejected.
    c4 = store.begin("local", "default", "sid-1", "k4", fp)
    c5 = store.begin("local", "default", "sid-1", "k5", fp)
    assert isinstance(c4, idem.IdempotencyClaim) and isinstance(c5, idem.IdempotencyClaim)
    with pytest.raises(idem.IdempotencyError) as exc:
        store.begin("local", "default", "sid-1", "k6", fp)
    assert exc.value.status == 429
    assert exc.value.code == "idempotency_store_full"


def test_routes_wire_idempotency_after_auth_and_before_stream_start():
    src = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    start = src.index("def _handle_chat_start")
    end = src.index("\ndef _resolve_chat_workspace_with_recovery", start)
    body = src[start:end]

    assert 'headers.get("Idempotency-Key")' in body
    get_session_idx = body.index("s = get_session(body[\"session_id\"])")
    begin_idx = body.index("_idem_store.begin(")
    adapter_idx = body.index("from api.runtime_adapter import")
    assert get_session_idx < begin_idx < adapter_idx, (
        "idempotency lookup must happen after session access check and before execution"
    )
    assert "_idem_store.complete(" in body and "_idem_store.abort(" in body
    assert "replayed_from_idempotency_key" in body
    assert '("member:" + str(_request_member_id))' in body


def test_frontend_sends_idempotency_key_and_retries_in_flight():
    messages = (REPO / "static" / "messages.js").read_text(encoding="utf-8")
    workspace = (REPO / "static" / "workspace.js").read_text(encoding="utf-8")
    assert "crypto.randomUUID" in messages
    assert "idempotencyKey:_chatStartIdempotencyKey" in messages
    assert "Idempotency-Key" in workspace
    assert "idempotency_in_flight" in workspace
    assert "idempotency_conflict" in messages
