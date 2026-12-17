# 交付报告：hermes-batches-b-e（批次 B–E + 一/五 收尾）

- 日期：2026-12-17
- 仓库/分支：`/Users/simon/workspace/intellect-webui` · `simon`（基线 `62bc75e`；本轮改动尚未提交）
- 方案：`docs/plans/2026-12-17-hermes-updates-improvement-plan.md`（§三~§七）
- 状态与决策：`docs/plans/2026-12-17-followup-status.md`
- 手册：`docs/hermes-batches-b-e-manual.md`、契约 `docs/model-identity-contract.md`
- Spec：`tests/e2e-tests/spec/hermes-batches-b-e-spec.md`
- 大纲/用例/夹具：`tests/e2e-tests/{outline,cases/hermes-batches-b-e,fixtures/hermes-batches-b-e}/`
- 执行日志：`tests/e2e-tests/results/hermes-batches-b-e/execution-20261217-100553.log`

## 1. 结论摘要（条目 × 实现 × 验收证据）

| 条目 | 实现摘要 | 验收证据（用例文件） |
|---|---|---|
| 一 近期收尾 | R6-01/R6-03 由 toolkit `74cb479` + team `9363651b` 关闭；R6-05 两既有测试固定 python 后端并适配 `build_agent`/`storage_bridge`；R6-04 串行约束写入 `run-batch-a.sh`；R6-02 记受限 | 两测试复跑通过；批次 A 套件 44 passed / 2 skipped |
| B CHAT-1 | `api/idempotency.py`（进程内有界 LRU 1024/TTL 900s/等待 10s）+ `_handle_chat_start` 接入：作用域 `(principal, effective_profile, session_id, key)`、canonical 白名单指纹、409 conflict / 409 in-flight + Retry-After / 429 capacity、仅 2xx 带 `stream_id` 完成、响应白名单脱敏；前端 `api()` 幂等重试与 409 友好文案 | `test_hermes_batch_b_chat_idempotency.py`（14 例） |
| B SEARCH-1 | FTS 与全历史子串搜索统一返回 `match_message_idx`/`match_message_id`；前端 `jumpToMessageIndex` 校验 query、展开历史窗口、滚动 + `<mark>` 高亮 + 4s 边框，过期响应不覆盖 live transcript | `test_hermes_batch_b_search_jump.py`（4 例） |
| B OPS-1 | `api/shutdown_gate.py`：准入栅栏（POST 分发器 5 路径 503 + 内部 start 二次检查）、SIGTERM/SIGINT 幂等 handler、可配 90s 有界排空、超时持久化 interrupted；`apply_force_update(drain=)` 审计 + 排空，`/api/updates/force` 读取 drain | `test_hermes_batch_b_ops1_shutdown.py`（7 例） |
| C SEC-2 | `api/csp.py` 统一 CSP builder（应用/Report-Only/预览沙箱），默认 `img-src 'self' data: blob:`；`INTELLECT_WEBUI_CSP_IMG_EXTRA` 整值校验、非法整值忽略并告警；回滚 `INTELLECT_WEBUI_CSP_IMG_ALLOW_HTTPS=1` | `test_hermes_batch_c_sec2_csp.py`（6 例）+ 既有 CSP 回归（issue1909/2901/1112/pwa_manifest） |
| C SEC-3 | `api/passkeys.py`：可信代理才采信 XFP/XFH；Host 解析校验；RPID 后缀约束与 `INTELLECT_WEBUI_PASSKEY_RP_ID`/`_ORIGINS` 白名单（全非法拒绝）；COSE/载荷校验，畸形注册 400 / 登录 401；`PasskeyError.status` | `test_hermes_batch_c_sec3_passkeys.py`（7 例） |
| C PERF-1 | `api/run_journal.py`：TTL/每会话 run 数/字节保留（默认 7 天/40 个/256MB，<=0 关闭），归档移动不删除、活跃/持锁/非终态跳过；偏移索引增量构建 + 半行容忍 + inode 变化重建，`read_run_events(after_seq=)` 仅读增量 | `test_hermes_batch_c_perf1_journal.py`（7 例）+ `test_run_journal.py` |
| C PERF-2 | 侧栏 `_sessionListRenderSignatureFor` 前置短路避免 `innerHTML=''` 重建；gateway 兜底轮询签名比对、空闲退避至最多 300s、`document.hidden` 跳过、递归 `setTimeout` | `test_hermes_batch_c_perf2_sidebar.py`（2 例） |
| D PROJ-1 | 项目新增 `workspaces/default_workspace/model/model_provider/reasoning_effort`；`POST /api/projects/bind` 校验 workspace 受信/列表≤32/长度/推理档位/活跃 profile 404；新建会话预填默认工作区、模型与推理档位 | `test_hermes_batch_d_proj1.py`（4 例） |
| D UX-1/2 | opt-in 屏幕阅读器模式 + `announceA11y` + 模态 inert/焦点归还；会话行中键/⌘ 新标签；移动相机采集与 44px 触控；对话内 Todos 托盘开关并抑制侧栏双入口（localStorage 显式 `'1'/'0'`） | `test_hermes_batch_d_ux.py`（3 例） |
| D INS-1/2 | `_handle_insights` 成员作用域过滤；`start/end` 本地时区闭区间（非法/单边/逆序/超 3660 天回退 days）；新增 cache read/write 与命中率（`prompt = input + cache_read + cache_write`）；前端自定义日期控件 | `test_hermes_batch_d_insights.py`（5 例）+ `test_insights.py` |
| D QUOTA-1 | `api/rate_limits.py` 解析 `x-ratelimit-*`/`anthropic-ratelimit-*`/`retry-after`（边界校验、profile/凭据隔离、永不抛错）；`get_provider_quota` 快照兜底；前端窗口/hover 渲染 | `test_hermes_batch_d_quota1.py`（6 例） |
| D MEM-1 | `api/profiles.py` profile 级技能统计缓存（默认 TTL 300s，clamp 5–3600），stale-while-revalidate 单飞刷新；创建/删除失效 | `test_hermes_batch_d_mem1.py`（6 例） |
| D MOD-1 | `_LIVE_MODELS_CACHE` 键含 `(active_profile, member_id, provider, credential_fingerprint)`，profile 解析失败 fail-closed；`api/live_models_guard.py` SSRF 防护（禁 metadata/link-local/reserved/userinfo/重定向，响应≤2MiB，私网默认允许可禁）；凭据变更清缓存；契约文档 | `test_hermes_batch_d_mod1.py`（5 例）+ `test_live_models_ttl_cache.py` |
| E KAN-1 | `BOARD_COLUMNS` 增加 `review`；`request_review` 状态机与 `review_requested` 事件（拒绝重复/running/claimed/已完成/归档）；review 不可直接 done 绕过；前端状态下拉、编辑、详情按钮与 i18n 支持 review | `test_hermes_batch_e_kanban_ops2_dock1.py`（5 例） |
| E OPS-2 | `api/remote_channel_contract.py`：通道生命周期（terminal 不可覆盖、取消对账）、停滞阈值（默认 0 关闭）、最小唤醒载荷；网关侧联调留待跨仓 | 同上 |
| E DOCK-1 | WebUI `docker_init.bash` 缺 `.deps_installed` 默认 fail-closed 并提示重建（`INTELLECT_WEBUI_ALLOW_RUNTIME_INSTALL=1` 开发绕过）+ `umask 077`；team lazy default 保持（见状态文档） | 同上 |
| E EXT-1/OPT-1~3 | EXT-1 决策暂不实现（维持现静态注入）；OPT-1~3 记入 `docs/plans/2026-12-17-followup-status.md` Backlog | 状态文档 |

## 2. 用例执行结果

执行口令：`bash tests/e2e-tests/fixtures/hermes-batches-b-e/run-batches-b-e.sh`
（单进程串行；带 `PYTHONPATH=intellect-toolkit:intellect-team`，见 R6-05）

| 阶段 | 日志/命令 | 结果 |
|---|---|---|
| 批次 B–E 新测试 + 相关既有回归（23 文件） | `results/hermes-batches-b-e/execution-20261217-100553.log` | **140 passed in 9.60s**（exit 0） |
| 其中 B–E 新增 14 个测试文件 | 同上 | 81 例全部通过（B 25 / C 22 / D 29 / E 5） |
| 其中既有回归 10 个文件 | 同上 | 59 例通过（run_journal / inflight / issue1897 / issue2965 / CSP 4 件 / live_models / insights） |
| 定向全量回归（新套件 + 更多既有文件） | `python3 -m pytest -q --tb=no ...` | **225 passed, 2 failed**；2 失败均为 HEAD 既有 `test_kanban_ui_static.py`（见 R6-03） |
| 批次 A 套件（不带 PYTHONPATH） | `bash tests/e2e-tests/fixtures/hermes-batch-a/run-batch-a.sh` | **44 passed, 2 skipped** |
| i18n parity 单测 | `pytest tests/test_kanban_ui_static.py::test_kanban_locale_parity` | **1 passed** |
| 静态校验 | `node --check static/*.js`；`python3 -m py_compile` 修改 py | 全部通过 |

## 3. 交付物清单

| 类别 | 路径 |
|---|---|
| 新增代码 | `api/idempotency.py`、`api/shutdown_gate.py`、`api/csp.py`、`api/rate_limits.py`、`api/live_models_guard.py`、`api/remote_channel_contract.py` |
| 修改代码 | `api/routes.py`、`api/helpers.py`、`api/passkeys.py`、`api/updates.py`、`api/run_journal.py`、`api/profiles.py`、`api/providers.py`、`api/kanban_bridge.py`、`api/config.py`、`server.py`、`docker_init.bash` |
| 前端 | `static/{workspace,messages,sessions,ui,panels,boot,i18n}.js`、`static/index.html`、`static/style.css` |
| 回归测试 | `tests/test_hermes_batch_{b,c,d,e}_*.py`（14 文件、81 例）；既有测试修复 `test_issue1897`、`test_issue2965`、`test_issue1112`、`test_pwa_manifest_csp` |
| 测试资产 | `tests/e2e-tests/outline/hermes-batches-b-e{,-research}.md`、`cases/hermes-batches-b-e/TC-BE.md`、`fixtures/hermes-batches-b-e/run-batches-b-e.sh`、`spec/hermes-batches-b-e-spec.md`、`results/hermes-batches-b-e/execution-20261217-100553.log` |
| 文档 | `docs/hermes-batches-b-e-manual.md`、`docs/model-identity-contract.md`、`docs/plans/2026-12-17-followup-status.md`、`docs/hermes-batch-a-manual.md`（同步）、`docs/plans/2026-12-17-hermes-updates-improvement-plan.md`（状态表） |

## 4. 部署验证

- WebUI 源码模式进程已重启（旧 PID 28447 → 新 PID 40465），日志 `/tmp/intellect-webui-9119.log`；连续 3 次 `curl -s -H 'Connection: close' http://127.0.0.1:9119/health` 均 `status: ok`，`agent_backend: remote`。
- 网关（`intellect-team`）当前进程 PID 9477（`target/debug/intellect-gateway`，监听 `*:8642`）启动于 Dec 14，早于批次 A 跨仓提交 `74cb479`/`9363651b`。`~/Library/LaunchAgents/ai.intellect.gateway.plist` 指向的 `/Users/simon/workspace/intellect-agent/venv/bin/python` **在本机已不存在**，launchd 处于 `spawn scheduled` / `active count = 0` 状态，**不能**用 `launchctl kickstart` 盲目重启（重启可能失败导致网关不可用）。见 R6-02。

## 5. 受限注记专节（R6）

| 编号 | 内容 | 处置 |
|---|---|---|
| R6-01 | 前端交互（幂等发送、搜索跳转高亮、屏幕阅读器模式、Todos 托盘、相机/触控、日期区间、配额 hover）以静态契约测试 + `node --check` 验证，未做真实浏览器截图（本机登录重定向、无已登录浏览器会话） | 如实记录；建议用已登录浏览器补走查并归档截图 |
| R6-02 | 网关进程 PID 9477 为 Dec 14 旧二进制，未包含批次 A 跨仓提交；launchd plist 的 python 路径已不存在，无法安全自动重启 | 未重启；需用户确认正确网关启动方式后重启，使 toolkit/team 新代码（MCP profile 隔离、技能目录动态解析、review 认领）生效 |
| R6-03 | `tests/test_kanban_ui_static.py` 2 个失败为 HEAD 既有：`test_kanban_dashboard_parity_core_controls_are_native`（HEAD `panels.js` 已有 `window.prompt(`）与 `test_kanban_task_detail_renderer_executes_with_log_and_formats_feedback`（vm 上下文缺 `document.cookie`）；本轮 i18n parity 已通过 | 记入遗留；不属本轮引入 |
| R6-04 | 本仓 `api/routes.py` 原本未接 passkey HTTP 路由（既有缺口，`test_passkey_auth.py` 源码契约测试在 HEAD 即失败）；SEC-3 仅加固 `api/passkeys.py` 模块层并设 `PasskeyError.status` | 记录现状；接线路由需另立项 |
| R6-05 | 测试环境口径差异：批次 A 套件需**不带** `PYTHONPATH`（带后 `gateway.session_context` 解析到 team 仓缺 `set_terminal_cwd`，2 个 review-fix 失败）；批次 B–E 套件需 `PYTHONPATH=toolkit:team`（否则 `agent`/`intellect_cli` import 失败） | 已分别固化在 `run-batch-a.sh` 与 `run-batches-b-e.sh`；均单进程串行（禁止并发 pytest，共享派生端口冲突） |
| R6-06 | CHAT-1 幂等存储为单进程内存；多副本部署需外部共享存储，当前文档注明单副本语义 | 后续多副本部署前升级存储层 |
| R6-07 | KAN-1 端到端联调（真实网关认领 review → 审核 → 完成）需网关重启后手工/集成环境验证；OPS-2 网关侧生命周期/watchdog/事件唤醒未在本期改动 | 见 `docs/plans/2026-12-17-followup-status.md` §2 |
| R6-08 | DOCK-1 team 侧 `allow_lazy_installs` 默认 True 因既有测试契约未改；WebUI 侧 `docker_init.bash` 已 fail-closed | 留待安全基线专项同步 team 单测与部署配置 |
| R6-09 | 本轮改动尚未 commit/push（三仓：webui 有改动，team/toolkit 干净）；是否提交推送待用户确认 | 等待用户指令 |

## 6. 遗留建议（不阻塞）

1. 确认网关正确启动方式（修复 plist/venv 路径或改用 `target/debug/intellect-gateway`）后重启，验证 toolkit/team 新代码与 KAN-1 联调。
2. 用已登录浏览器补做批次 B–E 前端真实走查与截图，关闭 R6-01。
3. 修复 HEAD 既有 `test_kanban_ui_static.py` 两个失败（或同步测试与既有 `window.prompt`/`document.cookie` 实现）。
4. 如需 passkey HTTP 路由，单独立项接线并在路由层补越权/畸形输入测试（R6-04）。
5. 推进 `docs/plans/2026-12-17-followup-status.md` §2–§4 的跨仓项与 Backlog（OPS-2 网关侧、KAN-1 联调、DOCK-1 team 侧、EXT-1 触发条件、OPT-1~3）。

## 7. 九步闭环声明

调研（outline/research）→ 手册（manual + contract）→ 双向检视（pages/API 口径）→ 用例（TC-BE）→ 执行（140 passed）→ 修复（实现与既有测试适配）→ 构建/语法校验（node --check / py_compile）→ 定向回归（225 passed，2 既有失败说明）→ 终检归档（本报告 + 状态文档 + 结果日志）。所有结论均有可复现命令或日志；受限项已按 R6 如实记录，无伪造通过。
