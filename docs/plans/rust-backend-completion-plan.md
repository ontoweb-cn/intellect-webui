# Rust Backend 完成度与执行计划

## 背景

本文档汇总 Rust 后端 `intellect-agent-rust` 对接 WebUI 的全部修改、已修复问题、未完成功能及优先级，作为后续开发的执行依据。

## 一、已修复问题清单

### WebUI 侧 (Python)

| # | 问题 | 修改 | 文件 |
|---|------|------|------|
| 1 | `done` 事件缺少 `session` 字段 | `_to_sse_event` 透传 `session` | `api/agent_bridge.py` |
| 2 | Rust 侧 session 不持久化 | streaming 前保存用户消息，完成后保存 assistant | `api/streaming.py` |
| 3 | `done` 事件无 `session.messages` | `on_event` 在 `message.complete` 时构建完整 session 数据 | `api/streaming.py` |
| 4 | 用户消息顺序错乱 | 去掉 `_materialize_pending_user_turn_before_error` 的早期调用 | `api/streaming.py` |
| 5 | Run journal 未写入 | 新增 `_put()` 函数，同步写入 journal | `api/streaming.py` |
| 6 | 多轮历史未传递 | `session.create` 传入 `messages` 参数 | `api/streaming.py` |
| 7 | 子进程崩溃卡死 | EOF 时触发 `on_done`，避免 300s 空等 | `api/agent_bridge.py` |
| 8 | 超时/异常无 session 记录 | `finally` / `except` 路径写 error marker | `api/streaming.py` |
| 9 | `done` 事件格式与 Python 不一致 | 改为 `{"session": ..., "usage": ...}` 匹配 Python 路径 | `api/streaming.py` |
| 10 | `ctl.sh` 未加载 `~/.intellect/.env` | 在 `start_cmd()` 中加载用户级 .env | `ctl.sh` |

### Rust 侧

| # | 问题 | 修改 | 文件 |
|---|------|------|------|
| 1 | 通道反压死锁 | `channel(1024)` → `channel(4096)` | `agent_rust.rs` |
| 2 | `eprintln!` 同步阻塞 tokio | 全部改为 `info!` 或移除 | `agent_rust.rs`, `loop.rs` |
| 3 | 流式读取无超时 | 首包后 30s 空闲超时 | `provider.rs` |
| 4 | 工具执行无超时 | 每个工具加 300s timeout | `loop.rs` |
| 5 | HTTP 连接无超时 | `connect_timeout(30s)` | `provider.rs` |
| 6 | 连接池复用失效连接 | `pool_idle_timeout(60s)` | `provider.rs` |
| 7 | tracing stderr 阻塞 | 默认禁用，仅 RUST_LOG 时启用 | `agent_rust.rs` |
| 8 | stdout pipe 满阻塞 tokio | 专用 writer 线程解耦 | `agent_rust.rs` |
| 9 | session.create 不支持 `messages` 历史 | 反序列化 `messages` 初始化对话 | `agent_rust.rs` |
| 10 | 工具结果不截断导致 body 过大 | 超过 10KB 截断 | `loop.rs` |
| 11 | `run_conversation` 无总超时 | 280s 超时兜底 | `agent_rust.rs` |

### Rust 侧已具备的核心能力（原有实现，非本次修复）

| 能力 | 说明 | 位置 |
|------|------|------|
| 单 provider 重试 | 指数退避重试（默认 3 次），支持 RateLimited/timeout/connection error | `provider.rs:1910` |
| Fallback 链 | config.yaml fallback_models 按顺序降级 | `provider.rs:3197` |
| 压缩恢复 | ContextLength/PayloadTooLarge 时压缩消息后重试 | `loop.rs:1650` |
| 凭证池轮换 | 逗号分隔多 key 时自动轮换 | `provider.rs:545-548` |
| 多模型后援 | API 失败时尝试 fallback_models 中的其他模型 | `provider.rs:516-543` |

## 二、当前超时链（已对齐）

```
浏览器 WebSocket(60s) → SSE 心跳(5s) → WebUI Python → RustAgentBridge(300s) → intellect-agent-rust
                                                                                      │
                     ┌─────────────────────────────────────────────────────────────────┤
                     │                                                                 │
                     ▼                                                                 ▼
           run_conversation 总超时 ← 280s →            工具执行超时 ← 300s→
           LLM 流式空闲超时 ← 首包后30s→                HTTP 总超时 ← 300s→
           HTTP 连接超时 ← 30s→                         HTTP chunk 读取 ← 300s→
```

## 三、未完成功能（优先级排序）

## 三、各阶段完成状态

### P1 — 凭据解析补齐 ✅ 已完成

| 功能 | 描述 | 状态 |
|------|------|------|
| `PROVIDER_REGISTRY` 移植 | 在 `provider.rs` 创建 ProviderConfig + 注册表（DeepSeek/OpenAI/Anthropic/Gemini/Groq/Mistral/xAI/OpenRouter），替代域名推断 | ✅ |
| `session.create` 参数覆盖 | webui 恢复 `bridge.start(extra_env=extra_env)`，传 `api_key/base_url/model` 给 Rust | ✅ |
| OpenAI 凭据支持 | 注册表明确列出 `OPENAI_API_KEY` + `AGENT_API_KEY`，不再被跳过 | ✅ |
| Gemini 凭据修复 | `generativelanguage.googleapis.com` → `GEMINI_API_KEY` / `GOOGLE_API_KEY` | ✅ |

### P2 — 稳定性增强 ✅ 已完成

| 功能 | 描述 | 状态 |
|------|------|------|
| LLM 调用耗时日志 | 每次 API 调用记录 msgs/tool_defs 数量和耗时 | ✅ |
| `tx.send()` 错误处理 | ToolCallStart/ToolCallResult 的 send 改为 `is_err()` 检查 | ✅ |
| 凭证轮换 | 基础设施已存在（`CredentialPool`/`rotate_backend_key`），错误分类已覆盖 401 | ✅ |

### P3 — 功能扩展（待完成）

| 功能 | 描述 | 状态 |
|------|------|------|
| OAuth 支持 | 设备码/浏览器 redirect 流程 | ❌ 需 OAuth 客户端库 |
| `credential_pool` 落底 | 读 `~/.intellect/auth.json` | ❌ 需扩展 CredentialPool |

## 四、推荐执行顺序

### 阶段 1：凭据解析补齐（当前 P1）

1. `PROVIDER_REGISTRY` 移植到 Rust
   - 在 `provider.rs` 中定义结构体 + 映列表
   - 替代 `resolve_host_derived_api_key` 的域名推断
   - 覆盖 DeepSeek / OpenAI / Anthropic / Gemini / Groq / Mistral / xAI 等常见 provider
   
2. WebUI 传参启用
   - 改回 `bridge.start(extra_env=extra_env)`
   - `create_params["api_key"]` / `create_params["base_url"]` 传参

3. 修复 Gemini 和 OpenAI 的凭据推断

### 阶段 2：稳定性增强（可选）

4. 加 LLM 调用耗时日志
5. 补全 `tx.send()` 的错误处理

## 五、相关资料

- 凭据解析差异对照: `docs/plans/rust-credential-resolve-diff.md`
- 重试/Fallback 机制分析: `docs/plans/rust-retry-fallback-mechanism.md`
- 原始集成计划: `docs/plans/rust-agent-backend-plan.md`
