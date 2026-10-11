# intellect-webui 开发计划索引

> 最后更新: 2026-10-04（提问导航设计方案入索引）

**产品 Edition（Community / Team）**：[`../editions.md`](../editions.md) · 跨仓库架构 [agent `webui-editions-community-vs-team.md`](../../intellect-team/docs/plans/webui-editions-community-vs-team.md)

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
| `profile-management-disabled-restore.md` | Profile 管理屏蔽 — **WebUI 索引**；完整文件/函数清单见 intellect-team 同主题文档 | 📋 参考 |

## 跨仓库（intellect-team + intellect-webui）

| 计划文档 | 内容 | 状态 |
|----------|------|:---:|
| [intellect-team: `2026-06-02-multi-database-cache-mq-design.md`](../../intellect-team/docs/plans/2026-06-02-multi-database-cache-mq-design.md) | 存储 / 缓存 / 事件；§16.6 **迁移 runbook**；§10.3 单用户仅 SQLite | ✅ P1–P4 已落地（含 W4b 完整） |
| [`../troubleshooting.md`](../troubleshooting.md) § PostgreSQL | PG 依赖安装、`migrate-sqlite-to-pg`、`doctor --storage` | 📋 运维参考 |
| [`../session-isolation-rollout.md`](../session-isolation-rollout.md) | 多用户会话隔离上线检查（audit-null、migrate、冒烟） | 📋 运维 |
| [`storage-backend-isolation.md`](storage-backend-isolation.md) | SQLite/PG 互斥隔离；Phase 1–5 + P4 | ✅ 见 agent canonical |

**WebUI 工作包（agent §16.5）：** W1 ✅ → W2 ✅ → W3 ✅ → **W4b** ✅ → **W5** 读副本 + 滞后剔除 ✅ → W6 ✅。

**联合 PR 里程碑：** P1–P4 ✅（`v0.4.2`）。WebUI 近期：`78a98c53` 踢人/管理员 · `23b12a16` SOUL/企微钉钉 E2E · `0f76b0a6` CSP/CI · `9afe875d` i18n。**合并 `main` 门禁：** [oauth-qa-signoff.md](../../intellect-team/docs/plans/oauth-qa-signoff.md)。

**P2 门禁 M1–M3：** ✅ 已拍板 — [brief](../../intellect-team/docs/plans/2026-06-05-p2-gates-m1-m3-decision-brief.md)（M1=A hex，M2=B joined_at，M3=strict 默认）。  
**T1–T12 + M4：** ✅ 已拍板 — [remaining-decisions](../../intellect-team/docs/plans/2026-06-05-joint-pr-remaining-decisions.md)。  
**对齐：** `webui-agent-gap-analysis.md`、`session-member-isolation-plan.md`。

---

## 进行中 / 待开发

| 计划文档 | 内容 | 状态 |
|----------|------|:---:|
| `oauth-db-only-migration-pr-plan.md` | OAuth 只配 DB + 内置目录（企微/钉钉/飞书）+ `intellect setup` 种子 | 🔄 Settings DB 面板已落地；文档 stub 待对齐 |
| `sidebar-avatar-slow-fix.md` | Sidebar + Avatar 更新慢修复 + 团队/项目管理员 | ✅ 管理员 + 踢人 + Projects SOUL/link-team |
| `webui-agent-gap-analysis.md` | intellect-webui ↔ agent 协议差异分析 | 🔄 存储/HA 已对齐；§9 真机 QA 待签字；i18n teams/projects ✅、全量 parity 待做 |
| [oauth-device-code-msal-p3.md](../../intellect-team/docs/plans/oauth-device-code-msal-p3.md) | P3 可选：设备码流统一、Azure MSAL 原生 | 📋 规划参考 |
| `session-member-isolation-plan.md` | 多用户会话隔离加固（A–E + E.6；E.1 暂缓） | ✅ 已落地 |
| `groovy-jingling-perlis.md` | Obsidian LLM WIKI 多租户隔离 & Quartz-Vault 分站生成 | 🔄 Phase 1–2 ✅ / Phase 3 调度 ✅ / static 迁移待做 |
| `insights-scoped-analytics.md` | Insights 按个人 / 团队·项目 / Profile / 来源（CLI·Gateway）分层统计 | 📋 设计稿 |
| [`2026-10-04-webui-turn-navigator.md`](2026-10-04-webui-turn-navigator.md) | WebUI 提问导航：P0 提问刻度轨（对齐开源版 v0.7.0 Turn Navigator）+ P1 LLM 首屏建议 + P2 Ask Hint | ✅ P0/P1/P2 已实施（46+27 新测试；人工 QA 待跑） |
| `wiki-vault-browser-panel.md` | Wiki Rail 入口 + 侧栏作用域目录 + 主区 Vault 浏览与构建进度 | ✅ P1 已实现 |
| `llm-wiki-scoped-path.md` | 多租户路径隔离 + Global Wiki RBAC + Skill 更新；**✅ 已批准**，待联合 PR | ✅ 已批准 |
| `llm-wiki-global-contribution.md` | 个人 wiki → Global **审核合并**（Contributions API + admin 收件箱 + `wiki_merge`） | 📋 设计稿 M1/P2 |
| [`performance-optimization-plan.md`](performance-optimization-plan.md) | 全栈性能优化 backlog（Phase J-1～J-5：i18n/懒加载/bootstrap/虚拟滚动/存储 RFC） | 📋 待开发 |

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
- [x] **W5 / P5：** PG 读副本路由 + 滞后剔除（agent `pg_replica_pool`）
- [x] **R2/R3（P2）：** Bootstrap **默认推荐 PostgreSQL** + 可选 SQLite；迁移 `migrate-sqlite-to-pg`（含 OAuth）— agent §16.6 **W7**（WebUI）+ **W8**（`intellect doctor --storage`）+ CLI `members bootstrap --storage`
  - 本机已验证：`--dry-run` → `--apply-config` → `doctor --storage` 通过；`state.db.pre-pg-migrate.*` 备份保留
  - PG 依赖须从 **源码 checkout** 安装（见 [`troubleshooting.md`](../troubleshooting.md#postgresql-storage-migration)）；`pip install intellect-team[db-postgresql]` **无效**（包未上 PyPI）

---

### P0 — 团队/项目管理角色 ✅
- [x] 成员列表 teams/projects 显示 `id (role)`
- [x] 设置/取消团队、项目管理员 + 踢人 API/UI
- [x] 团队/项目管理员 scoped 审批

### P1 — 功能完善
- [x] 团队/项目面板基础管理（管理员、踢人、SOUL、link-team）
- [ ] 面板体验打磨（空态、批量、移动端）
- [ ] 密码重置邮件/通知
- [ ] OAuth 登录流错误提示 / provider 一致性

### P1 — Insights 分层统计（详见 `insights-scoped-analytics.md`）

> 现状：用量卡读全量 `_index.json`；Wiki 卡已租户感知；Skill 分析读全库 `state.db`。目标：与 `/api/sessions` 同款隔离 + 按来源拆分。

- [ ] **P1a** — `GET /api/insights` 接入 `session_visibility` + profile 过滤；默认 `scope=personal`
- [ ] **P1b** — Insights UI 作用域选择器 + i18n
- [ ] **P2a** — `scope=team` / `project`（含 project 可见性补齐）
- [ ] **P2b** — 按来源（WebUI / CLI / Gateway / Cron）分组与筛选
- [ ] **P3a** — `scope=profile` 全量聚合（owner/admin + `session_isolation.*` 门控）
- [ ] **P3b** — `sync_to_insights` 合并 state.db，避免双计数
- [ ] **P3c** — `GET /api/analytics` 同 scope 过滤

### P1 — Wiki / Vault 浏览面板（详见 `wiki-vault-browser-panel.md`）

> Rail Wiki 图标；侧栏按个人/团队/项目分组（显示名称）；主区 iframe 展示 Vault；构建中分阶段进度 + 轮询。

- [x] **P1a** — Rail + `panelWiki` / `mainWiki` 壳 + `GET /api/wiki/catalog`（personal）
- [x] **P1b** — 团队/项目分组 + 显示名 + 权限过滤
- [x] **P1c** — Vault iframe ready / no_vault 状态
- [x] **P1d** — 构建触发 + 进度条 + 完成后自动加载
- [ ] **P2** — Init wiki、Global 行、流式构建进度、移动端

### P2 — 性能 / 体验

> **Canonical backlog**：[`performance-optimization-plan.md`](performance-optimization-plan.md)（Phase J-1～J-5）。下列为索引摘要。

- [ ] **J-1** i18n 按需加载 + panels 懒加载 + `GET /api/bootstrap`
- [ ] **J-2** 消息真虚拟滚动 + index.html 面板惰性 DOM + 轮询合并
- [ ] **J-3** session index backfill + STREAMS 清理 + HTTP 并发治理
- [ ] **J-4** 消息存储分层 / state.db 统一（需 RFC）
- [ ] **J-5** `/health` 性能指标 + CI perf gate
- [ ] `get_status()` 双 `_store()` 连接合并
- [ ] `reload_config` 线程安全
- [x] i18n teams/projects（ja/ko/es/ru/tr/de/it/pt/fr）— `test_teams_projects_locale.py`
- [ ] i18n 全量 parity（成员审计等 ~53 key / locale）
- [ ] #2950 / #2949 renderMessages 与 visWithIdx 剩余项（见 J-2）

### LLM WIKI & Quartz Vault（多租户隔离）
- [x] **Phase 1** — WIKI 路径按 project → team → member → global 层级隔离（`resolve_wiki_target`）
- [x] **Phase 1** — WebUI `_llm_wiki_resolve_target()` 与 agent 解析对齐
- [x] **Phase 1** — Insights 面板显示 WIKI 归属范围（scope + scope_id）
- [x] **Phase 1** — llm-wiki SKILL.md 路径指令；`runtime_context.build_env_snapshot` 实现
- [ ] **Phase 1b** — **P0 联合 PR**：`inject_wiki_runtime_env` + Docker forward `WIKI_*`（见 [`llm-wiki-scoped-path.md`](llm-wiki-scoped-path.md)）
- [ ] **Phase 1b** — **Global Wiki**：`wiki/global/` 全员读、owner/admin 写 + `WIKI_WRITE_MODE`
- [ ] **Phase 1b** — `wiki.scoping: auto` + doctor 警告 legacy `WIKI_PATH`
- [ ] **Phase 2** — Skill 包更新（`skills_sync`）与 wiki 数据迁移（`intellect wiki migrate`）
- [x] **Phase 2** — Quartz 构建工具链（`quartz/build.sh` + `quartz.config.ts`）
- [x] **Phase 2** — Vault 服务端点：`/vault/` context 重定向 + `/vault/{p,t,m,g}/*` 显式路由
- [x] **Phase 2** — `POST /api/wiki/build` 构建触发 API（节流 + 并发控制）
- [x] **Phase 2** — `plugins/vault-builder/` agent 插件：`on_session_end` 自动构建
- [x] **Phase 2** — Insights 面板 "Rebuild Vault" 按钮 + 构建状态显示
- [x] **Phase 2** — `config.yaml` 新增 `vault` 配置段（routing / build_trigger / throttle 等）
- [ ] **Phase 3** — 现有 `static/vault/` 迁移到 vaults/global/ + 文档更新
- [x] **Phase 3** — Quartz 定时构建调度器（`scheduled` 模式）→ [`vault-scheduled-build-phase3.md`](vault-scheduled-build-phase3.md)

### 联合 PR 之后（非 P0 门禁）
- [ ] **OAuth §9 人工 QA** — [oauth-qa-signoff.md](../../intellect-team/docs/plans/oauth-qa-signoff.md)（自动化已覆盖子集）
- [x] **Profile 管理恢复** — `profile-management-disabled-restore.md`（2026-08-05：agent 默认已翻 true，WebUI 跨 profile 会话切换 UI 已恢复，门控保留）
- [ ] **OAuth 设备码 / MSAL** — [oauth-device-code-msal-p3.md](../../intellect-team/docs/plans/oauth-device-code-msal-p3.md)（P3 可选）
- [ ] **Deferred §17** — RAG / Graphiti / Helm（独立 PR，不进联合 train）
