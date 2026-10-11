"""Behavior contract for the chat turn navigator outline (P0, see
docs/plans/2026-10-04-webui-turn-navigator.md). Locks api/turn_outline.py,
which mirrors static/turn-outline.js — keep both in sync.
"""

from __future__ import annotations

import os
import sys

import pytest

# Ensure the project root is on sys.path (same convention as other api.* tests).
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from api import turn_outline as outline  # noqa: E402


def test_empty_and_short_transcripts_still_return_entries():
    assert outline.build_turn_outline(None) == []
    assert outline.build_turn_outline([]) == []
    short = outline.build_turn_outline(
        [
            {"role": "user", "content": "one"},
            {"role": "assistant", "content": "ack"},
        ]
    )
    assert len(short) == 1
    assert short[0]["raw_idx"] == 0
    assert short[0]["title"] == "one"
    assert short[0]["reply"] == "ack"


def test_skips_tool_empty_user_compaction_and_preserved_task_list():
    messages = [
        {"role": "tool", "content": "tool output"},
        {"role": "user", "content": "   "},
        {
            "role": "user",
            "content": "[Your active task list was preserved across context compression]\n- stay",
        },
        {"role": "user", "content": "[context compaction finished]"},
        {"role": "user", "content": "real question"},
        {"role": "assistant", "content": "[context compaction finished]"},
        {"role": "assistant", "content": "", "tool_calls": [{"name": "search"}]},
        {"role": "tool", "content": "found it"},
        {"role": "assistant", "content": "the answer"},
    ]
    entries = outline.build_turn_outline(messages)
    assert [item["title"] for item in entries] == ["real question"]
    assert entries[0]["raw_idx"] == 4
    assert entries[0]["reply"] == "the answer"


def test_workspace_prefix_and_markdown_do_not_enter_the_title():
    messages = [
        {
            "role": "user",
            "content": "[Workspace::v1: /tmp/proj]\n# See [docs](https://example.test) now",
        },
        {"role": "assistant", "content": "ok"},
    ]
    entries = outline.build_turn_outline(messages)
    assert entries[0]["title"] == "See docs now"


def test_legacy_workspace_prefix_is_stripped():
    messages = [
        {"role": "user", "content": "[Workspace: /tmp/old]\nhello"},
        {"role": "assistant", "content": "ok"},
    ]
    assert outline.build_turn_outline(messages)[0]["title"] == "hello"


def test_reply_does_not_cross_the_next_user_message():
    messages = [
        {"role": "user", "content": "Q1"},
        {"role": "assistant", "content": "A1"},
        {"role": "user", "content": "Q2"},
        {"role": "assistant", "content": "A2"},
    ]
    entries = outline.build_turn_outline(messages)
    assert [(item["title"], item["reply"]) for item in entries] == [("Q1", "A1"), ("Q2", "A2")]


def test_attachment_only_user_message_uses_filename():
    messages = [
        {"role": "user", "content": "", "attachments": [{"path": "notes/pic.png"}]},
        {"role": "assistant", "content": "seen"},
    ]
    entries = outline.build_turn_outline(messages)
    assert entries[0]["title"] == "pic.png"
    assert entries[0]["reply"] == "seen"


def test_array_content_uses_text_parts_only():
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "before "},
                {"type": "image", "url": "x"},
                {"type": "text", "text": "after"},
            ],
        }
    ]
    assert outline.build_turn_outline(messages)[0]["title"] == "before after"


def test_title_and_reply_are_cut_to_limits():
    messages = [
        {"role": "user", "content": "q" * 120},
        {"role": "assistant", "content": "a" * 200},
    ]
    entry = outline.build_turn_outline(messages)[0]
    assert len(entry["title"]) == outline.TITLE_LIMIT
    assert entry["title"] == "q" * outline.TITLE_LIMIT
    assert len(entry["reply"]) == outline.REPLY_LIMIT


def test_pick_active_turn():
    assert outline.pick_active_turn([]) is None
    assert outline.pick_active_turn(None) is None
    # Last candidate at or above the line wins.
    assert outline.pick_active_turn(
        [{"raw_idx": 1, "rel_top": -20}, {"raw_idx": 4, "rel_top": 10}, {"raw_idx": 8, "rel_top": 200}]
    ) == 4
    # All below the line: the one closest to it.
    assert outline.pick_active_turn(
        [{"raw_idx": 2, "rel_top": 200}, {"raw_idx": 5, "rel_top": 400}]
    ) == 2
    # A candidate above the line beats one sitting exactly at the viewport top.
    assert outline.pick_active_turn(
        [{"raw_idx": 3, "rel_top": -1}, {"raw_idx": 9, "rel_top": 100}]
    ) == 9


def test_scroll_top_floors_at_zero():
    assert outline.scroll_top_for_turn(10, 20, 56) == 0
    assert outline.scroll_top_for_turn(400, -80, 56) == 264
