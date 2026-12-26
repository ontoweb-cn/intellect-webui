"""Lineage metadata must resolve session columns on PostgreSQL connections."""

from __future__ import annotations

import sqlite3
import time
from unittest.mock import MagicMock

import pytest

from tests.agent_gate import requires_team


@requires_team
def test_session_columns_uses_information_schema_on_postgresql_adapter():
    from agent.storage.pg_connection import PGConnectionAdapter
    from api.agent_sessions import _session_columns

    conn = MagicMock()
    type(conn).__name__ = PGConnectionAdapter.__name__
    conn.execute.return_value.fetchall.return_value = [
        {"column_name": "id"},
        {"column_name": "parent_session_id"},
        {"column_name": "end_reason"},
        {"column_name": "title"},
        {"column_name": "started_at"},
    ]
    cols = _session_columns(conn)
    assert {"parent_session_id", "end_reason"}.issubset(cols)
    assert "information_schema.columns" in conn.execute.call_args[0][0]


@requires_team
def test_read_session_lineage_metadata_with_postgresql_conn(tmp_path):
    from agent.storage.pg_connection import PGConnectionAdapter
    from api.agent_sessions import read_session_lineage_metadata

    conn = MagicMock()
    type(conn).__name__ = PGConnectionAdapter.__name__
    t0 = time.time()
    conn.execute.side_effect = [
        MagicMock(
            fetchall=lambda: [
                {"column_name": "id"},
                {"column_name": "source"},
                {"column_name": "session_source"},
                {"column_name": "title"},
                {"column_name": "started_at"},
                {"column_name": "parent_session_id"},
                {"column_name": "ended_at"},
                {"column_name": "end_reason"},
            ]
        ),
        MagicMock(
            fetchall=lambda: [
                {
                    "id": "child",
                    "source": "webui",
                    "session_source": "webui",
                    "title": "Child",
                    "started_at": t0,
                    "parent_session_id": "root",
                    "ended_at": None,
                    "end_reason": None,
                }
            ]
        ),
        MagicMock(
            fetchall=lambda: [
                {
                    "id": "root",
                    "source": "webui",
                    "session_source": "webui",
                    "title": "Root",
                    "started_at": t0 - 10,
                    "parent_session_id": None,
                    "ended_at": t0 - 5,
                    "end_reason": "compression",
                }
            ]
        ),
    ]

    meta = read_session_lineage_metadata(
        tmp_path / "state.db",
        ["child"],
        _conn=conn,
    )

    assert meta["child"]["parent_session_id"] == "root"
    assert meta["child"]["_lineage_root_id"] == "root"


def test_session_columns_falls_back_to_pragma_for_sqlite(tmp_path):
    from api.agent_sessions import _session_columns

    db = tmp_path / "state.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            parent_session_id TEXT,
            end_reason TEXT
        );
        """
    )
    cols = _session_columns(conn)
    assert cols == {"id", "parent_session_id", "end_reason"}
    conn.close()
