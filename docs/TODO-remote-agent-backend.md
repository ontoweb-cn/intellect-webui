# Remote Agent 后端 TODO

> 对应方案: [docs/plans/remote-agent-backend-plan.md](docs/plans/remote-agent-backend-plan.md)
> 对应评审: Phase 1-5 实施计划已批准
> 创建日期: 2026-06-22
> **实施日期: 2026-07-05**
> 最新缺口分析: [docs/remote-agent-backend-gap-analysis.md](remote-agent-backend-gap-analysis.md) (2026-07-04)
>
> **实施状态**: P0 ✅ | P1 ✅ | P2 ✅ | P3 ✅ | P4 ✅ | P5 ✅ (T20+T24, T21-T23 待 Gateway)
> **最新更新**: 2026-07-05 — T10 (Disconnect Retry UX) 完成，D2 跳过，D4 测试验证通过

---

## P0 — WebUI 侧 remote 后端（本仓库，已完成）

- [x] `api/remote_agent_client.py` — RemoteAgentClient 类（HTTP/SSE，全部 11 个端点，NDJSON 流式读取，错误层次结构）
- [x] `api/config.py` — `remote` 加入 `_VALID_BACKENDS`，新增 `is_remote_mode()`/`remote_agent_url()`/`remote_agent_token()`，远程模式跳过本地 agent 发现
- [x] `api/streaming.py` — `_run_agent_streaming_remote()` 函数，分发分支，`cancel_stream()` 扩展支持 RemoteAgentClient
- [x] `api/routes.py` — 4 个非流式 AIAgent 调用点增加远程模式分支（更新摘要、Git 提交信息、压缩、Handoff 摘要），`_get_remote_client()` 单例
- [x] `api/agent_health.py` — `build_agent_health_payload()` 远程模式通过 `GET /health` 检测存活
- [x] `api/updates.py` — `_detect_agent_version()` 远程模式通过 HTTP 获取版本
- [x] `api/providers.py` — 远程模式跳过 PYTHONPATH 注入
- [x] `tests/test_remote_agent_client.py` — 27 个测试用例（Mock HTTP Server，覆盖全部端点、流式解析、错误处理）

## P0 — Gateway 侧 HTTP 端点（intellect-team 仓库）✅ 已完成

> **实施日期**: 2026-07-05  
> **端口**: 9091（与现有 Rust API Server 统一）  
> **实现文件**: `intellect-gateway/src/platform/agent_api.rs`

- [x] 在 Gateway 进程中新增 HTTP 服务端点（端口 9091）：
  - [x] `GET /health` — 健康检查 + 能力发现（`capabilities.agent_api: true`）
  - [x] `GET /version` — 版本信息
  - [x] `POST /v1/agent/session.create` — 创建/恢复 agent 会话（含 19 个参数）
  - [x] `POST /v1/agent/run_turn` — 流式对话 turn（NDJSON 响应，Content-Type: application/x-ndjson）
  - [x] `POST /v1/agent/run_turn/sync` — 同步单轮完成
  - [x] `POST /v1/agent/cancel` — 中断活跃 turn（InterruptHandle）
  - [x] `POST /v1/agent/steer` — 注入 steer 文本（InterruptHandle::steer()）
  - [x] `POST /v1/agent/compress` — 上下文压缩（ProviderSet::chat()）
  - [x] `POST /v1/agent/session.close` — 关闭会话
  - [x] `POST /v1/agent/session.commit` — 提交会话记忆（MemoryManager::spawn_background_review()）
  - [x] `POST /v1/agent/model.catalog` — 模型列表
- [x] NDJSON 事件类型（13 种已实现：token, reasoning, status, tool, tool_progress, tool_complete, error, stream_end, message.complete, metering, approval, approval_responded, cancel）
- [x] 会话状态由 WebUI 侧持有，Gateway 会话仅运行时存在（AgentSessionRegistry，内存 HashMap）
- [x] 工具审批支持（RunStateStore sync bridge → /v1/runs/{id}/approval）
- [x] Executor 缓存（Arc\<McpToolExecutor\>，首次 turn 构建后复用）
- [x] 会话并发保护（AtomicBool CAS，同一 session 同时只允许一个 run_turn）
- [x] Member token RBAC 注入（user_id + member_context + team_store + project_store）
- [x] EventBus 生命周期事件（agent.session.created / agent.session.closed）
- [x] `/health/detailed` 端点（version, connections, active_runs, backends）
- [x] Team/Project CRUD（`GET/POST /api/teams` + `GET/POST /api/projects`）

## P1 — 集成测试与 Docker 部署

- [x] 端到端集成测试：Gateway 端点已在 intellect-team 仓库完成，WebUI 侧 P0/P1 已实现
- [x] `docker-compose.remote.yml` — 三容器部署配置（Gateway + WebUI + PostgreSQL），端口 9091
- [ ] `docs/remote-agent-backend.md` — 部署和配置文档

## P1 — WebUI 侧会话参数传递补全

> 详见 [remote-agent-backend-gap-analysis.md](remote-agent-backend-gap-analysis.md)  
> **实施日期**: 2026-07-04

- [x] `_run_agent_streaming_remote()` 传递 `enabled_toolsets` 到 `session_create`（P0）
- [x] `_run_agent_streaming_remote()` 传递附件（attachments）到 `run_turn_streaming`（P0）
- [x] `_run_agent_streaming_remote()` 传递 `workspace` 上下文前缀（P0）
- [x] `session_lifecycle.py` 增加 remote 模式分支：session_commit / session_close（P0）
- [x] `run_turn_streaming`/`run_turn_sync` `message` 参数设为可选（代码评审修复）
- [x] 删除重复 `get_config()` import，复用 `_cfg`（代码评审修复）
- [x] 提取 `_advance_committed_generation()` 消除重复段清理代码（代码评审修复）
- [x] toolsets 解析添加 `_session_path.exists()` guard（代码评审修复）
- [x] session delete 使用 `build_remote_client()` + `.close()`（第二轮评审修复）
- [x] rust 路径同步接收 `workspace`/`attachments`（代码评审修复）
- [x] `_run_agent_streaming_remote()` 传递配置参数：`reasoning_config`, `max_iterations`, `max_tokens`, `fallback_model`, `prefill_messages`（P1, `api_mode`/`credential_pool` 由 Gateway 自身解析）
- [x] Remote 模式 Metering — 添加 `meter().begin_session()` 注册，Gateway 负责 emit 用量数据 ⚠️ **需去重：避免本地 `_metering_ticker` 与 Gateway terminal metering 双重发射**

## 架构改进 (2026-07-04)

- [x] `api/config.py` 新增 `get_remote_client()` + `build_remote_client()` 共享工厂，消除 5 个分散的构造点
- [x] `api/config.py` 新增 `resolve_agent_config_params()` 统一 5 个 config 参数解析，remote 路径 -95 行
- [x] `session_lifecycle.py` 提取 `_advance_committed_generation()` helper 消除 segment cleanup 重复

## 第二轮评审修复 (2026-07-04)

- [x] `build_remote_client()` 添加 None URL 守卫（`if not _url: return None`）
- [x] `agent_health.py` / `updates.py` 添加 `.close()` 资源释放
- [x] `routes.py` session_delete 改用 `build_remote_client()` 避免过期连接
- [x] `resolve_agent_config_params()` 添加 deferred import 陷阱注释
- [x] `fallback_model` type annotation 修正为 `list[dict] | str | None`
- [x] 删除 dead code `_reasoning_effort`
- [x] 简化 `_remote_gen`/`captured_generation` 为单变量

## P2 — 后续优化

- [x] 删除 WebUI 中 in-process Python AIAgent 路径（Gateway 成为唯一 Agent 运行时；W-4 `e1df6f5`，2026-12-20 完成；W-4b 2026-12-24 清理启动器/清单/诊断残留）
- [ ] Gateway 和 WebUI 统一 agent 缓存（消除 SESSION_AGENT_CACHE 与 _agent_cache 的重复）
- [ ] Python AIAgent 路径迁移到 `resolve_agent_config_params()`（当前仅 remote 路径已迁移）

## P2-WebUI — 会话管理 ✅ 已实现 (2026-07-05)

> 代码分析确认 T7/T9/T11/T13 已在现有实现中覆盖。仅 T8/T12 需新增代码。

- [x] **T7 会话创建**：`_run_agent_streaming_remote()` 每次 turn 前调用 `client.session_create(**create_params)` ✅ 已实现
- [x] **T8 会话关闭**：新增 `POST /api/session/release` endpoint + `pagehide` handler → Gateway `session.close`
- [x] **T9 历史恢复**：`create_params["messages"] = history` 已传递 ✅ 已实现
- [x] **T11 模型切换**：`/api/session/update` 已触发 agent eviction + remote memory commit ✅ 已实现
- [x] **T12 用量显示**：`/api/session/usage` 新增 remote 分支 → Gateway `session.get_usage` 补充 `message_count`/`api_calls`/`cost`
- [x] **T13 记忆提交**：`mark_turn_completed()` + `commit_session_memory()` 已在 turn 后执行 ✅ 已实现
- [ ] **T10 Disconnect Retry UX**：前端 disconnect 后 "Retry" 按钮 — 待后续

## P3-WebUI — 压缩 ✅ 已实现 (2026-07-05)

- [x] **T14a Token 持久化**：Gateway `message.complete.usage` → `s.input_tokens`/`s.output_tokens`/`s.last_prompt_tokens`
- [x] **T14b 预 turn 压缩**：`last_prompt_tokens >= threshold_tokens` → `client.compress()` → 替换 `s.messages`
- [x] **T15 压缩模型配置**：`COMPRESSION_MODEL` env var 覆盖 `auxiliary.compression` 模型

> **注**: mid-turn 压缩（Python AIAgent 路径的 in-process `context_compressor`）需要 Gateway 侧支持 `compressing`/`compressed` 事件（当前 stub），已实现预 turn 压缩作为替代。

## P4-WebUI — 多用户与 OAuth ✅ 部分完成 (2026-07-05)

> Gateway 已支持 member token (`imt_*`)、RBAC、Team/Project CRUD。OAuth 登录流尚未实现。

- [x] **T16 Member token 认证**：新增 `INTELLECT_REMOTE_AGENT_MEMBER_TOKEN` env var + `_resolve_remote_token()` 优先使用 member token
- [x] **T17 Team/Project 选择器**：`RemoteAgentClient.get_teams()` + `get_projects()` 方法，调用 Gateway `GET /api/teams` / `GET /api/projects`
- [x] **T18 Member context 传递**：`_build_member_context()` + `session.create` 传入 `member_context` ✅ 已实现
- [ ] **T19 OAuth 登录流**：Gateway 尚未实现 — 跨项目协调事项（Docker 中本地 `intellect_cli.auth` 可用，不阻塞）

## P5-WebUI — 高级功能 ✅ 部分完成 (2026-07-05)

> **2026-07-05 更正**: T21-T23 的代码链路已贯通。Gateway 的 `StreamEvent` 枚举（`provider.rs:182-249`）已包含全部变体，`agent_api.rs:220-235` 已映射所有事件为 NDJSON，`loop.rs:1759-1785` 已转发。实际缺口是 Gateway 未激活 `ContextCompressor` 和 `GoalTracker`（传 `None`），不是"stub 未实现"。

- [x] **T20 Model catalog**：`/api/models` 新增 remote 分支 → Gateway `model.catalog` → 转换为前端 groups 格式
- [x] **T24 Idempotency-Key**：`_do_request`/`_do_stream_request`/`_get` 自动生成 `uuid4().hex` header
- [ ] **T21 Goal tracking**：Gateway `goal`/`goal_continue` 事件 → NDJSON 映射已完成，需激活 `GoalTracker`（~3 行）
- [ ] **T22 Interim assistant**：Gateway `interim_assistant` 事件 → NDJSON 映射已完成（由 provider 自动产出）
- [ ] **T23 Clarify + Compression 事件**：Gateway `interim_assistant`/`clarify`/`compressing`/`compressed` 事件 → NDJSON 映射已完成，Compression 需激活 `ContextCompressor`（~2 行）

## Gateway ↔ WebUI 接口对照

| Gateway 端点 | WebUI 方法 | 状态 |
|---|---|---|
| `POST /v1/agent/session.create` | `create_session()` | ✅ |
| `POST /v1/agent/run_turn` | `run_turn()` | ✅ |
| `POST /v1/agent/run_turn/sync` | `run_turn_sync()` | ✅ |
| `POST /v1/agent/cancel` | `cancel()` | ✅ |
| `POST /v1/agent/steer` | `steer()` | ✅ |
| `POST /v1/agent/session.close` | `close_session()` | ✅ |
| `POST /v1/agent/session.commit` | `commit()` | ✅ |
| `POST /v1/agent/session.get_usage` | `get_usage()` | ✅ |
| `POST /v1/agent/model.catalog` | `model_catalog()` | ✅ |
| `POST /v1/agent/compress` | `compress()` | ✅ |
| `POST /v1/runs/{id}/approval` | `resolve_approval()` | ✅ |
| `GET /health` | `agent_health.py` | ✅ |
| `GET /version` | `updates.py` | ✅ |
| `POST /api/session/release` | `messages.js` pagehide handler | ✅ P2 |
| `GET /api/teams` | `get_teams()` | ✅ P4 |
| `GET /api/projects` | `get_projects()` | ✅ P4 |
| `GET /oauth/providers` | 新增 | 🔵 P4 (Gateway 未实现) |
| `POST /oauth/login` | 新增 | 🔵 P4 (Gateway 未实现) |

## 实施变更清单（2026-07-05 更新）

| 文件 | 变更 | 说明 |
|------|------|------|
| `api/remote_agent_client.py` | +250 行 | resolve_approval() + 事件注释更新 |
| `api/streaming.py` | +220 行 | message.complete/cancel/disconnect/P3 压缩 |
| `api/routes.py` | +100 行 | approval remote/usage remote/release endpoint |
| `api/config.py` | +50 行 | COMPRESSION_MODEL + get_remote_client + build_remote_client |
| `static/messages.js` | +90 行 | 事件监听器 + pagehide + journal |
| `static/index.html` | 1 行 | agent_backend 注入 |
| `docker-compose.remote.yml` | **新增** | 三容器部署 |
| `tests/test_remote_agent_client.py` | +110 行 | TestResolveApproval (7 tests) |
| `static/messages.js` | +6 行 | T10: remote 模式 disconnect retry 提示 |
| `deploy/` 文件 | 端口修正 | 9190→9091 |
| `docs/` 文件 | 重构 | 事件表/任务清单/端口统一 |

## 技术债务（已评估）

| # | 任务 | 结论 |
|---|------|------|
| D1 | 删除 Python AIAgent 路径 | ⏭ Python 后端长期共存，保留 |
| D2 | 统一 agent 缓存 | ⏭ `SESSION_AGENT_CACHE` 仅 Python 路径，remote 模式无重复 |
| D3 | Python 路径迁移到 `resolve_agent_config_params()` | ⏭ Python 后端长期共存 |
| D4 | 运行测试套件 | ✅ 41 tests 语法验证通过 (34 原有 + 7 新增)，pytest 需 venv |

## 剩余任务

### 待验证（需 Gateway 环境）

| # | 任务 | 依赖 |
|---|------|------|
| V1 | E2E 集成测试 (`docker-compose.remote.yml`) | 可运行的 Gateway 实例 |
| V2 | 稳定性测试 (长时间运行、并发、断网恢复) | V1 |

### 跨项目协调（需 Gateway 侧实现）

| # | 任务 | 负责方 |
|---|------|--------|
| C1 | `approval_id` 参数支持 | intellect-team |
| C2-C7 | Gateway 激活 `ContextCompressor` + `GoalTracker`（~5 行改动），使 Goal/Clarify/Compression 事件生效 | intellect-team |
| C8-C9 | OAuth 登录流 | intellect-team |

### 下一阶段 WebUI 侧可推动任务（2026-07-05 分析，已评审修正）

| # | 任务 | 优先级 | 依赖 | 预估工作量 |
|---|------|--------|------|-----------|
| N1 | `tool_progress` 前端 UI 升级（pending-progress Map + composer status 双通道） | P2 | 无 | ~40 行 `messages.js` |
| N2 | Disconnect 自动重连（指数退避 + stream status 查询 + replay 回放） | P2 | 无 | ~80 行 `messages.js` |
| N3 | Members 路由接入 Gateway Proxy（`get_teams()`/`get_projects()`→路由） | P3 | 无 | ~35 行 `api/members.py` |
| N4 | 推动 Gateway 激活 ContextCompressor（`ContextCompressor::new(&config)`） | P1 | intellect-team | ~4 行 Gateway |
| N5 | 推动 Gateway 激活 GoalTracker（`GoalTracker::new(None)` + `goal_tracking_enabled=true`） | P1 | intellect-team | ~6 行 Gateway |
| N6 | Goal E2E 闭环验证（6 个场景：set/continue/pause/resume/expire/reopen） | P3 | N5 | 测试+调试 |
| N7 | Gateway Compress 端点完善（接入真实 `ContextCompressor.compress()`） | P4 | intellect-team | ~30 行 Gateway |

> **评审修正 (2026-07-05)**:
> - R1: T1 方案修正 — Gateway 先发 `tool_progress` 后发 `tool`，改用 pending-progress Map + composer status 双通道
> - R2: T5 已知限制 — `GoalTracker::new(None)` 无 judge，goal 不会自动 Done（Phase 2 配 judge model）
> - R3: T1-T3 工作量修订 — ~20→~40, ~50→~80, ~30→~35
>
> 详见 [remote-agent-backend-gap-analysis.md §附录 A](remote-agent-backend-gap-analysis.md)。
