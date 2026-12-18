# R6 后续项（1-6）调研笔记

日期：2026-12-17；模块：`r6-followup`；仓库：`intellect-webui` + `intellect-team`。

## 1. 运行库与基线

- WebUI 主实例：`http://localhost:9119`，`INTELLECT_HOME=/Users/simon/workspace/dev-loop/webui-home`，状态目录 `webui/sessions/`，PostgreSQL/Redis 环境来自 WebUI `.env`（值不落文档）。
- 网关：launchd `ai.intellect.gateway`，二进制来自 `intellect-team/target/debug/intellect-gateway`，监听 `127.0.0.1:8642`，实例租户 `00000000000000000000000000000000`。
- 浏览器验证：真实 Chrome（`--headless=new`）+ CDP；浏览器桥接 `browser_use` 在本次会话持续 60s 超时，按 runbook 与九步技能 R6 采用本地 CDP 驱动真实 Chrome，不伪造截图。
- 隔离宿：`/tmp/r6f-passkey`（Legacy 单用户 + `INTELLECT_WEBUI_PASSKEY=1`）仅用于 Passkey 真实验收；测试成员/团队使用 `e2e-r6f-*` 前缀。

## 2. Passkey（第 1 项）

- 开关：`api/auth.py:482-524` `are_passkeys_enabled()`（`INTELLECT_WEBUI_PASSKEY=1` 或 `webui_passkey_enabled: true`）；登录页按钮由 `/api/auth/status` 的 `passkeys_enabled` 控制（`static/login.js:581-588`）。
- 路由：`api/routes.py:9963-10049`：`/api/auth/passkey/options`、`/api/auth/passkey/login`、`/api/auth/passkey/register/options`、`/api/auth/passkey/register`；`/api/auth/status` 在 `routes.py:6330-6357`。
- 存储：`api/passkeys.py` 使用 `get_state_dir()/webui/passkeys.json` 与 `.passkey_challenges.json`，隔离状态目录可完全隔离凭据。
- 注册 UI：`static/user-profile.js:246-267` 仅 `profile.mode === 'legacy'` 显示 `btnGoPasswordless`；`static/panels.js::goPasswordless` 调用 `navigator.credentials.create` 并 POST `/api/settings` `_passwordless: true`。
- 现状差异：成员模式（`members.enabled=true`）下不展示 Passkey 注册/登录入口；Passkey 属于 Legacy 单用户流程，本轮以隔离 Legacy 实例真实验收并记 R6 注记。

## 3. 双租户/双实例（第 2 项）

- 成员/团队：`members.enabled=true`、`teams.enabled=true`；会话语义隔离由 `api/session_visibility.py::apply_member_scope_to_session_rows` 按成员/团队作用域执行；`/api/session` 跨租户返回 404 `Session not found`。
- 跨实例唤醒：`api/session_events.py` 发布 Redis `webui.sessions` 最小载荷（无会话正文）；`api/gateway_watcher.py` 订阅并唤醒，SSE `/api/sessions/events` 仅通知版本变化，数据仍经带成员 Cookie 的 `/api/sessions` 拉取。
- 网关租户头：`intellect-core/src/identity.rs::resolve_request_tenant` 读取 `X-Intellect-Tenant`（别名 `X-Tenant-Id`/`X-Intellect-Tenant-Id`），与实例租户不一致返回 `tenant_mismatch`；`api/auth/mod.rs:580` 统一接入。

## 4. 记忆提示（第 4 项 / R6-02）

- DOM：`static/index.html` `#memoryStatusHint.memory-status-hint`（样式 `static/style.css:5745-5757`）。
- 事件：`static/messages.js:2389-2396` 监听 SSE `memory_status` → `S.session.memory_status` + `renderMemoryStatusHint`；文案映射在 `static/i18n.js:181-186` / `11153-11158`。
- 远端后端：`api/streaming.py:6293-6320` `_project_backend_memory_status` 对 remote/rust/llm-service/binary fail-closed 发出 `reason=backend_external`，本地主实例每次新会话首轮即可触发真实提示。

## 5. sdlc-review 技能与缺技能降级（第 3 项）

- 网关 review 分发：`intellect-gateway/src/kanban/spawn.rs:250-314` `spawn_review_workers` 领取 `status='review'` 任务并强制加载 `sdlc-review`。
- 问题：技能既不在仓库 `skills/`，也不在本机 `~/.intellect/skills`；CLI `agent/skill_commands.py:476-522` 对缺失技能抛 `Unknown skill(s)`，真实 worker 启动即退出。
- 相关 Rust `skill_available_in_home`（本轮新增）：按 worker home 的 `skills/**/<name>/SKILL.md` 解析；缺失时省略 `--skills` 并记录 `warn` 日志，保持 worker 可运行。
- Python 对等实现：`intellect_cli/kanban_db.py::_skill_available_in_home` 与 `_default_spawn` 的 per-task skills 循环同样做门禁。

## 6. 文档与 Phase 5 P-4（第 5-6 项）

- 文档口径漂移：`runbook §4 R6-08` 仍写“本机无 Redis/多租户环境”；`followup-status` 仍写“R6-02 仍受限 / Passkey 登录仍受限”。
- Phase 5 P-4 延后项：`intellect-team/docs/plans/2026-12-17-phase-decision-review.md` 表格结论“维持无排期（D6）”，本轮补“延后归档”专节记录重启触发条件与复核命令，不改既有 D6 决策。
