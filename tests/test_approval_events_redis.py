"""Approval/clarify Redis bridge tests."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("agent.events.channels")
from agent.events.channels import webui_approval_channel, webui_clarify_channel


def test_approval_channel_names():
    assert webui_approval_channel("sess-1") == "webui.approval.sess-1"
    assert webui_clarify_channel("sess-2") == "webui.clarify.sess-2"


def test_publish_approval_changed_calls_redis(monkeypatch):
    from api import approval_events

    monkeypatch.setattr(approval_events, "_events_backend_is_redis", lambda: True)
    published: list[tuple] = []

    def _capture(channel, payload, *, config=None):
        published.append((channel, payload))

    monkeypatch.setattr("agent.events.redis_sync.publish_sync", _capture)

    approval_events.publish_approval_changed("sid", {"id": "a1"}, 2)

    assert published == [
        ("webui.approval.sid", {"session_id": "sid", "head": {"id": "a1"}, "total": 2}),
    ]


def test_subscribe_approval_channel_idempotent(monkeypatch):
    from api import approval_events

    approval_events._SUBSCRIBERS.clear()
    monkeypatch.setattr(approval_events, "_events_backend_is_redis", lambda: True)

    thread = MagicMock()
    with patch("agent.events.redis_sync.RedisSubscriberThread", return_value=thread):
        approval_events.subscribe_approval_channel("sid", lambda _m: None)
        approval_events.subscribe_approval_channel("sid", lambda _m: None)

    thread.start.assert_called_once()
