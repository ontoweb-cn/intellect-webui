"""PostgreSQL-safe SQL helpers in api.storage_bridge."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tests.agent_gate import requires_team


def test_sessions_order_by_started_desc_postgresql():
    from api.storage_bridge import sessions_order_by_started_desc_sql

    sql = sessions_order_by_started_desc_sql(dialect="postgresql")
    assert "COALESCE(started_at, 0)" not in sql
    assert "NULLS LAST" in sql


def test_messages_order_by_avoids_rowid_on_postgresql():
    from api.storage_bridge import messages_order_by_sql

    assert messages_order_by_sql({"session_id", "role", "content"}, dialect="postgresql") == "id"
    assert (
        messages_order_by_sql(
            {"session_id", "role", "content", "timestamp", "id"},
            dialect="postgresql",
        )
        == "timestamp, id"
    )


def test_optional_column_started_at_postgresql_fallback():
    from api.storage_bridge import optional_column_sql

    expr = optional_column_sql("started_at", set(), "0", dialect="postgresql")
    assert "0" not in expr.split("AS")[0]
    assert "timestamptz" in expr


@requires_team
def test_table_column_names_from_conn_postgresql():
    from agent.storage.pg_connection import PGConnectionAdapter
    from api.storage_bridge import table_column_names_from_conn

    conn = MagicMock()
    type(conn).__name__ = PGConnectionAdapter.__name__
    conn.execute.return_value.fetchall.return_value = [
        {"column_name": "id"},
        {"column_name": "parent_session_id"},
        {"column_name": "end_reason"},
    ]
    cols = table_column_names_from_conn(conn, "sessions")
    assert cols == {"id", "parent_session_id", "end_reason"}
    executed = conn.execute.call_args[0][0]
    assert "information_schema.columns" in executed


@requires_team
def test_scoped_intellect_home_uses_context_override(monkeypatch):
    from api.storage_bridge import _scoped_intellect_home

    calls: list[tuple[str, object]] = []

    def fake_set(path):
        calls.append(("set", path))
        return "token"

    def fake_reset(token):
        calls.append(("reset", token))

    monkeypatch.setattr("intellect_constants.set_intellect_home_override", fake_set)
    monkeypatch.setattr("intellect_constants.reset_intellect_home_override", fake_reset)

    with _scoped_intellect_home("/tmp/profile-home"):
        calls.append(("inside", None))

    assert calls[0] == ("set", "/tmp/profile-home")
    assert calls[1] == ("inside", None)
    assert calls[2] == ("reset", "token")
