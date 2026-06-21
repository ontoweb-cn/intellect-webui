# async-openai Provider 切换设计与实现

## 概述

在 `Provider` 层新增 env var 开关 `INTELLECT_RUST_AGENT_PROVIDER`，控制 LLM API 调用走 `async-openai` SDK 或当前手写 `reqwest`。

## 开关变量

```rust
pub fn use_async_openai() -> bool {
    std::env::var("INTELLECT_RUST_AGENT_PROVIDER")
        .map(|v| v.trim().to_lowercase() == "async-openai")
        .unwrap_or(false)
}
```

| 值 | 行为 |
|----|------|
| 未设置 / `reqwest` | 当前手写 `reqwest` 路径 |
| `async-openai` | `async-openai` SDK 路径（仅 streaming） |

## 变化范围

仅影响 `Provider::chat_stream()`。非流式 `chat()` 不走 async-openai。

不变的内容：
- `ProviderSet` / `run_conversation` / `StreamEvent` / stdout JSON / WebUI `_to_sse_event`
- 所有超时、重试、fallback 链
- 工具执行、上下文压缩

## 实现方式

```
Provider::chat_stream()
  ├── use_async_openai() && ApiMode::ChatCompletions
  │     → chat_stream_async_openai()
  │       → JSON round-trip 构造请求体
  │       → async_openai::Client::chat().create_stream()
  │       → Stream::next() 循环
  │       → StreamEvent::TextDelta / ToolCallDelta / Done
  │
  └── 默认路径
        → ChatAdapter::chat_stream()（现有代码）
```

**JSON round-trip**：序列化 `ChatRequest` 到 `serde_json::Value` → 反序列化为 `async_openai::types::CreateChatCompletionRequest`。避免手动映射每个消息类型的字段。

## Cargo.toml

```toml
[dependencies]
async-openai = { version = "0.41", default-features = false, features = ["chat-completion"] }
```

## 验证

1. `INTELLECT_RUST_AGENT_PROVIDER=async-openai` → streaming 请求走 async-openai
2. 未设置 → 行为完全不变
3. 所有 8 个单元测试通过
