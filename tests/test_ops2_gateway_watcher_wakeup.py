"""OPS-2: event-woken gateway watcher + OPT-2 WebUI trace consumption wiring."""

import time
from pathlib import Path


def test_gateway_watcher_wakes_immediately_on_event(monkeypatch):
    from api import gateway_watcher as gw

    rows = [{
        "session_id": "s1",
        "title": "one",
        "message_count": 1,
        "updated_at": 1,
        "source": "cli",
    }]
    monkeypatch.setattr(gw, "_get_agent_sessions_from_db", lambda: list(rows))
    monkeypatch.setattr(gw.GatewayWatcher, "_start_wakeup_subscriber", lambda self: None)

    watcher = gw.GatewayWatcher()
    watcher.POLL_INTERVAL = 30  # fixed-poll fallback is far away
    q = watcher.subscribe()
    watcher.start()
    try:
        first = q.get(timeout=2)
        assert first["type"] == "sessions_changed"

        rows[0]["title"] = "two"
        rows[0]["updated_at"] = 2
        rows[0]["message_count"] = 2
        t0 = time.monotonic()
        watcher.wake()
        event = q.get(timeout=2)
        elapsed = time.monotonic() - t0
        assert event["type"] == "sessions_changed"
        assert event["sessions"][0]["title"] == "two"
        assert elapsed < 1.0, f"wakeup took {elapsed:.2f}s (still polling?)"
    finally:
        watcher.stop()


def test_gateway_watcher_redis_wakeup_callback_filters_action():
    from api import gateway_watcher as gw

    watcher = gw.GatewayWatcher()
    assert watcher._on_redis_wakeup({"action": "other"}) is None
    assert not watcher._wake.is_set()
    watcher._on_redis_wakeup({"action": "sessions_changed", "origin": "gateway"})
    assert watcher._wake.is_set()


def test_webui_consumes_subagent_trace_events():
    streaming_src = Path("api/streaming.py").read_text(encoding="utf-8")
    assert "subagent_trace" in streaming_src
    assert 'event_type == "subagent.progress"' in streaming_src
    assert 'inner_type = "subagent.tool"' in streaming_src
    assert "trace_payload" in streaming_src

    js_src = Path("static/messages.js").read_text(encoding="utf-8")
    assert "addEventListener('subagent_trace'" in js_src
    assert "subagentTraces" in js_src
