# intellect-webui 开发计划索引

> 最后更新: 2026-06-06（**P4 / W4b** ✅；**P5 W5** 读副本 + 滞后剔除 ✅；团队/项目管理员 + 踢人 + 企业 OAuth E2E ✅）

---

## 已完成

| 计划文档 | 内容 | 状态 |
|----------|------|:---:|
| `crystalline-twirling-quilt.md` | hermes-webui 14 项修复移植 + STATE_DIR 漂移修复 | ✅ 完成 |
| `validate-id-fix-plan.md` | member_id 迁移：slug → agent hex id | ✅ 完成 |
| `webui-validate-id-dev-plan.md` | WebUI 端 validate-id 开发计划 | ✅ 完成 |
| `oauth-follow-up-tasks.md` | OAuth v0.4.1 后 agent/webui 待办与联调清单 | 🔄 人工 QA 待签字（见 agent `oauth-qa-signoff.md`） |
| `fix-code-review-bugs.md` | member_id 迁移 Code Review 7 项修复 | ✅ 完成 |
| `member-id-code-review-findings.md` | Code Review 发现的 7 项缺陷 | ✅ 完成 |
| `members-toggle-ui-plan.md` | Settings → 多用户开关 + Bootstrap 对话框 | ✅ 完成 |
| `code-review-fixes-2026-06-02.md` | 多用户开关 Code Review 8 项修复 + loopback 敏感 API 测试 | ✅ 完成 |

## 运维 / 临时门控

| 计划文档 | 内容 | 状态 |
|----------|------|:---:|
| `profile-management-disabled-restore.md` | Profile 管理屏蔽 — **WebUI 索引**；完整文件/函数清单见 intellect-agent 同主题文档 | 📋 参考 |

## 跨仓库（intellect-agent + intellect-webui）

| 计划文档 | 内容 | 状态 |
|----------|------|:---:|
| [intellect-agent: `2026-06-02-multi-database-cache-mq-design.md`](../../intellect-agent/docs/plans/2026-06-02-multi-database-cache-mq-design.md) | 存储 / 缓存 / 事件；§16.6 **迁移 runbook**；§10.3 单用户仅 SQLite | ✅ P1–P4 已落地（含 W4b 完整） |
| [`../troubleshooting.md`](../troubleshooting.md) § PostgreSQL | PG 依赖安装、`migrate-sqlite-to-pg`、`doctor --storage` | 📋 运维参考 |
| [`../session-isolation-rollout.md`](../session-isolation-rollout.md) | 多用户会话隔离上线检查（audit-null、migrate、冒烟） | 📋 运维 |
| [`storage-backend-isolation.md`](storage-backend-isolation.md) | SQLite/PG 互斥隔离；Phase 1–5 + P4 | ✅ 见 agent canonical |

**WebUI 工作包（agent §16.5）：** W1 ✅ → W2 ✅ → W3 ✅ → **W4b** ✅ → **W5** 读副本（待做）→ W6 ✅。

**联合 PR 里程碑：** P1–P4 ✅（`v0.4.2`：`ecec77496` agent / `3e8703f7` webui）。**下一里程碑 P5：** PG 读副本路由（W5）。

**P2 门禁 M1–M3：** ✅ 已拍板 — [brief](../../intellect-agent/docs/plans/2026-06-05-p2-gates-m1-m3-decision-brief.md)（M1=A hex，M2=B joined_at，M3=strict 默认）。  
**T1–T12 + M4：** ✅ 已拍板 — [remaining-decisions](../../intellect-agent/docs/plans/2026-06-05-joint-pr-remaining-decisions.md)。  
**对齐：** `webui-agent-gap-analysis.md`、`session-member-isolation-plan.md`。

---

## 进行中 / 待开发

| 计划文档 | 内容 | 状态 |
|----------|------|:---:|
| `oauth-db-only-migration-pr-plan.md` | OAuth 只配 DB + 内置目录（企微/钉钉/飞书）+ `intellect setup` 种子 — **WebUI stub** | 📋 待实施 |
| `sidebar-avatar-slow-fix.md` | Sidebar + Avatar 更新慢修复 + 团队/项目管理员 | ✅ 管理员 + 踢人 + Projects SOUL/link-team |
| `webui-agent-gap-analysis.md` | intellect-webui ↔ agent 协议差异分析 | 🔄 存储/HA 已对齐；OAuth 真机 QA / i18n 其他语言仍待做 |
| `session-member-isolation-plan.md` | 多用户会话隔离加固（A–E + E.6；E.1 暂缓） | ✅ 已落地 |

## 已完成的功能清单

### 多用户系统
- [x] Settings → Members & OAuth 多用户滑动开关
- [x] Bootstrap 对话框（成员 ID + 密码 + Teams/Projects 开关）
- [x] Bootstrap 创建成员 + owner 角色 + 密码
- [x] `members.enabled` 仅在 bootstrap 成功后写入
- [x] 单用户模式无密码时锁定多用户开关
- [x] Loopback 限制：`POST /api/config`（仅 `members.*`）、`POST /api/members/bootstrap`、远程拒绝 `POST /api/members/session`
- [x] `tests/test_loopback_sensitive_api.py` 回归上述限制
- [x] 多用户登录（member_id + 密码）
- [x] 登出（清除所有 session 跳转 /login）
- [x] Login 页面隐藏"本地开发"标签页
- [x] Avatar 显示成员 display_name

### Members 面板
- [x] Settings 风格 side-menu + 内容 panes
- [x] 账号密码修改
- [x] 三方账号绑定/解绑
- [x] API 令牌管理
- [x] 邀请审核（邀请成员 + 审批注册）
- [x] 成员列表（表格 + 操作按钮）
- [x] 防止自我停用/删除

### Agent 端补充
- [x] `MembershipStore(TeamDB)` 子类（35 个 WebUI 兼容方法）
- [x] `validate_member_id` / `validate_team_id`
- [x] `create_member(member_id=)` 参数
- [x] `members_http.py` / `member_session.py` / 桩函数
- [x] `create_member_session` 支持 `provider_id`/`external_id`

### Sidebar / UI
- [x] Members/Teams 标签根据多用户模式自动显示/隐藏
- [x] `fetchMembersStatus` 30s TTL 缓存
- [x] `renderSessionList` 提前到 `initMemberAuth` 之前
- [x] 移除重复的 `refreshUserProfileChrome` 调用
- [x] Cookie 检测乐观显示 sidebar 标签

---

## 待开发清单

### P0 — 多用户会话隔离 ✅（详见 `session-member-isolation-plan.md`）

> 阶段 A–E 已落地（E.1 物理分目录暂缓）。配置：`members.session_isolation.*`；CLI 迁移：`intellect members sessions migrate-ownership`。

### P0 — 存储 / 缓存 / 事件（联合 agent，见上方跨仓库表）

- [x] W1：`get_storage_manager(profile)` — `api/storage_bridge.py`；`state_sync` / `streaming` / `gateway_watcher` / handoff 已接线
- [x] W7：Settings 多用户 Bootstrap — PG 默认 +「测试并迁移」dry-run + SQLite 高级路径（`panels.js` + `/api/storage/*`）
- [x] W2：PG CI + 成员 schema 对齐 + `state_sync` / gateway watcher 走 PG
- [x] W2+：CLI 侧栏 / `get_state_db_session_messages` / `delete_cli_session` 经 `storage_bridge`（`read_importable_agent_session_rows_for_profile`）
- [x] W3：`kanban_bridge` → `KanbanRepository`（T1 — `migrate-kanban` + `kanban.storage=unified`）
- [x] **T6（W3 子项）：** `intellect db backup` / `backup-inspect` — tarball + manifest（含 `webui/sessions/`、`config.yaml`、PG `state.pg.dump` 或 SQLite `state.db`）
- [x] **W4b（基础）**：T5 `INTELLECT_WEBUI_WORKERS` 门禁；`events.backend=redis` 时 `webui.sessions` pub/sub 桥接
- [x] **W4b（完整）**：`webui.kanban.{board}` Redis 桥接；agent `ResponseStore` / idempotency / run status → CacheBackend；M4 `member_sessions` 多 worker DB 登录；gateway `runs.{run_id}` 事件发布
- [x] W5：读副本路由 + 滞后剔除（agent `pg_replica_pool`）
- [x] W6：`models.py` 去裸 `sqlite3`；`agent_sessions` 保留诊断路径 + `for_profile` 桥接
- [x] **侧栏搜索 Option A（联合 PR）：** 保持 `/api/sessions/search` 子串 + 文档化限制 — agent §17.1
- [x] **侧栏搜索 Option B：** `mode=fts` + hybrid JSON fallback
- [x] **M1=A：** 注册/邀请改为 agent 生成 hex（P2 前）
- [x] **T5：** `INTELLECT_WEBUI_WORKERS` 门禁 + Redis session / approval / clarify / kanban 桥接
- [x] **M4：** 多 worker 成员认证走 `member_sessions`（DB-first）
- [x] **T7：** WebUI 读 agent `config.yaml` + env（`load_config`）
- [ ] **W5 / P5：** PG 读副本路由 — [remaining-decisions](../../intellect-agent/docs/plans/2026-06-05-joint-pr-remaining-decisions.md)
- [x] **R2/R3（P2）：** Bootstrap **默认推荐 PostgreSQL** + 可选 SQLite；迁移 `migrate-sqlite-to-pg`（含 OAuth）— agent §16.6 **W7**（WebUI）+ **W8**（`intellect doctor --storage`）+ CLI `members bootstrap --storage`
  - 本机已验证：`--dry-run` → `--apply-config` → `doctor --storage` 通过；`state.db.pre-pg-migrate.*` 备份保留
  - PG 依赖须从 **源码 checkout** 安装（见 [`troubleshooting.md`](../troubleshooting.md#postgresql-storage-migration)）；`pip install intellect-agent[db-postgresql]` **无效**（包未上 PyPI）

---

### P0 — 团队/项目管理角色 ✅
- [x] 成员列表 teams/projects 显示 `id (role)`
- [x] 设置/取消团队、项目管理员 + 踢人 API/UI
- [x] 团队/项目管理员 scoped 审批

### P1 — 功能完善
- [ ] 团队面板（Teams panel）完善
- [ ] 项目面板（Projects panel）新建
- [ ] 密码重置邮件/通知
- [ ] OAuth 登录流程完善

### P2 — 性能 / 体验
- [ ] `get_status()` 双 `_store()` 连接合并
- [ ] `reload_config` 线程安全
- [ ] i18n 其他语言补全

### 联合 PR 之后（非 P0 门禁）
- [ ] **OAuth §9 联调** — `auth-json-deprecation` + `oauth-db-only` E2E（见 agent `oauth-follow-up-tasks.md`）
- [ ] **侧栏搜索 Option B** — FTS 侧栏 v2（agent §17.1，P4 稳定后可开 PR）
- [ ] **Deferred §17** — RAG / Graphiti / Helm（独立 PR，不进联合 train）
