# Intellect Agent MCP 架构与实现机制

本文档梳理 **intellect-agent** 的 MCP（Model Context Protocol）客户端/服务端实现，以及 **intellect-webui** 的 MCP 管理 API 与 UI 集成。代码路径以 `~/workspace/intellect-agent` 与 `~/workspace/intellect-webui` 为准。

---

## 1. 整体架构：两条方向

```mermaid
flowchart TB
    subgraph Agent["intellect-agent 进程"]
        MT["model_tools.py<br/>get_tool_definitions / handle_function_call"]
        REG["tools/registry.py<br/>统一工具注册表"]
        MCP["tools/mcp_tool.py<br/>MCP Client"]
        LOOP["_mcp_loop 后台线程<br/>专用 asyncio event loop"]
    end

    subgraph Config["~/.intellect/config.yaml"]
        CFG["mcp_servers: { name: { command/url, ... } }"]
    end

    subgraph External["外部 MCP Servers"]
        STDIO["stdio 子进程<br/>npx / python / ..."]
        HTTP["HTTP / StreamableHTTP"]
        SSE["SSE transport"]
    end

    subgraph Outbound["对外暴露（MCP Server 角色）"]
        SERVE["mcp_serve.py<br/>intellect mcp serve"]
        TOOLS_SRV["agent/transports/intellect_tools_mcp_server.py"]
        WEBUI_SRV["intellect-webui/mcp_server.py"]
    end

    CFG --> MCP
    MCP --> LOOP
    LOOP --> STDIO & HTTP & SSE
    MCP -->|"discover + register"| REG
    REG --> MT
    MT -->|"LLM tool call"| REG
    REG -->|"dispatch handler"| MCP

    SERVE & TOOLS_SRV & WEBUI_SRV -.->|"供 Cursor/Claude/Codex 调用"| External
```

| 方向 | 模块 | 作用 |
|------|------|------|
| **Client（主路径）** | `intellect-agent/tools/mcp_tool.py` | 连接外部 MCP server，发现工具，注册进 registry，运行时转发调用 |
| **Server（消息桥）** | `intellect-agent/mcp_serve.py` | `intellect mcp serve`，把会话/消息能力暴露给 Claude Code、Cursor 等 |
| **Server（Codex 桥接）** | `intellect-agent/agent/transports/intellect_tools_mcp_server.py` | codex_app_server 运行时暴露 web_search、browser 等无状态工具 |
| **Server（WebUI）** | `intellect-webui/mcp_server.py` | 暴露项目/会话管理工具（独立实现，配置方式相同） |

---

## 2. 配置入口：`mcp_servers`

配置写在 `~/.intellect/config.yaml`：

```yaml
mcp_servers:
  filesystem:
    command: "npx"
    args: ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]
    env: {}
    timeout: 120
    connect_timeout: 60
    enabled: true
    supports_parallel_tool_calls: false
    tools:
      include: []   # 白名单
      exclude: []   # 黑名单
  remote_api:
    url: "https://example.com/mcp"
    headers:
      Authorization: "Bearer ${API_TOKEN}"
    transport: sse
    auth: oauth
```

- 加载：`_load_mcp_config()`（`tools/mcp_tool.py`）读 config，解析 `${ENV_VAR}`。
- CLI 管理：`intellect_cli/mcp_config.py`（`intellect mcp add/remove/list/test/configure`）。
- 用户文档：`intellect-agent/website/docs/user-guide/features/mcp.md`。

---

## 3. MCP Client 核心：`tools/mcp_tool.py`

### 3.1 后台事件循环 + 长连接

- 独立 daemon 线程运行 `_mcp_loop`，避免阻塞主线程或 gateway asyncio loop。
- 每个 server 一个 `MCPServerTask`，整个 connect/discover/serve/disconnect 在同一 asyncio Task 内完成（满足 anyio cancel-scope 约束）。
- 支持 **stdio**、**HTTP/StreamableHTTP**、**SSE** 三种 transport。
- 每个 server 有 `_rpc_lock`，串行化 JSON-RPC，防止 `list_changed` 通知与 tool call 并发导致 stdio stream wedge。

### 3.2 发现与注册

公开入口 `discover_mcp_tools()`：

1. `_load_mcp_config()` 读配置
2. `register_mcp_servers()` 并行连接尚未在 `_servers` 中的 server（`enabled: false` 跳过）
3. `_discover_and_register_server()` → `_register_server_tools()`
4. 返回所有已注册 MCP 工具名

**幂等**：已连接 server 不重连；失败的可下次重试。

**触发时机**（不在 `model_tools` import 时自动执行，避免 gateway 阻塞 #16856）：

| 入口 | 调用方式 |
|------|----------|
| `cli.py` / `intellect_cli/main.py` | 启动时 inline |
| `gateway/run.py` | `run_in_executor` |
| `tui_gateway/entry.py` | 启动时 inline |
| `acp_adapter/entry.py` | `asyncio.to_thread` |
| `intellect_cli/mcp_startup.py` | 后台 daemon 线程 |
| `intellect-webui/api/streaming.py` | 每次 agent 流式请求前，且在 `INTELLECT_HOME` 切换之后（#1968） |

### 3.3 工具名映射

外部工具名加前缀，避免与内置工具冲突：

```
mcp_{safe_server_name}_{safe_tool_name}
```

- `sanitize_mcp_name_component()` 将非 `[A-Za-z0-9_]` 替换为 `_`。
- 注册时 **toolset** = `mcp-{server_name}`，并 `registry.register_toolset_alias(server_name, f"mcp-{server_name}")`，可用 server 名或 `mcp-{name}` 启用。
- 额外 utility tools：`list_resources`、`read_resource`、`list_prompts`、`get_prompt`（按 server capability 与配置门控）。

### 3.4 运行时调用

```
LLM tool_call → model_tools.handle_function_call()
              → registry.dispatch()
              → _make_tool_handler() 闭包
              → _run_on_mcp_loop(session.call_tool(...))
              → JSON 字符串返回模型
```

容错：circuit breaker（3 次失败 → 60s 冷却）、OAuth 401 恢复、session 过期重连、错误 credential 脱敏、图片块转 `MEDIA:` 标签。

### 3.5 Sampling（反向 LLM 请求）

MCP server 可通过 `sampling/createMessage` 请求 Intellect 补全。`SamplingHandler` 作为 `ClientSession` 的 `sampling_callback`，经 `agent.auxiliary_client.call_llm()` 调用辅助模型。

### 3.6 状态查询

`get_mcp_status()` 返回 `{name, transport, tools, connected}`，供 CLI banner 与 WebUI 只读面板使用。

---

## 4. 工具注册表：`tools/registry.py`

所有工具（内置 + MCP + 插件）统一注册：

- `register(name, toolset, schema, handler, check_fn, ...)`
- `dispatch(name, args)` 执行 handler
- `deregister(name)` 供动态 `list_changed` 刷新移除过时工具
- `_generation` 计数器供 `get_tool_definitions()` 缓存失效

`model_tools.py` import 时仅 `discover_builtin_tools()`；MCP 由各入口显式 `discover_mcp_tools()`。

---

## 5. 对外 MCP Server（反向暴露）

| 模块 | 命令/入口 | 暴露内容 |
|------|-----------|----------|
| `mcp_serve.py` | `intellect mcp serve` | 会话列表、读消息、发消息、事件轮询、审批 |
| `intellect_tools_mcp_server.py` | Codex 子进程 stdio MCP | web_search、browser_*、vision、skills、kanban 等**无状态**工具 |
| `intellect-webui/mcp_server.py` | `python3 mcp_server.py` | list/create/rename/delete project、rename/move/list session |

`delegate_task`、`memory`、`session_search` 等需要 `AIAgent` 上下文的工具**不**通过 stateless MCP 暴露。

---

## 6. WebUI 衔接（概要）

- **发现**：`api/streaming.py` 在 `INTELLECT_HOME` 切换后调用 `discover_mcp_tools()`。
- **工具集**：`_resolve_cli_toolsets()` → `intellect_cli.tools_config._get_platform_tools(cfg, "cli")`，自动包含已启用 MCP server 名。
- **管理 API**：见下文第 10 节。

---

## 7. OAuth 刷新流程（深入）

### 7.1 组件职责

| 模块 | 职责 |
|------|------|
| `tools/mcp_oauth.py` | Token 磁盘存储（`intellectTokenStorage`）、浏览器回调、client metadata |
| `tools/mcp_oauth_manager.py` | **进程级单例** `MCPOAuthManager`；唯一实例化 SDK `OAuthClientProvider` 的地方 |
| `tools/mcp_tool.py` | HTTP transport 挂载 OAuth provider；401 时触发恢复 + reconnect |

### 7.2 Provider 构建（连接时）

HTTP server 且 `auth: oauth` 时，`MCPServerTask._run_http()` 调用：

```python
_oauth_auth = get_manager().get_or_build_provider(server_name, url, config.get("oauth"))
```

`get_or_build_provider()`：

1. 按 `server_name` 缓存 `_ProviderEntry`（URL 变更则丢弃缓存）
2. 构建 `intellectMCPOAuthProvider`（SDK `OAuthClientProvider` 子类）
3. 使用 `intellectTokenStorage(server_name)` 持久化 token 到 `~/.intellect/...`
4. 非交互环境且无缓存 token 时打 warning，要求先交互式授权

### 7.3 预流磁盘监视（外部刷新）

`intellectMCPOAuthProvider.async_auth_flow()` **每次** auth flow 前调用：

```python
await get_manager().invalidate_if_disk_changed(server_name)
```

`invalidate_if_disk_changed()`：

- 比较 token 文件 `st_mtime_ns` 与 `entry.last_mtime_ns`
- 若磁盘更新（cron、另一 CLI 实例刷新），将 provider `_initialized = False`，强制下次 flow 从 storage 重载

这解决「外部进程已写新 token，但运行中 MCP session 仍用内存旧 token」的问题（对标 Claude Code `invalidateOAuthCacheIfDiskChanged`）。

### 7.4 冷启动 metadata 恢复

`_initialize()` 额外：

- 从 token 的 `expires_in` 设置 `token_expiry_time`（避免重启后 `is_token_valid()` 误判为有效）
- 从磁盘恢复 OAuth ASM/PRM metadata，避免 refresh 打到错误的 `{server_url}/token`（404）
- 必要时 pre-flight PRM + ASM discovery

### 7.5 运行时 401 恢复（tool call 路径）

当 `session.call_tool()` 等抛出 auth 相关异常时，`_handle_auth_error_and_retry()`：

```mermaid
sequenceDiagram
    participant Handler as _make_tool_handler
    participant Mgr as MCPOAuthManager
    participant Task as MCPServerTask
    participant SDK as OAuthClientProvider

    Handler->>Handler: _is_auth_error(exc)?
    Handler->>Mgr: handle_401(server_name) via _mcp_loop
    Mgr->>Mgr: invalidate_if_disk_changed()
    alt 磁盘 token 已更新
        Mgr-->>Handler: recovered=True
    else 磁盘未变
        Mgr->>SDK: can_refresh_token()?
        Mgr-->>Handler: recovered=can_refresh
    end
    Handler->>Task: _reconnect_event.set()
    Handler->>Task: 轮询 _ready（最多 15s）
    Handler->>Handler: retry_call() 一次
    alt 重试成功
        Handler-->>LLM: result JSON
    else 仍失败
        Handler-->>LLM: needs_reauth 错误 JSON
    end
```

`handle_401()` 细节：

- **去重**：同一 `failed_access_token` 的并发 401 共用一个 `asyncio.Future`，只跑一次恢复逻辑
- 返回 `True` → 调用方触发 reconnect 并重试；`False` → 返回 `needs_reauth`，阻止模型幻觉式「手动 refresh」

Reconnect 机制：`_reconnect_event` 使 `_run_http` / `_run_stdio` 退出当前 `async with` transport 块，`run()` 外层循环重新 enter transport，用新 credential 建 session。

### 7.6 与 session 过期的区别

`_handle_session_expired_and_retry()` 处理 transport session 过期（token 仍有效，server 侧 session 失效 #13383），**跳过** OAuth recovery，直接 reconnect + 重试。

---

## 8. 动态 `list_changed` 刷新（深入）

### 8.1 订阅

stdio/HTTP `ClientSession` 创建时，若 SDK 支持 notification types，挂载 `message_handler`（`_make_message_handler()`）。

收到 `ToolListChangedNotification` 时：

- **不**在 notification handler 内同步 `list_tools()`（会与进行中的 RPC 竞态，导致 stream wedge）
- 调用 `_schedule_tools_refresh()` → 后台 `asyncio.create_task(_refresh_tools_task())`

### 8.2 `_refresh_tools()` 算法

在 `_refresh_lock` 下：

1. `session.list_tools()` 拉取新列表
2. 计算 **stale** 工具名（旧 registry 有、新列表无）→ `registry.deregister()`
3. 更新 `server._tools`，调用 `_register_server_tools()` **原地覆盖**仍存在的 handler（避免 agent turn 中 tool-call ID 指向已替换的 handler）
4. 记录 added/removed 并打 log

与首次发现共用 `_register_server_tools()`，因此 include/exclude 过滤、built-in 冲突跳过、utility tools 规则一致。

### 8.3 与 `registry._generation` 的联动

每次 `register` / `deregister` 递增 `_generation`，使 `get_tool_definitions(quiet_mode=True)` 的 memoization 失效，下一轮 agent turn 看到更新后的 schema。

### 8.4 Keepalive 与重连

`_wait_for_lifecycle_event()` 每 180s 无 shutdown/reconnect 事件时发 `list_tools()` keepalive；失败则 ` _reconnect_event.set()` 触发重连（#17003）。

---

## 9. Toolset 启用策略（深入）

### 9.1 三层概念

| 概念 | 说明 |
|------|------|
| **Registry toolset** | `mcp-{server_name}`，MCP 工具注册时写入 |
| **Alias** | `registry.register_toolset_alias(server_name, "mcp-{name}")`，可用短名 `filesystem` 启用 |
| **Platform toolsets** | `config.yaml` → `platform_toolsets.cli`（及 webui 等）列表，决定运行时 `enabled_toolsets` |

`toolsets.get_toolset(name)` 对非静态 TOOLSETS 名：查 registry alias → 返回 `registry.get_tool_names_for_toolset("mcp-{name}")`。

`validate_toolset(name)` 对 MCP：alias 在 `_get_registry_toolset_aliases()` 中即为 valid。

### 9.2 `_get_platform_tools()` 中的 MCP 规则

（`intellect_cli/tools_config.py`）

1. 从 `mcp_servers` 收集 **全局已启用** server 名：`enabled != false`
2. **默认**：`enabled_toolsets.update(enabled_mcp_servers)` — 所有已启用 MCP server 对 CLI（及 WebUI 通过 `_resolve_cli_toolsets`）**自动可用**
3. **显式 allowlist**：若 `platform_toolsets.cli` 列出 MCP server 名，则只启用列表中与 `enabled_mcp_servers` 交集的部分
4. **哨兵 `no_mcp`**：列表含 `no_mcp` 时，该平台禁用全部 MCP server toolset
5. **最后减法**：`agent.disabled_toolsets` 全局剔除（如 `"memory"`）

WebUI agent 创建时（`api/streaming.py`）：

```python
_toolsets = _resolve_cli_toolsets(_cfg)  # 含 MCP server 名
# 会话级覆盖 #493
if session.enabled_toolsets:
    _toolsets = _override
AIAgent(..., enabled_toolsets=_toolsets)
```

### 9.3 `get_tool_definitions()` 过滤

```python
for toolset_name in enabled_toolsets:
    tools_to_include.update(resolve_toolset(toolset_name))
filtered_tools = registry.get_definitions(tools_to_include, quiet=...)
```

- `enabled_toolsets=None` → 默认 **所有** toolset（含所有 `mcp-*`）
- 指定列表 → 只包含对应 toolset 解析出的工具名
- `check_fn` 再过滤：MCP 工具的 `check_fn` 检查 `_servers[name].session` 是否存在

### 9.4 并行 tool call

仅当 server config 设 `supports_parallel_tool_calls: true` 时，`is_mcp_tool_parallel_safe(tool_name)` 返回 True；通过注册时记录的 `_mcp_tool_server_names` 精确映射，而非前缀猜测。

### 9.5 配置示例

```yaml
platform_toolsets:
  cli:
    - intellect-cli
    - filesystem    # 只启用该 MCP server（需同时在 mcp_servers 中 enabled）
    # - no_mcp      # 禁用全部 MCP

agent:
  disabled_toolsets:
    - mcp-github    # 若 github 以 alias 注册，可全局禁用
```

---

## 10. intellect-webui MCP 管理 API（深入）

### 10.1 设计原则

- **只读运行时**：`get_mcp_status()` / registry **不**主动 spawn MCP 子进程；面板显示的是「已发现/已连接」状态。
- **配置写入**：增删改 `config.yaml` 的 `mcp_servers`，`reload_config()` 热加载。
- **安全**：secret 掩码、schema 摘要不含 raw default/example、错误文本 redaction。

### 10.2 端点一览

| 方法 | 路径 | Handler | 行为 |
|------|------|---------|------|
| GET | `/api/mcp/servers` | `_handle_mcp_servers_list` | 配置 + runtime 摘要 |
| GET | `/api/mcp/tools` | `_handle_mcp_tools_list` | 全局工具清单（分页 UI 在客户端） |
| PATCH | `/api/mcp/servers/{name}` | `_handle_mcp_server_toggle` | 切换 `enabled` |
| PUT | `/api/mcp/servers/{name}` | `_handle_mcp_server_update` | 新增或更新 server 配置 |
| DELETE | `/api/mcp/servers/{name}` | `_handle_mcp_server_delete` | 从 config 永久删除条目 |

列表响应字段（`_server_summary`）：

- `transport`: `stdio` | `http` | `invalid`
- `status`: `active` | `configured` | `disabled` | `invalid_config`
- `active`: runtime `connected`
- `tool_count`: 已注册工具数（未连接则为 null/0）
- `enabled`, `timeout`, `connect_timeout`
- stdio: `command`, `args`, `env`（掩码）
- http: `url`, `headers`（掩码）

`reload_required: true` 表示改配置后需重启 agent 进程或等待下次 `discover_mcp_tools()` 才能连接新 server（toggle enabled 不 disconnect 已连接 session，与 agent 侧 `register_mcp_servers` 语义一致）。

### 10.3 工具清单 API

`_handle_mcp_tools_list()` 数据源优先级：

1. **`mcp_runtime_status`**：`get_mcp_status()` 中每个 server 的 `tools` / `tool_schemas` 列表
2. **`tool_registry`**：fallback，`registry.get_all_tool_names()` 中 toolset 以 `mcp-` 开头的项
3. **`none`**：空列表

响应：

```json
{
  "tools": [{ "name", "server", "description", "active", "enabled", "status", "schema_summary" }],
  "total": N,
  "source": "mcp_runtime_status",
  "inventory_scope": "already_known_runtime_only",
  "unavailable_servers": ["configured-but-not-connected", ...]
}
```

`schema_summary` 每项仅 `{name, type, required, description}`，最多 12 个参数，描述经 `_mcp_safe_display_text` 截断与 redact。

### 10.4 写入 API 细节

**PATCH toggle**：要求 body `{"enabled": bool}`，写回 `mcp_servers.{name}.enabled`。

**PUT update**：

- 必须提供 `url`（HTTP）或 `command`（stdio）
- `headers` / `env` 支持掩码占位符 `••••••`（`_strip_masked_values`）保留原 secret
- 可选 `timeout`、`args`

**DELETE**：从 config 删除条目，`reload_config()`；返回 `{"ok": true, "deleted": name}`。

### 10.5 前端（`static/panels.js`）

- `loadMcpServers()` → GET `/api/mcp/servers`，渲染 transport/status badge、tool count、**enable/disable toggle**（PATCH）
- `loadMcpTools()` → GET `/api/mcp/tools`，客户端搜索 + 分页（5/10/20/40）
- `toggleMcpServer(name, enabled)` → PATCH
- `deleteMcpServer(name)` → DELETE（`showConfirmDialog` + `data-mcp-name` 事件委托，防 XSS）

### 10.6 关联：Notes 抽屉

`_notes_sources_from_mcp_inventory()` 根据 server/tool 名启发式识别 Joplin、Obsidian 等 notes MCP，供可选的外部 notes 抽屉（默认关闭）。

---

## 11. 一次完整调用时序

```mermaid
sequenceDiagram
    participant User
    participant WebUI as intellect-webui
    participant Agent as AIAgent
    participant MT as model_tools
    participant REG as registry
    participant MCP as mcp_tool
    participant Srv as 外部 MCP Server

    User->>WebUI: 发送消息
    WebUI->>MCP: discover_mcp_tools()（INTELLECT_HOME 就绪后）
    MCP->>Srv: initialize + list_tools
    MCP->>REG: register(mcp_*)

    WebUI->>Agent: enabled_toolsets 含 MCP server 名
    Agent->>MT: get_tool_definitions(enabled_toolsets)
    MT->>REG: get_definitions()
    Agent->>LLM: tools schema

    LLM-->>Agent: tool_call(mcp_filesystem_...)
    Agent->>MT: handle_function_call()
    MT->>REG: dispatch()
    REG->>MCP: handler → call_tool
    MCP->>Srv: JSON-RPC
    Srv-->>User: 经 WebUI 流式展示
```

---

## 12. 已知限制

1. **进程级 `_servers` 注册表**：按 server name 索引，多 profile 并发可能串台；完整修复需在 agent 侧按 `(profile_home, name)` 分桶。
2. **发现阻塞**：并行发现外层 timeout 120s；gateway 必须用 executor。
3. **Toggle vs 连接**：禁用或删除 config 条目不主动 disconnect 已有 `MCPServerTask`；需 gateway `/mcp reload` 或进程重启才能完全生效。

---

## 参考文件索引

| 主题 | 路径 |
|------|------|
| MCP Client | `intellect-agent/tools/mcp_tool.py` |
| OAuth Manager | `intellect-agent/tools/mcp_oauth_manager.py` |
| OAuth Storage | `intellect-agent/tools/mcp_oauth.py` |
| Registry | `intellect-agent/tools/registry.py` |
| Tool 编排 | `intellect-agent/model_tools.py` |
| Toolset 解析 | `intellect-agent/toolsets.py` |
| Platform MCP 策略 | `intellect-agent/intellect_cli/tools_config.py` |
| MCP CLI | `intellect-agent/intellect_cli/mcp_config.py` |
| WebUI 发现 | `intellect-webui/api/streaming.py` |
| WebUI API | `intellect-webui/api/routes.py` |
| WebUI UI | `intellect-webui/static/panels.js` |
| WebUI MCP Server | `intellect-webui/mcp_server.py` |
