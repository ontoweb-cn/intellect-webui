"""Session recovery SQL must be PostgreSQL-safe when using the storage bridge."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest


def test_missing_sidecar_scan_uses_postgresql_order_and_message_id(tmp_path):
    from api.session_recovery import _read_missing_sidecar_rows_from_conn

    executed: list[str] = []

    class FakeCursor:
        def __init__(self, sql: str):
            self.sql = sql

        def fetchall(self):
            if "FROM sessions" in self.sql:
                return [
                    {
                        "id": "sid-1",
                        "source": "webui",
                        "title": "T",
                        "model": "m",
                        "started_at": None,
                        "parent_session_id": None,
                        "message_count": 1,
                        "workspace": None,
                        "worktree_path": None,
                        "worktree_branch": None,
                        "worktree_repo_root": None,
                        "worktree_created_at": None,
                    }
                ]
            return [
                {"role": "user", "content": "hello", "timestamp": 1.0},
            ]

    conn = MagicMock()

    def execute(sql, params=()):
        executed.append(sql)
        return FakeCursor(sql)

    conn.execute = execute

    rows = _read_missing_sidecar_rows_from_conn(
        conn,
        tmp_path,
        session_cols={"id", "source", "title", "model", "started_at", "message_count"},
        message_cols={"session_id", "role", "content", "timestamp", "id"},
        dialect="postgresql",
    )

    assert len(rows) == 1
    assert rows[0]["messages"][0]["content"] == "hello"
    session_sql = next(sql for sql in executed if "FROM sessions" in sql)
    message_sql = next(sql for sql in executed if "FROM messages" in sql)
    assert "COALESCE(started_at, 0)" not in session_sql
    assert "NULLS LAST" in session_sql
    assert "rowid" not in message_sql.lower()
    assert "ORDER BY timestamp, id" in message_sql
