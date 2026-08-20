"""成员管理员判定在 PostgreSQL 存储后端上的 SQL 回归测试。"""

from __future__ import annotations


class _FakeCursor:
    """记录 SQL 与参数，模拟只读查询所需的最小 DB-API 接口。"""

    def __init__(self) -> None:
        self.sql = ""
        self.params = ()

    def execute(self, sql: str, params: tuple) -> "_FakeCursor":
        self.sql = sql
        self.params = params
        return self

    def fetchone(self):
        return (1,)


class _FakeStore:
    """仅提供管理员判定函数访问的 conn 属性。"""

    def __init__(self) -> None:
        self.conn = _FakeCursor()


def test_member_admin_queries_use_postgresql_placeholders():
    """PostgreSQL 不接受 SQLite 的问号占位符，两个判定查询都必须使用 %s。"""
    from api.members import _member_is_project_admin_on_any, _member_is_team_admin_on_any

    project_store = _FakeStore()
    assert _member_is_project_admin_on_any(project_store, "member-1") is True
    assert "%s" in project_store.conn.sql
    assert "?" not in project_store.conn.sql
    assert project_store.conn.params == ("member-1",)

    team_store = _FakeStore()
    assert _member_is_team_admin_on_any(team_store, "member-1") is True
    assert "%s" in team_store.conn.sql
    assert "?" not in team_store.conn.sql
    assert team_store.conn.params == ("member-1",)
