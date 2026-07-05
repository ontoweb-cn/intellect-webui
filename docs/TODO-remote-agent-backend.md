# Remote Agent 后端 TODO

> 对应方案: [docs/plans/remote-agent-backend-plan.md](docs/plans/remote-agent-backend-plan.md)
> 对应评审: Phase 1-5 实施计划已批准
> 创建日期: 2026-06-22
> 最新缺口分析: [docs/remote-agent-backend-gap-analysis.md](remote-agent-backend-gap-analysis.md) (2026-07-04)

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

- [ ] 端到端集成测试：启动 Gateway + WebUI（remote 模式），发送聊天消息，验证 NDJSON 响应
- [ ] `docker-compose.remote.yml` — 参考两容器部署配置（Gateway 端口 9091，非 9190）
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
- [x] Remote 模式 Metering — 添加 `meter().begin_session()` 注册，Gateway 负责 emit 用量数据（P2）
- [ ] Remote 模式 SessionDB 初始化 — Gateway 侧责任，WebUI 无需实现（P2）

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

- [ ] 删除 WebUI 中 in-process Python AIAgent 路径（Gateway 成为唯一 Agent 运行时）
- [ ] Gateway 和 WebUI 统一 agent 缓存（消除 SESSION_AGENT_CACHE 与 _agent_cache 的重复）
- [ ] Python AIAgent 路径迁移到 `resolve_agent_config_params()`（当前仅 remote 路径已迁移）

## P3 — intellect_cli 本地依赖解耦

> 详见 [remote-agent-backend-gap-analysis.md](remote-agent-backend-gap-analysis.md) P3 节

Remote 模式下 `_AGENT_DIR = None`，所有 `from intellect_cli.* import ...` 
在缺少本地 agent checkout 时会失败（18+ 个模块受影响）。虽然多数有 try/except 
保护，但功能会静默降级。

- [ ] 评估每个 `intellect_cli` 依赖项是否已由 Gateway HTTP API 覆盖
- [ ] 对 Gateway 已提供的功能：新增 `RemoteAgentClient` 方法对接 HTTP API
- [ ] 对 Gateway 未提供的功能：确认是否需要在 Gateway 中实现，或保留为 client-side 本地能力

---

## 三种部署模式

### 模式 1: 同节点（默认，不变）
```bash
./start.sh
# INTELLECT_WEBUI_AGENT_BACKEND 默认为 "python"
```

### 模式 2: 跨容器共享卷（不变）
```bash
export INTELLECT_WEBUI_AGENT_DIR=/mnt/agent/intellect-agent
export INTELLECT_WEBUI_PYTHON=/mnt/agent/intellect-agent/venv/bin/python
./start.sh
```

### 模式 3: 远程 Gateway（新增）
```bash
export INTELLECT_WEBUI_AGENT_BACKEND=remote
export INTELLECT_REMOTE_AGENT_URL=http://gateway:9190
export INTELLECT_REMOTE_AGENT_TOKEN=secret-token  # 可选
./start.sh
```

Docker Compose 参考:
```yaml
services:
  gateway:
    image: ontoweb/intellect-agent:latest
    environment:
      - INTELLECT_GATEWAY_HTTP_PORT=9190

  webui:
    image: ontoweb/intellect-webui:latest
    environment:
      - INTELLECT_WEBUI_AGENT_BACKEND=remote
      - INTELLECT_REMOTE_AGENT_URL=http://gateway:9190
    ports:
      - "9119:9119"
```

---

## 变更清单

| 文件 | 变更 | 说明 |
|------|------|------|
| `api/remote_agent_client.py` | **新增** | RemoteAgentClient 类，全部 11 个端点 |
| `api/config.py` | ~15 行 | remote 后端模式，新辅助函数 |
| `api/streaming.py` | ~300 行 | `_run_agent_streaming_remote()`，分发分支 |
| `api/routes.py` | ~100 行 | 4 个非流式调用点远程分发，`_get_remote_client()` |
| `api/agent_health.py` | ~20 行 | 远程模式健康检查 |
| `api/updates.py` | ~15 行 | 远程模式版本检测 |
| `api/providers.py` | ~10 行 | 远程模式跳过 PYTHONPATH |
| `tests/test_remote_agent_client.py` | **新增** | 27 个测试用例 |

---

## P1-WebUI — 审批与交互（Gateway P1 已就绪）

> Gateway 端已实现 approval callback + RunStateStore sync bridge。WebUI 端需对接。

- [ ] **Approval 对话框**：收到 `{"type":"approval","tool_name":...,"arguments":...}` → 弹出确认框
  - 文件：`remote_agent_client.py` 新增 `on_approval` 事件回调
- [ ] **新增 `resolve_approval()` 方法**：用户点击 Allow/Deny → `POST /v1/runs/{session_id}/approval {"choice":"once"|"deny"}`
  - 文件：`remote_agent_client.py`
  - Gateway 端点：`POST /v1/runs/{run_id}/approval`（已实现）
- [ ] **Steer 输入框**：运行中显示 steer 文本输入框 → `POST /v1/agent/steer {"session_id","text"}`
- [ ] **Cancel 按钮**：运行中显示取消按钮 → `POST /v1/agent/cancel`
- [ ] **`tool_progress` 处理**：解析 `{"type":"tool_progress","tool":...,"preview":...}` → 显示进度条
- [ ] **`stream_end` 处理**：解析 `{"type":"stream_end"}` → 标记流结束
- [ ] **`metering` 处理**：解析 `{"type":"metering","input_tokens":...,"output_tokens":...,"cost_usd":...}` → 显示成本
- [ ] **`approval_responded` 处理**：解析 `{"type":"approval_responded","tool_name":...,"choice":...}` → 更新审批状态

**注意**：`metering` 和 `approval_responded` 是新增事件类型，需添加到 `KNOWN_EVENT_TYPES`。

## P2-WebUI — 会话管理（Gateway P2 已就绪）

- [ ] **会话创建**：页面加载 → `session.create` 传入 19 个参数
- [ ] **会话关闭**：页面关闭/切换 → `session.close`
- [ ] **历史恢复**：`session.create` 时传入 `messages` 数组
- [ ] **模型切换**：覆盖 `model`/`base_url`/`api_key` 参数
- [ ] **用量显示**：定期调用 `session.get_usage` 显示 `message_count/api_calls/total_cost_usd`
- [ ] **记忆提交**：对话结束调用 `session.commit`

## P3-WebUI — 压缩（Gateway P1 已就绪）

- [ ] **自动压缩触发**：`current_tokens > threshold` → `POST /v1/agent/compress`
- [ ] **压缩模型配置**：`COMPRESSION_MODEL=claude-haiku-4-5`

## P4-WebUI — 多用户与 OAuth（Gateway P3 规划中）

- [ ] **OAuth 登录流**：`GET /oauth/providers` → 显示提供者列表 → `POST /oauth/login` → 弹出浏览器窗口
- [ ] **Member token 认证**：使用 `imt_*` token 替代全局 token
- [ ] **Team/Project 选择器**：`GET /api/teams` + `GET /api/projects`
- [ ] **Member context 传递**：`session.create` 时传入 `member_context`

## P5-WebUI — 高级功能（依赖 Gateway P5）

- [ ] **Model catalog**：`model.catalog` → 模型下拉选择器
- [ ] **Goal tracking UI**：`goal`/`goal_continue` 事件
- [ ] **Interim assistant**：`interim_assistant` 事件
- [ ] **Clarify 交互**：`clarify` 事件 → 多选题 UI
- [ ] **Idempotency-Key**：请求重试 header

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
| `POST /v1/runs/{id}/approval` | **需新增** `resolve_approval()` | 🔴 |
| `GET /health` | `agent_health.py` | ✅ |
| `GET /oauth/providers` | 新增 | 🔵 |
| `POST /oauth/login` | 新增 | 🔵 |
| `GET /api/teams` | 新增 | 🔵 |
| `GET /api/projects` | 新增 | 🔵 |
