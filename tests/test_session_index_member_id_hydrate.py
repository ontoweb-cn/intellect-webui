"""Sidebar index member_id must match on-disk session JSON before list filtering."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.agent_gate import requires_team


@pytest.fixture
def webui_sessions_dir(tmp_path, monkeypatch):
    """Point SESSION_DIR at a temp webui/sessions tree."""
    sessions = tmp_path / "webui" / "sessions"
    sessions.mkdir(parents=True)
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    import api.config as cfg

    monkeypatch.setattr(cfg, "SESSION_DIR", sessions)
    monkeypatch.setattr(cfg, "STATE_DIR", tmp_path / "webui")
    import api.models as models

    monkeypatch.setattr(models, "SESSION_DIR", sessions)
    monkeypatch.setattr(models, "SESSION_INDEX_FILE", sessions / "_index.json")
    return sessions


def test_hydrate_overwrites_stale_index_member_id(webui_sessions_dir):
    sid = "abc123deadbeef"
    (webui_sessions_dir / f"{sid}.json").write_text(
        json.dumps(
            {
                "session_id": sid,
                "title": "owned by samgu",
                "member_id": "samgu",
                "team_id": None,
                "created_at": 1,
                "updated_at": 2,
                "messages": [{"role": "user", "content": "hi", "timestamp": 1}],
                "tool_calls": [],
            }
        ),
        encoding="utf-8",
    )
    (webui_sessions_dir / "_index.json").write_text(
        json.dumps(
            [
                {
                    "session_id": sid,
                    "title": "owned by samgu",
                    "member_id": "simon",
                    "message_count": 1,
                    "created_at": 1,
                    "updated_at": 2,
                }
            ]
        ),
        encoding="utf-8",
    )

    from api.session_visibility import hydrate_session_rows_from_disk

    rows = hydrate_session_rows_from_disk(
        [{"session_id": sid, "member_id": "simon", "title": "owned by samgu"}]
    )
    assert rows[0]["member_id"] == "samgu"

    index = json.loads((webui_sessions_dir / "_index.json").read_text(encoding="utf-8"))
    assert index[0]["member_id"] == "samgu"


@requires_team
def test_apply_member_scope_uses_disk_member_id(webui_sessions_dir, monkeypatch):
    sid = "def456deadbeef"
    (webui_sessions_dir / f"{sid}.json").write_text(
        json.dumps(
            {
                "session_id": sid,
                "title": "samgu only",
                "member_id": "samgu",
                "created_at": 1,
                "updated_at": 2,
                "messages": [],
                "tool_calls": [],
            }
        ),
        encoding="utf-8",
    )

    from agent.session_visibility import SessionListScope
    from api.session_visibility import apply_member_scope_to_session_rows

    scope = SessionListScope(actor_member_id="simon")
    monkeypatch.setattr(
        "api.session_visibility.resolve_effective_session_scope",
        lambda _scope=None: scope,
    )
    monkeypatch.setattr(
        "api.session_visibility._visibility_config_and_store",
        lambda: ({}, None, False),
    )

    visible = apply_member_scope_to_session_rows(
        [{"session_id": sid, "member_id": "simon", "title": "samgu only"}]
    )
    assert visible == []
