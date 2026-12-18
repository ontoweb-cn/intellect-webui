# 交付报告：hermes-batches-b-e（批次 B–E + 一/五 收尾）

- 日期：2026-12-17
- 仓库/分支：`/Users/simon/workspace/intellect-webui` · `simon`（基线 `62bc75e`；本轮改动已提交并推送，见 git log）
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
| 批次 B–E 新测试 + 相关既有回归（25 文件，含评审修复 20 例） | `bash tests/e2e-tests/fixtures/hermes-batches-b-e/run-batches-b-e.sh` | **160 passed**（exit 0） |
| 其中 B–E 新增 15 个测试文件 | 同上 | 101 例全部通过（含 `test_hermes_batch_b_e_review_fixes.py` 20 例） |
| 其中既有回归 10 个文件 | 同上 | 59 例通过（run_journal / inflight / issue1897 / issue2965 / CSP 4 件 / live_models / insights） |
| 定向全量回归（新套件 + 更多既有文件） | `python3 -m pytest -q --tb=no ...` | **225 passed, 2 failed**；2 失败均为 HEAD 既有 `test_kanban_ui_static.py`（P2 已修复，见 R6-03） |
| 批次 A 套件（不带 PYTHONPATH） | `bash tests/e2e-tests/fixtures/hermes-batch-a/run-batch-a.sh` | **36 passed**（exit 0） |
| `test_kanban_ui_static.py` / `test_passkey_auth.py` | 定向复跑 | **43 passed**；passkey HTTP 接线与静态 UI 均通过 |
| i18n parity 单测 | `pytest tests/test_kanban_ui_static.py::test_kanban_locale_parity` | **1 passed** |
| 静态校验 | `node --check static/*.js`；`python3 -m py_compile` 修改 py | 全部通过 |

## 3. 交付物清单

| 类别 | 路径 |
|---|---|
| 新增代码 | `api/idempotency.py`、`api/shutdown_gate.py`、`api/csp.py`、`api/rate_limits.py`、`api/live_models_guard.py`、`api/remote_channel_contract.py` |
| 修改代码 | `api/routes.py`、`api/helpers.py`、`api/passkeys.py`、`api/updates.py`、`api/run_journal.py`、`api/profiles.py`、`api/providers.py`、`api/kanban_bridge.py`、`api/config.py`、`server.py`、`docker_init.bash` |
| 前端 | `static/{workspace,messages,sessions,ui,panels,boot,i18n}.js`、`static/index.html`、`static/style.css` |
| 回归测试 | `tests/test_hermes_batch_{b,c,d,e}_*.py`（14 文件、81 例）+ `tests/test_hermes_batch_b_e_review_fixes.py`（20 例）；既有测试修复 `test_issue1897`、`test_issue2965`、`test_issue1112`、`test_pwa_manifest_csp` |
| 测试资产 | `tests/e2e-tests/outline/hermes-batches-b-e{,-research}.md`、`cases/hermes-batches-b-e/TC-BE.md`、`fixtures/hermes-batches-b-e/run-batches-b-e.sh`、`spec/hermes-batches-b-e-spec.md`、`results/hermes-batches-b-e/execution-20261217-100553.log` |
| 文档 | `docs/hermes-batches-b-e-manual.md`、`docs/model-identity-contract.md`、`docs/plans/2026-12-17-followup-status.md`、`docs/hermes-batch-a-manual.md`（同步）、`docs/plans/2026-12-17-hermes-updates-improvement-plan.md`（状态表） |

## 4. 部署验证

- WebUI 源码模式进程运行于 `127.0.0.1:9119`，日志 `/tmp/intellect-webui-9119.log`；`curl -s -H 'Connection: close' http://127.0.0.1:9119/health` 返回 `status: ok`（host 需用 `localhost` 或带端口重定向，见 R6-01 注记）。
- 网关（`intellect-team`）：原 PID 9477 为 Dec 14 旧二进制且不属 launchd；已重新 `cargo build` 最新 `target/debug/intellect-gateway`（包含 `9363651b` 等提交），备份并将 `~/Library/LaunchAgents/ai.intellect.gateway.plist` 改为直接运行该二进制（WorkingDirectory=`intellect-team`，`INTELLECT_HOME=/Users/simon/.intellect`，`KeepAlive=true`，日志 `~/.intellect/logs/gateway{.error}.log`），`launchctl bootstrap` 启动成功。新进程监听 `*:8642`，`/health` 返回 `{"status":"ok","service":"intellect-gateway","version":"0.8.18"}`；日志确认 `kanban notifier` 与 `kanban dispatcher`（60s）已启动。旧 plist 备份为 `ai.intellect.gateway.plist.bak-20261217`。

## 5. 受限注记专节（R6）

| 编号 | 内容 | 处置 |
|---|---|---|
| R6-01 | 前端交互（幂等发送、搜索跳转高亮、屏幕阅读器模式、Todos 托盘、相机/触控、日期区间、配额 hover、通行密钥登录/注册）以静态契约测试 + `node --check` + 路由单测验证；本机 WebUI 开启认证+成员模式（`/api/auth/status` 返回 `auth_enabled:true, logged_in:false`），无成员登录凭据，无法完成真实浏览器截图/走查 | 如实记录；用已登录成员浏览器补走查并归档截图后关闭 |
| R6-02 | ~~网关旧二进制/launchd plist 失效~~ | **已关闭**：重建最新网关、plist 改为直接运行 `target/debug/intellect-gateway`、launchd 启动成功且健康/kanban dispatcher 正常（见 §4） |
| R6-03 | ~~`test_kanban_ui_static.py` 2 个 HEAD 既有失败~~ | **已关闭**：`panels.js` 的 `window.prompt`/`window.confirm` 改为 `showPromptDialog`/`showConfirmDialog`，`document.cookie` 访问加类型守卫；`test_kanban_ui_static.py` 43 passed |
| R6-04 | ~~passkey HTTP 路由缺失~~ | **已关闭**：`api/routes.py` 接入 `/api/auth/passkey/{options,login,register/options,register}` 与 `/api/auth/passkeys` 删除保护，`/api/auth/status` 返回 `passkeys_enabled/passkeys_count/password_auth_enabled/passwordless_enabled`，登录页与用户资料密码无感按钮接线，`api/auth.py` 公开路径放行；`test_passkey_auth.py` + SEC-3 用例全通 |
| R6-05 | 测试环境口径差异：批次 A 套件需**不带** `PYTHONPATH`（带后 `gateway.session_context` 解析到 team 仓缺 `set_terminal_cwd`，2 个 review-fix 失败）；批次 B–E 套件需 `PYTHONPATH=toolkit:team`（否则 `agent`/`intellect_cli` import 失败） | 已分别固化在 `run-batch-a.sh` 与 `run-batches-b-e.sh`；均单进程串行（禁止并发 pytest，共享派生端口冲突） |
| R6-06 | CHAT-1 幂等存储明确约束为**单进程内存**（有界 LRU 1024/TTL 900s）；多 worker/多副本部署时跨进程无法去重，需在部署前升级为 Redis/PG 共享存储（按 `(principal, profile, session_id, key)` 唯一约束）或冻结 `webui_workers=1` | 已写入 `api/idempotency.py` 部署注记与状态文档；多副本前必须升级 |
| R6-07 | 网关已重启至最新二进制且 `kanban dispatcher/notifier` 启动；KAN-1 端到端（WebUI 送审 → 网关认领 review worker → 审核完成）因无已登录成员会话/无浏览器自动化凭据未执行；OPS-2 网关侧生命周期/watchdog/事件唤醒仍属跨仓 backlog | 见 `docs/plans/2026-12-17-followup-status.md` §2；在联调环境带认证会话补测 |
| R6-08 | DOCK-1 对齐核实：team 部署清单 `deploy/helm/intellect/values-aiwust.yaml` 已配置 `security.allow_lazy_installs: false` 与 `intellect_DISABLE_LAZY_INSTALLS=1`/`INTELLECT_DISABLE_LAZY_INSTALLS=1`；代码默认 True 为本地开发约定且有单测契约，保持不变 | 部署侧已对齐；本地默认差异属预期 |
| R6-09 | ~~未提交推送~~ | **已关闭**：webui 改动已提交并推送 `origin/simon` |

## 6. 遗留建议（不阻塞）

1. 用已登录成员浏览器补做批次 B–E 前端真实走查与截图（含 passkey 登录/注册流程），关闭 R6-01。
2. 在带认证会话的联调环境补测 KAN-1 端到端（送审 → 网关认领 review → 完成），并推进 OPS-2 网关侧生命周期/watchdog/事件唤醒（R6-07、状态文档 §2）。
3. 多副本/多 worker 部署前将 CHAT-1 幂等存储升级为共享存储（Redis/PG 唯一约束），否则保持 `webui_workers=1`（R6-06）。
4. 按 `docs/plans/2026-12-17-followup-status.md` §3–§4 的触发条件推进 EXT-1 与 OPT-1~3 Backlog。

## 7. 九步闭环声明

调研（outline/research）→ 手册（manual + contract，已同步 passkey 登录/无密码操作）→ 双向检视（pages/API 口径）→ 用例（TC-BE）→ 执行（批次 A 36 passed；B–E 160 passed）→ 修复（批次 B–E 实现、评审 8 项修复、P2 接线/存量失败修复）→ 构建/语法校验（node --check / py_compile / cargo build）→ 回归（160 + 36 + 43 passed；部署健康验证通过）→ 终检归档（本报告 + 状态文档 + 结果日志 + 项目记忆）。所有结论均有可复现命令或日志；受限项已按 R6 如实记录，无伪造通过。

## 8. 评审修复回归与 P0–P2 收尾记录

| 阶段 | 实施内容 | 证据 |
|---|---|---|
| P0-1 评审 8 项修复补测 | 新增 `tests/test_hermes_batch_b_e_review_fixes.py`（20 例）：配额头采集（流式/OpenRouter 兜底/live models/Codex 子进程脚本语法）、更新排水顺序与 `reset_draining`、会话级 `reasoning_effort`、侧栏渲染签名 density/hideSearchPreviews、洞察成员范围 fail-closed、SSRF 固定 IP/多 IP 回退/`on_headers`、搜索扫描上限与 FTS 回退去重、CHAT-1 幂等先于会话写入（conflict/replay 不改会话） | 该文件 20 passed |
| P0-2 完整回归 | 批次 A（无 PYTHONPATH）36 passed；批次 B–E（`PYTHONPATH=toolkit:team`，25 文件）160 passed；均串行执行 | `results/hermes-batches-b-e/regression-20261217-review-fixes.log` |
| P0-3 提交推送 | webui 改动提交并推送 `origin/simon` | `0dade21` 及收尾提交 |
| P1-1 网关修复重启 | 定位旧 PID 9477 非 launchd 且 plist 指向不存在 venv；重建最新二进制、备份并重写 plist、`launchctl bootstrap` 成功 | `launchctl print` active、8642 `/health` ok（v0.8.18）、kanban dispatcher/notifier 启动日志 |
| P1-2 浏览器验收 | 探测 `/api/auth/status`：认证开启且成员模式，未登录；无成员凭据无法进入应用页 | R6-01（受限） |
| P1-3 KAN-1 联调 | 网关侧最新版已含 `spawn_review_workers`/review 状态；重启后 dispatcher 运行中；端到端认领需登录会话 | R6-07（部分受限） |
| P2-1 Passkey 路由接线 | `api/routes.py` 新增 passkey options/login/register/delete 路由与状态字段、`api/auth.py` 公开路径、`static/login.js` + 登录页按钮、`static/index.html` + `panels.js` 无密码注册流程；删除最后凭据保护 | `test_passkey_auth.py` + `test_hermes_batch_c_sec3_passkeys.py` 全通 |
| P2-2 存量失败修复 | `panels.js` 原生 `prompt/confirm` 改为自定义对话框、`document.cookie` 守卫 | `test_kanban_ui_static.py` 43 passed |
| P2-3 遗留处置 | CHAT-1 明确单进程约束（R6-06）；DOCK-1 核实部署清单已禁用 lazy installs（R6-08）；OPS-2 网关侧/EXT-1/OPT-1~3 保持状态文档 Backlog；手册/报告/状态/记忆同步 | 本文档、`docs/plans/2026-12-17-followup-status.md`、项目记忆 |
