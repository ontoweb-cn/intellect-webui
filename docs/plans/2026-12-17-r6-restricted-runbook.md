# R6 受限项降级验证与联调手册（2026-12-17）

本文件对应九步交付中对 `R6-01`（前端真实浏览器走查）与 `R6-07`（KAN-1 联调）的受限记录：
本机 WebUI 运行在成员认证模式且无可用登录凭据，无法执行「已登录成员」的真实浏览器端到端走查；
代码侧已完成降级验证（单测/契约/源码守卫），真实环境复核步骤保留如下。

## 1. R6-01 前端真实浏览器走查（受限项）

### 1.1 已完成降级验证

- 后端与前端契约单测：`tests/test_chat_idempotency_redis.py`、`tests/test_opt1_continuation_lineage.py`、
  `tests/test_opt3_config_precedence.py`、`tests/test_ops2_gateway_watcher_wakeup.py`。
- 既有批次回归：批次 A（36 passed）、批次 B–E（161 passed）。
- 静态守卫：`static/messages.js` 注册 `subagent_trace` 监听并写入有界 `subagentTraces`；
  `api/streaming.py` 将 `subagent.*` 归一为 `subagent_trace` SSE 帧。

### 1.2 待联调环境执行步骤

前置：准备一个已启用的成员账号与密码/Passkey；确认 WebUI 地址（本地默认 `http://127.0.0.1:9119`）
与浏览器可访问。

| 用例组 | 操作 | 目标页断言 |
|---|---|---|
| TC-R6-01-01 登录 | 成员登录（密码与 Passkey 两条路径） | 登录后进入会话页，右上角显示成员身份 |
| TC-R6-01-02 幂等发送 | 同一聊天请求快速重复提交/断网重放 | 只产生一个 stream/session mutation，重放返回同一 `stream_id` |
| TC-R6-01-03 搜索高亮 | 搜索历史会话关键词（含内容搜索） | 搜索结果点击跳转目标页并高亮命中片段；带谱系会话显示 lineage_root_id 归属 |
| TC-R6-01-04 委派可观测 | 触发一次 `delegate_task`（可含两个子任务） | 工具卡片显示 `subagent 1/2 running → completed · <ms>`，多级嵌套显示 `↳ subagent L2`，无 prompt/参数泄漏 |
| TC-R6-01-05 屏幕阅读器 | 键盘 Tab 遍历消息操作、审批、Todo 托盘 | 焦点顺序可见、按钮有可读名称、对话框可 Esc 关闭 |
| TC-R6-01-06 归档/续写 | 归档一个带谱系会话，再从另一会话点分支 | 归档列表与搜索结果出现 `continuation_of` 字段；分支后新会话的 lineage 根指向源会话 |

截图归档目录：`tests/e2e-tests/results/r6-01/`（每例按编号命名）。

## 2. R6-07 KAN-1 真实网关联调（受限项）

### 2.1 已完成降级验证

- Rust 网关 kanban 单元/契约测试：`cargo test -p intellect-gateway --lib kanban::` → 112 passed, 0 failed, 3 ignored。
- OPS-2 网关侧新增生命周期/看门狗/租户隔离/唤醒测试：`platform::run_state`、`platform::session_wakeup`、`kanban::events` 通过。
- WebUI 侧 kanban bridge 与纯函数契约测试：`tests/test_kanban_ui_static.py` 等既有批次通过。

### 2.2 待联调环境执行步骤

前置：已登录成员会话；网关进程已按最新二进制启动（`intellect-gateway`），
`kanban dispatcher` 与 `kanban notifier` 运行中；测试数据使用 `e2e-` 前缀任务并在收尾清理。

1. 在 WebUI Kanban 看板（或任务创建页）创建 `e2e-kanban-<ts>` 任务，进入待认领状态。
2. 观察网关日志出现 `claimed`/`spawned` 事件，且 WebUI 看板无需手动刷新即可更新（事件唤醒）。
3. 等待子代理产出结果后，以已登录成员身份在看板执行审核（通过/打回）→ 观察任务进入完成/重试终态。
4. 断言：`task_events` 有 `claimed`/`completed`；run 终止后 SSE 收到 `run.completed`/`run.cancelled`；
   `webui.sessions` 收到最小 `sessions_changed` 唤醒载荷（无内容/令牌字段）。
5. 异常路径：运行中停止任务（`/stop`），确认状态进入 `stopping → cancelled` 且后续迟到完成事件不覆盖终态。

执行记录追加到 `tests/e2e-tests/results/r6-07/`。

## 3. 2026-12-17 真实环境执行记录（PG/Redis 容器 + 真实浏览器）

已在本机容器环境完成以下实走（详细证据与截图见
`tests/e2e-tests/reports/REPORT-nine-step-2-4-2026-12-17.md` §7 与
`tests/e2e-tests/results/r6-01/`、`tests/e2e-tests/results/r6-07/`）：

- **R6-01**：成员密码登录、会话导入/分支、内容搜索命中高亮跳转、归档列表与谱系字段、浏览器 Fork from here、键盘 Tab 焦点遍历均通过；
  发现并修复 `static/sessions.js` 内容搜索结果丢 `message_count`/未回退 `match_preview` 的缺陷；Passkey 未配置。
- **R6-09（委派 trace 真实浏览器验收，已通过）**：修复 `delegate_task` 工具 schema/参数解析（兼容 MCP `goal`/`tasks` 批量形状）、
  子代理生命周期 `subagent.start`/`subagent.tool`/`subagent.complete` 事件透传（含 `duration_ms`/`tool_name`），以及 WebUI
  `api/streaming.py` SSE 命名帧（`event: subagent_trace`）与 `static/messages.js`/`static/ui.js` 折叠 Activity 分组可见性。
  真实 Chrome 经 `http://localhost:9119/login?local=1` 登录（模型 `Qwen3-30B-A3B-Instruct-2507`）发起 `delegate_task`，
  DOM 依次捕获 `subagent 1/1 running → tool: read_file → completed · 3799ms`，最终回复含 `r6-trace-ok-42`，trace 文本不含
  prompt/参数；截图 `results/r6-01/TC-R6-01-04-subagent-{running,tool,complete,final}.png`（`TC-R6-01-04-subagent-trace.png`
  为完成态截图）；`cargo test -p intellect-core subagent::` 10 passed、`node --check static/{messages,ui}.js` 通过。
- **R6-07**：通过 WebUI 看板创建任务，网关 `claimed` + `spawn worker`，看板 SSE 实时更新 RUNNING/评论/心跳，浏览器点击 Done 后
  `done/completed` 且终止 worker 后终态不被迟到事件覆盖；网关初版 launchd PATH 缺 venv 导致 worker 报
  `ModuleNotFoundError: intellect_cli` 并触发 crashed/gave_up/auto-block（已观察异常路径）。
  **真实审核 worker 流程（已通过，2026-12-17 补跑）**：经 WebUI API 创建 `status='review'` 的 `e2e-kanban-review-*` 任务，网关
  `spawn_review_workers` 以 `--skills sdlc-review` 领取并 spawn worker。首次暴露本机 `~/.intellect/skills` 缺少 `sdlc-review`
  技能，worker 启动报 `Unknown skill(s): sdlc-review` 并以 exit 1 退出，触发 `crashed` 事件与重试；本机补装最小
  `~/.intellect/skills/software-development/sdlc-review/SKILL.md` 后重试成功：worker 真实调用 `kanban_show` → `kanban_comment`
  → `kanban_complete`，任务 `review → running → done`，运行记录 `status=done/outcome=completed`，事件序列
  `created → status(review) → claimed → heartbeat → commented → completed`，评论与 summary 落库；证据归档
  `results/r6-07/r6-review-task-detail.json`、`r6-review-worker.log`、`r6-review-worker-first-failed.log`。
  验证期间临时为 launchd plist PATH 注入 WebUI `.venv/bin`，结束后已恢复原 plist 并重新 bootstrap。
- **R6-08**：真实 Redis `webui.sessions` 最小载荷触发 WebUI 立即 `GET /api/sessions` 并驱动浏览器 SSE 刷新；会话导入后浏览器侧栏
  自动出现新会话；多租户隔离仍以 Rust 单测覆盖，未做双租户双实例联调。
- **R6-10**：真实 Redis（db4）上验证跨实例 claim/wait/complete/replay（响应脱敏）、conflict 409、abort 重领、principal 隔离。
- **R6-11**：容器 PG 可用后 `test_goal_command.py` + `test_storage_postgresql_smoke.py` 共 15 passed。

环境注意：本机 launchd `ai.intellect.gateway.plist` 默认 PATH 不含 WebUI `.venv/bin` 且不携带 dev-loop 密钥/OAuth 环境；
真实 kanban worker 与 OAuth 登录需在启动环境中提供 venv PATH 或 `INTELLECT_BIN`（本次验证用临时包装脚本加载 `dev-loop/env.sh` +
venv PATH，验证后已恢复原 plist）。

## 4. R6 注记

- R6-08：OPS-2 网关侧代码与单测已落地，但真实多实例/租户头下的 SSE 隔离与 `webui.sessions` 唤醒
  尚待在联调环境以双成员、双租户身份复验（本机无 Redis/多租户环境）。
- R6-09（已关闭）：真实浏览器 DOM/截图验收已完成，见 §3；`subagent_trace` 在简化工具调用折叠 Activity 分组时会把进度同步到分组标题，
  顶层委派显示 `subagent 1/1 running → tool: ... → completed · <ms>`，多级嵌套（depth>1）才显示 `↳ subagent L<n>`。
