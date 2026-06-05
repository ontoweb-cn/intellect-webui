# intellect-webui ↔ intellect-agent 协议差异分析报告

> 分析日期: 2026-06-01（**状态更新 2026-06-06**）  
> 对比基准: agent Schema v18+ ∥ webui `api/members.py` + `api/auth.py`

**2026-06-06 对齐进度：** 联合存储 P1–P4 ✅（PG 迁移、Kanban 统一、`storage_bridge`、Redis 多 worker 桥接、M4 `member_sessions`）。**本文档历史差异分析仍保留作参考**；下列 §1–§6 中部分条目（如 hex `member_id`、侧栏 PG 导入）已在后续 PR 中修复。  
**仍开放的差距：** 团队/项目管理员 UI、OAuth §9 E2E、`auth.json` 推理真源收薄、侧栏 FTS Option B、在线状态展示完善 — 见 [`README.md`](README.md) 待开发清单。

---

## 1. 数据格式差异

### 1.1 Member ID 格式

| 维度 | intellect-agent | intellect-webui | 差异 |
|------|----------------|-----------------|------|
| 格式 | `uuid.uuid4().hex[:12]` — 12 位小写 hex | `[a-z0-9][a-z0-9_-]{0,63}` — 用户自定义 slug | **不兼容** |
| 示例 | `a1b2c3d4e5f6` | `alice`, `zhang-san` | |
| 生成方式 | `MembershipDB._new_id()` 自动生成 | 用户注册时自行填写 | |
| 校验函数 | 无专门校验（由 DB 生成） | `validate_member_id()` | |

**影响**: WebUI 注册的 member_id 如果是用户自定义名称（如 `alice`），agent CLI 的 `intellect members add <login>` 接受同名参数但内部仍生成 hex id。两端生成的 member_id 格式不一致，`members` 表中的 `id` 列可能混存两种格式。

### 1.2 Member 表字段

| 字段 | agent (Schema v18) | webui 使用情况 | 差异 |
|------|-------------------|---------------|------|
| `id` | TEXT PRIMARY KEY | 使用 ✓ | |
| `display_name` | TEXT | 使用 ✓ | |
| `login_name` | TEXT | **未使用** | webui 不区分 login_name |
| `email` | TEXT | **未使用** | webui 注册流程无 email 字段 |
| `enabled` | INTEGER DEFAULT 0 | 使用 ✓ | |
| `platform` | TEXT DEFAULT 'cli' | 使用 ✓ | webui 注册的 member platform 固定为 `'webui'`? |
| `role` | TEXT DEFAULT 'member' | 使用 ✓ | owner/admin/member/guest |
| `password_hash` | TEXT | 使用 ✓ (通过 agent library) | agent 用 `sha256:hex`，webui 委托 agent |
| `password_salt` | TEXT | 使用 ✓ | agent 随机 16 字节 hex |
| `password_reset_code` | TEXT | **部分使用** | webui 改用临时密码方案（`set_member_password` + `force_password_reset`），不再依赖 reset_code |
| `password_reset_expiry` | REAL | **未使用** | CLI 仍可使用 reset_code 流程 |
| `password_set_at` | REAL | ✅ 使用 | `force_password_reset` 将 password_set_at 置 NULL 触发强制改密 |
| `failed_login_count` | INTEGER DEFAULT 0 | 使用 ✓ (webui 自有 rate limiter) | webui 用 IP 级别限流，非 DB 字段 |
| `locked_until` | REAL | **未使用** | |
| `last_active_at` | REAL | **未使用** | Schema v18 新增 |
| `last_active_platform` | TEXT | **未使用** | Schema v18 新增 |
| `online_status` | TEXT DEFAULT 'offline' | **未使用** | Schema v18 新增 |
| `created_at` | REAL NOT NULL | 使用 ✓ | |
| `updated_at` | REAL | 使用 ✓ | |

### 1.3 Team 表字段

| 字段 | agent | webui | 差异 |
|------|-------|-------|------|
| `id` | TEXT PRIMARY KEY | 使用 ✓ | |
| `slug` | TEXT NOT NULL UNIQUE | 使用 ✓ (映射为 team_id) | webui 用 slug 作为 team_id |
| `display_name` | TEXT NOT NULL | 使用 ✓ | |
| `created_by` | TEXT REFERENCES members(id) | **未使用** | webui 不记录创建者 |
| `enabled` | INTEGER DEFAULT 0 | **未使用** | webui 用 status (active/pending/archived) |
| `created_at` | REAL NOT NULL | 使用 ✓ | |
| `updated_at` | REAL | 使用 ✓ | |

### 1.4 team_memberships 表字段

| 字段 | agent | webui | 差异 |
|------|-------|-------|------|
| `id` | TEXT PRIMARY KEY | **未使用** | webui 不生成自己的 membership id |
| `team_id` | TEXT NOT NULL | 使用 ✓ | |
| `member_id` | TEXT NOT NULL | 使用 ✓ | |
| `role` | TEXT DEFAULT 'member' | **未使用** | webui 不区分 team admin/member |
| `joined_at` | REAL | 使用 ✓ (映射为 joined_at) | |
| `invited_by` | TEXT | **未使用** | |
| `status` | — (agent 无此字段) | 使用 ✓ | **agent 缺少 status 字段**（pending/active/rejected） |

### 1.5 成员认证/会话格式

| 维度 | agent | webui | 差异 |
|------|-------|-------|------|
| 会话存储 | `member_sessions` DB 表 | `.member-sessions` 文件 + Cookie | **完全不同** |
| 会话标识 | `member_sessions.id` (hex) | `intellect_member_session` cookie (opaque token) | |
| 会话 TTL | CLI 24h, Gateway 1h | 168h (7 天) 默认 | |
| 在线状态 | `member_sessions.status` + `online_status` | 无 | webui 不追踪在线状态 |
| 密码哈希 | `sha256:<hex>` + per-member salt | 委托 agent library 验证 | webui 不直接处理 |
| API Token | `imt_*` Bearer, SHA-256 哈希存储 | 相同，通过 agent library | 一致 |

### 1.6 邀请码格式

| 维度 | agent | webui |
|------|-------|-------|
| 格式 | `IM-CH-XXXXXXXX` (8 位大写 hex) | 委托 agent library |
| TTL | 604800s (7 天) | 168h (通过 agent) |
| 存储 | `member_invites` DB 表 | 通过 agent library |

---

## 2. 协议格式差异

### 2.1 认证协议

| 维度 | agent API Server | webui |
|------|-----------------|-------|
| 认证方式 | `Authorization: Bearer imt_<token>` | Cookie `intellect_member` + `intellect_member_session` |
| CSRF | 无（Bearer Token 天然防 CSRF） | SameSite=Lax Cookie + CSRF 豁免 |
| 成员解析 | 从 Bearer token 解析 member_id | 4 步 Cookie/Header 解析链 |
| 团队解析 | `X-Intellect-Team` header | Header → Cookie → agent library 回退 |
| **项目解析** | `X-Intellect-Project` header | **WebUI** — cookie/header + `RuntimeContext.project_id` ✅ |

### 2.2 API 端点对比

| 功能 | agent API Server | webui |
|------|-----------------|-------|
| 聊天 | `POST /api/sessions/{id}/chat` | `POST /api/chat/stream` (SSE) |
| 会话列表 | `GET /api/sessions` | `GET /api/sessions` |
| 成员注册 | ❌ CLI only | `POST /api/members/register` ✅ |
| 成员登录 | ❌ CLI only | `POST /api/members/login` ✅ |
| 成员登出 | ❌ CLI only | `DELETE /api/members/session` ✅ |
| 成员列表 | ❌ CLI only | `GET /api/members` ✅ |
| 成员状态 | ❌ | `GET /api/members/status` ✅ |
| 团队 CRUD | ❌ CLI only | `GET/POST /api/teams` ✅ |
| 团队加入/审批 | ❌ CLI only | `POST /api/teams/{id}/join|approve` ✅ |
| 邀请创建 | ❌ CLI only | `POST /api/members/invites` ✅ |
| 密码修改 | ❌ CLI only | `POST /api/members/me/password` ✅ |
| API Token | ❌ | `POST /api/members/tokens` ✅ |
| OAuth 关联 | ❌ | `GET /api/members/oauth/*` ✅ |
| 注册审批 | ❌ | `POST /api/members/registrations/{id}/approve` ✅ |
| **项目 CRUD** | ✅ CLI 23 个命令 | ❌ |
| **项目 Token** | ✅ `imt_p_*` | ❌ |
| **在线状态** | ✅ member_sessions 表 | ❌ |
| **RBAC** | ✅ Action enum + ROLE_PERMISSIONS | ❌ |
| **Doctor 检查** | ✅ 7 项 | ❌ |
| Passkey | ❌ | `GET /api/auth/passkey/*` ✅ |

---

## 3. 关键差异分析

### 3.1 🔴 严重：member_id 格式不兼容

Agent 自动生成的 member_id 是 12 位 hex (`a1b2c3d4e5f6`)，webui 允许用户自定义 slug (`alice`)。如果同一个 INTELLECT_HOME 同时被 CLI 和 WebUI 使用，`members` 表中会混存两种格式的 id。目前不会导致崩溃（都是合法字符串），但可能造成：

- CLI `bootstrap` 创建 `default` member (hex id)，WebUI 注册 `alice` (slug) — 两个不同的 member
- Team membership 引用 member_id 时，slug 和 hex 无法互操作

**当前状态**: WebUI delegate 给 agent library 创建 member 时，agent 会生成 hex id。但 webui 注册流程 (`POST /api/members/register`) 接受用户提供的 `member_id` 字段，如果直接传给 agent 的 `create_member()` 会覆盖自动生成的 hex id。需确认 webui 注册时是用用户输入作为 id 还是让 agent 生成。

### 3.2 🔴 严重：team_memberships 缺 status 字段

Agent 的 `team_memberships` 表只有 `role` 和 `joined_at`，没有 `status` (pending/active/rejected)。WebUI 实现了完整的 join → pending → approve/reject 流程，但 agent DB schema 无法存储 pending 状态。

**当前状态**: WebUI 通过 agent library 操作 team membership 时，pending 状态可能存储在 webui 自有逻辑中，或通过其他方式标记（如不插入 `joined_at` 表示 pending）。需要验证。

### 3.3 🟡 重要：Members Project vs Session Project

Agent 已实现完整的 **members** Project 系统（Schema v15+, CLI, `RuntimeContext.project_id`）。WebUI 现已提供 **`/api/member-projects`**、活跃项目 Cookie/header、Projects 面板与账户菜单切换，并在聊天流中设置 `agent.runtime_context`。

**不要混淆：** 侧边栏 **`/api/projects`** 仍是 **session 分组**（`projects.json`），与 members `projects/<slug>/` 工作区无关。

### 3.4 🟡 重要：在线状态未同步

Agent Schema v18 新增 `member_sessions` 表和 `online_status` 字段，CLI 和 Gateway 都会更新在线状态。WebUI 完全不读写这些数据，既不更新自己的在线状态，也不展示其他成员的在线状态。

### 3.5 🟢 次要：会话存储机制不同

Agent 使用 `member_sessions` DB 表追踪会话。WebUI 使用 `.member-sessions` 文件（通过 agent library）加上自己的 Cookie (`intellect_member_session`)。两种机制互不感知，可能导致：
- WebUI 登录在 DB 中不产生 member_sessions 记录
- Agent CLI 看不到 WebUI 的在线会话

### 3.6 🟢 次要：RBAC 未在 WebUI 执行

Agent 实现了完整的 RBAC（owner/admin/member/guest + 17 个 Action），WebUI 目前仅检查基本的成员认证状态，不执行细粒度权限控制。例如，任何已登录成员都可以创建团队，而不检查是否有 `team:create` 权限。

### 3.7 🟢 次要：字段缺失

WebUI 不支持以下 agent schema 字段：
- `members.login_name` — 不区分登录名和显示名
- `members.email` — 注册流程无邮箱
- `members.password_reset_code` / `locked_until` — 无密码重置 UI
- `members.last_active_at` / `online_status` — 无在线状态
- `team_memberships.role` — 不区分 team admin/member
- `team_memberships.invited_by` — 不记录邀请人

---

## 4. WebUI 已实现但 Agent 未实现的功能

| 功能 | webui 实现 | agent 状态 |
|------|-----------|-----------|
| Web 端成员注册 | `POST /api/members/register` | ❌ CLI only |
| Web 端成员登录 (Cookie) | `POST /api/members/login` + Cookie 设置 | ❌ CLI only |
| 团队 REST API | `GET/POST /api/teams/*` | ❌ CLI only |
| 团队加入/审批 Web UI | Teams 面板 + API | ❌ CLI only |
| 成员邀请 Web 管理 | `POST /api/members/invites` | ❌ CLI only |
| 注册审批流 | Pending → Approve/Reject | ❌ |
| API Token Web 管理 | `POST/DELETE /api/members/tokens` | ❌ CLI only |
| OAuth 身份关联 Web UI | `GET /api/members/oauth/*` | P2 规划中 |
| Passkey/WebAuthn | `GET /api/auth/passkey/*` | ❌ |
| 成员密码修改 Web UI | `POST /api/members/me/password` | ❌ CLI only |
| Provider OAuth 引导 | Codex/Anthropic OAuth 流 | ❌ 无等效功能 |

---

## 5. 开发计划建议

### Phase 1 — 对齐数据格式（降低风险）

| 任务 | 文件 | 说明 |
|------|------|------|
| 1.1 确认 member_id 生成路径 | `api/members.py`, agent library | 验证 WebUI 注册时 member_id 是用户自定义还是 agent 生成。如果用户自定义，统一为 agent 自动生成 hex id，display_name 存用户名 |
| 1.2 添加 team_memberships.status 支持 | agent `intellect_state.py` | 确认 agent schema 是否需要加 `status` 列，或 webui 用 `joined_at IS NULL` 表示 pending |
| 1.3 同步 member 表字段使用 | `api/members.py` | webui 注册时写入 `login_name`、`email`、`platform='webui'` |

### Phase 2 — 补齐 Project 支持（功能缺口）

| 任务 | 文件 | 说明 |
|------|------|------|
| 2.1–2.4 Members projects parity | `api/members.py`, `static/projects.js`, `api/streaming.py` | **Done (Jun 2026)** — see `docs/plans/projects-webui-parity.md` |

### Phase 3 — 在线状态与 RBAC

| 任务 | 文件 | 说明 |
|------|------|------|
| 3.1 登录时记录 member_session | `api/members.py` | WebUI 登录/登出时调用 agent 的 `record_session()` / `end_session()` |
| 3.2 展示成员在线状态 | `static/members.js` | 成员列表显示 online/offline + 最后活跃时间 |
| 3.3 WebUI 执行 RBAC 检查 | `api/members.py` | 团队创建、成员邀请等操作前调用 agent `authorize()` |

### Phase 4 — 补齐 Agent 缺失的 Web API

| 任务 | 说明 |
|------|------|
| 4.1 Agent REST API 对齐 | 将 webui 成熟的 members/teams REST API 模式贡献回 agent 的 API Server |
| 4.2 统一会话管理 | 用 `member_sessions` DB 表替代 `.member-sessions` 文件 |

---

## 6. 🔴 关键发现（运行时验证）

### `validate_member_id` / `validate_team_id` 在 agent 中不存在

webui 的 `api/members.py` 多处导入：
```python
from agent.membership import validate_member_id
from agent.membership import validate_team_id
```

但这两个函数在 intellect-agent (`v0.4.1`, `8fc6aba80`) 代码库中 **完全不存在**（全文搜索 0 结果）。

导入被 `try/except ImportError` 包裹：
- `resolve_member_id()` → 导入失败 → 返回 None → 成员解析回退到 cookie 路径
- `resolve_team_id()` → 同理
- 注册/邀请的 member_id 校验 → 跳过

**影响**: webui 的 multi-user 功能当前依赖 agent library 提供这些函数但 agent 尚未实现。如果 agent 安装了包含这些函数的开发版本才能完整工作。

### `store.create_member()` 的 member_id 参数行为未确认

webui 注册调用 `store.create_member(mid, status="active")`，其中 `mid` 是用户提供的 slug。
agent `MembershipDB.create_member()` 内部使用 `_new_id()` 生成 hex id，但需确认它是否：
- (a) 使用传入的参数作为 id → webui slug 存入 DB，与 CLI hex id 混存
- (b) 忽略传入参数，内部生成 hex id → webui 的 slug 被丢弃
