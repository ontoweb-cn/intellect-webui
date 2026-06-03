"""Lazy session index hydrate — skip disk read when index row looks current."""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def webui_sessions_dir(tmp_path, monkeypatch):
    sessions = tmp_path / "webui" / "sessions"
    sessions.mkdir(parents=True)
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    import api.config as cfg
    import api.models as models

    monkeypatch.setattr(cfg, "SESSION_DIR", sessions)
    monkeypatch.setattr(models, "SESSION_DIR", sessions)
    monkeypatch.setattr(models, "SESSION_INDEX_FILE", sessions / "_index.json")
    return sessions


def test_hydrate_skips_disk_when_index_member_id_current(webui_sessions_dir, monkeypatch):
    sid = "fastpath01deadbeef"
    now = time.time()
    (webui_sessions_dir / f"{sid}.json").write_text(
        json.dumps(
            {
                "session_id": sid,
                "title": "ok",
                "member_id": "alice",
                "created_at": now,
                "updated_at": now,
                "messages": [],
                "tool_calls": [],
            }
        ),
        encoding="utf-8",
    )
    row = {
        "session_id": sid,
        "member_id": "alice",
        "updated_at": now + 10,
        "title": "ok",
    }

    mock_load = MagicMock()
    monkeypatch.setattr("api.models.Session.load_metadata_only", mock_load)

    from api.session_visibility import hydrate_session_rows_from_disk

    out = hydrate_session_rows_from_disk([row])
    assert out[0]["member_id"] == "alice"
    mock_load.assert_not_called()


def test_hydrate_reads_disk_when_index_member_id_missing(webui_sessions_dir, monkeypatch):
    sid = "missingmiddeadbeef"
    (webui_sessions_dir / f"{sid}.json").write_text(
        json.dumps(
            {
                "session_id": sid,
                "title": "from file",
                "member_id": "bob",
                "created_at": 1,
                "updated_at": 2,
                "messages": [],
                "tool_calls": [],
            }
        ),
        encoding="utf-8",
    )

    from api.session_visibility import hydrate_session_rows_from_disk

    out = hydrate_session_rows_from_disk(
        [{"session_id": sid, "title": "from file"}]
    )
    assert out[0]["member_id"] == "bob"


def test_hydrate_caps_disk_reads_per_list_request(webui_sessions_dir, monkeypatch):
    from api.session_visibility import (
        _LIST_HYDRATE_DISK_READ_CAP,
        hydrate_session_rows_from_disk,
    )

    rows = []
    for i in range(_LIST_HYDRATE_DISK_READ_CAP + 5):
        sid = f"captest{i:04d}deadbeef"
        (webui_sessions_dir / f"{sid}.json").write_text(
            json.dumps(
                {
                    "session_id": sid,
                    "member_id": f"member{i}",
                    "messages": [],
                    "tool_calls": [],
                }
            ),
            encoding="utf-8",
        )
        rows.append({"session_id": sid, "title": f"s{i}"})

    mock_load = MagicMock(
        side_effect=lambda sid: MagicMock(
            member_id=json.loads(
                (webui_sessions_dir / f"{sid}.json").read_text(encoding="utf-8")
            )["member_id"],
            team_id=None,
        )
    )
    monkeypatch.setattr("api.models.Session.load_metadata_only", mock_load)

    hydrate_session_rows_from_disk(rows)
    assert mock_load.call_count == _LIST_HYDRATE_DISK_READ_CAP
