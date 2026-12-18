# Hermes 改进计划 批次 B–E 调研笔记（2026-12-17）

## 1. 运行库与环境

- WebUI 真源：`/Users/simon/workspace/intellect-webui`（simon 分支）；服务入口 `server.py`，路由在 `api/routes.py`，流式引擎 `api/streaming.py`。
- 跨仓：`intellect-toolkit`（MCP 按 profile 建键、技能目录动态解析 `74cb479`）、`intellect-team`（网关适配 `9363651b`）。
- 测试运行口径：系统 `python3 -m pytest`，需设置 `PYTHONPATH=/Users/simon/workspace/intellect-toolkit:/Users/simon/workspace/intellect-team`；串行执行，避免派生测试服务器端口冲突（R6-04）。
- 登录重定向：本机服务开启登录校验，curl/无会话浏览器无法直接访问受保护页面，UI 级真实截图受限（见报告受限注记）。

## 2. 批次 B（Chat / Search / Ops）

- **CHAT-1**：`_handle_chat_start`（`api/routes.py`）原无幂等控制；前端 `static/messages.js` 直接 POST，`static/workspace.js::api()` 仅对 `TypeError` 重试。新增 `api/idempotency.py`（进程内有界 LRU + 单飞等待/重放），作用域 `(principal, profile, session_id, key)`，指纹取白名单字段 canonical JSON；`api()` 幂等键模式有限重试并复用同一 key。
- **SEARCH-1**：`_handle_sessions_search_fts` 已取 `match_message_id` 但前端丢弃；`_handle_sessions_search_substring_rows` 仅扫 `messages[:depth]` 且无索引。后端统一补 `match_message_idx` 并扫描全历史；前端 `static/sessions.js` 记录命中索引，`static/ui.js::jumpToMessageIndex()` 在目标会话加载后校验 query、展开渲染窗口、滚动并高亮文本。
- **OPS-1**：`server.py` 原仅停 watcher + 排空记忆提交。新增 `api/shutdown_gate.py`：SIGTERM/SIGINT 幂等栅栏、`INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS`（默认 90s）有界排空、超时持久化 interrupted（`_apply_core_sync_or_error_marker` / journal `apperror`）、路由 503 拒绝新 run、`apply_force_update(target, drain=True)` 显式排空 + 审计日志。

## 3. 批次 C（Security / Perf）

- **SEC-2**：CSP 策略散落于 `api/helpers.py` 与 `server.py`，`img-src` 允许任意 `https:`。新增 `api/csp.py` 统一构建 app/report-only/sandbox CSP；默认 `img-src 'self' data: blob:`；`INTELLECT_WEBUI_CSP_IMG_EXTRA` 校验白名单；回滚开关 `INTELLECT_WEBUI_CSP_IMG_ALLOW_HTTPS=1`。
- **SEC-3**：`api/passkeys.py::rp_context` 无条件信任 `X-Forwarded-Proto`、Host 未校验。改为仅可信代理 peer 采信转发头，Host 规范化，新增 `INTELLECT_WEBUI_PASSKEY_RP_ID` / `INTELLECT_WEBUI_PASSKEY_ORIGINS`，畸形 payload/响应头在选项/注册/登录路径返回带 `status` 的 `PasskeyError`（400/401）而非 500。
- **PERF-1**：`api/run_journal.py` 无保留策略；`read_run_events(after_seq=...)` 解析整文件。新增 TTL/每会话 run 数/字节预算清理（活跃 writer 与未终态 journal 永不清理，归档至 `_run_journal/_archive/`），以及 live JSONL 字节偏移索引（容忍半行写入）。
- **PERF-2**：`renderSessionListFromCache` 每轮轮询 `innerHTML=''` 全量重建。新增渲染签名跳过无变化重建；gateway 兜底轮询改递归定时器并按空闲次数退避（上限 5 分钟）。

## 4. 批次 D（Product / Insights / Quota / Cache / Contract）

- **PROJ-1**：项目模型无绑定字段。新增 `_apply_project_binding_fields`（workspaces 需通过可信工作区校验、default_workspace 自动入列、model/model_provider 长度、reasoning_effort 枚举），`/api/projects/bind` 仅活跃 profile 可写，`/api/session/new` 缺省回填并设置推理档位，前端新会话读取绑定预填。
- **UX-1 / UX-2**：前端新增屏幕阅读器 opt-in 模式（localStorage + `data-screen-reader` + live region）、模态背景 `inert`、会话行中键/⌘ 新标签、相机拍照输入、44px 触控目标；聊天区顶部 Todos 托盘（显式 `'1'/'0'`，启用时隐藏侧栏 Todos）。
- **INS-1 / INS-2**：`_handle_insights` 补成员作用域过滤、`start/end` 本地时区日历日闭区间及非法成对回退、cache_read/cache_write/prompt 口径（prompt=input+cache_read+cache_write）与命中率；前端新增自定义日期输入与缓存指标展示。
- **QUOTA-1**：新增 `api/rate_limits.py` 捕获/校验 OpenAI/Anthropic rate-limit 头与 retry-after（profile+凭据指纹缓存、异常静默忽略）；`get_provider_quota` 在无经典配额时返回观测窗口或结构化失败，失败以快照兜底；前端 hover 展示窗口/重置时间。
- **MEM-1**：`list_profiles_api` 改为按 profile 名缓存技能统计，过期返回旧值并单飞后台刷新；切换 profile 保留缓存，创建/删除失效对应条目。
- **MOD-1**：live models 缓存键补 `(profile, member, provider, credential_fingerprint)`，profile 解析失败 fail-closed 跳过缓存；凭据编辑/删除/config 保存联动清缓存；新增 `api/live_models_guard.py` SSRF 防护（拒绝 metadata/link-local/重定向，限制响应 2MiB，可禁私有地址）；新增契约文档 `docs/model-identity-contract.md`。

## 5. 批次 E（跨仓 / Backlog）

- **KAN-1**：`api/kanban_bridge.py` 列新增 `review`；PATCH 增加 `request_review` 状态机（review 重复送审、running/claimed、done/archived 均拒绝；review 状态禁止直接 done 绕过）；前端编辑/详情/下拉支持 review 并补齐 i18n。
- **OPS-2**：新增 `api/remote_channel_contract.py`（通道生命周期、取消幂等对账、默认关闭的停滞 watchdog、最小唤醒载荷）；网关侧契约未改动，记录于后续状态文档。
- **DOCK-1**：`docker_init.bash` 在缺少 `.deps_installed` 时 fail-closed（除非显式 `INTELLECT_WEBUI_ALLOW_RUNTIME_INSTALL=1`），并设置 `umask 077`。team 侧 `allow_lazy_installs` 默认值保持 `True`（既有测试契约，变更留待后续安全基线决策）。
- **EXT-1 / OPT-1~3**：记录路线图决策与 backlog，见 `docs/plans/2026-12-17-followup-status.md`。
