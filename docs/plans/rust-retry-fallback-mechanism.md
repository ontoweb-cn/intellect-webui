# Rust Retry/Fallback 机制分析

## 一、当前 Rust 路径的三层架构（已有）

```
Provider.chat_with_retry()           ← 单 provider 重试(指数退避)
  └── 重试条件: RateLimited / timeout / connection error
  └── 不重试: Auth / ContextLength

ProviderSet.chat_stream()            ← fallback 链
  └── backend[0] → backend[1] → ... (按 config.yaml fallback_models)
  └── terminal 错误（Auth/ContextLength）跳过所有 fallback

loop.rs 压缩恢复                    ← 第二轮机会
  └── Err(ContextLength/PayloadTooLarge) → 压缩消息 → retry
```

## 二、各层代码位置

### 第一层: Provider.chat_with_retry()

**位置**: `intellect-core/src/provider.rs:1910-1965`

```
attempt=0 ~ attempt=max_retries (默认 3, 最多 4 次)
retry 退避: 2^attempt × 1s + jitter(±50%)
  attempt=1: 1s + 0-500ms
  attempt=2: 2s + 0-1000ms
  attempt=3: 4s + 0-2000ms

重试条件（满足任一）:
  ✅ RateLimited
  ✅ Provider("timed out")
  ✅ Provider("connection error")
  ✅ Provider("reset")
  ✅ Http error
  ❌ Auth 错误 → 不重试
  ❌ ContextLength → 不重试（走压缩恢复）

非重试条件直接返回错误:
  if !retryable || attempt == self.max_retries { return Err(e); }
```

### 第二层: ProviderSet.chat_stream()

**位置**: `intellect-core/src/provider.rs:3197-3236`

```yaml
# config.yaml 配置 fallback:
model:
  default: deepseek-v4-pro
  fallback:
    - model: deepseek-v4-pro
      base_url: https://api.deepseek.com/v1
    - model: gpt-4o-mini
      api_key: ${OPENAI_API_KEY}
```

```
for backend in [primary, fallback1, fallback2, ...]:
  result = backend.chat_with_retry(messages, tools)
  if result.ok → return
  if terminal error (Auth/ContextLength) → return Err
  → 尝试下一个 backend
```

### 第三层: loop.rs 压缩恢复

**位置**: `intellect-core/src/loop.rs:1650-1671`

```
Err(AgentError::ContextLength) | Err("PayloadTooLarge")
  → compressor.compress(&messages)
  → 压缩成功 → rotate_session → continue（用压缩后消息重试）
  → 压缩失败 → end_session("error") → return Err
```

## 三、重试触发的 API 错误分类

**位置**: `intellect-core/src/provider.rs:388-490`

```
OpenAI 格式:
  timeout → retryable ✓
  5xx → retryable ✓
  429 → retryable ✓（RateLimited）
  400/401/403 → 不重试
  413 → 不重试（走 compression recovery）

Anthropic 格式:
  529 → retryable ✓（Overloaded）
  5xx → retryable ✓
  429 → retryable ✓
  context_length → 不重试（走 compression recovery）
```

## 四、当前 Rust vs Python 差异

| 能力 | Rust | Python |
|------|------|--------|
| 指数退避重试 | ✅ `chat_with_retry` | ✅ `openai.Retry` |
| Fallback 链 | ✅ `ProviderSet` | ✅ `litellm` fallbacks |
| 压缩恢复 | ✅ `loop.rs:1650` | ✅ `AIAgent.compress` |
| 重试条件判断 | 硬编码 `msg.contains("timed out")` | ✅ `openai` SDK 自动分类 |
| 流式重试 | ✅ `chat_stream` 也走 fallback | ✅ `litellm` 自动 |
| 凭证轮换 | ❌ 单 key，无轮换 | ✅ `api_key.split(',')` + rotation |
| credential_pool 落底 | ❌ | ✅ `load_pool()` |

## 五、为什么"第二轮 LLM 调用"仍然挂起

重试/fallback/压缩恢复的设计是好的，但第二轮 LLM 调用挂起的**根因不是它们没工作**，而是：

1. **工具结果原样传入 messages** → 文件内容 50KB+ 进入下一轮 body
2. HTTP body 过大 → `req.json(&body).send().await` 传输慢
3. **不是 timeout/connection error/rate limit** → 重试条件不满足
4. HTTP 请求对象已建立 → `reqwest` 内部等待，不返回错误
5. **run_conversation 无总超时** → 一直等下去

**修复**：
- 工具结果截断（10KB）→ 控制 body 大小（已修）
- `run_conversation` 加 280s 总超时 → 安全网（已修）

## 六、改进建议

### P0: 工具结果截断（已完成）

```rust
const MAX_TOOL_RESULT_BYTES: usize = 10_000;
if text.len() > MAX_TOOL_RESULT_BYTES {
    // 取前 10KB + 截断标记
} else {
    text.clone()
}
```

### P1: run_conversation 总超时（已完成）

```rust
tokio::time::timeout(Duration::from_secs(280), run_conversation(...))
```

### P2: PROVIDER_REGISTRY 移植（待做）

Rust 端补充 `api_key_env_vars` 表，替代 `resolve_host_derived_api_key` 的域名推断。

### P3: 凭证轮换（待做）

Rust 已有 `api_key.split(',').map(|k| k.trim())` 逻辑，但只在 `build_provider_set` 中。需在 401 错误时自动轮换。
