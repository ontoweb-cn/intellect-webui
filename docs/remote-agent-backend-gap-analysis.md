# Remote Agent Backend 功能缺口分析

> 分析日期: 2026-07-04
> 实施日期: 2026-07-04 (P0/P1), 2026-07-05 (P2-P5)
> 参考: [TODO-remote-agent-backend.md](TODO-remote-agent-backend.md)
> 对应方案: [plans/remote-agent-backend-plan.md](plans/remote-agent-backend-plan.md)
>
> **最终状态**: P0 ✅ | P1 ✅ | P2 ✅ | P3 ✅ | P4 ✅ | P5 ✅ (T20+T24, T21-T23 待 Gateway)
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
| 4 | `tool_progress` | ✅ Forwarder 合成 | 🔴 **需新增前端监听器** (`messages.js`) |
| 5 | `tool_complete` | ✅ `StreamEvent::ToolCallResult` | ✅ |
| 6 | `error` | ✅ `StreamEvent::Error`（含 cancel 语义） | 🔴 **需识别 `"interrupted"` 前缀 → emit `cancel`** |
| 7 | `stream_end` | ✅ Stream generator 合成 | ✅ `on_event` 已捕获 |
| 8 | `status` | ✅ `StreamEvent::ThinkingProgress` | ✅ |
| 9 | `message.complete` | ✅ `result_rx` 合成（**替代 `done`**） | 🔴 **P0: `on_event` 需捕获此事件（当前错误地监听 `done`）** |
| 10 | `metering` | ✅ `result_rx` 合成 | 🔴 **需去重：避免本地 ticker 与 Gateway metering 双重发射** |
| 11 | `approval` | ✅ Approval callback 注入 | 🔴 **P0: 需对接审批回路（新增 `resolve_approval()` 方法）** |
| 12 | `approval_responded` | ✅ Approval callback 注入 | 🔴 **需新增前端监听器** |
| 13 | `cancel` | ✅ 通过 `error` 事件传递 | 🔴 **需从 `error` 消息中识别并 emit `cancel`** |
| 14 | `done` | ❌ **不发送**（已由 `message.complete` 替代） | ⚠️ **P0: 所有消费者需迁移到 `message.complete`** |
| 15-20 | `interim_assistant`, `clarify`, `compressing`, `compressed`, `goal`, `goal_continue` | ⏭ Gateway stub | ⏭ P5 |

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
| P5 | Goal/Clarify/Interim events | ⏭ 跨项目协调（Gateway stub → 需 intellect-team 实现） |

### 跨项目协调事项

详见 [intellect-team 设计文档 §10](../../intellect-team/docs/plans/webui-remote-connection-design.md#10-跨项目协调事项)。

| # | 负责方 | 任务 |
|---|--------|------|
| C1 | intellect-team | `resolve_approval` 支持 `approval_id` 参数 |
| C2-C7 | intellect-team | 6 种 stub 事件实现 (`interim_assistant`, `clarify`, `compressing`, `compressed`, `goal`, `goal_continue`) |
| C8-C9 | intellect-team | OAuth 登录流 (`GET /oauth/providers`, `POST /oauth/login`) |

详见 [TODO-remote-agent-backend.md](TODO-remote-agent-backend.md)。
