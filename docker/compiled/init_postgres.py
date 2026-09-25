#!/usr/bin/env python3
"""Initialize the PostgreSQL schema for the compiled two-image stack.

This helper is mounted by docker-compose.compiled.yml into a one-shot init
container that uses the compiled Agent image.  It intentionally lives outside
the runtime images so it does not add backend source files to either final
image.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any


class _QmarkCompatCursor:
    """Tiny cursor adapter for catalog seed SQL that still uses qmark binds."""

    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor
        self.rowcount = 0

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> "_QmarkCompatCursor":
        self._cursor.execute(sql.replace("?", "%s"), params)
        self.rowcount = int(getattr(self._cursor, "rowcount", 0) or 0)
        return self


def _exec_statements(cursor: Any, statements: list[str], *, label: str) -> int:
    count = 0
    for stmt in statements:
        sql = stmt.strip().rstrip(";")
        if not sql:
            continue
        cursor.execute(sql)
        count += 1
    print(f"[init-postgres] applied {count} {label} statements", flush=True)
    return count


def main() -> int:
    dsn = (os.environ.get("INTELLECT_PG_DSN") or "").strip()
    if not dsn:
        print("[init-postgres] INTELLECT_PG_DSN is required", file=sys.stderr, flush=True)
        return 2

    import psycopg2
    from agent.oauth.builtin_catalog import seed_builtin_oauth_providers
    from agent.storage.ddl_postgresql import (
        postgresql_ddl_statements,
        postgresql_fts_ddl,
        postgresql_kanban_ddl_statements,
    )
    from intellect_state import SCHEMA_VERSION

    conn = psycopg2.connect(dsn)
    conn.autocommit = True
    try:
        cur = conn.cursor()
        try:
            _exec_statements(cur, postgresql_ddl_statements(), label="core DDL")
            _exec_statements(cur, postgresql_kanban_ddl_statements(), label="kanban DDL")
            _exec_statements(cur, postgresql_fts_ddl(), label="FTS DDL")

            cur.execute("SELECT COUNT(*) FROM schema_version")
            version_rows = int(cur.fetchone()[0])
            if version_rows == 0:
                cur.execute("INSERT INTO schema_version (version) VALUES (%s)", (SCHEMA_VERSION,))
                print(f"[init-postgres] inserted schema_version={SCHEMA_VERSION}", flush=True)

            seed_stats = seed_builtin_oauth_providers(_QmarkCompatCursor(cur))

            cur.execute(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='public'"
            )
            table_count = int(cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM oauth_providers")
            oauth_count = int(cur.fetchone()[0])
        finally:
            cur.close()
    finally:
        conn.close()

    print(
        "[init-postgres] ready "
        + json.dumps(
            {
                "tables": table_count,
                "oauth_providers": oauth_count,
                "seed": seed_stats,
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
