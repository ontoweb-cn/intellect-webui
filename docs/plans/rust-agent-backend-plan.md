# intellect-webui Rust Agent 后端集成方案

> 文档版本: v1.0
> 创建日期: 2026-06-21
> 状态: 待实施

## 一、背景

`intellect-core`（团队仓库 `intellect-team/intellect-core`）是 Rust 实现的 AI Agent 核心引擎，具备完整能力：
- `ProviderSet` — 6+ 协议（OpenAI, Anthropic, Gemini, Codex, Bedrock, Azure 等）
- `McpToolExecutor` — MCP 桥接工具执行
- `ContextCompressor` — 三层上下文压缩
- `InterruptHandle` — 中断/引导
- `MemoryManager` — 记忆持久化
- `ToolGuardrail` — 防循环检测
- `rbac` — 多用户/团队/项目 RBAC 权限控制

当前 `intellect-webui` 通过 Python 的 `run_agent.AIAgent` 驱动对话。本方案旨在：

1. 通过 `intellect-webui` 的完整 HTTP + SSE 前端链路 **端到端验证 `intellect-core` (Rust) 模块的正确性**
2. 产出可直接用于生产的 `intellect-agent-rust` binary
3. 通过单环境变量 `INTELLECT_WEBUI_AGENT_BACKEND` 在 Python/Rust/both 三种模式间切换
4. `both` 模式同时向 Python 和 Rust 后端发送请求，实时对比两个后端的输出，用于详细验证

## 二、整体架构

```
WebUI 前端 (vanilla JS / SSE)
         ↕ fetch API + EventSource
intellect-webui Python HTTP Server
         ↕ SSE 事件 ← → STREAMS[stream_id]
api/streaming.py: _run_agent_streaming()
         ↓ 根据环境变量分支

  [=python]                  [=rust]                     [=both]
  ┌──────────────┐    ┌──────────────────┐    ┌──────────────────────────────────┐
  │ Python       │    │ api/agent_bridge │    │ Python AIAgent ← ─ ─ ─ ─ → Rust │
  │ AIAgent      │    │ .py              │    │ (两个后端同时执行)                │
  │ (现有代码)    │    │  ↓ spawn         │    │  ↓ 各自写入独立 stream queue      │
  └──────────────┘    │ intellect-agent  │    │ 前端 diff 面板实时对比            │
                      │ -rust            │    └──────────────────────────────────┘
                      └──────────────────┘
```

## 三、Binary 命名策略

```
仓库: intellect-team/intellect-core/

| Binary 名              | 文件                  | 用途                        | 可生产 |
|------------------------|-----------------------|-----------------------------|--------|
| intellect-core         | src/bin/agent.rs      | 现有 CLI (stdin 交互)       | ✅     |
| intellect-agent-rust   | src/bin/agent_rust.rs | JSON-RPC stdio server (新增) | ✅     |
| intellect-gateway      | gateway/ 自有 binary  | 多平台消息网关               | ✅     |
```

**命名原则**："test" 字眼不出现在 binary 名中 —— `intellect-agent-rust` 即可用于测试验证也可直接进入生产部署。

## 四、环境变量设计

**单一开关变量**：

| 变量名 | 允许值 | 缺省值 | 说明 |
|--------|--------|--------|------|
| `INTELLECT_WEBUI_AGENT_BACKEND` | `python` / `rust` / `both` | `python` | 缺省为 Python（现有行为不变）；`both` 时同时从两个后端获取数据 |

**配套配置**（可选）：

| 变量名 | 说明 |
|--------|------|
| `RUST_AGENT_BINARY` | Rust binary 路径，缺省在 `PATH` 中查找 `intellect-agent-rust` |

**Python 端读取逻辑** (`api/config.py`):

```python
_AGENT_BACKEND_ENV = "INTELLECT_WEBUI_AGENT_BACKEND"
_VALID_BACKENDS = {"python", "rust", "both"}

def agent_backend() -> str:
    raw = os.environ.get(_AGENT_BACKEND_ENV, "python").strip().lower()
    return raw if raw in _VALID_BACKENDS else "python"

def is_compare_mode() -> bool:
    """Return True when both backends are active and results should be compared."""
    return agent_backend() == "both"
```

### 4.1 both 模式 —— 双后端并行验证

`INTELLECT_WEBUI_AGENT_BACKEND=both` 模式下，`_run_agent_streaming()` **同时启动 Python AIAgent 和 RustAgentBridge**，将同一个 prompt 分发给两个后端并行执行，实时对比结果。

#### 4.1.1 数据流

```
用户发送 prompt
       ↓
_run_agent_streaming()
       ↓  (both 模式)
  ┌─────────────────────────────────────┐
  │  Python AIAgent (现有代码)           │
  │    → SSE 事件流写入 STREAMS[py_id]   │
  └─────────────────────────────────────┘
  ┌─────────────────────────────────────┐
  │  RustAgentBridge                    │
  │    → intellect-agent-rust           │
  │    → SSE 事件流写入 STREAMS[rust_id]│
  └─────────────────────────────────────┘
       ↓
前端收到两个 stream_id，各自渲染
       ↓
(可选) 后端或前端 diff 面板对比两个结果
```

#### 4.1.2 stream_id 命名约定

```python
# both 模式下，原始 stream_id 派生出两个子 stream_id
original_stream_id = "stream_abc123"
py_stream_id   = f"{original_stream_id}__py"     # "stream_abc123__py"
rust_stream_id = f"{original_stream_id}__rust"   # "stream_abc123__rust"

# 两个 stream 分别写入各自的 STREAMS 队列
# 前端通过两个 EventSource 连接独立渲染
```

#### 4.1.3 前端对比方案

**方案 A（轻量）**：两个 EventSource 各自渲染独立消息卡片

```
┌─────────────────────────────────┐
│ User: 请帮我分析这份日志文件      │
├──────────────┬──────────────────┤
│ Python 后端   │ Rust 后端        │
│ (stream__py) │ (stream__rust)   │
│              │                  │
│ 流式输出...   │ 流式输出...       │
│ 工具调用 A    │ 工具调用 A        │
│ 工具调用 B    │ 工具调用 B        │
│ 最终回复...   │ 最终回复...       │
├──────────────┴──────────────────┤
│ Diff 总结:                       │
│ ✓ 最终回复语义一致               │
│ ✓ 工具调用序列一致               │
│ △ 回复措辞略有差异（同一语义）    │
│ ✗ 流式分段时机不同               │
└─────────────────────────────────┘
```

**方案 B（完整）**：后端生成 diff 摘要事件

```python
# 两个后端都完成后，对比最终结果并发送 diff 事件
def _emit_compare_result(py_events, rust_events, stream_id):
    """对比 Python 和 Rust 后端的完整输出，发出 diff 事件。"""
    comparison = {
        "final_text_match": py_final == rust_final,
        "tool_sequence_match": py_tools == rust_tools,
        "usage_diff": {...},
        "duration_diff_s": py_duration - rust_duration,
    }
    sse_event = {
        "type": "backend_comparison",
        "comparison": comparison,
        "py_usage": py_usage,
        "rust_usage": rust_usage,
    }
    q = STREAMS.get(stream_id)
    if q:
        q.put(json.dumps(sse_event) + "\n")
```

#### 4.1.4 后端对比指标

| 维度 | 对比方法 | 预期（完全一致时） |
|------|---------|-------------------|
| 最终回复文本 | 字符串精确匹配 | 不应要求严格一致（LLM 随机性） |
| 最终回复语义 | LLM-as-judge 评分 | ≥ 0.8 |
| 工具调用序列 | 按 name + args 匹配 | 精确匹配 |
| 工具调用顺序 | 按 tool_id 顺序 | 精确匹配 |
| token 用量 | input_tokens / output_tokens | 允许 TPU 级别的微小差异 |
| 事件顺序 | delta → tool → complete → done | 一致 |
| 响应延迟 | 首 token 时间 / 总耗时 | Rust 应 ≤ Python |
| 错误处理 | 相同错误条件下结果一致 | 一致 |

#### 4.1.5 异常处理

```python
# 一个后端失败不影响另一个
def _run_both(session_id, msg, ...):
    results = {}
    errors = {}
    
    def on_py_done(stream_id, result):
        results["python"] = result
        if "rust" in results:
            _emit_compare_result(results["python"], results["rust"])
    
    def on_rust_done(stream_id, result):
        results["rust"] = result
        if "python" in results:
            _emit_compare_result(results["python"], results["rust"])
    
    def on_py_error(stream_id, error):
        errors["python"] = error
        _emit_status("python backend failed, showing Rust result only")
    
    def on_rust_error(stream_id, error):
        errors["rust"] = error
        _emit_status("Rust backend failed, showing Python result only")
    
    # 启动 Python 后端
    _run_agent_streaming_python(session_id, msg, ..., 
        done_cb=on_py_done, error_cb=on_py_error)
    
    # 启动 Rust 后端
    _run_agent_streaming_rust(session_id, msg, ...,
        done_cb=on_rust_done, error_cb=on_rust_error)
```

关键行为：
- 一个后端失败不影响另一个的运行和显示
- 两个后端都完成时自动输出对比结果
- 只有一个后端完成时显示 `backend_comparison` status 事件提示用户

## 五、JSON-RPC 协议定义

### 5.1 传输层

- **传输方式**: stdin/stdout (每行一个 JSON)
- **帧格式**: 请求行: `{"id":"<str>","jsonrpc":"2.0","method":"<str>","params":{...}}\n`
- **响应行**: `{"id":"<str>","jsonrpc":"2.0","result":{...}}\n` 或 `{"id":"<str>","jsonrpc":"2.0","error":{"code":<int>,"message":"<str>"}}\n`
- **事件行**: `{"type":"<event_type>",...}\n`
- **事件行无 `id` 和 `jsonrpc` 字段**，以 `type` 为首要区分标识

### 5.2 RPC 方法

| 方法 | 方向 | 说明 |
|------|------|------|
| `ping` | 请求 → 响应 | 健康检查，返回 `"pong"` |
| `session.create` | 请求 → 响应 | 创建会话，注入 `member_context` |
| `session.close` | 请求 → 响应 | 关闭会话，释放资源 |
| `run_turn` | 请求 → 事件流 → 响应 | 提交消息，边处理边输出事件，完成后响应 |
| `cancel` | 请求 → 响应 | 中断当前 `run_turn` |
| `get_usage` | 请求 → 响应 | 返回会话用量统计 |

### 5.3 session.create 协议

```json
// 请求
{
  "id": "1",
  "method": "session.create",
  "params": {
    "session_id": "20240621_123456_abc123",
    "source": "webui",
    "model": "anthropic/claude-sonnet-4-20250514",
    "visibility": "private",
    "member_context": {
      "member_id": "user-42",
      "role": "member",
      "team_id": "team-engineering",
      "project_id": "project-intellect"
    }
  }
}

// 成功响应
{
  "id": "1",
  "result": { "ok": true }
}

// RBAC 拒绝响应
{
  "id": "1",
  "error": { "code": 403, "message": "session is private to user 'alice', access denied for 'bob'" }
}
```

### 5.4 run_turn 协议

```json
// 请求
{
  "id": "2",
  "method": "run_turn",
  "params": {
    "session_id": "20240621_123456_abc123",
    "message": "请帮我查看项目配置",
    "member_context": {
      "member_id": "user-42",
      "role": "member",
      "team_id": "team-engineering",
      "project_id": "project-intellect"
    }
  }
}

// stdout 事件行（流式输出，事件类型见下表）
{"type":"message.delta","text":"让我查"}
{"type":"message.delta","text":"看项目配置..."}
{"type":"tool.start","tool_id":"tc1","name":"read_file","args":{"path":"..."}}
{"type":"reasoning.delta","text":"用户想查看项目配置，我需要读取..."}
{"type":"tool.complete","tool_id":"tc1","name":"read_file","result":"..."}
// ... 更多 delta/tool/reasoning ...

// 事件结束 + 请求响应
{"type":"message.complete","text":"项目配置如下：...","usage":{"input":150,"output":42}}
{"id":"2","result":{"ok":true,"session_id":"..."}}

// RBAC 拒绝事件
{"type":"error","code":403,"message":"insufficient role: viewer < member"}
{"id":"2","error":{"code":403,"message":"role 'viewer' may not perform chat"}}
```

### 5.5 事件类型定义

| type | 触发时机 | 关键字段 |
|------|---------|---------|
| `message.delta` | 文本增量 | `text`: 增量文本片段 |
| `reasoning.delta` | 推理过程块 | `text`: 推理内容 |
| `tool.start` | 工具调用开始 | `tool_id`, `name`, `args` |
| `tool.progress` | 工具执行进度 | `tool_id`, `preview` |
| `tool.complete` | 工具调用完成 | `tool_id`, `name`, `result`, `duration_s` |
| `message.complete` | 消息最终完成 | `text`: 完整回复, `usage`: `{input,output,cache_read,...}` |
| `error` | 运行时错误 | `code`, `message` |

## 六、SSE 事件转换

Rust 子进程输出的 JSON 事件与 WebUI 前端期望的 SSE 格式不同，在 `api/agent_bridge.py` 中做转换：

| Rust stdout JSON type | WebUI SSE type | 字段映射 |
|----------------------|----------------|----------|
| `message.delta` | `delta` | `text` |
| `reasoning.delta` | `reasoning` | `content` ← `text` |
| `tool.start` | `tool_start` | `tool` ← `name`, `args`, `tool_id` |
| `tool.progress` | `tool_progress` | `tool`, `preview` |
| `tool.complete` | `tool_result` | `tool`, `result`, `tool_id` |
| `message.complete` | `done` | `text`, `input_tokens`, `output_tokens` |
| `error` | `error` | `message` |

## 七、多用户/多团队/多项目 RBAC 支持

### 7.1 用户上下文贯穿全链路

```
WebUI 登录用户
  → HTTP 请求携带 member_id
  → api/streaming.py 的 _run_agent_streaming()
  → 通过 member_context JSON-RPC 参数传递
  → intellect-agent-rust 构建 MemberContext
  → AgentConfig.member_context = ...
  → run_conversation() 内部 RBAC 检查：
      ├── session.create → check_session_access()
      ├── run_turn → authorize_role(action::Chat)
      └── 每次 tool 执行 → required_action_for_tool() + authorize()
```

### 7.2 Rust 端 RBAC 架构

```
intellect-core/src/rbac.rs
  ├── Role: Owner(100) / Admin(80) / Member(50) / Viewer(10)
  ├── Action: Chat / Read / ProjectManage / TeamManage / Admin / ...
  ├── Resource: Member / Team / Project / Session
  ├── MemberContext: { member_id, role, team_id?, project_id? }
  ├── authorize_role()     — 纯角色矩阵检查
  ├── authorize_scoped()   — 带团队/项目 DB 存储的细粒度检查
  ├── check_session_access() — 会话可见性检查 (Private/Team/Project)
  └── required_action_for_tool() — 工具到 Action 的映射（含路径敏感）
```

### 7.3 测试场景

| 场景 | member_context | 预期 |
|------|---------------|------|
| Owner 访问自己的私有会话 | `{member_id:"alice",role:"owner"}` | ✅ Allowed |
| 他人访问私有会话 | `{member_id:"bob",role:"member"}` | ❌ 403 Denied |
| 同团队访问 team-scoped 会话 | `{member_id:"bob",role:"member",team_id:"eng"}` | ✅ Allowed |
| 外团队访问 team-scoped 会话 | `{member_id:"mallory",role:"member",team_id:"sales"}` | ❌ 403 Denied |
| Viewer 角色无法 Chat | `{member_id:"guest",role:"viewer"}` | ❌ 403 Denied |
| Member 写入自己的 members/ 目录 | `{member_id:"alice",role:"member"}` | ✅ Allowed (Chat) |
| Member 写入他人的 members/ 目录 | `{member_id:"alice",role:"member"}` 写 `members/bob/x` | ❌ 403 (需要 Admin) |
| Guest 写入 config.yaml | `{member_id:"guest",role:"viewer"}` | ❌ 403 Denied |

## 八、分阶段实施计划

### 第一阶段：Rust 端 `agent_rust.rs` binary + 核心 RPC（预计 4-5 天）

**文件**: `intellect-team/intellect-core/src/bin/agent_rust.rs`

**实现内容**:

| RPC 方法 | 对应功能 | RBAC |
|----------|---------|------|
| `ping` | 健康检查 + 版本返回 | 无 |
| `session.create` | 创建内存会话 + 注入 `MemberContext` | `check_session_access()` |
| `run_turn` | 同步模式：等待完整结果后响应 | `authorize_role(Chat)` |
| `cancel` | 通过 `InterruptHandle` 中断 | 无 |
| `session.close` | 销毁会话数据 | 无 |

**会话管理**:

```rust
struct SessionState {
    config: AgentConfig,
    member_context: Option<MemberContext>,
    history: Vec<ChatMessage>,
    provider_set: ProviderSet,
    executor: McpToolExecutor,
    interrupt_handle: InterruptHandle,
}

// HashMap<SessionId, SessionState> 支持多用户/多会话并发
```

**验收标准**：
```bash
# 健康检查
echo '{"id":"1","method":"ping","params":{}}' | ./intellect-agent-rust
# → {"id":"1","result":{"ok":true,"version":"0.6.3"}}

# 创建会话 + 运行对话
echo '{"id":"2","method":"session.create","params":{"session_id":"s1","member_context":{"member_id":"alice","role":"owner"}}}' | ./intellect-agent-rust
echo '{"id":"3","method":"run_turn","params":{"session_id":"s1","message":"Hello","member_context":{"member_id":"alice","role":"owner"}}}' | ./intellect-agent-rust
# → 事件行 + {"id":"3","result":{"ok":true,...}}
```

### 第二阶段：Python 端代理 + 流式事件转换 + both 模式框架（预计 3-4 天）

**新增文件**:

| 文件 | 说明 |
|------|------|
| `intellect-webui/api/agent_bridge.py` | `RustAgentBridge` 类：管理子进程生命周期 + JSON-RPC 调用 + SSE 事件转换 |

**修改文件**:

| 文件 | 修改内容 |
|------|---------|
| `intellect-webui/api/config.py` | 新增 `agent_backend()` 函数（支持 `python`/`rust`/`both`）+ `is_compare_mode()` |
| `intellect-webui/api/streaming.py` | `_run_agent_streaming()` 中增加 Rust 分支和 both 分支 |
| `intellect-webui/api/routes.py` | 部分新路由需要兼容 Rust 后端；both 模式新增前端 stream_id 路由 |
| `intellect-webui/static/sessions.js` | both 模式前端 diff 面板（独立消息卡片渲染）|
| `intellect-webui/static/style.css` | diff 面板样式 |

**agent_bridge.py 核心设计**:

```python
class RustAgentBridge:
    def __init__(self, binary="intellect-agent-rust"):
        self._resolve_binary()
        self.proc: Optional[subprocess.Popen] = None
        self._seq = 0
        self._lock = threading.Lock()

    def start(self):
        """启动子进程。"""
        self.proc = subprocess.Popen(
            [self.binary], stdin=PIPE, stdout=PIPE, stderr=PIPE,
            text=True, bufsize=1
        )
        threading.Thread(target=self._drain_stderr, daemon=True).start()

    def call(self, method, params) -> dict:
        """同步 RPC。"""
        with self._lock:
            self._seq += 1
            req = json.dumps({"id": str(self._seq), "method": method, "params": params})
            self.proc.stdin.write(req + "\n")
            self.proc.stdin.flush()
            return json.loads(self.proc.stdout.readline())

    def start_streaming(self, stream_id, method, params, on_event):
        """启动流式 RPC，事件在后台线程回调。"""
        def _listen():
            for line in self.proc.stdout:
                event = json.loads(line)
                if event.get("type"):  # 事件行
                    sse_event = self._to_sse(event)
                    on_event(sse_event)
                elif event.get("id"):  # 响应行
                    break
        threading.Thread(target=_listen, daemon=True).start()
        with self._lock:
            ...
```

**验收标准**：
```bash
INTELLECT_WEBUI_AGENT_BACKEND=rust RUST_AGENT_BINARY=../intellect-team/target/debug/intellect-agent-rust python server.py
# → 浏览器中可发起一轮对话，能看到完整的响应
```

### 第三阶段：流式输出完善 + reasoning/tool 事件（预计 2-3 天）

**Rust 端改造**：`run_turn` 从"等待完整结果后一次性返回"改为"边处理边逐行输出 JSON 事件"

```rust
// 改造前：run_turn 完成后才输出
let result = run_conversation(...).await;
write_response(id, result);

// 改造后：run_turn 过程中实时输出事件
let (tx, rx) = mpsc::unbounded_channel();

tokio::spawn(async move {
    run_conversation_stream(config, ..., |stream_event| {
        let event_json = convert_to_rpc_event(stream_event);
        tx.send(event_json);
    }).await;
});

while let Some(event) = rx.recv() {
    write_line(event);
}
```

**StreamEvent → JSON 事件映射**：

| `StreamEvent` 变体 | Rust 输出 JSON |
|--------------------|---------------|
| `TextDelta(text)` | `{"type":"message.delta","text":"..."}` |
| `ToolCallStart(id,name,args)` | `{"type":"tool.start","tool_id":"...","name":"...","args":{...}}` |
| `ToolCallResult(id,result)` | `{"type":"tool.complete","tool_id":"...","result":"..."}` |
| `ReasoningDelta(text)` | `{"type":"reasoning.delta","text":"..."}` |
| `Done(result)` | `{"type":"message.complete","text":"...","usage":{...}}` |
| `Error(e)` | `{"type":"error","code":...,"message":"..."}` |

**验收标准**：浏览器中能看到打字机效果、工具调用卡片、reasoning 过程展示。

**both 模式前端工作**：

1. `sessions.js` 新增 `backend_mode` 检测，`both` 模式下同时订阅两个 `EventSource`（`stream__py` 和 `stream__rust`）
2. 两个后端的事件分别写入独立的队列和渲染面板
3. 新增 diff 面板 CSS 样式（双栏布局、差异高亮）
4. 两个后端都完成后，前端统计对比结果摘要（文本差异、工具序列差异、延迟对比）
5. 一个后端失败时另一后端正常显示，并提示"部分后端不可用"

**验收标准**：
```bash
INTELLECT_WEBUI_AGENT_BACKEND=both python server.py
# → 浏览器中每轮对话同时出现两张消息卡片（Python 左 / Rust 右）
# → 卡片下方显示对比摘要
# → 一个后端失败时另一个仍正常显示
```

### 第四阶段：RBAC 全链路 + both 模式验证 + 端到端测试（预计 4-5 天）

**测试文件**（`intellect-webui/tests/` 下）：

| 文件 | 内容 |
|------|------|
| `conftest.py` | 新增 `rust_bridge` 和 `rust_server` fixture |
| `test_rust_agent_base.py` | 基础对话、多轮对话、cancel、usage 查询 |
| `test_rust_agent_rbac.py` | 多用户/团队/项目隔离测试 |
| `test_rust_agent_streaming.py` | 流式事件正确性测试 |
| `test_rust_agent_comparison.py` | Python vs Rust 语义一致性对比 |

**测试架构**：

```
测试类型 A: 直接调用 RustAgentBridge (不启动 HTTP server)
  快速验证 JSON-RPC 协议正确性 + RBAC 逻辑
  → pytest tests/test_rust_agent*.py

测试类型 B: 通过 WebUI HTTP 链路 (启动 test_server + Rust 后端)
  端到端验证：浏览器 HTTP → Python routes → Rust backend → SSE → 断言
  → pytest tests/test_rust_agent_end2end.py

测试类型 C: both 模式对比测试 (启动后端比较器)
  同时调用 Python 和 Rust 后端，断言事件序列一致
  → pytest tests/test_rust_agent_comparison.py
```

**both 模式测试用例**：

```python
# tests/test_rust_agent_comparison.py

@pytest.fixture
def both_bridge():
    """Fixture 同时启动 Python AIAgent 和 RustAgentBridge。"""
    # ...setup both backends...
    yield BothBackendManager(agent, rust_bridge)
    # ...teardown...

def test_tool_call_sequence_match(both_bridge):
    """相同 prompt 下，两个后端的工具调用序列完全一致。"""
    result = both_bridge.run("搜索最新的 AI 新闻")
    
    py_tools = result.python.tool_calls    # [("web_search", {...}), ...]
    rust_tools = result.rust.tool_calls
    
    assert len(py_tools) == len(rust_tools)
    for (py_name, py_args), (rust_name, rust_args) in zip(py_tools, rust_tools):
        assert py_name == rust_name
        # Args 中的 key 应一致，value 允许微小差异（如时间戳）
        assert set(py_args.keys()) == set(rust_args.keys())

def test_event_order_consistency(both_bridge):
    """两个后端的事件顺序（delta → tool → reasoning）一致。"""
    result = both_bridge.run("Hello")
    
    py_types = [e["type"] for e in result.python.events]
    rust_types = [e["type"] for e in result.rust.events]
    
    # 事件类型序列应匹配（时间戳等时序性事件允许交错）
    assert py_types == rust_types

def test_both_mode_one_fails_gracefully(both_bridge):
    """一个后端失败时另一个仍然完整运行。"""
    # 模拟 Rust 端失败
    both_bridge.rust_bridge.inject_failure()
    
    result = both_bridge.run("Hello")
    assert result.python.completed  # Python 端正常
    assert not result.rust.completed  # Rust 端失败
    assert result.status == "partial"  # 整体状态为部分完成

def test_final_semantic_similarity(both_bridge):
    """最终回复语义一致性评分 ≥ 0.8。"""
    result = both_bridge.run("Explain quantum computing in 3 sentences")
    
    score = llm_judge_similarity(
        result.python.final_text,
        result.rust.final_text,
    )
    assert score >= 0.8

def test_usage_stats_both_backends(both_bridge):
    """两个后端都正确返回 usage 信息。"""
    result = both_bridge.run("Hello")
    
    assert result.python.usage["input_tokens"] > 0
    assert result.rust.usage["input_tokens"] > 0
    # 允许 token 数微小差异（不同后端的 tokenizer 可能不同）
    assert abs(result.python.usage["output_tokens"] - result.rust.usage["output_tokens"]) < 50
```

**RBAC E2E 测试示例**：

```python
# tests/test_rust_agent_rbac.py

@pytest.fixture
def bridge():
    b = RustAgentBridge()
    b.start()
    assert b.call("ping", {})["result"]["ok"]
    yield b
    b.proc.terminate()

def test_owner_access_private_session(bridge):
    bridge.call("session.create", {
        "session_id": "s1",
        "member_context": {"member_id": "alice", "role": "owner"}
    })
    events = bridge.call("run_turn", {
        "session_id": "s1", "message": "hello",
        "member_context": {"member_id": "alice", "role": "owner"}
    })
    assert "error" not in events

def test_intruder_denied_private_session(bridge):
    bridge.call("session.create", {
        "session_id": "s2",
        "member_context": {"member_id": "alice", "role": "owner"}
    })
    result = bridge.call("run_turn", {
        "session_id": "s2", "message": "hello",
        "member_context": {"member_id": "bob", "role": "member"}
    })
    assert result.get("error", {}).get("code") == 403

def test_viewer_cannot_chat(bridge):
    bridge.call("session.create", {
        "session_id": "s3",
        "member_context": {"member_id": "guest1", "role": "viewer"}
    })
    result = bridge.call("run_turn", {
        "session_id": "s3", "message": "hello",
        "member_context": {"member_id": "guest1", "role": "viewer"}
    })
    assert result.get("error", {}).get("code") == 403

def test_team_member_access_team_session(bridge):
    bridge.call("session.create", {
        "session_id": "s4",
        "member_context": {"member_id": "alice", "role": "member", "team_id": "eng"},
        "visibility": "team"
    })
    result = bridge.call("run_turn", {
        "session_id": "s4", "message": "hello",
        "member_context": {"member_id": "bob", "role": "member", "team_id": "eng"}
    })
    assert "error" not in result

def test_other_team_member_denied(bridge):
    ...
```

### 第五阶段：功能复盖补全 + 语义验证（预计 3-5 天）

| 场景 | 方法 | 验证标准 |
|------|------|---------|
| 基础对话 | 相同 prompt 分别请求 Rust 和 Python 后端 | LLM-as-judge 语义一致性 ≥ 0.8 |
| 工具调用 | `web_search`, `read_file` 等 | 工具调用序列精确匹配 |
| 多轮对话 | 3+ 轮对话 | 上下文正确传递 |
| cancel | 中途发送 cancel 请求 | 响应时间 < 500ms |
| context 压缩 | 长对话后触发 `/compress` | SSE 事件正确，消息数减少 |
| 记忆持久化 | 对话后检查 MEMORY.md | 记忆内容正确 |
| 错误处理 | 无效 API key / 网络错误 | 友好错误提示 |
| 工具 Guardrail | 重复工具调用触发 limit | 错误提示正确 |

## 九、项目结构变更

### intellect-team 侧（Rust）

```
intellect-team/
  intellect-core/
    src/bin/
      agent.rs           (不变) 现有 CLI
      agent_rust.rs      (新增) JSON-RPC stdio server
```

### intellect-webui 侧（Python）

```
intellect-webui/
  api/
    agent_bridge.py             (新增) RustAgentBridge 代理
    backend_comparator.py       (新增) both 模式双后端对比引擎
    config.py                   (修改) 添加 agent_backend() 函数（python/rust/both）
    streaming.py                (修改) _run_agent_streaming 中增加 Rust 分支 + both 分支
    routes.py                   (修改) 部分路由兼容 Rust 后端；both 模式新增 stream_id 映射
  static/
    sessions.js                 (修改) both 模式 diff 面板渲染
    style.css                   (修改) 对比面板样式
  tests/
    conftest.py                 (修改) 添加 rust_bridge 和 both_bridge fixture
    test_rust_agent_base.py            (新增) 基础对话测试
    test_rust_agent_rbac.py            (新增) RBAC 多用户/团队/项目测试
    test_rust_agent_streaming.py       (新增) 流式事件测试
    test_rust_agent_comparison.py      (新增) both 模式双后端对比测试
```

## 十、实施时间线

```
第 1 周 ████████░░░░░░  P0: agent_rust.rs binary + session.create/run_turn/cancel/ping
                          (intellect-team 侧)
第 2 周 ██████████░░░░  P1: agent_bridge.py + backend_comparator.py + streaming.py 分支 +
                          both 模式并行执行框架 (intellect-webui 侧)
第 3 周 ██████████░░░░  P2: 流式输出完善 + RBAC 全链路集成 + both 模式 diff 面板
                          (两端配合)
第 4 周 ██████████░░░░  P3: E2E 测试 + both 模式对比测试 + 语义一致性验证 + 边界情况处理
                          (intellect-webui 测试)
```

## 十一、风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| Python tui_gateway 的 SSE 事件格式持续演化 | 转换层持续维护成本 | 冻结 SSE 事件基线，建立协议兼容性测试 |
| Rust 端 StreamEvent 缺少某些 WebUI 需要的事件 | 前端显示不完整 | 在 agent_bridge.py 转换层做补充兜底 |
| Rust 端尚未实现的功能（voice、部分 slash 命令） | 功能覆盖不全 | 在 WebUI 中标记"Rust 后端暂不支持"降级提示 |
| 多轮对话历史同步 | 历史状态不一致 | 统一由 Rust 端维护 conversation history |
| `both` 模式同时调用两个后端使 API 费用翻倍 | 非生产模式的额外成本 | 仅用于测试/验证环境；通过 `INTELLECT_WEBUI_AGENT_BACKEND` 切回 `python` 或 `rust` 即可关闭 |
| `both` 模式下两个后端的会话状态可能产生不一致 | 对比结果失效 | 两个后端各自维护独立的消息历史；前端只消费一个作为"主显示"，另一个作为"对比参考" |
