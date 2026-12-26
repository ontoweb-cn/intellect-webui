"""W4b — session sidebar invalidation Redis bridge."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import api.session_events as session_events

from tests.agent_gate import requires_team


@requires_team
def test_publish_session_list_changed_publishes_to_redis_when_enabled(monkeypatch):
    session_events._REDIS_CONFIG = {"events": {"backend": "redis"}}
    published: list[tuple] = []

    monkeypatch.setattr(session_events, "_events_backend_is_redis", lambda: True)
    monkeypatch.setattr(
        "agent.events.redis_sync.publish_sync",
        lambda channel, message, config=None: published.append((channel, message, config)),
    )

    session_events.publish_session_list_changed("unit-test")

    assert len(published) == 1
    channel, message, _cfg = published[0]
    assert channel == "webui.sessions"
    assert message["action"] == "sessions_changed"
    assert message["reason"] == "unit-test"
    assert isinstance(message["version"], int)


def test_redis_message_bumps_local_version(monkeypatch):
    session_events._SESSION_EVENTS_VERSION = 5
    received: list[dict] = []

    def _capture(payload):
        received.append(payload)

    monkeypatch.setattr(session_events, "_fanout_local", _capture)
    session_events._on_redis_message(
        {"action": "sessions_changed", "version": 10, "reason": "remote"}
    )

    assert session_events._SESSION_EVENTS_VERSION == 10
    assert received[0]["version"] == 10
    assert received[0]["origin"] == "redis"


@requires_team
def test_start_session_events_bridge_idempotent(monkeypatch):
    fake_thread = MagicMock()
    monkeypatch.setattr(session_events, "_events_backend_is_redis", lambda: True)
    monkeypatch.setattr(session_events, "_REDIS_SUBSCRIBER", None)
    monkeypatch.setattr(
        "agent.events.redis_sync.RedisSubscriberThread",
        lambda *a, **k: fake_thread,
    )

    session_events.start_session_events_bridge()
    session_events.start_session_events_bridge()

    fake_thread.start.assert_called_once()
