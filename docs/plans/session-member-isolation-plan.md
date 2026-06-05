# 多用户会话隔离加固计划

> 日期: 2026-06-02（跟进全面代码分析）  
> 状态: ✅ 阶段 A–E 已落地；2026-06-05 加固 CLI 缓存/SSE/list_dir/import 旁路（E.1 物理分目录仍为可选）  
> 范围: `intellect-agent` + `intellect-webui`  
> 背景: v0.4.1 已落地 `session_visibility`、`list_sessions_rich(member_id)`、WebUI `apply_member_scope`（见 agent `2026-06-02-members-webui-hardening-design.md` §17），但生产仍可能出现「不同用户看到同一会话」——本计划补齐遗留策略、写路径与并发/前端缺口。

**用户文档（目标态）:** `docs/members-oauth-webui.md` § Loopback-only sensitive endpoints 旁将增 **Session isolation** 专节（阶段 D）。

**关联:** `tests/test_session_member_scope.py`、`agent/session_visibility.py`、`intellect_state.py`、`api/session_visibility.py`、`api/models.py`、`api/state_sync.py`

---

## 1. 问题摘要

| 现象 | 典型根因 |
|------|----------|
| 侧栏出现他人会话 | `member_id` 为 NULL 的「遗留」会话对**所有成员可见**（agent 故意兼容） |
| 新会话仍无归属 | `chat/start` 保存前未 stamp；`sync_session_start` 不写 `member_id` |
| 知道 session_id 可读写 | 过滤链 `scope is None` 时不过滤；worker 线程无 TLS |
| 换账号后打开旧聊天 | `localStorage['intellect-webui-session']` 未按成员命名空间 |
| Agent 记忆串用户 | `memory_tool` 未读 `INTELLECT_MEMBER_ID` |

**架构事实:** 所有成员共用 `{INTELLECT_HOME}/sessions/*.json` + 进程内 `SESSIONS`；隔离仅靠 `member_id` 元数据 + 请求级过滤，非物理分目录。

---

## 2. 产品决策（实施前需确认）

**原则:** 仅当 `members.enabled: true` 时适用本计划；**多用户配置下不存在 single-user 会话模式**（`member_id=None` 全量可见是迁移遗留，不是合法终态）。会话旁路**只认**全局 `members.role`（`owner` / `admin`）。注册审批与邀请仅 **owner/admin**。

| # | 问题 | 建议默认 | 影响阶段 |
|---|------|----------|----------|
| P1 | `owner` 是否默认可见全员会话？ | `owner_sees_all_sessions: true`（可配置关闭） | A |
| P2 | 全局 `admin` 是否可见全员会话？ | `admin_sees_all_sessions: false`（默认仅看自己的） | A |
| P3 | 遗留 `member_id IS NULL` 如何处理？ | 新默认 `strict`；迁移期可选 `legacy_shared_null` | A + 迁移 |
| P4 | 是否按 `team_id` 过滤侧栏？ | v1 不做；`SessionListScope.active_team_id` 已存在但未用于过滤 | E |
| P5 | WebUI 是否默认展示 CLI/Gateway 的 NULL 会话？ | 默认不展示；仅 `owner`/`admin` 在 P1/P2 开启时可看 | A |

---

## 3. 实施阶段

### 阶段 A — 策略收紧（P0，agent + webui 过滤）

**目标:** 多用户模式下 NULL 会话不再对普通成员全员可见；`scope is None` 时禁止列表裸奔。

| 任务 | 仓库 | 文件 / 模块 |
|------|------|-------------|
| [x] A.1 配置 `members.session_isolation.*` | agent | `intellect_cli/config.py` |
| [x] A.2 `session_row_visible` strict / `legacy_shared_null`；owner/admin 旁路 | agent | `agent/session_visibility.py` |
| [x] A.3 `list_sessions_rich` SQL 按策略过滤 | agent | `intellect_state.py` |
| [x] A.4 `get_session(actor_member_id=...)` 与 A.2 一致 | agent | `intellect_state.py` |
| [x] A.5 `filter_session_rows`: members 启用且 `scope is None` → 空列表 | webui | `api/session_visibility.py` |
| [x] A.6 WebUI `test_session_member_scope.py`（legacy 对 bob 隐藏） | webui | `tests/` |
| [x] A.7 agent `test_session_visibility.py` | agent | `tests/agent/` |

**验收:** 两成员各建会话列表互不可见；磁盘无 `member_id` 的 JSON 对普通成员不可见。

**预估:** 1–2 人日

---

### 阶段 B — 写路径全覆盖（P0，webui + state.db）

**目标:** 新会话与首次落盘在 JSON + `state.db` 必有 `member_id`（及 `team_id`）。

| 任务 | 仓库 | 文件 / 模块 |
|------|------|-------------|
| [x] B.1 `ensure_session_owner()`（TLS / parent / env） | webui | `api/session_visibility.py` |
| [x] B.2 `/api/session/new` | webui | `api/routes.py` |
| [x] B.3 `_prepare_chat_start_session_for_stream` + `sync_session_start` | webui | `api/routes.py` |
| [x] B.4 duplicate / btw / background / branch | webui | `api/routes.py` |
| [x] B.5 `Session.save()` + `require_member_id_on_save` | webui | `api/models.py` |
| [x] B.6 `sync_session_start` / `sync_session_usage` + `_get_state_db(profile=)` | webui | `api/state_sync.py` |
| [x] B.7 agent 已有 `INTELLECT_MEMBER_ID`（`run_agent.py` / `gateway/session.py`） | agent | 核对通过 |

**验收:** 仅 `chat/start`、不先 `session/new`，JSON 与 state.db 均有 `member_id`。

**预估:** 2 人日

---

### 阶段 C — 读路径与并发加固（P1，webui）

| 任务 | 仓库 | 文件 / 模块 |
|------|------|-------------|
| [x] C.1 `_enforce_request_session_access`：TLS 为空时用 env `INTELLECT_MEMBER_ID` 或 deny | webui | `api/session_visibility.py` |
| [x] C.2 流式 worker 传入 `SessionListScope` 快照或线程入口绑定 scope | webui | `api/routes.py`、`api/streaming.py` |
| [x] C.3 `SESSION_AGENT_CACHE` 键含 `member_id` 或命中前校验归属 | webui | `api/streaming.py`、`api/config.py` |
| [x] C.4 审计 `routes.py` 全部 `get_session(`，统一 `_get_session` 包装 | webui | `api/models.py` `get_session` → `_enforce_request_session_access` |
| [x] C.5 扩展跨成员 404 测试：rename、delete、draft、export、chat/start | webui | `tests/test_session_member_scope.py` |

**验收:** 跨成员 POST/GET 会话 API 均 404；A 流式时 B 无法 chat/start 同一 session_id。

**预估:** 2 人日

---

### 阶段 D — 前端与迁移（P1）

| 任务 | 仓库 | 文件 / 模块 |
|------|------|-------------|
| [x] D.1 `intellect-webui-session:<member_id>` 命名空间；登出清当前成员 key | webui | `static/sessions.js`、`static/boot.js`、`static/member-auth.js` |
| [x] D.2 登录/OAuth 成功后强制 `refreshChatAfterMemberContextChange` | webui | `static/login.js`、`static/member-auth.js` |
| [x] D.3 CLI `intellect members sessions migrate-ownership`（JSON + state.db） | agent | `intellect_cli/members_sessions.py` |
| [x] D.4 文档 `members-oauth-webui.md` § Session isolation | webui | `docs/members-oauth-webui.md` |
| [x] D.5 更新 spec §12.7：strict 为默认 | agent | `docs/plans/2026-05-31-profile-teams-members-projects-spec-v2.md` |

**验收:** 同浏览器 A 登出、B 登录不恢复 A 的 session id；迁移后 NULL 计数为 0 或仅 P1/P2 配置的 owner/admin 可见。

**预估:** 1–2 人日

---

### 阶段 E — 纵深防御（P2，可选）

| 任务 | 说明 |
|------|------|
| E.1（暂缓） | `{HOME}/sessions/by-member/<id>/` 物理分目录 — 元数据隔离已足够；需改索引/迁移时再单独立项 |
| E.6 ✅ | CLI 侧栏缓存按 `cli_sessions_scope_cache_token` 分成员；`list_sessions_rich(member_id=)`；SSE/list_dir/import 旁路封堵 |
| [x] E.2 | `session_row_visible` 增加 `team_id` 匹配 |
| [x] E.3 | `tools/memory_tool._resolve_current_member_id` 优先 `INTELLECT_MEMBER_ID` |
| [x] E.4 | `session_search` 工具按 member 过滤 |
| [x] E.5 | 跨成员拒绝访问审计日志（`enforce_session_access` warning） |

---

## 4. 迁移与上线 playbook

**完整清单:** [`docs/session-isolation-rollout.md`](../session-isolation-rollout.md)（含 PG、`doctor --storage`、OAuth 注册冒烟）。

1. 先合并 **A + B**（`members.session_isolation.legacy_null_visibility` 默认 `strict`）。  
2. 盘点: `intellect members sessions audit-null`（JSON + SQLite/PostgreSQL）；可选 `rg '"member_id":\s*null' $INTELLECT_HOME/sessions/*.json`  
3. 运行 **D.3** 或手工归档 `sessions/.archive/pre-members/`；`migrate-ownership --member-id <owner-hex>`  
4. `intellect doctor` / `intellect doctor --storage` — 隔离段应为 0 未归属会话  
5. 跑 §5 测试矩阵 + `tests/test_session_member_scope.py`

---

## 5. 测试矩阵（CI）

| # | 场景 | 期望 |
|---|------|------|
| 1 | A/B 各 `session/new` + rename | 列表互不可见 |
| 2 | B `GET /api/session?session_id=A` | 404 |
| 3 | B `POST /api/chat/start` with A's id | 404 |
| 4 | 仅 A `chat/start`（无 prior new） | JSON + DB 有 `member_id` |
| 5 | NULL 遗留 JSON | strict：普通成员不可见 |
| 6 | `show_cli_sessions` + NULL state.db | 不泄漏给其他成员 |
| 7 | A 登出 B 登录同浏览器 | 不恢复 A 的 localStorage session |
| 8 | A 换 team | 侧栏刷新；不可见会话则 newSession |
| 9 | Worker + wrong env | `get_session` 仍 404（阶段 C） |
| 10 | `sync_session_start` | state.db `member_id` = actor |

---

## 6. PR 拆分建议

| PR | 内容 | 阶段 |
|----|------|------|
| `session-isolation-strict-visibility` | A.1–A.7 | A |
| `session-isolation-stamp-and-sync` | B.1–B.7 | B |
| `session-isolation-enforce-and-cache` | C.1–C.5 | C |
| `session-isolation-frontend-migrate` | D.1–D.5 | D |
| `session-isolation-hardening-optional` | E.* | E |

**最快止血:** 仅合并 PR `strict-visibility` + `stamp-and-sync`（A+B）。

---

## 7. 参考代码

| 模块 | 路径 |
|------|------|
| 可见性核心 | `intellect-agent/agent/session_visibility.py` |
| WebUI 过滤 | `intellect-webui/api/session_visibility.py` |
| 会话模型 | `intellect-webui/api/models.py` |
| state.db 同步 | `intellect-webui/api/state_sync.py` |
| 成员请求上下文 | `intellect-webui/api/members.py` `bind_request_member_context` |
| 已有测试 | `intellect-webui/tests/test_session_member_scope.py` |
