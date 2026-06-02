# intellect-webui validate-id 开发测试计划

> 日期: 2026-06-01
> 基于: validate-id-fix-plan.md + 完整 member_id 审计
> 前提: agent 端 Phase 1.1-1.4 先完成（validate 函数 + create_member 扩展 + 4 个缺失模块）

---

## 1. 影响面总结

### 1.1 后端 Python 文件

| 文件 | member_id 引用数 | 变更类型 |
|------|:---:|------|
| `api/members.py` | 79 | 核心修改——注册、登录、cookie 设置 |
| `api/auth.py` | 5 | 读取 member_id 构建 context |
| `api/user_profile.py` | 10 | 展示 display_name，回退到 member_id |
| `api/session_visibility.py` | 6 | 会话 scope 过滤 |
| `api/routes.py` | 10 | 登录端点 + i18n 字符串 |
| `api/models.py` | 4 | Session 数据模型的 member_id 字段 |

### 1.2 前端 JS 文件

| 文件 | 变更类型 |
|------|------|
| `static/login.js` | 收集 member_id 输入 → 改为 display_name |
| `static/register.js` | 收集 member_id + 可用性检查 → 区分 display_name |
| `static/members.js` | 发送 member_id 参数 |
| `static/teams.js` | 审批/拒绝 member_id |
| `static/user-profile.js` | **展示** member_id → 改为展示 display_name |

### 1.3 测试文件

| 文件 | 变更类型 |
|------|------|
| `tests/test_members_webui.py` | 所有 slug 断言需更新 |
| `tests/test_session_member_scope.py` | member_id 格式更新 |

---

## 2. 变更清单（按文件）

### 2.1 `api/members.py` — 核心修改

#### A. `resolve_member_id()` (L323-376)

**当前**: 从 cookie/session 中取 member_id，调用 `validate_member_id()` 校验，返回校验后的值（即用户 slug）。

**修改**: 无需大改。当 agent 端 `validate_member_id()` 实现后，它会同时接受 hex id 和 slug，返回规范化后的值。cookie 中已存的 slug 在过渡期仍能通过校验。`get_member(mid)` 如果用 slug 查不到（因为 DB 中 id 是 hex），需要新增回退逻辑。

```python
# L341: 从 session data 中解析
mid = validate_member_id(str(data["member_id"]))
row = store.get_member(mid)
if not row:
    # Fallback: try by login_name (for slugs stored before migration)
    row = store.get_member_by_login(mid)
    if row:
        mid = row["id"]  # use hex id going forward
return mid
```

#### B. `_post_session()` — Loopback 登录 (L1132-1169)

**当前**: 用户输入 slug → `validate_member_id(slug)` → `store.create_member(mid, status="active")` → cookie 存 slug。

**修改**: 区分 `display_name`（用户输入）和 `member_id`（agent 生成）。

```python
def _post_session(handler, parsed, body):
    display_name = str(body.get("member_id") or "").strip()  # keep param name for compat
    if not display_name:
        return bad(handler, "member_id required", 400)
    store = _store()
    try:
        # 1. Try to find by login_name first
        row = store.get_member_by_login(display_name)
        if row:
            mid = row["id"]
        else:
            # 2. Create new member — agent generates hex id
            mid = store.create_member(
                display_name=display_name,
                login_name=display_name,
                platform="webui",
            )
    finally:
        store.close()
    # 3. Cookie stores hex id
    j_with_cookies(handler, {"ok": True, "member_id": mid}, ...)
```

#### C. `_handle_register()` — 注册 (L1400-1460)

**当前**: 用户输入 slug → `validate_member_id(slug)` → 存入。

**修改**: 同上模式——display_name 传给 agent，hex id 存 cookie。新增 `display_name` 字段到请求 body，`member_id` 字段保留作为兼容（映射为 login_name）。

#### D. `_post_member_login()` — 密码登录 (L1408+)

**当前**: `validate_member_id(member_id_raw)` → 用 slug 登录。

**修改**: 支持 hex id 和 login_name 两种登录方式。先用 `get_member()` 查 hex id，查不到再用 `get_member_by_login()` 查。

#### E. `_post_active_team()` (L1703) / `_post_team_approve()` (L1834) / `_post_team_reject()` (L1857)

**当前**: `validate_member_id(str(body.get("member_id") or ""))` 校验 team member 的 id。

**修改**: 无需大改——validate 函数接受 hex id 和 slug。

#### F. `_session_cookie_lines()` (L464-482)

**当前**: cookie 值直接使用 `member_id`（用户 slug）。

**修改**: cookie 值改为 agent 返回的 hex id。函数签名不变，调用方传入 hex id。

### 2.2 `static/login.js` — 登录表单

**当前**: 收集 `member_id` 字段，POST 到 `/api/members/login`。

**修改**: 标签改为 "Member ID or Display Name"，同时支持 hex id 和显示名登录。后端通过 login_name 回退处理。

### 2.3 `static/register.js` — 注册表单

**当前**: 收集 `member_id`（slug），实时检查可用性。

**修改**:
- 新增 `display_name` 字段（用户友好的显示名）
- `member_id` 字段保留但标注为 "可选，留空自动生成"
- 可用性检查改为检查 `display_name`（映射到 login_name）
- 注册成功后的响应中不再展示 hex member_id

### 2.4 `static/user-profile.js` — 用户下拉菜单

**当前**: 展示 `profile.member_id`。

**修改**: 优先展示 `profile.display_name`，仅当 display_name 为空时回退到 member_id。`subEl.textContent` 不再展示 hex id，改为展示 display_name。

### 2.5 `static/teams.js` — 团队管理

**当前**: 批准/拒绝时发送 `member_id`。

**修改**: 无需修改——API 接受 hex id 和 slug。

### 2.6 `api/routes.py` — 登录端点

**当前**: L7133-7204 有独立的 login handler，重复了 members.py 的逻辑。

**修改**: 统一登录入口，routes.py 的 login handler 委托给 members.py。

---

## 3. 向后兼容策略

迁移期间新旧 member_id 格式共存：

| 场景 | 处理 |
|------|------|
| 旧 cookie 中有 slug | `resolve_member_id()` 用 `get_member_by_login()` 回退查找，找到后更新 cookie 为 hex id |
| 新 cookie 中有 hex id | `get_member()` 直接命中 |
| 旧注册表单（只有 member_id 字段） | 后端映射为 login_name |
| API 响应中的 member_id | 返回 hex id（agent 权威值） |
| 前端展示 | 始终展示 display_name，不展示 hex id |

---

## 4. 测试计划

### 4.1 单元测试（agent 端完成后可运行）

#### 测试文件: `tests/test_member_id_migration.py`（新建）

| 测试 | 场景 | 预期 |
|------|------|------|
| `test_resolve_hex_id_from_session` | 会话中 member_id 是 hex，get_member 命中 | 返回 hex id |
| `test_resolve_slug_falls_back_to_login` | 会话中 member_id 是 slug，get_member 返回 None，get_member_by_login 命中 | 返回 hex id |
| `test_resolve_unknown_slug_returns_none` | slug 既不是 id 也不是 login_name | 返回 None |
| `test_register_returns_hex_id` | POST /api/members/register | 响应中 member_id 是 12 位 hex |
| `test_register_cookie_stores_hex` | 注册成功 | Set-Cookie 中 intellect_member 值是 hex |
| `test_login_with_display_name` | 用 display_name（=login_name）登录 | 成功 |
| `test_login_with_hex_id` | 用 hex member_id 登录 | 成功 |
| `test_login_with_unknown_id` | 用不存在的 id 登录 | 401 |
| `test_loopback_creates_with_display_name` | POST /api/members/session {"member_id": "Alice"} | DB 中 display_name="Alice"，id=hex |
| `test_duplicate_display_name_ok` | 两个用户注册相同的 display_name | 第二个成功（login_name 唯一性由 agent 处理？），或明确报错 |
| `test_api_response_member_id_is_hex` | 多个 API 端点 | member_id 字段始终是 hex |
| `test_frontend_displays_display_name` | user-profile 端点 | display_name 优先于 member_id |

#### 测试文件: `tests/test_members_webui.py`（更新现有）

所有使用 `"alice"`, `"bob"` 等 slug 作为 member_id 的断言，改为：
- 先通过 agent 创建 member（得到 hex id）
- 断言中使用 hex id

### 4.2 集成测试

| 测试 | 步骤 | 验证点 |
|------|------|--------|
| 新旧共存 | 1. 用旧版 webui 注册 "alice" → 2. 升级 webui → 3. 用 "alice" 登录 | 自动迁移，cookie 更新为 hex |
| CLI ↔ WebUI | 1. `intellect members add alice` → 2. webui 登录 "alice" | webui 能查到 CLI 创建的 member |
| OAuth | 1. 通过 Google OAuth 登录 → 2. 查看 member_id | hex id 正确关联 |
| Team 跨平台 | 1. CLI 创建 team → 2. webui 加入 team → 3. CLI 查看成员 | member_id 一致 |

### 4.3 前端测试

| 测试 | 验证 |
|------|------|
| 注册表单 | display_name 和 member_id 字段正确渲染 |
| 用户下拉 | 显示 display_name 而非 hex id |
| 团队审批 | member_id 参数正确编码 |

---

## 5. 实施步骤

```
Day 1 (agent 端):
  □ 1.1 实现 validate_member_id/validate_team_id + 测试    (2h)
  □ 1.2 扩展 create_member(member_id=...) + 测试           (1h)
  □ 1.3 新建 intellect_cli/members_http.py                 (0.5h)
  □ 1.4 新建 agent/member_session.py + 测试                (2h)
  □ 1.5 确认 member_credentials/members_team 是否存在       (0.5h)

Day 2 (webui 后端):
  □ 2.1 修改 _post_session 注册流程                        (1h)
  □ 2.2 修改 _handle_register 注册流程                     (1h)
  □ 2.3 修改 _post_member_login 支持 hex+login_name         (1h)
  □ 2.4 resolve_member_id 添加 login_name 回退              (0.5h)
  □ 2.5 移除 ImportError 静默退化（依赖模块已存在）         (0.5h)

Day 3 (webui 前端 + 测试):
  □ 3.1 修改 login.js 标签和提示                           (0.5h)
  □ 3.2 修改 register.js 字段                              (1h)
  □ 3.3 修改 user-profile.js 展示逻辑                       (0.5h)
  □ 3.4 编写 test_member_id_migration.py                   (2h)
  □ 3.5 更新 test_members_webui.py                         (1h)

Day 4 (集成 + 回归):
  □ 4.1 端到端测试 webui 注册 ↔ CLI                        (1h)
  □ 4.2 运行全量测试套件                                    (0.5h)
  □ 4.3 修复回归问题                                        (2h)
```

---

## 6. 风险与缓解

| 风险 | 概率 | 缓解 |
|------|------|------|
| 旧 cookie 中的 slug 在 get_member_by_login 也查不到 | 中 | 降级：提示用户重新登录 |
| agent create_member 签名变更影响 CLI | 低 | member_id=None 默认值保持兼容 |
| 前端硬编码了 member_id 展示 | 中 | user-profile.js 优先展示 display_name |
| 测试数据中大量 slug 断言需更新 | 高 | 分批次更新，先让 agent 端测试通过 |
| 注册表单 UX 变更用户困惑 | 低 | 保留 member_id 输入框但标注"可选" |
