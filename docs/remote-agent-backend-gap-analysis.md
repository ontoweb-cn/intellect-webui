# Remote Agent Backend 功能缺口分析

> 分析日期: 2026-07-04
> 实施日期: 2026-07-04 (P0/P1), 2026-07-05 (P2-P5, T1-T11)
> 最后更新: 2026-07-05 (T1-T9 全部实施 + E2E 验证)
> 参考: [TODO-remote-agent-backend.md](TODO-remote-agent-backend.md)
> 对应方案: [plans/remote-agent-backend-plan.md](plans/remote-agent-backend-plan.md)
>
> **最终状态**: P0 ✅ | P1 ✅ | P2 ✅ | P3 ✅ | P4 ✅ | P5 ✅ | T1-T9 ✅ | C2-C9 ✅
>
> **Gateway 实施日期**: 2026-07-05 (P0-P2)
> **WebUI 实施日期**: 2026-07-05 (P0-P5，12 文件，736 行新增)
> **最新 TODO**: [TODO-remote-agent-backend.md](TODO-remote-agent-backend.md)
> **Gateway 详细设计**: [intellect-team/docs/plans/webui-remote-connection-design.md](../../intellect-team/docs/plans/webui-remote-connection-design.md)
> **跨项目协调**: [intellect-team/docs/plans/webui-remote-connection-design.md §10](../../intellect-team/docs/plans/webui-remote-connection-design.md#10-跨项目协调事项)

本文档详细记录了当 `INTELLECT_WEBUI_AGENT_BACKEND=remote` 时，WebUI 侧与 `python` 模式相比存在
的功能缺口。分类按影响程度排列。

---

## P0 — 核心功能缺口 ✅ 全部完成

### 1. `enabled_toolsets` 未传递给 Gateway — ✅ 已修复

**文件**: `api/streaming.py`  
**修复**: `_run_agent_streaming_remote()` 中新增 toolsets 解析逻辑，调用
`_resolve_cli_toolsets()` + per-session override，通过 `create_params["enabled_toolsets"]`
传递给 Gateway。同步添加了 `_session_path.exists()` guard 以匹配 Python 路径行为。

### 2. 附件/图片上传未传递给 Gateway — ✅ 已修复

**文件**: `api/streaming.py`, `api/remote_agent_client.py`  
**修复**: `RemoteAgentClient.run_turn_streaming()` 和 `run_turn_sync()` 新增 `content`
参数（OpenAI-format multimodal content parts）。`message` 参数设为可选（默认 `""`）。
`_run_agent_streaming_remote()` 调用 `_build_native_multimodal_message()` 构建多模态
内容并传递给 Gateway。纯文本 `message` 字段保持向后兼容。

### 2b. Workspace 上下文未传递给 Gateway — ✅ 已修复

**文件**: `api/streaming.py`  
**修复**: `_run_agent_streaming_remote()` 签名新增 `workspace` 参数，通过
`_workspace_context_prefix()` 注入 `[Workspace::v1: /path]\n` 前缀。
同步修复了 rust 模式（`_run_agent_streaming_rust` 也接收 `workspace`/`attachments`）。

### 3. 会话生命周期管理缺失 — ✅ 已修复

**文件**: `api/session_lifecycle.py`, `api/streaming.py`, `api/routes.py`  
**修复**:
- `_run_agent_streaming_remote()` turn 完成后调用 `commit_session_memory(session_id)`
  正确追踪 `committed_generation`，避免重复提交
- `commit_session_memory()` 新增 remote 分支，通过 HTTP 调用 Gateway `session_commit`
- `/api/session/delete` 调用 `_get_remote_client().session_close(sid)` 释放 Gateway 资源
- `drain_all_on_shutdown()` 和 `/api/session/new?prev_session_id=` 自动获得 remote 感知
- 提取 `_advance_committed_generation()` 消除远程/本地分支的重复段清理代码

### 4. Session Agent 缓存缺失 — Gateway 侧责任

此缺口位于 Gateway 侧。WebUI 已通过 `session_create` 的 `messages` 参数传递完整历史。
Gateway 需据此计算当前 turn 数以支持 injection frequency 控制。

---

## 代码评审修复 (2026-07-04)

实施 P0 后进行了高强度的代码评审，发现并修复了以下问题：

| 严重度 | 问题 | 修复 |
|--------|------|------|
| P0 Bug | `client.session_commit()` 绕过 `commit_session_memory()` tracking，导致重复记忆提取 | 改用 `commit_session_memory(session_id)` |
| P0 Bug | `mark_turn_completed` 异常被吞后 `session_commit` 仍执行 | 合并为单 `try` 块，异常时原子回退 |
| P1 | `message` 参数为 required 但 `content` 提供时多余 | `message` 默认值改为 `""` |
| P1 | `get_config()` 重复 import + 二次 YAML 解析 | 删除重复 import，复用 `_cfg` |
| P1 | 段清理代码在远程/本地分支重复 | 提取 `_advance_committed_generation()` |
| P1 | toolsets 解析缺少 `_session_path.exists()` guard | 添加 guard |
| P1 | session delete 创建新 client 而非复用单例 | 改用 `_get_remote_client()` |
| P1 | rust 路径未接收 `workspace`/`attachments` | 签名和分派均已添加 |

## P1 — 会话配置参数缺失 ✅ 已修复

以下参数原本未传递给 Gateway，现已全部在 `_run_agent_streaming_remote()` 中解析并传入
`session_create`。`api_mode` 和 `credential_pool` 由 Gateway 自身 runtime provider 解析，
WebUI 侧不传递（避免冲突）。

| 参数 | 来源 | 状态 |
|------|------|------|
| `reasoning_config` | `cfg['agent']['reasoning_effort']` → `parse_reasoning_effort()` | ✅ |
| `max_iterations` | `cfg['agent']['max_turns']` (回退 `cfg['max_turns']`) | ✅ |
| `max_tokens` | `cfg['max_tokens']` (回退 `cfg['agent']['max_tokens']`) | ✅ |
| `fallback_model` | `cfg['fallback_providers']` + `cfg['fallback_model']` (去重) | ✅ |
| `prefill_messages` | `_load_webui_prefill_context(cfg)['messages']` | ✅ |
| `api_mode` | Gateway 自身 runtime provider 解析 | ⏭ 跳过 |
| `credential_pool` | Gateway 自身 runtime provider 解析 | ⏭ 跳过 |

---

## P2 — 实时监控/计量

### 7. 实时 Usage/Metering 事件 — ✅ 部分完成

**文件**: `api/streaming.py`  
**修复**: 添加 `meter().begin_session(stream_id)` 注册 remote 流到全局 streaming meter。
Gateway 需在自身的 `metering` 事件中包含 `input_tokens`、`output_tokens`、
`context_length`、`threshold_tokens` 等字段。WebUI 侧将所有 Gateway 事件原样转发给前端。

### 8. 实时 Prompt Estimate 缺失 — Gateway 侧责任

Client-side prompt estimate 在 remote 模式下不适用（WebUI 不持有 AIAgent 引用）。
Gateway 应在 `metering` 事件中携带 `last_prompt_tokens` 等字段。

### 9. SessionDB（会话搜索）未初始化 — Gateway 侧责任

SessionDB 依赖 `intellect_cli`（remote 模式下不可用）。Gateway 应自行管理
SessionDB 并在 `session.create` 时初始化。

---

## P3 — 依赖本地 intellect_cli 模块的特性

> **更新 (2026-07-05)**: 以下功能在 remote 模式下部分已通过新增的 `RemoteAgentClient` 方法对接 Gateway HTTP API，部分仍需后续评估。

当 `remote` 模式下 `_AGENT_DIR = None`（`api/config.py:287`），所有依赖 
`intellect_cli` 模块的 import 会失败。虽多数有 try/except 保护，但功能会静默降级。

以下表格列出了所有依赖 `intellect_cli` 本地模块的 WebUI 功能及其 Gateway 覆盖状态：

| 功能 | 文件 | 依赖模块 | Gateway 覆盖 |
|------|------|----------|-------------|
| Team/Project CRUD | `api/members.py` | `intellect_cli.members_http` | ✅ `get_teams()`/`get_projects()` (P4) |
| Model IDs | `api/routes.py:10831` | `intellect_cli.models` | ✅ `model.catalog` → `/api/models` (P5) |
| Goals 管理 | `api/goals.py` | `intellect_cli.goals` | ⏭ Gateway stub (C6-C7) |
| Vault/Cron 调度 | `api/routes.py:4646-4744` | `intellect_cli.vault_build` | ⏭ 待评估 |
| Wiki 操作 | `api/routes.py:3447-4547` | `intellect_cli.wiki_scaffold` | ⏭ 待评估 |
| Plugin 管理 | `api/plugins_manage.py` | `intellect_cli.plugins` | ⏭ 待评估 |
| OAuth/Auth 状态 | `api/oauth.py:1113` | `intellect_cli.auth` | ⏭ 跨项目协调 (C8-C9) |
| Profile 管理 | `api/profiles.py` | `intellect_cli.profiles` | ⏭ 待评估 |
| Runtime Provider | `api/streaming.py:3274` | `intellect_cli.runtime_provider` | ⏭ Gateway 自身解析，WebUI 跳过 |
| Config 读写 | 多个文件 | `intellect_cli.config` | ⏭ 纯客户端功能，无需 Gateway |
| Storage Bridge | `api/storage_bridge.py:173` | `intellect_cli.config` | ⏭ Gateway 管理自身 PG，WebUI 无需 |
| CLI Toolsets | `api/config.py:747` | `intellect_cli.tools_config` | ⏭ 待评估 |
| Editions | `api/editions.py:19` | `intellect_cli.config` | ⏭ 待评估 |
| Kanban DB | `api/kanban_bridge.py:35` | `intellect_cli.kanban_db` | ⏭ 待评估 |

> **注**: 标记为 "待评估" 的功能需要确认是否已在 Gateway 中有等价 HTTP API，或是否适合保留为 client-side 本地能力。

---

## 架构改进 (2026-07-04)

实施 P0/P1 后进行了两轮代码评审，额外完成了以下架构级改进：

### RemoteAgentClient 共享工厂

**问题**: 代码库中有 5 处各自创建 `RemoteAgentClient`（routes.py 单例、streaming.py、
session_lifecycle.py、agent_health.py、updates.py），构造逻辑重复。

**方案**: 在 `api/config.py` 中新增两个工厂函数：
- `get_remote_client()` — 缓存单例，进程级生命周期，线程安全
- `build_remote_client()` — 每次创建新实例，调用方负责 `.close()`

`routes.py` 的私有单例改为从 `config.py` import。所有一次性调用方
（session_lifecycle、agent_health、updates）使用 `build_remote_client()`。

| 文件 | 变更 |
|------|------|
| `api/config.py` | +40 行 — `get_remote_client()` + `build_remote_client()` |
| `api/routes.py` | -22 行 — 删除私有单例，改为 import |
| `api/session_lifecycle.py` | -5 行 — 使用 `build_remote_client()` |
| `api/agent_health.py` | -2 行 — 使用 `build_remote_client()` |
| `api/updates.py` | -2 行 — 使用 `build_remote_client()` |

### Config 参数解析去重

**问题**: Python AIAgent 路径和 remote 路径各自独立解析 5 个 config 参数
（toolsets、reasoning_config、max_iterations、max_tokens、fallback_chain），
总计 ~130 行近乎相同的代码。

**方案**: 在 `api/config.py` 中新增 `resolve_agent_config_params(cfg, session_id=None)`，
统一解析 5 个参数并返回 dict。Remote 路径已迁移（-95 行 → 1 个函数调用）。
Python AIAgent 路径保留原实现（迁移涉及 `if 'param' in _agent_params` 等 guard
逻辑，适合独立 PR）。

### 第二轮评审修复 (2026-07-04)

| 严重度 | 问题 | 修复 |
|--------|------|------|
| P0 | `build_remote_client()` 无 None URL 守卫 | 添加 `if not _url: return None`，4 个调用方处理返回值 |
| P1 | `agent_health.py` 未调用 `.close()` | 添加 `try/finally` 确保资源释放 |
| P1 | `updates.py` 未调用 `.close()` | 添加 `try/finally` 确保资源释放 |
| P1 | session_close 使用缓存单例可能过期 | 改用 `build_remote_client()` + `.close()` |
| P2 | `resolve_agent_config_params` 延迟导入陷阱 | 添加注释说明 `from api.models import Session` 约束 |
| P1 | `fallback_model` type annotation `str\|None` | 修正为 `list[dict] \| str \| None` |
| P1 | `_reasoning_effort` dead code | 删除未使用变量 |
| P2 | `_remote_gen`/`captured_generation` 双变量 | 简化为单变量 `captured_generation` |
| P2 | Segment cleanup 重复代码 | 提取 `_advance_committed_generation()` helper |

---

## 已完成的功能（Remote 模式已覆盖）

以下功能已在 remote 模式下正确实现，无需额外工作：

| 功能 | 文件 | 说明 |
|------|------|------|
| 基础流式聊天 | `api/streaming.py:3850` | `_run_agent_streaming_remote()` |
| 取消 (Cancel) | `api/remote_agent_client.py:319` | `POST /v1/agent/cancel` |
| 引导 (Steer) | `api/remote_agent_client.py:329` | `POST /v1/agent/steer` |
| 压缩 (Compress) | `api/routes.py:14376` | 有 remote 分支 |
| Handoff 摘要 | `api/routes.py:15047` | 有 remote 分支 |
| 更新摘要 | `api/routes.py:8881` | 有 remote 分支 |
| Git 提交信息生成 | `api/routes.py:13163` | 有 remote 分支 |
| 健康检查 | `api/agent_health.py:293` | 通过 `GET /health` |
| 版本检测 | `api/updates.py:206` | 通过 `GET /version` |
| 模型目录 | `api/remote_agent_client.py:374` | `get_model_catalog()` |
| PYTHONPATH 跳过 | `api/providers.py:1216` | Remote 模式不注入 agent 目录 |

---

## 修复优先级排序

```
P0-1  enabled_toolsets 传递          ✅ 完成
P0-2  附件传递                      ✅ 完成
P0-3  会话生命周期（commit/close）    ✅ 完成
P1    配置参数传递（5个参数）         ✅ 完成
P2    实时监控/计量                  ✅ 部分完成（meter().begin_session 已添加）
P2    SessionDB 初始化              ⏭ Gateway 侧责任
P3    intellect_cli 本地依赖        ⏭ 长期目标
Arch  RemoteAgentClient 共享工厂     ✅ 完成
Arch  Config 参数解析去重            ✅ Remote 路径完成，Python 路径待迁移
```

---

## Gateway 端实施状态（2026-07-05 更新）

Gateway 端 P0-P2 已全部实现。详见 [intellect-team 设计文档](../../intellect-team/docs/plans/webui-remote-connection-design.md)。

### Gateway 端点实现

| 端点 | 文件 | 状态 |
|---|---|---|
| `POST /v1/agent/session.create` | `agent_api.rs` | ✅ |
| `POST /v1/agent/session.close` | `agent_api.rs` | ✅ |
| `POST /v1/agent/run_turn` | `agent_api.rs` | ✅ NDJSON 流式 |
| `POST /v1/agent/run_turn/sync` | `agent_api.rs` | ✅ |
| `POST /v1/agent/cancel` | `agent_api.rs` | ✅ InterruptHandle |
| `POST /v1/agent/steer` | `agent_api.rs` | ✅ InterruptHandle::steer() |
| `POST /v1/agent/compress` | `agent_api.rs` | ✅ ProviderSet::chat() |
| `POST /v1/agent/session.commit` | `agent_api.rs` | ✅ MemoryManager |
| `POST /v1/agent/session.get_usage` | `agent_api.rs` | ✅ |
| `POST /v1/agent/model.catalog` | `agent_api.rs` | ✅ |
| `POST /v1/runs/{id}/approval` | `api_server.rs` | ✅ RunStateStore |
| `GET /health` | `api_server.rs` | ✅ 含 capabilities |
| `GET /version` | `api_server.rs` | ✅ |
| `GET /health/detailed` | `api_server.rs` | ✅ P2 |
| `GET /api/teams` | `api_server.rs` | ✅ P2 |
| `POST /api/teams` | `api_server.rs` | ✅ P2 |
| `GET /api/projects` | `api_server.rs` | ✅ P2 |
| `POST /api/projects` | `api_server.rs` | ✅ P2 |

### NDJSON 事件类型对照

| # | 事件类型 | Gateway 状态 | WebUI 处理 |
|---|---|---|---|
| 1 | `token` | ✅ `StreamEvent::TextDelta` | ✅ |
| 2 | `reasoning` | ✅ `StreamEvent::ReasoningDelta` | ✅ |
| 3 | `tool` | ✅ `StreamEvent::ToolCallStart` | ✅ |
| 4 | `tool_progress` | ✅ Forwarder 合成（ToolCallStart 后自动 emit） | ✅ `messages.js` 已添加监听器（P1: console.debug） |
| 5 | `tool_complete` | ✅ `StreamEvent::ToolCallResult` | ✅ |
| 6 | `error` | ✅ `StreamEvent::Error`（含 cancel 语义） | ✅ `on_event` 检测 `interrupted` 前缀 → emit `cancel` |
| 7 | `stream_end` | ✅ Stream generator 合成 | ✅ `on_event` 已捕获 |
| 8 | `status` | ✅ `StreamEvent::ThinkingProgress` | ✅ |
| 9 | `message.complete` | ✅ `result_rx` 合成（替代 `done`） | ✅ `on_event` 捕获 `message.complete` |
| 10 | `metering` | ✅ `result_rx` 合成 | ✅ remote 路径无本地 ticker，无重复 |
| 11 | `approval` | ✅ Approval callback 注入 | ✅ `resolve_approval()` + 前端 approval card |
| 12 | `approval_responded` | ✅ Approval callback 注入 | ✅ `messages.js` 已添加监听器 |
| 13 | `cancel` | ✅ 通过 `error` 事件传递（`interrupted:` 前缀） | ✅ `on_event` 识别并 emit `cancel` |
| 14 | `done` | ❌ 不发送（已由 `message.complete` 替代） | ✅ 所有消费者已迁移到 `message.complete` |
| 15 | `interim_assistant` | ✅ `StreamEvent::InterimAssistant` → NDJSON 已映射 | ✅ `messages.js:1550` 已有完整 handler |
| 16 | `clarify` | ✅ `StreamEvent::Clarify` → NDJSON 已映射 | ✅ `messages.js:1715` 已有 clarify card |
| 17 | `compressing` | ✅ `StreamEvent::Compressing` → NDJSON 已映射 | ✅ `messages.js:2045` 已有 toast handler |
| 18 | `compressed` | ✅ `StreamEvent::Compressed` → NDJSON 已映射 | ✅ `messages.js:2075` 已有 toast + 统计 |
| 19 | `goal` | ✅ `StreamEvent::Goal` → NDJSON 已映射 | ✅ `messages.js:1772` 已有完整 handler |
| 20 | `goal_continue` | ✅ `StreamEvent::GoalContinue` → NDJSON 已映射 | ✅ `messages.js:1790` 已有 auto-continue 逻辑 |

> **重要更正 (2026-07-05)**: 对 intellect-team 代码库的逐文件核实表明，事件 15-20（原来标记为 "Gateway stub"）的**全部代码链路已贯通**：
> - `StreamEvent` 枚举在 `provider.rs:182-249` 中已定义全部 17 种变体（含 `InterimAssistant`, `Clarify`, `Compressing`, `Compressed`, `Goal`, `GoalContinue`）
> - `loop.rs:1759-1785` 已将这些事件从 inner stream 转发到 outer stream
> - `agent_api.rs:220-235` 已将其映射为 NDJSON 事件
> - `messages.js` 已有对应的前端 handler
>
> **实际缺口**: Gateway 在调用 `run_conversation()` 时传入 `None::<&mut ContextCompressor>` 和 `None::<&mut GoalTracker>`（`agent_api.rs:445-447, 619-621`），导致这些特性引擎未被激活。`ContextCompressor` 和 `GoalTracker` 在 `intellect-core` 中已有完整实现，Gateway 侧只需 1-3 行改动即可激活。详见下方 §"Gateway 特性引擎激活状态"。

> **重要**: 
> - `done` 事件已被 `message.complete` 替代。WebUI 的 `RemoteAgentClient` 如果注册了 `done` 回调，需要改为注册 `message.complete`。
> - `cancel` 事件以 `error` 形式传递：`{"type":"error","message":"interrupted: ..."}`。客户端需要从 error message 中识别 interrupt 场景。
> - `status` / `stream_end` 已在 WebUI `on_event` 中捕获，无额外工作。

**WebUI 侧任务**（实施状态 2026-07-05）：

| 优先级 | 任务 | 状态 |
|--------|------|------|
| P0 | `done` → `message.complete` 迁移 | ✅ `streaming.py` on_event 捕获 `message.complete` |
| P0 | 新增 `resolve_approval()` 方法 | ✅ `remote_agent_client.py` +107 行，含重试 + JSON 异常处理 |
| P1 | 前端 `tool_progress`/`approval_responded` 监听器 | ✅ `messages.js` + Run Journal 更新 |
| P1 | `metering` 去重 | ✅ 已验证 remote 路径无本地 ticker |
| P1 | `cancel` 识别 | ✅ `on_event` 检测 `interrupted` 前缀 |
| P1 | Disconnect 错误分类 | ✅ 4 种分类 + `disconnect_reason` 字段 |
| P1 | Docker Compose | ✅ `docker-compose.remote.yml` 三容器部署 |
| P2 | Tab 关闭 session release | ✅ pagehide handler + `/api/session/release` |
| P2 | Remote 用量查询 | ✅ `/api/session/usage` → Gateway `session.get_usage` |
| P3 | Token 持久化 + 预 turn 压缩 | ✅ `COMPRESSION_MODEL` env var + threshold check |
| P4 | Member token + team/project proxy | ✅ `INTELLECT_REMOTE_AGENT_MEMBER_TOKEN` + `get_teams()`/`get_projects()` |
| P5 | Idempotency-Key + model catalog | ✅ 自动 UUID key + `/api/models` remote 分支 |
| P5 | Goal/Clarify/Interim/Compression 事件 | ⏭ 代码链路已贯通，等待 Gateway 激活 `ContextCompressor` + `GoalTracker`（各 1-3 行改动） |

### 跨项目协调事项

详见 [intellect-team 设计文档 §10](../../intellect-team/docs/plans/webui-remote-connection-design.md#10-跨项目协调事项)。

| # | 负责方 | 任务 |
|---|--------|------|
| C1 | intellect-team | `resolve_approval` 支持 `approval_id` 参数 |
| C2-C7 | intellect-team | Gateway `agent_api.rs` 中激活 `ContextCompressor`（~2 行）和 `GoalTracker`（~3 行），使 `interim_assistant`/`clarify`/`compressing`/`compressed`/`goal`/`goal_continue` 事件生效 |
| C8-C9 | intellect-team | OAuth 登录流 (`GET /oauth/providers`, `POST /oauth/login`) |

详见 [TODO-remote-agent-backend.md](TODO-remote-agent-backend.md)。

---

## Gateway 特性引擎激活状态（2026-07-05 核实）

本节基于对 [intellect-team](../../intellect-team/) 仓库的实际代码核实。

### 代码链路分析

以下特性的事件链路已**全线贯通**，但 Gateway 在调用 `run_conversation()` 时未激活对应的引擎组件：

| 事件类型 | StreamEvent 变体 | Gateway 映射 | loop.rs 转发 | 前端 handler | 引擎组件 | 激活状态 |
|----------|-----------------|-------------|-------------|-------------|---------|---------|
| `interim_assistant` | `provider.rs:223` | `agent_api.rs:220` | `loop.rs:1759` | `messages.js:1550` | Provider chat 产生的中间输出 | ✅ 自动 |
| `clarify` | `provider.rs:226` | `agent_api.rs:222` | `loop.rs:1764` | `messages.js:1715` | `ClarifyCallback` | ⚠️ 取决于 provider |
| `compressing` | `provider.rs:233` | `agent_api.rs:226` | `loop.rs:1769` | `messages.js:2045` | **`ContextCompressor`** | 🔴 `None` (line 445, 619) |
| `compressed` | `provider.rs:235` | `agent_api.rs:228` | `loop.rs:1774` | `messages.js:2075` | **`ContextCompressor`** | 🔴 `None` (line 445, 619) |
| `goal` | `provider.rs:241` | `agent_api.rs:231` | `loop.rs:1779` | `messages.js:1772` | **`GoalTracker`** | 🔴 `None` (line 447, 621) |
| `goal_continue` | `provider.rs:248` | `agent_api.rs:234` | `loop.rs:1784` | `messages.js:1790` | **`GoalTracker`** | 🔴 `None` (line 447, 621) |

### 根因定位

`agent_api.rs` 两处调用 `run_conversation()` 的位置：

**流式路径** (`agent_api.rs:442-450`):
```rust
let result = intellect_core::run_conversation(
    &session_cfg, &mut pset, &*executor, &message, effective_history,
    None::<&intellect_storage::SessionStore>,
    None::<&mut intellect_core::ContextCompressor>,  // ← 应激活
    None::<&intellect_core::MemoryManager>,
    None::<&mut GoalTracker>,                        // ← 应激活
    Some(&interrupt_handle), Some(&stream_tx),
    Some(&approval_callback), None, Some(&approved_tools), None, None,
).await;
```

**同步路径** (`agent_api.rs:616-623`):
```rust
let result = intellect_core::run_conversation(
    &session_config, &mut pset, &*executor, &message, conversation_history,
    None::<&intellect_storage::SessionStore>,
    None::<&mut intellect_core::ContextCompressor>,  // ← 应激活
    None::<&intellect_core::MemoryManager>,
    None::<&mut GoalTracker>,                        // ← 应激活
    Some(&interrupt_handle), None, None, None, None, None, None,
).await;
```

### 激活方案

**ContextCompressor**（`intellect-core/src/compressor.rs:160`）：
```rust
// agent_api.rs 改动 (~2 行)
let mut compressor = intellect_core::ContextCompressor::from_config(&session_config);
// 传入 Some(&mut compressor) 替代 None
```
- 配置已就绪：`compression_enabled: true`（默认），`compression_threshold: 0.50`
- `ContextCompressor::from_config()` 自动从 `AgentConfig` 读取参数
- 激活后 mid-turn 压缩事件 (`compressing`/`compressed`) 自动生效

**GoalTracker**（`intellect-core/src/goal_tracking.rs:135`）：
```rust
// agent_api.rs 改动 (~3 行)
let mut goal_tracker = intellect_core::goal_tracking::GoalTracker::new(None);
// 传入 Some(&mut goal_tracker) 替代 None，并设置 config.goal_tracking_enabled = true
```
- 需将 `session_config.goal_tracking_enabled` 设为 `true`（当前默认 `false`）
- 可选：WebUI 在 `session.create` 参数中传入 `goal_tracking_enabled: true`
- 激活后 goal 事件 (`goal`/`goal_continue`) 自动生效

### 压缩相关补充说明

WebUI 侧已有 **pre-turn 压缩**（`streaming.py:4133-4202`），通过 HTTP `POST /v1/agent/compress` 实现。Gateway 的 compress 端点（`agent_api.rs:790-823`）使用内联 chat summarization 而非 `ContextCompressor` 组件，且 `compressed_tokens: 1` 为占位值。

两套压缩机制的分工：
- **Pre-turn**（WebUI 侧 HTTP call）：turn 开始前检测 token 超阈 → HTTP compress → 替换 session messages
- **Mid-turn**（Gateway 侧 `ContextCompressor`）：对话中途上下文爆满时自动触发 → emit `compressing`/`compressed` 事件

Pre-turn 已生效，mid-turn 需激活 `ContextCompressor` 后可用。

---

## 下一阶段可推动任务（2026-07-05 分析）

基于对 intellect-team 仓库代码的逐文件核实，以下是 WebUI 侧可以推动的任务清单。

### 🟢 立即可推动（WebUI 侧独立完成）

#### T1. `tool_progress` 前端 UI 升级

**现状**: `messages.js:1692-1696` 仅 `console.debug`（P1 minimal 实现）。

**工作内容**:
- 在 tool card 上展示实时进度文本（`d.preview` 字段）
- 工具执行完成时自动清除进度状态

**文件**: `static/messages.js`（约 +20 行）

#### T2. Disconnect 重连策略优化

**现状**: `messages.js:2379-2387` disconnect 时显示 "Connection lost — press Send to retry" 提示，不自动重连。

**工作内容**:
- 指数退避自动重连 SSE 流（1s → 2s → 4s → max 30s）
- 重连时查询 `/api/chat/stream/status` 检查 run 状态
- 实现已有的 `reconnecting` 参数逻辑（`messages.js:2400` 已预留）

**文件**: `static/messages.js`（约 +50 行）

#### T3. Members 路由接入 Gateway Proxy（架构改进）

**现状**: `RemoteAgentClient.get_teams()` / `get_projects()` 方法已存在但未接入路由。当前 `api/members.py` 的 `_get_teams_list()` 和 `_get_projects_list()` 直连本地 `agent.membership.MembershipStore`。Docker 中本地模块可用，功能不阻塞。

**工作内容**:
- 在 `api/members.py:3500, 3880` 添加 `is_remote_mode()` 分支
- remote 模式走 `get_remote_client().get_teams()` / `get_projects()`
- 本地路径保留为 fallback

**文件**: `api/members.py`（约 +30 行）

### 🟡 短期可推动（依赖 Gateway 微量改动）

#### T4. 推动 Gateway 激活 ContextCompressor

**intellect-team 侧**（`agent_api.rs`，~2 行）:
```rust
// 在两处 run_conversation() 调用之前添加:
let mut compressor = intellect_core::ContextCompressor::from_config(&session_config);
// 将 None::<&mut ContextCompressor> 替换为 Some(&mut compressor)
```

**WebUI 侧关联**:
- 前端 `compressing`/`compressed` handler 已就绪（`messages.js:2045-2117`）
- 需确认 pre-turn 压缩和 mid-turn 压缩不会在同一 turn 中重复触发
- 压缩阈值可通过 WebUI config 的 `compression_threshold` 字段传递到 `session.create`

#### T5. 推动 Gateway 激活 GoalTracker

**intellect-team 侧**（`agent_api.rs`，~3 行）:
```rust
let mut goal_tracker = intellect_core::goal_tracking::GoalTracker::new(None);
session_config.goal_tracking_enabled = true;
// 将 None::<&mut GoalTracker> 替换为 Some(&mut goal_tracker)
```

**WebUI 侧关联**:
- 前端 `goal`/`goal_continue` handler 已就绪（`messages.js:1772-1807`）
- `api/goals.py` 的本地 `GoalManager` 在 Docker 中可用（状态管理），需与 Gateway `GoalTracker` 协调不冲突
- WebUI 可选在 `session.create` 参数中传入 `goal_tracking_enabled` 标志

### 🔵 中期可推动

#### T6. Goal 完整闭环验证

依赖 T5。端到端测试：WebUI 设置 goal → Gateway `GoalTracker` 管理状态 → agent 执行 → `goal` 事件 → `goal_continue` 自动续跑。

#### T7. Gateway Compress 端点完善

Gateway `POST /v1/agent/compress` 使用内联 chat summarization，返回 `compressed_tokens: 1` 占位值。应接入真实的 `ContextCompressor.compress()` 方法。

### ⚪ 长期

#### T8. Gateway OAuth 端点 (C8-C9)

Gateway 有 `OAuthStore` 但无路由 handler。Docker 中本地 `intellect_cli.auth` 可用，不阻塞。

### 优先级排序

| 优先级 | 任务 | 工作量 | 依赖 | 影响 |
|--------|------|--------|------|------|
| P1 | T4 激活 ContextCompressor | ~4 行 Gateway | intellect-team | Mid-turn 压缩 |
| P1 | T5 激活 GoalTracker | ~6 行 Gateway | intellect-team | Goal 自动化 |
| P2 | T1 tool_progress UI 升级 | ~40 行 前端 | 无 | 工具执行可视化 |
| P2 | T2 Disconnect 自动重连 | ~80 行 前端 | 无 | 连接健壮性 |
| P3 | T3 Members 接入 Gateway | ~35 行 WebUI | 无 | 架构同源性 |
| P3 | T6 Goal E2E 验证 | 测试+调试 | T5 | Goal 闭环 |
| P4 | T7 Compress 端点完善 | ✅ `c31bf50` | intellect-team | 压缩准确性 |
| P5 | T8 OAuth 统一登录 | ~70 行 两端 | intellect-team | 统一认证 |

---

## 附录 A：T1-T8 详细实施方案（2026-07-05）

> **评审记录**: 2026-07-05 评审发现 R1（T1 tool_progress/tool 事件顺序倒置）已修正、R2（T5 GoalTracker 无 judge 限制）已标注、R3（T1-T3 工作量修正）。

---

### T1: `tool_progress` 前端 UI 升级

**当前状态**: `messages.js:1692-1696` — 仅 `console.debug`。Gateway 的 `agent_api.rs:430-433` 在 `ToolCallStart` 后合成 `tool_progress` 事件。

**关键约束（R1 发现）**: Gateway 的发送顺序是先 `tool_progress` 后 `tool`（`agent_api.rs:430→435`），前端收到 `tool_progress` 时 tool card DOM 尚未创建。不能直接 querySelector card。

**修正方案**: 使用 pending-progress Map + composer status 双通道：

1. 维护 `_pendingToolProgress: Map<streamId, {tool, preview}>` 全局变量
2. `tool_progress` handler：若 tool card 存在则更新 card；否则存入 pending map + 更新 composer status
3. `tool` handler（`appendLiveToolCard` 后）：检查 pending map → consume 并显示到新创建的 card 上
4. `tool_complete` handler：清除对应 pending 和 card 上的 progress 元素

**改动文件**: `static/messages.js`（~40 行）

**前端实现**:

```javascript
// 1. 在 SSE wiring 作用域顶部新增：
let _pendingToolProgress = new Map(); // tool_name → {preview}

// 2. tool_progress handler（替换 line 1692-1696）：
source.addEventListener('tool_progress', e => {
  const d = JSON.parse(e.data);
  if (!S.session || S.session.session_id !== activeSid) return;
  const tool = d.tool || '(unknown)';
  const preview = typeof d.preview === 'object'
    ? JSON.stringify(d.preview).slice(0, 100)
    : String(d.preview || '').slice(0, 100);
  // Update composer status as immediate feedback
  setComposerStatus(`Running: ${tool}...`);
  // Try to find existing card; if not found, store as pending
  const turn = document.getElementById('liveAssistantTurn');
  const cards = turn ? turn.querySelectorAll('.tool-card-row') : [];
  let found = false;
  for (const card of cards) {
    if ((card.textContent || '').includes(tool)) {
      _showToolProgressOnCard(card, preview);
      found = true;
      break;
    }
  }
  if (!found) {
    _pendingToolProgress.set(tool, preview);
  }
});

// 3. 在 tool card 创建后检查 pending（在 appendLiveToolCard 调用之后）：
// 在 messages.js 的 tool handler（line 1646/1685 附近）的 appendLiveToolCard 调用后添加：
const pendingPreview = _pendingToolProgress.get(tc.name);
if (pendingPreview) {
  // 用 setTimeout 确保 DOM 已插入
  setTimeout(() => {
    const turn = document.getElementById('liveAssistantTurn');
    const cards = turn ? turn.querySelectorAll('.tool-card-row') : [];
    for (const card of cards) {
      if ((card.textContent || '').includes(tc.name)) {
        _showToolProgressOnCard(card, pendingPreview);
        break;
      }
    }
  }, 0);
  _pendingToolProgress.delete(tc.name);
}

// 4. helper function（放在 ui.js 或 messages.js）：
function _showToolProgressOnCard(card, preview) {
  let el = card.querySelector('.tool-progress-status');
  if (!el) {
    el = document.createElement('span');
    el.className = 'tool-progress-status';
    el.style.cssText = 'display:inline-flex;align-items:center;gap:4px;font-size:0.82em;opacity:0.7;padding:2px 6px;';
    card.appendChild(el);
  }
  el.innerHTML = `<span class="spinner" style="width:10px;height:10px;"></span> ${_h(preview)}`;
}
```

**测试验证**:
1. Remote 模式下发需要工具调用的消息
2. 确认 composer status 立即显示 "Running: read_file..."
3. 确认工具卡片上出现进度行（spinner + preview）
4. 工具完成后 card progress 清除，status 恢复

---

### T2: Disconnect 自动重连策略

**当前状态**: `messages.js:2379-2387` disconnect 时插入静态 retry 提示，不自动重连。`messages.js:2400-2422` 已有 `reconnecting` 参数路径（支持 CSP replay），可复用。

**改动文件**: `static/messages.js`（~80 行）

**核心逻辑**:

```
disconnect 检测
  ├─ 非 remote 模式 → 现有行为（静态提示）
  └─ remote 模式
       ├─ 重试次数 < MAX (5次)
       │    ├─ 指数退避延迟 (1s→2s→4s→8s→16s，上限 30s)
       │    ├─ 更新 composer status 显示倒计时
       │    ├─ 延迟后查询 /api/chat/stream/status
       │    │    ├─ st.active → 重连现有 SSE stream
       │    │    ├─ st.replay_available → replay from run journal
       │    │    └─ 两者皆否 → run 已死，显示 retry 提示（停止重连）
       │    └─ try/catch → 状态查询失败，尝试重连 SSE 作为 fallback
       └─ 重试次数 >= MAX
            └─ 显示 "Connection lost — press Send to retry"
```

**关键实现细节**:

```javascript
// 在 SSE wiring 作用域顶部新增变量：
let _reconnectAttempt = 0;
const _MAX_RECONNECT = 5;
const _RECONNECT_BASE_MS = 1000;

function _reconnectDelay(){
  return Math.min(_RECONNECT_BASE_MS * Math.pow(2, _reconnectAttempt), 30000);
}

// 在 _closeSource() 调用之后（line ~2373 附近），修改 disconnect 处理：
// 将 line 2379-2383 的 remote 分支替换为：
if (cfg.agent_backend === 'remote' && _reconnectAttempt < _MAX_RECONNECT) {
  _reconnectAttempt++;
  const delay = _reconnectDelay();
  setComposerStatus(
    `Connection lost — retrying in ${Math.round(delay/1000)}s ` +
    `(${_reconnectAttempt}/${_MAX_RECONNECT})`
  );
  const sid = activeSid;
  const sid2 = streamId;
  setTimeout(async () => {
    try {
      const st = await api(
        `/api/chat/stream/status?stream_id=${encodeURIComponent(sid2)}`
      );
      if (st.active) {
        // Run still active — reconnect SSE
        _wireReconnectSSE(sid2);
        return;
      }
      if (st.replay_available) {
        // Replay from run journal
        const rp = _runJournalReplayParams();
        _wireSSE(new EventSource(
          `api/chat/stream?stream_id=${encodeURIComponent(sid2)}${rp}`,
          { withCredentials: true }
        ));
        return;
      }
    } catch (_) {}
    // Status check failed or run is dead — show retry prompt
    _showDisconnectRetryPrompt(sid);
  }, delay);
  return; // don't fall through to error message insertion
}
// 在正常 completion（done/message.complete/stream_end）时：
_reconnectAttempt = 0;
```

**注意事项**:
- `/api/chat/stream/status`（`routes.py:6700`）已存在，返回 `active` + `replay_available`
- Remote 模式的 `STREAMS[stream_id]` 在 `_run_agent_streaming_remote()` 的 finally 块中清理（`streaming.py:4472`）
- Gateway 有 orphan sweep（60s 周期，300s TTL），短时间断开 run 仍存活
- 重连使用**同一个 stream_id**，保证 Gateway 的 NDJSON 流关联正确

**测试验证**:
1. 对话进行中 kill Gateway 容器 → 确认倒计时显示
2. 在重连窗口内重启 Gateway → 确认自动恢复
3. 超过 5 次重试 → 确认显示 retry 提示
4. 非 remote 模式 → 确认行为不变

---

### T3: Members 路由接入 Gateway Proxy

**当前状态**: `RemoteAgentClient.get_teams()`/`get_projects()` 方法存在（`remote_agent_client.py:168-207`），但 `api/members.py` 路由仍直连本地 `agent.membership.MembershipStore`。

**关键约束**: Docker 中 `agent.membership` 已安装在 venv，功能不阻塞。此任务为架构改进。

**改动文件**: `api/members.py`（~35 行）

**实施**:

```python
# _get_teams_list()（line 3500），在现有逻辑之前插入：
def _get_teams_list(handler, parsed, actor: str) -> None:
    from api.config import is_remote_mode as _is_remote
    try: _is_remote = _is_remote
    except Exception: _is_remote = lambda: False

    if _is_remote():
        from api.config import get_remote_client
        rc = get_remote_client()
        if rc is not None:
            try:
                teams = rc.get_teams()
                json_response(handler, {"teams": teams})
            except Exception:
                logger.exception("Gateway get_teams failed")
                bad(handler, "Gateway teams unavailable", status=502)
            return

    # ... existing local store code unchanged ...

# _get_projects_list()（line 3880），同样模式：
def _get_projects_list(handler, parsed, actor: str) -> None:
    # 同上 — is_remote_mode() → get_remote_client().get_projects(team_id)
    # ... existing local store code unchanged ...
```

**格式兼容性验证**（实施前必须确认）:
- 本地 `store.list_teams_brief()` 返回格式 vs Gateway `GET /api/teams` 返回格式
- 若不一致，添加 field mapping adapter
- 前端 `sessions.js` / `members.js` 消费的 JSON schema 需保持不变

---

### T4: 推动 Gateway 激活 ContextCompressor

**文件**: `intellect-team/intellect-gateway/src/platform/agent_api.rs`

**正确 API**: `ContextCompressor::new(&config)`（非 `from_config`，`compressor.rs:104`）

**流式路径**（line 441 之前新增 + line 445 替换）:

```rust
// +++ 在 let mut pset = session_cfg.build_provider_set(); 之前 +++
let mut compressor = intellect_core::ContextCompressor::new(&session_cfg);

// 将 line 445:
//     None::<&mut intellect_core::ContextCompressor>,
// 替换为:
//     Some(&mut compressor),
```

**同步路径**（line 616-623）: 同样改动。

**配置参数**（`AgentConfig` 中已就绪）:

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `compression_enabled` | `true` | 是否启用压缩 |
| `compression_threshold` | `0.50` | 触发阈值（上下文长度的 50%） |
| `compression_protect_first_n` | — | 保护前 N 条消息 |
| `compression_protect_last_n` | — | 保护后 N 条消息 |
| `compression_target_ratio` | — | 压缩目标比例 |

**WebUI 侧关联**:
- 前端 `compressing`/`compressed` handler 已就绪
- Pre-turn 压缩（HTTP call）更新 `s.last_prompt_tokens` → mid-turn 压缩不会重复触发
- 压缩阈值可通过 WebUI config 传递到 `session.create` 参数

**激活后数据流**:
```
ContextCompressor.should_compress() → compress()
  → loop.rs emit StreamEvent::Compressing/Compressed
    → agent_api.rs map to NDJSON {"type":"compressing"/"compressed"}
      → messages.js:2045-2117 show toast
```

---

### T5: 推动 Gateway 激活 GoalTracker

**文件**: `intellect-team/intellect-gateway/src/platform/agent_api.rs`

**流式路径**（紧接 T4 改动之后）:

```rust
// +++ 在 compressor 声明之后 +++
session_cfg.goal_tracking_enabled = true;
let mut goal_tracker = intellect_core::goal_tracking::GoalTracker::new(None);

// 将 line 447:
//     None::<&mut GoalTracker>,
// 替换为:
//     Some(&mut goal_tracker),
```

**同步路径**（line 621）: 同样改动。

**🎯 Phase 1 已知限制**: `GoalTracker::new(None)` 不配置 judge provider → `judge_after_turn()` 永远返回 `GoalVerdict::Skipped` → goal **不会自动判定完成**。Phase 1 行为：
- ✅ Turn 计数（`increment_turn`）
- ✅ Auto-continue（`should_continue()` → loop 自动注入 continuation prompt）
- ✅ Turn 预算耗尽时自动停止（`max_turns` 到达后 `should_continue()` 返回 false）
- ❌ 自动判定 goal 完成（需 judge model）— 用户通过 `/goal status` 手动查看

**Phase 2 增强**: 配置 judge model（如 `claude-haiku-4-5`）→ `GoalTracker::new(Some(judge_provider))` → 每 3 轮自动 judge。

**WebUI 侧关联**:
- `api/goals.py` 的 `GoalManager`（本地持久化）与 Gateway `GoalTracker`（运行时引擎）**不冲突**——前者是存储层，后者是执行层
- `session.create` 可传 `"goal_tracking_enabled": true`，由 `build_session_config()` 映射到 `session_config`
- 前端 `goal`/`goal_continue` handler 已就绪

---

### T6: Goal 完整闭环验证

**依赖**: T5。

**涉及组件**:

| 层 | 组件 | 角色 |
|----|------|------|
| 存储 | `api/goals.py` → `GoalManager` → SessionDB | 持久化 goal state |
| 路由 | `api/routes.py:12378` → `/api/goal` | 命令处理 |
| 引擎 | Gateway `GoalTracker` → `loop.rs:2175-2209` | Turn 计数 + auto-continue |
| 事件 | `agent_api.rs:231-235` → NDJSON | 事件传输 |
| UI | `messages.js:1772-1807` | 状态提示 + 续写队列 |

**验证场景**:

| # | 场景 | 预期 |
|---|------|------|
| S1 | `/goal Write a test` → agent 自动执行 | `goal` 事件 → composer 显示 goal status |
| S2 | Goal active 时 turn 完成 | `goal_continue` 事件 → 自动发送下一条消息 |
| S3 | `turns_used >= max_turns` | 自动停止，composer 恢复空闲 |
| S4 | `/goal pause` 中途暂停 | auto-continue 停止 |
| S5 | `/goal resume` 恢复 | auto-continue 恢复 |
| S6 | 关闭浏览器后重新打开 session | goal state 从 SessionDB 恢复到 GoalTracker |

**Source of Truth 策略（Phase 1）**: WebUI `GoalManager` 为主（文件系统持久化）。`session.create` 时将当前 goal state 序列化传入 Gateway `GoalTracker` 初始化。Gateway 的运行时状态（turns_used）不写回 WebUI——下次 `session.create` 时 WebUI 根据自身的 turns tracking 更新。

---

### T7: Gateway Compress 端点完善

**文件**: `intellect-team/intellect-gateway/src/platform/agent_api.rs`（line 790-823）

**当前问题**:
- 使用内联 `pset.chat()` 做 summarization，不走 `ContextCompressor`
- `compressed_tokens: 1` 硬编码占位值
- 不支持 `prune_old_tool_results`（Phase 1 压缩优化）

**修正方案**: 重构 `handle_compress` 使用 `ContextCompressor.compress()`:

```rust
async fn handle_compress(req: Json<Value>, st: &AppState) -> ... {
    // ... parse params（保持不变）...
    let tmp_cfg = build_session_config(&st.agent_config, &params, &None);

    let mut compressor = intellect_core::ContextCompressor::new(&tmp_cfg);

    // 将 JSON messages 转为 ChatMessage
    let chat_msgs: Vec<ChatMessage> = messages.iter().filter_map(|m| {
        Some(ChatMessage {
            role: m.get("role")?.as_str()?.into(),
            content: m.get("content").and_then(|v| v.as_str()).map(|s| s.into()),
            content_parts: None,
            tool_calls: None, tool_call_id: None, reasoning_content: None,
        })
    }).collect();

    let result = compressor.compress(
        &chat_msgs,
        system_prompt.unwrap_or(""),
        Some(&focus_topic),
    ).await;

    match result {
        Some((compressed_msgs, meta)) => Ok(Json(json!({
            "id": req.id,
            "result": {
                "compressed_messages": compressed_msgs,
                "original_tokens": meta.original_prompt_tokens,
                "compressed_tokens": meta.compressed_prompt_tokens,
            }
        }))),
        None => Err(internal_error("compression produced no result".into())),
    }
}
```

**WebUI 侧**: `streaming.py:4173` 已正确解析返回字段，无需改动。

---

### T8: Gateway OAuth 端点

**当前状态**: Gateway `api_server.rs:114` 有 `OAuthStore` 但无路由 handler。Docker 中本地 `intellect_cli.auth` 可用，不阻塞。

**Gateway 侧**（intellect-team，`api_server.rs`）:

新增两个路由：

```rust
// GET /oauth/providers
async fn handle_oauth_providers(
    State(st): State<AppState>,
) -> Result<Json<Value>, (StatusCode, Json<Value>)> {
    let providers = match &st.oauth_store {
        Some(store) => store.list_providers().unwrap_or_default(),
        None => vec![],
    };
    Ok(Json(json!({"providers": providers})))
}

// POST /oauth/login
// Body: {"provider": "github", "redirect_uri": "http://localhost:9119/oauth/callback"}
async fn handle_oauth_login(
    State(st): State<AppState>,
    Json(body): Json<serde_json::Value>,
) -> Result<Json<Value>, (StatusCode, Json<Value>)> {
    let provider = body.get("provider").and_then(|v| v.as_str())
        .ok_or_else(|| bad_request("provider is required"))?;
    let redirect_uri = body.get("redirect_uri").and_then(|v| v.as_str())
        .unwrap_or("");
    let store = st.oauth_store.as_ref()
        .ok_or_else(|| (StatusCode::SERVICE_UNAVAILABLE,
            Json(json!({"error": {"message": "OAuth not configured"}}))))?;
    match store.start_auth(provider, redirect_uri) {
        Ok(auth_url) => Ok(Json(json!({"auth_url": auth_url}))),
        Err(e) => Err(internal_error(format!("OAuth error: {e}"))),
    }
}
```

**WebUI 侧**（`api/oauth.py`，~30 行）:

在 OAuth 流程入口函数添加 remote 分支，通过 `RemoteAgentClient._get()` proxy 到 Gateway。具体切入点取决于现有 `api/oauth.py` 的函数调用链。

**优先级**: P5 — 不阻塞。Docker 中本地 auth 链路可工作。

---

### 汇总

| 任务 | 侧 | 文件 | 行数 | 独立可做 | 阻塞项 |
|------|-----|------|------|---------|--------|
| T1 tool_progress UI | WebUI | `messages.js` | ~40 | ✅ | 无 |
| T2 Disconnect 重连 | WebUI | `messages.js` | ~80 | ✅ | 无 |
| T3 Members Gateway Proxy | WebUI | `members.py` | ~35 | ✅ | 无 |
| T4 激活 ContextCompressor | Gateway | `agent_api.rs` | ~4 | ❌ | intellect-team |
| T5 激活 GoalTracker | Gateway | `agent_api.rs` | ~6 | ❌ | intellect-team |
| T6 Goal E2E 验证 | 两端 | 多文件 | 调试 | ❌ | T5 |
| T7 Compress 端点完善 | Gateway | `agent_api.rs` | ✅ `c31bf50` | — |
| T8 OAuth 端点 | 两端 | 多文件 | ~70 | ❌ | intellect-team |

**本周可独立启动**: T1、T2、T3。

**推荐跨项目推动顺序**: T4 → T5（合计 <10 行 Gateway 改动，解锁 mid-turn 压缩 + goal 自动化）。

---

## 实施完成状态（2026-07-05 最终更新）

### WebUI 侧（本仓库）

| Commit | 任务 | 内容 |
|--------|------|------|
| `04988df` | T1-T3 | tool_progress UI + disconnect 重连 + Members proxy |
| `c4c4f74` | T8a | OAuth providers Gateway 接入 + code review 修复 |
| `4fb485d` | T10 + T8b | model.catalog 适配 + OAuth login proxy |
| `41655cc` | CR | 归一化下沉 + typed oauth_login + has_token 一致性 |
| `30b8e3c` | T6 | goal state 每 turn 传递到 Gateway GoalTracker |
| `acd6d49` | T6 | status 透传修复 |
| `9594712` | T9 | E2E 验证：OAuth payload 远程模式兼容 |
| `9648076` | T9 | E2E 验证：Teams fallback 优雅降级 |

**合计**: 8 个 commit, 9 个文件, +1,108/-46 行

### Gateway 侧（intellect-team）

| Commit | 任务 | 内容 |
|--------|------|------|
| `aef0fbc` | T4+T5 | 激活 ContextCompressor + GoalTracker |
| `9362147` | T6 | 解析 goal_state + 修复 sync 路径 |
| `0412b9c` | T9 | axum v0.8 路由语法修复 (`:param` → `{param}`) |
| `c31bf50` | T7 | compress 端点重构为 ContextCompressor |

**合计**: 4 个 commit, +55/-37 行

### 已验证状态

| 场景 | 状态 | 说明 |
|------|------|------|
| S0 健康检查 | ✅ | `backend=remote status=ok` |
| S5 Model Catalog | ✅ | Gateway 返回 provider groups |
| S6 OAuth Providers | ✅ | Gateway 返回 3 providers |
| S7 Teams | ⚠️ | 无 member token 时 fallback 到本地 store |

### 跨项目 C2-C9 全部完成

| # | 状态 |
|---|------|
| C1 approval_id | ✅ |
| C2-C7 StreamEvent 变体 + 激活 | ✅ |
| C8-C9 OAuth 端点 | ✅ |
