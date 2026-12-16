# D-AM-05 回归:_member_login_provider_id 必须从持久 identity 绑定反查
# provider——member_sessions.platform 写值恒为 "webui"(SSO 登录同样),
# 旧实现按 "oauth:" 前缀查会话永远为空 → 推理身份注入(B4/B5)永不生效。
# Hermetic:store 为最小 fake,无需 PostgreSQL/IdP。
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", "/workspace/intellect-team"))
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

import pytest  # noqa: E402

from api.members import _member_login_provider_id  # noqa: E402


class _Row:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def __getitem__(self, k):
        return self.__dict__[k]


class _FakeConn:
    """member_sessions 会话查询兜底:返回 platform=webui 的行(现状形态)。"""

    def __init__(self):
        self.queries = 0

    def execute(self, _sql, _params=None):
        self.queries += 1

        class _Cur:
            def fetchone(_self):
                return _Row(platform="webui", status="active")

        return _Cur()


class _FakeStore:
    def __init__(self, identities):
        self._identities = identities
        self.conn = _FakeConn()

    def list_identities(self, member_id):
        return list(self._identities)


def test_returns_provider_from_identity_binding():
    """存在 oauth: 绑定时反查 provider(即使会话 platform=webui)。"""
    store = _FakeStore(
        [SimpleNamespace(platform="oauth:wust-sso", external_id="sub-abc")]
    )
    assert _member_login_provider_id(store, "mem_abc") == "wust-sso"


def test_no_oauth_identity_falls_back_to_empty():
    """无 oauth: 绑定(本地密码账号)返回空——注入回退共享 key,不误判。"""
    store = _FakeStore([])
    assert _member_login_provider_id(store, "mem_abc") == ""


def test_non_oauth_identity_ignored():
    store = _FakeStore(
        [SimpleNamespace(platform="webui", external_id="x")]
    )
    assert _member_login_provider_id(store, "mem_x") == ""


def test_empty_member_id_short_circuits():
    assert _member_login_provider_id(_FakeStore([]), "") == ""
