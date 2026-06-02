# validate_member_id / validate_team_id 修复方案

> 日期: 2026-06-01
> 基于: agent v0.4.1 (`8fc6aba80`) + webui `main` (`b3382ac4`)

---

## 1. 现状总结

### 1.1 当前调用链

```
webui api/members.py
  │
  ├── from agent.membership import validate_member_id  ← 不存在 ❌
  ├── from agent.membership import validate_team_id     ← 不存在 ❌
  ├── from intellect_cli.members_http import ...        ← 整个模块不存在 ❌
  ├── from agent.member_session import ...              ← 整个模块不存在 ❌
  ├── from agent.member_credentials import ...          ← 未确认是否存在 ⚠️
  ├── from agent.members_team import ...                ← 未确认是否存在 ⚠️
  └── from agent.members_oauth import ...               ← 存在 ✅
```

所有不存在的导入都被 `try/except ImportError` 包裹，失败时静默退化。当前 webui 的 multi-user 功能在此退化路径上运行——不使用这些函数也能基本工作，但缺少格式校验层。

### 1.2 member_id 的两套体系

| 维度 | agent 内部生成 | webui 用户输入 |
|------|-------------|-------------|
| 格式 | `uuid.uuid4().hex[:12]` | `[a-z0-9][a-z0-9_-]{0,63}` |
| 示例 | `a1b2c3d4e5f6` | `alice`, `zhang-san` |
| 生成方 | `MembershipDB._new_id()` | 用户注册表单 |
| 存储位置 | `members.id` | `members.display_name` (webui 误用) |

### 1.3 webui 注册流程的实际行为

```python
# webui api/members.py L1144
mid = validate_member_id(user_input)     # 校验用户 slug "alice"
store.create_member(mid, status="active") # 传给 agent

# agent membership.py L277
def create_member(self, display_name, ...):
    member_id = self._new_id()           # 生成 hex "a1b2c3d4e5f6"
    # 用户 slug "alice" → display_name 列
    # 返回 hex "a1b2c3d4e5f6"

# webui L1164 — 丢弃返回值！
j_with_cookies(handler, {"ok": True, "member_id": mid}, ...)
# cookie 里存的是用户 slug "alice"，不是 agent 生成的 hex
```

后续 `resolve_member_id()` 用 cookie 中的 `"alice"` 查 `get_member("alice")` → `WHERE id = 'alice'` → **查不到**（因为 DB 里 id 是 hex）。

---

## 2. 修复方案

### 原则
- **member_id 由 agent 统一生成**（hex），用户不可自定义——这是 agent 已有的设计
- **display_name 用于展示**，用户注册时填写的名称存入 display_name
- **webui 不再丢弃 create_member() 的返回值**
- **login_name 用于登录**，等于 member_id（hex）或用户友好的 slug——由 agent 决定

### 2.1 agent 端修改

#### A. 新增 `validate_member_id()` 和 `validate_team_id()`

**文件**: `agent/membership.py`，在 standalone functions 区域（`_MEMBER_ID_RE` 之后）

```python
import re

# Spec v2 §3: member_id / team_id / project_id are stable slugs
_ID_SLUG_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')
_ID_MAX_LEN = 64


def validate_member_id(raw: str) -> str:
    """Validate and normalize a member_id string.

    Returns the normalized id on success.
    Raises ValueError if the id is empty, too long, contains invalid
    characters, or is a reserved name.

    This accepts *both* auto-generated hex ids (12-char lowercase hex)
    and user-chosen slugs matching the spec pattern.  It does NOT
    accept path-traversal sequences (``..``, ``/``, ``\\``).
    """
    if not raw or not isinstance(raw, str):
        raise ValueError("member_id must be a non-empty string")
    v = raw.strip()
    if not v:
        raise ValueError("member_id must not be blank")
    if len(v) > _ID_MAX_LEN:
        raise ValueError(f"member_id exceeds {_ID_MAX_LEN} characters")
    # Reject path traversal and separators before the slug regex
    if "/" in v or "\\" in v or ".." in v:
        raise ValueError("member_id contains invalid characters")
    if not _ID_SLUG_RE.match(v):
        raise ValueError(
            "member_id must start with a letter or digit and contain only "
            "lowercase letters, digits, hyphens, and underscores"
        )
    # Reject names that collide with system paths
    _RESERVED = frozenset({
        "default", "admin", "root", "system", "webui", "api",
        "template", "none", "null", "true", "false",
    })
    if v.lower() in _RESERVED:
        raise ValueError(f"member_id {v!r} is reserved")
    return v


def validate_team_id(raw: str) -> str:
    """Validate and normalize a team_id string.  Same rules as member_id."""
    if not raw or not isinstance(raw, str):
        raise ValueError("team_id must be a non-empty string")
    v = raw.strip()
    if not v:
        raise ValueError("team_id must not be blank")
    if len(v) > _ID_MAX_LEN:
        raise ValueError(f"team_id exceeds {_ID_MAX_LEN} characters")
    if "/" in v or "\\" in v or ".." in v:
        raise ValueError("team_id contains invalid characters")
    if not _ID_SLUG_RE.match(v):
        raise ValueError(
            "team_id must start with a letter or digit and contain only "
            "lowercase letters, digits, hyphens, and underscores"
        )
    return v
```

**设计决策**：
- 两个函数分开定义（而非共用一个别名），因为未来 member 和 team 可能有不同的保留字列表或长度限制
- 正则 `_ID_SLUG_RE` 与 Spec v2 完全一致：`[a-z0-9][a-z0-9_-]{0,63}`
- 显式拒绝路径遍历字符（`/`, `\\`, `..`），即使正则不会匹配它们，作为纵深防御
- 保留字列表防止与系统路径冲突

**测试**（新增 `tests/agent/test_validate_ids.py`）：

```python
class TestValidateMemberId:
    @pytest.mark.parametrize("valid", [
        "a", "alice", "zhang-san", "dev_team_01", "a1b2c3d4e5f6",
        "x" * 64,
    ])
    def test_accepts_valid_ids(self, valid):
        assert validate_member_id(valid) == valid

    @pytest.mark.parametrize("invalid,reason", [
        ("", "empty"),
        ("   ", "blank"),
        ("-foo", "starts with hyphen"),
        ("_bar", "starts with underscore"),
        ("Alice", "uppercase"),
        ("a/b", "path separator"),
        ("a\\b", "backslash"),
        ("..etc", "path traversal"),
        ("x" * 65, "too long"),
        ("admin", "reserved"),
        ("default", "reserved"),
        (None, "not a string"),
    ])
    def test_rejects_invalid_ids(self, invalid, reason):
        with pytest.raises(ValueError):
            validate_member_id(invalid)
```

#### B. `create_member()` 支持外部传入 member_id（可选）

**文件**: `agent/membership.py`，`MembershipDB.create_member()`

当前签名：
```python
def create_member(self, display_name, login_name=None, email=None,
                  platform="cli", actor_role=None) -> str | None:
```

修改为：
```python
def create_member(
    self,
    display_name: str,
    login_name: str | None = None,
    email: str | None = None,
    platform: str = "cli",
    member_id: str | None = None,       # NEW: external id override
    actor_role: str | None = None,
) -> str | None:
    if not is_members_enabled(self._config):
        return None
    if actor_role is not None and not authorize(actor_role, Action.MEMBER_INVITE):
        return None

    # Use provided id or generate one
    if member_id is not None:
        validate_member_id(member_id)  # raises ValueError on invalid
        # Check uniqueness
        existing = self.get_member(member_id)
        if existing is not None:
            raise ValueError(f"member_id {member_id!r} already exists")
    else:
        member_id = self._new_id()

    now = self._now()
    def _insert(cursor):
        cursor.execute(
            """INSERT INTO members (id, display_name, login_name, email,
               enabled, platform, created_at)
               VALUES (?, ?, ?, ?, 1, ?, ?)""",
            (member_id, display_name, login_name, email, platform, now),
        )
    self._execute_write(_insert)
    return member_id
```

**设计决策**：
- `member_id` 参数默认为 `None`，保持向后兼容——CLI 调用方不受影响
- 当外部提供 member_id 时，必须通过 `validate_member_id()` 校验
- 校验唯一性，重复时抛 `ValueError`（由调用方处理）
- 返回的始终是实际存入的 member_id（无论内部生成还是外部提供）

#### C. 同步 `get_member()` 支持按 login_name 查找

当前 `get_member(member_id)` 只查 `WHERE id = ?`。webui 注册后用户可能用 display_name 登录，需要新增按 login_name 查找的能力。已有 `get_member_by_login()`，但 webui 需要知道用哪个字段。

**决策**：不修改 `get_member()`。webui 注册后拿到 agent 返回的 hex member_id，存入 cookie。后续请求用 hex id 调用 `get_member()`。用户永远不需要记住 hex id——他们通过 OAuth 或 session 恢复身份。

---

### 2.2 webui 端修改

#### A. 注册流程：使用 agent 返回的 hex member_id

**文件**: `api/members.py`，`_post_session()` (L1132-1169) 和注册 handler (L1400+)

当前：
```python
mid = validate_member_id(str(body.get("member_id") or ""))
store = _store()
row = store.get_member(mid)
if not row:
    store.create_member(mid, status="active")  # BUG: mid is slug, not hex
# ...
j_with_cookies(handler, {"ok": True, "member_id": mid}, ...)
```

修改为：
```python
display_name = str(body.get("member_id") or body.get("display_name") or "").strip()
if not display_name:
    return bad(handler, "member_id or display_name required", 400)

store = _store()
# Try to find existing member by display_name or login
row = store.get_member_by_login(display_name)
if not row:
    try:
        hex_id = store.create_member(
            display_name=display_name,
            login_name=display_name,
            platform="webui",
        )
    except ValueError as exc:
        return bad(handler, str(exc), 400)
    if not hex_id:
        return bad(handler, "Failed to create member", 500)
else:
    hex_id = row["id"]

j_with_cookies(handler, {"ok": True, "member_id": hex_id}, ...)
```

#### B. 注册表单：区分 member_id 和 display_name

**文件**: `static/member-auth.js`

注册表单当前只收集 `member_id`。修改为：
- 收集 `display_name`（用户友好的名称，如 "Alice"）
- agent 自动生成 hex member_id，或接受用户提供的 slug 作为 login_name
- 注册成功后，前端不展示 hex id，展示 display_name

#### C. `resolve_member_id()`：适配 hex id

当前 `resolve_member_id()` 从 cookie/session 中取出 member_id 后调用 `validate_member_id()` 校验。修改为直接使用（因为 cookie 中已是 agent 返回的合法 hex id），`validate_member_id()` 仍然调用作为安全校验层。

#### D. 添加 `get_member_by_login()` 的 webui 回退

如果 webui 的 `_store()` 是 `MembershipDB` 的直接包装，则已有 `get_member_by_login()`。如果是自定义包装类，需确认是否暴露该方法。

---

### 2.3 缺失模块的处理

| 模块 | 状态 | 处理方案 |
|------|------|---------|
| `intellect_cli/members_http.py` | 不存在 | **agent 端新建**。提供 `member_cookie_name()`, `team_cookie_name()` |
| `agent/member_session.py` | 不存在 | **agent 端新建**。提供 `create_member_session()`, `resolve_member_session()`, `delete_member_session()` |
| `agent/member_credentials.py` | 待确认 | 检查是否存在；如不存在，在 agent 端新建 |
| `agent/members_team.py` | 待确认 | 检查是否存在；如不存在，在 agent 端新建 |

#### `intellect_cli/members_http.py` 最小实现

```python
"""HTTP cookie names shared between WebUI and CLI dashboard."""

def member_cookie_name() -> str:
    return "intellect_member"


def team_cookie_name() -> str:
    return "intellect_team"
```

#### `agent/member_session.py` 最小实现

```python
"""Server-side member session persistence.

Sessions are stored in {INTELLECT_HOME}/.member-sessions as a JSON file.
Each session is keyed by an opaque token (32 hex chars).
"""

import json
import os
import secrets
import time
from pathlib import Path


_SESSIONS_FILE = ".member-sessions"


def _sessions_path() -> Path:
    from intellect_cli.profiles import get_intellect_home
    return get_intellect_home() / _SESSIONS_FILE


def _load_sessions() -> dict:
    path = _sessions_path()
    if not path.exists():
        return {}
    try:
        with open(path, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_sessions(data: dict) -> None:
    path = _sessions_path()
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def member_session_cookie_name() -> str:
    return "intellect_member_session"


def create_member_session(member_id: str, ttl_hours: float = 168) -> str:
    """Create a new server-side session. Returns the session token."""
    token = secrets.token_hex(16)
    now = time.time()
    sessions = _load_sessions()
    # Prune expired sessions
    sessions = {
        k: v for k, v in sessions.items()
        if v.get("expires_at", 0) > now
    }
    sessions[token] = {
        "member_id": member_id,
        "created_at": now,
        "expires_at": now + ttl_hours * 3600,
    }
    _save_sessions(sessions)
    return token


def resolve_member_session(token: str) -> dict | None:
    """Resolve a session token. Returns {'member_id': ...} or None."""
    sessions = _load_sessions()
    entry = sessions.get(token)
    if not entry:
        return None
    if entry.get("expires_at", 0) < time.time():
        return None
    return {"member_id": entry["member_id"]}


def delete_member_session(token: str) -> None:
    sessions = _load_sessions()
    sessions.pop(token, None)
    _save_sessions(sessions)
```

---

## 3. 实施顺序

```
Phase 1 (agent):
  1.1 新增 validate_member_id() + validate_team_id() + 测试
  1.2 修改 create_member() 支持 member_id= 参数
  1.3 新建 intellect_cli/members_http.py
  1.4 新建 agent/member_session.py
  1.5 确认 member_credentials.py / members_team.py 是否存在

Phase 2 (webui):
  2.1 修改注册流程: 使用 agent 返回的 hex id
  2.2 修改注册表单: display_name vs member_id
  2.3 resolve_member_id() 适配 hex id
  2.4 移除 ImportError 静默退化（因为依赖模块已存在）

Phase 3 (集成测试):
  3.1 webui 注册 → agent 生成 hex id → cookie 存储 hex → 后续请求正常解析
  3.2 CLI bootstrap → webui 可见 CLI 创建的 member
  3.3 webui 创建 team → agent CLI 可见
```

---

## 4. 风险评估

| 风险 | 级别 | 缓解 |
|------|------|------|
| agent `create_member()` 签名变更破坏 CLI 调用方 | 低 | `member_id=None` 默认值保持向后兼容 |
| webui cookie 中 member_id 从 slug 变为 hex | 中 | 需要迁移现有 cookie——旧 cookie 中的 slug 在 `get_member()` 中查不到，用户需重新登录 |
| `.member-sessions` 文件并发写入 | 低 | 原子写入（tmp + os.replace），Python GIL 保护 |
| validate 保留字列表不完整 | 低 | 后续可扩展，当前覆盖最关键的系统路径 |
