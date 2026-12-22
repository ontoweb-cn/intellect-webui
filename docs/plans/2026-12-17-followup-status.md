# Hermes 后续计划状态与决策（2026-12-17）

配套文档：`docs/plans/2026-12-17-hermes-updates-improvement-plan.md`、`tests/e2e-tests/reports/REPORT-hermes-batches-b-e-2026-12-17.md`

## 1. 已落地（WebUI 仓）

| 条目 | 状态 | 实现/验证入口 |
|---|---|---|
| 一 近期收尾 | 完成 | R6-01/R6-03 由 toolkit `74cb479` + team `9363651b` 关闭；R6-05 两测试固定 python 后端并适配 build_agent/storage_bridge；R6-04 串行约束写入 `run-batch-a.sh`；R6-02 记忆提示已于 2026-12-17 真实浏览器亮/暗/移动端走查通过（`results/r6-followup/TC-R6F-03-*`） |
| CHAT-1 / SEARCH-1 / OPS-1 | 完成 | `api/idempotency.py`、`api/shutdown_gate.py`、`api/routes.py`、`static/{workspace,messages,sessions,ui}.js` |
| SEC-2 / SEC-3 / PERF-1 / PERF-2 | 完成 | `api/csp.py`、`api/passkeys.py`、`api/run_journal.py`、`static/sessions.js` |
| PROJ-1 / INS-1 / INS-2 / QUOTA-1 / MEM-1 / MOD-1 / UX-1 / UX-2 | 完成 | `api/routes.py`、`api/rate_limits.py`、`api/profiles.py`、`api/live_models_guard.py`、`docs/model-identity-contract.md`、前端相应文件 |
| KAN-1 / DOCK-1 / OPS-2(WebUI) | 完成 | `api/kanban_bridge.py`、`api/remote_channel_contract.py`、`docker_init.bash` |
| 评审 8 项修复 + 回归 | 完成 | 8 项修复补 `tests/test_hermes_batch_b_e_review_fixes.py`（20 例）；2026-12-22 复核：批次 A **36 passed**、批次 B–E **156 passed / 2 skipped**（W-4 移除的旧 Python 路径用例显式跳过；历史 160/161 口径已统一）；已提交推送 |
| P2 收尾 | 完成 | Passkey HTTP 路由/登录页/无密码注册接线；`test_kanban_ui_static.py` 既有 2 失败修复（43 passed）；网关重建+plist 修复重启（v0.8.18，kanban dispatcher 运行中） |
| 评审 26 项修复（2026-12-17 复审） | 完成 | 9 major + 17 minor 全量修复：`api/profile_scope.py`/`api/streaming.py`（fail-closed 作用域、技能栈、ContextVar 能力检测+环境回退）、`api/passkeys.py`/`api/routes.py`（直连 TLS 判断、Passkey 注册鉴权、日期溢出、reasoning_effort、项目 provider 绑定、跨 profile 类型与 OAuth 守卫）、`api/live_models_guard.py`（默认拒绝非全局、元数据/ULA/CGNAT 拒绝）、`api/shutdown_gate.py`/`api/updates.py`/`api/run_journal.py`/`api/idempotency.py`（先 fetch 后排水、取消后持久化、隐藏会话持久化、日志 seq 一致、abort 唤醒、在途 TTL、后台 prune）、`api/kanban_bridge.py`/`api/workspace.py`、前端 `static/{ui,sessions,panels,i18n}.js`/`style.css`；网关补齐 `set_terminal_cwd`/`reset_*` 接口；新增回归 `tests/test_review_fixes_2026_12_17.py`（17 passed）；2026-12-22 复核：批次 A **36 passed**、批次 B–E **156 passed / 2 skipped**（见 `REPORT-hermes-followup-residual-2026-12-22.md`） |

## 2. 跨仓后续（九步交付 2026-12-17 更新，r6-backlog-local 本机项已补）

- **本机可实施项补齐（2026-12-17，r6-backlog-local）**：① 成员模式 Passkey 端到端支持（`member_id` 绑定凭据、成员资料菜单注册入口、成员登录页 `#passkey-login-multi`、登录发双 Cookie + 成员本地限制、删除归属校验），真实 Chrome 虚拟认证器注册/登录 PASS（证据 `results/r6-backlog-local/r6b-member-passkey-evidence.json`，手册 `docs/r6-backlog-local-manual.md`）；② R6 夹具参数化（`fixtures/r6-followup/r6f_common.py` + `R6_*`/CLI 参数，去除绝对路径/端口/临时目录硬编码）；③ R6-08 第二网关实例本地验证 PASS（隔离 PG 容器 + 新租户 + Redis DB7 + 端口 8643，双向 `/v1/models` 租户头 200/403 `tenant_mismatch`，证据 `r6b-second-gateway-evidence.json`）；④ 三后端冒烟：`remote` 真实对话回复 `ok` PASS，`rust` 缺 `intellect-agent-rust`、`llm-service` 缺 `intellect_llm` 如实记 R6 受限（证据 `r6b-three-backends-evidence.json`）；报告 `tests/e2e-tests/reports/REPORT-r6-backlog-local-2026-12-17.md`。
- **2026-12-22 残留收口（2–4）**：R6B-02 关闭——`intellect-agent-rust` 已在 team `target/debug` 构建，新增 `r6b_rust_mock_smoke.py` 用本地 OpenAI 兼容 mock 在真实 WebUI + Chrome 下完成真实对话（PASS，`results/r6-backlog-local/r6b-rust-local-mock-evidence.json`），新增桥接测试 `tests/rust_tests/test_rust_agent_mock_provider.py`；**R6B-03 关闭（退役）**——`llm-service` 后端已退役，WebUI 移除对 `intellect_llm` Python SDK 的全部引用（`_VALID_BACKENDS` 仅保留 `rust`/`remote`，删除直通后端、gateway provider 委托与 clarify 分支，`suggestions`/`ask_hint` 改用 `api/llm_bridge.chat_completion` 标准库 HTTP 直连，删除 `api/intellect_llm_adapters.py`）；R6B-05 关闭（`test_agent_backend_config.py` 17 passed、`test_user_profile.py` 6 passed；`test_members_webui` 配置泄漏 cleanup + `conftest` 显式播种 legacy 配置 + `api/auth.py` auth 缓存按配置指纹失效）；B–E 回归口令去除旧工作区硬编码并统一为 **156 passed / 2 skipped**；报告 `tests/e2e-tests/reports/REPORT-hermes-followup-residual-2026-12-22.md`。
- **OPS-2 网关侧（已实现，R6-08 已完成双租户/双 WebUI 实例真实联调，并由 r6-backlog-local 补齐并行第二网关实例验证）**：2026-12-17 双实例（9119/9121 共享 state/PG/Redis）+ `e2e-r6f-alpha`（team alpha）/`e2e-r6f-beta`（team beta）复验：会话列表与 `/api/sessions` 互不可见、跨租户 `/api/session` 均 404、跨实例 Redis 唤醒触发 B 实例 `/api/sessions` 拉取但不泄露 A 会话、网关 `X-Intellect-Tenant` 不匹配返回 403 `tenant_mismatch`（证据 `results/r6-followup/r6f-tenant-*`）；并行第二网关实例已由 `results/r6-backlog-local/r6b-second-gateway-evidence.json` 覆盖。
  - `intellect-team/intellect-gateway/src/platform/run_state.rs`：理由 `RunStatusEnum::can_transition_to` 生命周期状态机，终态幂等（取消后迟到的 completed/failed 不再覆盖）；新增 `last_activity_at`/`cancel_requested_at` 与停滞 watchdog（`stagnation_candidates`/`cancel_stagnant_runs`，`INTELLECT_GATEWAY_RUN_STAGNATION_SECONDS` 默认 0 关闭，工具调用给 grace），并接入 `run_sweep_task`；注册/查询/中断/订阅/审批全部支持租户维度（`register_with_tenant`/`*_with_tenant`，跨租户即使 bypass 也拒绝）。
  - 事件唤醒：`intellect-gateway/src/platform/session_wakeup.rs` 在 run 完成/失败/停止时向 `webui.sessions` 发布最小 `sessions_changed` 载荷；WebUI `api/gateway_watcher.py` 订阅 Redis `webui.sessions` 立即唤醒（5s 轮询仅作兜底）；kanban dispatcher 改为 `Notify` 事件唤醒 + 间隔兜底（`kanban/events.rs`）。
  - 测试：`cargo test -p intellect-gateway --lib platform::run_state`（新增 3 个 OPS-2 用例）、`platform::session_wakeup`、`kanban::events` 全通过；`tests/test_ops2_gateway_watcher_wakeup.py` 通过。
- **KAN-1 联调（R6-07 已实走含真实审核 worker）**：2026-12-17 在容器 PG/Redis + 真实浏览器下验证：WebUI 看板创建任务 → 网关 `claimed`/`spawn worker` → 看板 SSE 自动更新 RUNNING/心跳/评论 → 浏览器 Done 后 `done/completed` 且终止 worker 后终态不被迟到事件覆盖；另观察 worker 缺 CLI 时的 crashed/gave_up/auto-block 路径。真实审核 worker 流：WebUI API 创建 `status='review'` 任务 → 网关 `spawn_review_workers` 领取并 spawn，发现并补齐本机缺失的 `sdlc-review` 技能后，worker 真实调用 `kanban_show → kanban_comment → kanban_complete`，任务 `review → running → done`，run `done/completed`，事件 `claimed/heartbeat/commented/completed` 落库（证据 `results/r6-07/r6-review-*`）。`cargo test -p intellect-gateway --lib kanban::`（112 passed）已复核；`sdlc-review` 正式技能已入仓 `intellect-team/skills/software-development/sdlc-review/SKILL.md`，Rust/Python 调度器新增技能可解析性门禁（缺技能省略 `--skills` 并告警，补 `test_kanban_spawn_skills.py`）。Passkey 已于隔离 Legacy 实例真实浏览器注册/登录通过（修复无密码登录页仍显示密码表单的 F-1；成员模式无 Passkey 入口记范围注记），详见 `REPORT-r6-followup-2026-12-17.md` 与 runbook。
- **DOCK-1 team 侧**：已核实部署清单 `intellect-team/deploy/helm/intellect/values-aiwust.yaml` 设置了 `security.allow_lazy_installs: false` 及 `intellect_DISABLE_LAZY_INSTALLS=1`/`INTELLECT_DISABLE_LAZY_INSTALLS=1`，部署面已与 WebUI fail-closed 对齐；代码默认 True 为本地开发约定（有既有单测契约），保持不变。
- **CHAT-1 多副本约束（已实现）**：`api/idempotency.py` 新增 `RedisChatStartIdempotencyStore`（Lua 原子 claim/complete/abort、按 `(principal, profile, session_id, key)` 摘要键、`max_entries` 有界 + 完成项驱逐、Redis pub/sub 唤醒等待者、完成响应白名单脱敏）；后端解析 `INTELLECT_WEBUI_IDEMPOTENCY_BACKEND=memory|redis|auto`（默认 `auto`：`events.backend=redis` 或显式 `INTELLECT_WEBUI_IDEMPOTENCY_REDIS_URL` 时自动切 Redis），Redis 不可用时 `begin` fail-closed 返回 `503 idempotency_store_unavailable`。`intellect-team/agent/webui_ha.py` 多 worker 启动门禁新增共享幂等校验，显式 `memory` 且 `INTELLECT_WEBUI_WORKERS>1` 时拒绝启动。测试：`tests/test_chat_idempotency_redis.py`（7）、`tests/agent/test_webui_ha.py` 通过。

## 3. 路线图决策（EXT-1，复审维持）

**决策：暂不实现扩展声明式消息动作模型，维持现静态注入方案。** 理由：
1. 当前扩展模型全量注入且权限为 session 级，声明式动作需服务端角色校验、核心渲染数量上限、点击重解析与过期 fail-closed，属于新子系统；
2. 现有需求的扩展入口数量与交互复杂度未达到需要 iframe/能力令牌隔离的阈值；
3. 建议触发条件：出现第三方扩展需要按角色渲染不同消息动作，或扩展数量 > 5 且需要独立权限边界时再立项；届时按 plan 中的服务端校验 + 最多 2 个核心动作 + 过期 fail-closed + 能力令牌方案实施。
4. 2026-12-17 九步交付复审：仍不满足触发条件（无按角色渲染的第三方扩展、扩展数未超阈值），维持不实现，记录于 `intellect-team/docs/plans/2026-12-17-phase-decision-review.md`。

## 3.1 Phase 5 P-4 延后项归档（2026-12-17 复核）

- Phase 5 P-4（§10.1.6 指标看板生产累计样本 / R6-F）维持 D6 无排期；看板脚本与工件已接线，缺口是生产累计观测数据而非代码。归档记录与重启触发条件见 `intellect-team/docs/plans/2026-12-17-phase-decision-review.md` §6；同日 `maintenance` 公告/回滚通道与部署模板默认值切换亦维持无排期，不改变既有决策。

## 4. Backlog（OPT-1~3，已完成）

- **OPT-1 续写谱系（已完成）**：WebUI `Session` 新增 `continuation_of` 元数据字段（`api/models.py`），随 compact/索引持久化；`/branch` 分支、CLI 续写导入（`import_cli_session`）写入该字段；归档与 `/api/sessions/search` 返回 `continuation_of` 及 `lineage_root_id` 谱系根（`api/routes.py:_attach_search_lineage`），侧栏 lineage 根回退支持 `continuation_of`。与 CLI 会话同步契约兼容：team 侧 `parent_session_id` 列不变，新字段仅是 WebUI 元数据附加，不破坏旧会话读取。测试：`tests/test_opt1_continuation_lineage.py`（5）。
- **OPT-2 委派可观测性（已完成，含 R6-09 真实浏览器验收）**：toolkit `tools/delegate_tool.py` 在 `subagent.start/complete/tool` 事件载荷增加 `started_at`/`duration_ms`/`trace`（`intellect.delegation.trace.v1`：父子 id、task_index/count、depth、model、status、tool_count、tool_name；不含 prompt/goal 文本）；`intellect-team/plugins/platforms/api_server/adapter.py` 转发为统一 `subagent.trace` SSE 帧（不转发工具参数）；WebUI `api/streaming.py` 消费并输出命名 `subagent_trace` SSE 帧，`static/messages.js` 维护有界 trace 列表并在工具卡片显示紧凑进度（简化工具调用折叠 Activity 分组时同步到分组标题）。Rust 侧补齐 `delegate_task` 的 MCP `goal`/`tasks` schema 与解析、子代理 start/tool/complete 生命周期事件及字段透传；真实 Chrome 验收见 `REPORT-nine-step-2-4-2026-12-17.md` §7。测试：`tests/agent/test_opt2_delegation_trace.py`、`tests/test_ops2_gateway_watcher_wakeup.py`、`cargo test -p intellect-core subagent::`。
- **OPT-3 INSTANCE 设置文件与环境变量优先级（已完成）**：梳理确认现状为「实例 config.yaml < 实例 .env/进程环境（env > .env） < 请求级 profile 绑定（profile config.yaml < profile .env）」，并在 `api/profiles.py` 以 `RUNTIME_ENV_PRECEDENCE` 与 `merge_runtime_env_layers()` 显式固化；`get_profile_runtime_env()` 改用该合并器，行为与线上一致（不破坏部署）。测试：`tests/test_opt3_config_precedence.py`（3）。
