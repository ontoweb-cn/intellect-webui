# Rust vs Python LLM Credential Resolution 差异对照

> 目标：Rust 端 `intellect-agent-rust` 按 Python 路径的能力补全凭据解析功能。

## 一、当前 Rust 实现路径

```
Rust 进程 (intellect-agent-rust)
  │
  ├── AgentConfig::load()
  │     └── IntellectConfig::load()
  │           ① load_dotenv()          → ~/.intellect/.env → os.environ
  │           ② load_yaml(config.yaml) → model.base_url, model.api_key
  │           ③ apply_env()            → AGENT_MODEL, AGENT_BASE_URL, AGENT_API_KEY
  │
  ├── handle_session_create(params)
  │     config.model    = params.model     ← webui 传入
  │     config.api_key  = params.api_key   ← webui 传入（当前未用）
  │     config.base_url = params.base_url  ← webui 传入（当前未用）
  │
  └── build_provider_set()
        ① resolve_model_base_url(base_url, model)
           从模型名推断默认 URL（硬编码 6 个）:
           deepseek → https://api.deepseek.com/v1
           claude/anthropic → https://api.anthropic.com/v1
           gemini → https://generativelanguage.googleapis.com/v1beta
           groq → https://api.groq.com/openai/v1
           mistral → https://api.mistral.ai/v1
           xai/grok → https://api.x.ai/v1

        ② resolve_host_derived_api_key(base_url)
           从 URL host 推断 {HOST}_API_KEY env var:
           api.deepseek.com → DEEPSEEK_API_KEY
           明确跳过: localhost, IP, api.openai.com, api.openrouter.com
```

## 二、当前 Python 实现路径

```
Python AIAgent
  │
  ├── intellect_cli/auth.py::PROVIDER_REGISTRY（完整注册表 20+ provider）
  │     deepseek:     api_key_env_vars=("DEEPSEEK_API_KEY",)
  │     openai-api:   api_key_env_vars=("OPENAI_API_KEY",)
  │     anthropic:    api_key_env_vars=("ANTHROPIC_API_KEY",)
  │     gemini:       api_key_env_vars=("GEMINI_API_KEY",)
  │     lmstudio:     api_key_env_vars=("LM_API_KEY",)
  │     copilot:      api_key_env_vars=("COPILOT_GITHUB_TOKEN", ...)
  │     xai:          api_key_env_vars=("XAI_API_KEY",)
  │     groq:         api_key_env_vars=("GROQ_API_KEY",)
  │     openrouter:   (通过 openai-api 兼容)
  │     ...（共 20+ 个，含 OAuth 和 api_key 两种类型）
  │
  ├── _resolve_api_key_provider_secret(provider_id, pconfig)
  │     ① 遍历 pconfig.api_key_env_vars
  │        对每个 var: get_env_value() → os.environ → ~/.intellect/.env
  │     ② 未找到 → credential_pool 兜底
  │
  ├── resolve_runtime_provider_with_anthropic_env_lock()
  │     → 返回 {api_key, base_url, model}
  │     → OAuth 类走设备码 / 外部 OAuth 流程
  │
  └── webui resolve_model_provider()
        → 额外的注册表 + 别名解析 + 自定义 provider slug
```

## 三、核心差异清单

### 3.1 凭据来源覆盖

| 功能 | Python | Rust | 状态 |
|------|--------|------|------|
| `~/.intellect/.env` 加载 | `load_intellect_dotenv()` | `load_dotenv()`  | ✅ 等同 |
| config.yaml `model.api_key` | ✅ 读取 | ✅ 读取 | ✅ 等同 |
| `AGENT_API_KEY` env var | ✅ 读取 | ✅ 读取 | ✅ 等同 |
| `{HOST}_API_KEY` 推断 | — | ✅ `resolve_host_derived_api_key` | Rust 独有 |
| `api_key_env_vars` 列表 | ✅ `PROVIDER_REGISTRY` 枚举 | ❌ 无 | **需要补** |
| `get_env_value()` 二次读 `.env` | ✅ 运行时也可读 | ❌ 仅启动时 `load_dotenv()` | **需要补** |
| `credential_pool` 兜底 | ✅ `load_pool()` | ❌ 无 | **需要补** |
| `session.create` params 覆盖 | ✅ webui 传入 | ✅ 代码支持但 webui 未启用 | **需要启用** |

### 3.2 OAuth 支持

| 功能 | Python | Rust | 接入层级 |
|------|--------|------|---------|
| ONTOWEB Portal OAuth | ✅ | ❌ | 需 Rust OAuth 客户端库 |
| Anthropic OAuth | ✅ | ❌ | 需实现设备码/浏览器 redirect |
| OpenAI OAuth (codex) | ✅ | ❌ | 同上 |
| xAI OAuth | ✅ | ❌ | 同上 |
| Qwen OAuth | ✅ | ❌ | 同上 |
| Gemini OAuth | ✅ | ❌ | 同上 |

> OAuth 类目前不可行——需要完整的 OAuth 客户端、浏览器交互、token refresh。短期内建议让 OAuth 类 provider fallback 回 Python AIAgent 处理。

### 3.3 默认 Base URL 解析

| Provider | Python (PROVIDER_REGISTRY) | Rust (resolve_model_base_url) |
|----------|---------------------------|-------------------------------|
| deepseek | `https://api.deepseek.com/v1` | ✅ `https://api.deepseek.com/v1` |
| claude/anthropic | `https://api.anthropic.com/v1` | ✅ `https://api.anthropic.com/v1` |
| gemini | `generativelanguage.googleapis.com/v1beta` | ✅ `generativelanguage.googleapis.com/v1beta` |
| groq | `https://api.groq.com/openai/v1` | ✅ `https://api.groq.com/openai/v1` |
| mistral | `https://api.mistral.ai/v1` | ✅ `https://api.mistral.ai/v1` |
| xai | `https://api.x.ai/v1` | ✅ `https://api.x.ai/v1` |
| openai | `https://api.openai.com/v1` | ❌ 默认值（不是模型推断） |
| openrouter | 通过 openai-api 兼容 | ❌ 需 `AGENT_BASE_URL` |
| lmstudio | `http://127.0.0.1:1234/v1` | ❌ 需 `AGENT_BASE_URL` |

### 3.4 host-derived API key 差异

`resolve_host_derived_api_key` 对常见 provider 的覆盖情况：

| base_url | host | 推断 env var | 结果 |
|----------|------|-------------|------|
| `https://api.deepseek.com/v1` | `api.deepseek.com` | `DEEPSEEK_API_KEY` | ✅ |
| `https://api.anthropic.com/v1` | `api.anthropic.com` | `ANTHROPIC_API_KEY` | ✅ |
| `https://api.mistral.ai/v1` | `api.mistral.ai` | `MISTRAL_API_KEY` | ✅ |
| `https://api.x.ai/v1` | `api.x.ai` | `XAI_API_KEY` | ✅ |
| `https://api.groq.com/openai/v1` | `api.groq.com` | `GROQ_API_KEY` | ✅ |
| `https://api.openai.com/v1` | `api.openai.com` | **明确跳过** | ❌ |
| `https://api.openrouter.ai` | `api.openrouter.ai` | **明确跳过** | ❌ |
| `http://127.0.0.1:1234/v1` | `127.0.0.1` | **IP 跳过** | ❌ |
| `https://generativelanguage.googleapis.com` | `generativelanguage.googleapis.com` | `GENERATIVELANGUAGE_API_KEY` ❌ 应读 `GOOGLE_API_KEY` | ❌ **错误** |

### 3.5 覆盖策略差异

```
Python 优先级:
  ① resolve_runtime_provider 返回的 api_key（含 OAuth 解析）
  ② api_key_env_vars 列表中第一个非空的 env var
  ③ credential_pool 兜底

Rust 优先级:
  ① config.api_key（来自 params / yaml / env）
  ② resolve_host_derived_api_key(base_url)
  ③ 空字符串
```

## 四、需要补全的功能（按优先级）

### P0 - session.create 参数覆盖（低风险，高收益）

webui 侧的 `_run_agent_streaming_rust` 已移除 `extra_env` 传递。改回 `bridge.start(extra_env=extra_env)`：

```python
extra_env = _resolve_runtime_credentials(model, model_provider)
bridge.start(extra_env=extra_env or None)
create_params["api_key"] = extra_env.get("AGENT_API_KEY")
create_params["base_url"] = extra_env.get("AGENT_BASE_URL")
```

Rust 侧代码已支持（`handle_session_create` L261-265），只需 webui 侧传。配合 `_resolve_runtime_credentials` 的 env fallback，可以覆盖 DeepSeek、OpenAI、Gemini 等。

### P1 - PROVIDER_REGISTRY 移植到 Rust

在 `intellect-core/src/provider.rs` 新建：

```rust
struct ProviderConfig {
    name: &'static str,
    default_base_url: &'static str,
    api_key_env_vars: &'static [&'static str],
}

const PROVIDER_REGISTRY: &[(&str, ProviderConfig)] = &[
    ("deepseek", ProviderConfig {
        name: "DeepSeek",
        default_base_url: "https://api.deepseek.com/v1",
        api_key_env_vars: &["DEEPSEEK_API_KEY"],
    }),
    ("openai", ProviderConfig { ... }),
    ("anthropic", ProviderConfig { ... }),
    ...
];
```

然后 `resolve_host_derived_api_key` 改为查表，而非从 host 推断。同时修复 Gemini 的错误推断。

### P2 - credential_pool 兜底

Rust 端从 `~/.intellect/auth.json` 读取 `credential_pool`：

```json
{
  "credential_pool": {
    "zai": { "access_token": "sk-xxx" }
  }
}
```

### P3 - OAuth（远期）

OAuth 涉及浏览器交互、设备码流程、token refresh——需要完整的 OAuth 客户端库。建议策略：检测到 OAuth 类 provider 时，返回错误信息让 webui fallback 到 Python AIAgent。

## 五、`_resolve_runtime_credentials` 的 env fallback（已实现）

`api/streaming.py` 中已新增的 fallback（可复用）：

```python
provider_env_map = {
    "deepseek": "DEEPSEEK_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "xai": "XAI_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "cohere": "COHERE_API_KEY",
}

# 先尝试 Anthropic 专用解析器
resolved = resolve_runtime_provider_with_anthropic_env_lock(...)
# 未命中 → 从 env fallback 表读取
if not resolved.get("api_key"):
    api_key = os.environ.get(provider_env_map.get(provider), "")
    if api_key:
        env["AGENT_API_KEY"] = api_key
```

这个 fallback 是 Python 侧的桥接方案。最终目标是 Rust 内部自己完成。
