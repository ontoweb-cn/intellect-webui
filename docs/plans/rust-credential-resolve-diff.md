# Rust vs Python LLM Credential Resolution 差异对照

> 目标：Rust 端 `intellect-agent-rust` 按 Python 路径的能力补全凭据解析功能。
>
> 当前状态：**P1-P2 已完成（2026-06-21）**，Rust 端凭据解析与 Python 在常用 api_key 类 provider 上已对齐。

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
  │     config.model    = params.model     ← webui 传入 ✅
  │     config.api_key  = params.api_key   ← webui 传入 ✅（P1 修复）
  │     config.base_url = params.base_url  ← webui 传入 ✅（P1 修复）
  │     config.messages = params.messages  ← 对话历史恢复
  │
  └── build_provider_set()                  ← 使用 PROVIDER_REGISTRY
        │
        ├── resolve_provider_credentials(config.api_key, base_url, model)
        │     ① config.api_key 非空 → 直接使用（来自 params / yaml / env）
        │     ② 查 PROVIDER_REGISTRY（8 个 provider）
        │        → 遍历 api_key_env_vars: ["DEEPSEEK_API_KEY", "AGENT_API_KEY"]
        │        → 首个非空 os.environ 值
        │     ③ 兜底: resolve_host_derived_api_key(base_url)
        │
        └── resolve_effective_base_url(model, base_url)
              ① config.base_url 非空且非默认 → 使用
              ② 查 PROVIDER_REGISTRY → 取 default_base_url
              ③ 查 base_url_env_var env 覆盖（如 DEEPSEEK_BASE_URL）
              ④ 兜底: 模型名硬编码映射

PROVIDER_REGISTRY（8 个内置条目）:
  host pattern → id → api_key_env_vars → default_base_url
  api.deepseek.com              → DEEPSEEK_API_KEY, AGENT_API_KEY
  api.anthropic.com             → ANTHROPIC_API_KEY, AGENT_API_KEY
  api.x.ai                      → XAI_API_KEY, AGENT_API_KEY
  api.groq.com                  → GROQ_API_KEY, AGENT_API_KEY
  api.mistral.ai                → MISTRAL_API_KEY, AGENT_API_KEY
  generativelanguage.googleapis → GEMINI_API_KEY, GOOGLE_API_KEY, AGENT_API_KEY
  api.openai.com                → OPENAI_API_KEY, AGENT_API_KEY
  api.openrouter.ai             → OPENROUTER_API_KEY, AGENT_API_KEY
```

## 二、Python 实现路径

```
Python AIAgent
  │
  ├── intellect_cli/auth.py::PROVIDER_REGISTRY（完整注册表 20+ provider）
  │     deepseek:     api_key_env_vars=("DEEPSEEK_API_KEY",)
  │     openai-api:   api_key_env_vars=("OPENAI_API_KEY",)
  │     anthropic:    api_key_env_vars=("ANTHROPIC_API_KEY",)
  │     gemini:       api_key_env_vars=("GEMINI_API_KEY",)
  │     lmstudio:     api_key_env_vars=("LM_API_KEY",)
  │     xai:          api_key_env_vars=("XAI_API_KEY",)
  │     groq:         api_key_env_vars=("GROQ_API_KEY",)
  │     ...（共 20+ 个，含 OAuth 和 api_key 两种类型）
  │
  ├── _resolve_api_key_provider_secret(provider_id, pconfig)
  │     ① 遍历 pconfig.api_key_env_vars
  │        get_env_value() → os.environ → ~/.intellect/.env
  │     ② 未找到 → credential_pool 兜底
  │
  ├── resolve_runtime_provider_with_anthropic_env_lock()
  │     → 返回 {api_key, base_url, model}
  │     → OAuth 类走设备码 / 外部 OAuth 流程
  │
  └── webui _resolve_runtime_credentials(model, provider)
        → resolve_runtime_provider_with_anthropic_env_lock()
        → env fallback 表
        → 映射为 AGENT_API_KEY / AGENT_BASE_URL / AGENT_MODEL
        → bridge.start(extra_env=...) 传给 Rust
```

## 三、对齐状态对照

### 3.1 凭据来源覆盖

| 功能 | Python | Rust | 状态 |
|------|--------|------|------|
| `~/.intellect/.env` 加载 | `load_intellect_dotenv()` | `load_dotenv()` | ✅ 等同 |
| config.yaml `model.api_key` | ✅ | ✅ | ✅ 等同 |
| `AGENT_API_KEY` env var | ✅ | ✅ | ✅ 等同 |
| `PROVIDER_REGISTRY` 注册表 | ✅ 20+ 条目 | ✅ **8 条目**（P1 新增） | ⚠️ 数量不足，常用已覆盖 |
| `api_key_env_vars` 列表遍历 | ✅ | ✅ `resolve_provider_credentials` | ✅ 对齐 |
| `base_url_env_var` env 覆盖 | ✅ | ✅ `resolve_effective_base_url` | ✅ 对齐（P1 新增） |
| 默认 base_url 查表 | ✅ | ✅ PROVIDER_REGISTRY | ✅ 对齐（P1 新增） |
| `session.create` params 覆盖 | ✅ | ✅ `handle_session_create` | ✅ 对齐（P1 修复） |
| `{HOST}_API_KEY` 推断 | — | ✅ `resolve_host_derived_api_key` | Rust 独有兜底 |
| `credential_pool` 兜底 | ✅ `load_pool()` | ✅ 基础设施已有（逗号分隔多 key 时） | ⚠️ 非多 key 时不自动 |
| OAuth 支持 | ✅ 7 个 OAuth provider | ❌ 无 | ❌ 需额外开发 |

### 3.2 默认 Base URL 解析

| Provider | Python (PROVIDER_REGISTRY) | Rust (PROVIDER_REGISTRY) | 状态 |
|----------|---------------------------|--------------------------|------|
| deepseek | `https://api.deepseek.com/v1` | ✅ | ✅ 对齐 |
| anthropic | `https://api.anthropic.com/v1` | ✅ | ✅ 对齐 |
| gemini | `generativelanguage.googleapis.com/v1beta` | ✅ | ✅ 对齐 |
| groq | `https://api.groq.com/openai/v1` | ✅ | ✅ 对齐 |
| mistral | `https://api.mistral.ai/v1` | ✅ | ✅ 对齐 |
| xai | `https://api.x.ai/v1` | ✅ | ✅ 对齐 |
| openai | `https://api.openai.com/v1` | ✅ | ✅ 对齐（P1 修复） |
| openrouter | `https://api.openrouter.ai/v1` | ✅ | ✅ 对齐（P1 新增） |

### 3.3 覆盖策略对比

```
Python 优先级:
  ① OAuth 解析结果
  ② api_key_env_vars 列表
  ③ credential_pool 兜底

Rust 优先级:
  ① session.create params（webui 传入）   ← 最高
  ② config.api_key（config.yaml）
  ③ PROVIDER_REGISTRY api_key_env_vars    ← 查 os.environ
  ④ resolve_host_derived_api_key(base_url) ← 域名推断兜底
  ⑤ 空字符串
```

Rust 多了 `resolve_host_derived_api_key` 第三层兜底，对 DeepSeek、Anthropic 等 host 明确的 provider 可以自动找到 `{HOST}_API_KEY` 环境变量，无需人工设 `AGENT_API_KEY`。

## 四、完整信息流（你的配置）

```
~/.intellect/.env:
  DEEPSEEK_API_KEY=sk-ecde...
  AGENT_API_KEY=sk-ecde...           ← 手动冗余
  INTELLECT_WEBUI_AGENT_BACKEND=rust

ctl.sh start_cmd()
  → source ~/.intellect/.env         ← ctl.sh 加载
  → exec bootstrap.py
    → server.py

用户发消息:
  _run_agent_streaming_rust
    → _resolve_runtime_credentials("deepseek-v4-pro", "deepseek")
      → resolve_runtime_provider_with_anthropic_env_lock() → 空
      → env fallback: DEEPSEEK_API_KEY → AGENT_API_KEY + AGENT_BASE_URL ✅
    → bridge.start(extra_env={AGENT_API_KEY: ..., AGENT_BASE_URL: ...})
    → create_params = {model: ..., api_key: ..., base_url: ...}

Rust handle_session_create:
  → config.api_key = params.api_key     ← webui 传来的 DEEPSEEK_API_KEY ✅
  → config.model   = params.model
  → build_provider_set()
    → resolve_provider_credentials("sk-ecde...", base_url, "deepseek-v4-pro")
      ① config.api_key 非空 → 直接使用 ✅
```

## 五、剩余差距

| 差距 | 影响 | 优先级 |
|------|------|--------|
| **OAuth 不支持** | Anthropic OAuth / ONTOWEB OAuth 用户无法通过 Rust 使用 | P3 |
| **PROVIDER_REGISTRY 条目少** | 缺少 alibaba/minimax/kimi/lmstudio/ollama 等小众 provider | P3 |
| **credential_pool 不自动加载** | auth.json 中的多 key 池不会自动初始化 | P3 |
| **二次读 .env 不完整** | Rust 仅启动时 `load_dotenv()`，Python 运行时还可读 | P3 |

**对于 api_key 类 provider（DeepSeek / OpenAI / Anthropic / Gemini / Groq / xAI）**，Rust 现在与 Python 完全对齐，可通过 `{PROVIDER}_API_KEY` 环境变量正常工作。
