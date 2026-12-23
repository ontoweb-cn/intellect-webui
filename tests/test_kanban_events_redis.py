"""Kanban Redis invalidation bridge tests (P4b / W4b)."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("agent.events.channels")
from agent.events.channels import webui_kanban_channel


def test_kanban_channel_name():
    assert webui_kanban_channel("experiments") == "webui.kanban.experiments"


def test_publish_kanban_changed_sets_wake_event():
    from api import kanban_events

    kanban_events._WAKE_EVENTS.clear()
    kanban_events.publish_kanban_changed("default")
    wake = kanban_events.wake_event("default")
    assert wake.is_set()


def test_publish_kanban_changed_calls_redis(monkeypatch):
    from api import kanban_events

    monkeypatch.setattr(kanban_events, "_events_backend_is_redis", lambda: True)
    published: list[tuple] = []

    def _capture(channel, payload, *, config=None):
        published.append((channel, payload))

    monkeypatch.setattr("agent.events.redis_sync.publish_sync", _capture)

    kanban_events.publish_kanban_changed("board-a", revision=3)

    assert published == [
        ("webui.kanban.board-a", {"action": "kanban_changed", "board": "board-a", "revision": 3}),
    ]


def test_start_kanban_events_bridge_idempotent(monkeypatch):
    from api import kanban_events

    kanban_events._SUBSCRIBERS.clear()
    monkeypatch.setattr(kanban_events, "_events_backend_is_redis", lambda: True)

    thread = MagicMock()
    with patch("agent.events.redis_sync.RedisSubscriberThread", return_value=thread):
        kanban_events.start_kanban_events_bridge()
        kanban_events.start_kanban_events_bridge()

    thread.start.assert_called_once()


def test_redis_message_wakes_board():
    from api import kanban_events

    kanban_events._WAKE_EVENTS.clear()
    wake = kanban_events.wake_event("team-board")
    wake.clear()
    kanban_events._on_redis_message({"action": "kanban_changed", "board": "team-board"})
    assert wake.is_set()
