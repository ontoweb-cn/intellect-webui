"""Test-only adapter that exposes a throw-away sqlite state.db fixture as a
PostgreSQL-shaped connection.

The session-store readers in ``api/agent_sessions.py`` became PostgreSQL-only
after the W2 storage migration: their SQL uses ``%s`` placeholders and expects
mapping-shaped rows. Legacy regression tests still seed a temporary
``state.db`` file. This adapter translates ``%s`` -> ``?`` and returns dict rows
so those fixture-driven tests keep exercising the real reader SQL without
requiring a PostgreSQL server or the private intellect_state package.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


class _SqliteCursor:
    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql, params=()):
        self._cur.execute(str(sql).replace("%s", "?"), tuple(params or ()))
        return self

    def fetchone(self):
        row = self._cur.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self):
        return [dict(row) for row in self._cur.fetchall()]

    def close(self):
        self._cur.close()


class SqlitePGConn:
    """sqlite connection wrapper with ``%s`` placeholders and dict rows."""

    def __init__(self, path: str | Path):
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row

    def execute(self, sql, params=()):
        return self.cursor().execute(sql, params)

    def cursor(self):
        return _SqliteCursor(self._conn.cursor())

    def close(self):
        self._conn.close()


class LegacyConnHandle:
    """Minimal stand-in for :class:`api.agent_sessions._LegacyPathDbHandle`."""

    def __init__(self, conn: SqlitePGConn):
        self._conn = conn

    def close(self):
        self._conn.close()


SESSION_COLUMNS = {
    "id": "TEXT PRIMARY KEY",
    "source": "TEXT",
    "session_source": "TEXT",
    "title": "TEXT",
    "model": "TEXT",
    "started_at": "REAL NOT NULL",
    "message_count": "INTEGER DEFAULT 0",
    "parent_session_id": "TEXT",
    "ended_at": "REAL",
    "end_reason": "TEXT",
}

MESSAGE_COLUMNS = {
    "id": "TEXT PRIMARY KEY",
    "session_id": "TEXT",
    "role": "TEXT",
    "content": "TEXT",
    "timestamp": "REAL",
}


def patch_agent_sessions_conn(monkeypatch, db_path: str | Path):
    """Make legacy ``*_for_conn`` readers open *db_path* via the adapter."""
    import api.agent_sessions as agent_sessions
    import api.storage_bridge as storage_bridge

    def _fake_conn_from_db_path(_path):
        conn = SqlitePGConn(db_path)
        return LegacyConnHandle(conn), conn

    monkeypatch.setattr(
        agent_sessions, "_conn_from_db_path", _fake_conn_from_db_path
    )
    monkeypatch.setattr(
        storage_bridge,
        "table_column_names_from_conn",
        lambda _conn, table: set(
            MESSAGE_COLUMNS if table == "messages" else SESSION_COLUMNS
        ),
    )
    agent_sessions._SESSION_COLUMNS_CACHE.clear()


def make_fake_session_db(db_path: str | Path):
    """Return a SessionDB look-alike exposing ``_conn`` and ``close()``."""
    conn = SqlitePGConn(db_path)

    class _FakeSessionDB:
        def __init__(self, inner):
            self._conn = inner

        def close(self):
            inner = self._conn
            if inner is not None:
                try:
                    inner.close()
                except Exception:
                    pass
                self._conn = None

    return _FakeSessionDB(conn)


def patch_columns(monkeypatch):
    import api.agent_sessions as agent_sessions
    import api.storage_bridge as storage_bridge

    monkeypatch.setattr(
        storage_bridge,
        "table_column_names_from_conn",
        lambda _conn, table: set(
            MESSAGE_COLUMNS if table == "messages" else SESSION_COLUMNS
        ),
    )
    agent_sessions._SESSION_COLUMNS_CACHE.clear()
