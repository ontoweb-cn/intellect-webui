# Model Identity Contracts (MOD-1)

本文档固化 WebUI 侧模型/Provider 身份与缓存的三个契约，实施代码以符号名为准。

## 1. Provider / Model 身份契约

- **规范化顺序**：`provider` 统一小写并去空白；别名通过 `api.config._resolve_provider_alias` 归一（如 `z.ai → zai`、`x.ai → xai`）。
- **模型 ID**：直接使用 provider 返回的模型字符串，不剥离前缀；展示标签由 `_make_label` 生成，仅用于 UI。会话上同时保存 `model` 与 `model_provider`；跨 profile 切换时以会话自身字段为准，不继承全局默认值。
- **静态 allowlist**：`providers.<id>.models`（本地显式配置）优先于 live 发现；显式 allowlist 时 live 列表不得覆盖本地配置（见 `/api/models` 构建逻辑）。
- **未知/失效模型**：保存时若 provider 已不存在或 key 被删除，会话保留历史 `model` 字段，下一条消息回退到当前默认模型并在响应中标记 `effective_model`。

## 2. Live Model Discovery / Cache / Allowlist 契约

- **端点**：`GET /api/models/live?provider=<id>`。发现顺序：`intellect_cli.models.provider_model_ids` → custom providers 配置 → `_OPENAI_COMPAT_ENDPOINTS` 固定端点 → 静态 `_PROVIDER_MODELS`。
- **缓存键**：`(active_profile, member_id, provider, credential_fingerprint)`，见 `api.routes._live_models_cache_key`。
  - `credential_fingerprint` 为 provider 凭据的 SHA-256 前 16 位；无凭据时为 `default`。
  - profile 解析失败时 **fail-closed**：返回 `None` 跳过缓存（不使用 `default` 作为伪装键），避免跨 profile 串用模型列表。
  - TTL 默认 60s（`_LIVE_MODELS_CACHE_TTL`）；读取返回深拷贝，避免调用方污染缓存。
- **失效时机**：`/api/providers`（key 新增/编辑）、`/api/providers/delete`、`/api/providers/custom`（新增/删除）、`/api/config` 保存、`/api/models/refresh`、profile 切换均调用 `invalidate_models_cache()`，其中会联动 `_clear_live_models_cache()`。
- **SSRF 防护**（`api/live_models_guard.py`）：
  - 仅允许 `http/https`，禁止 userinfo，URL 长度 ≤ 2048；
  - DNS 解析后默认只允许全局可路由（`ip.is_global`）地址；link-local / metadata（`169.254.169.254`、`fd00:ec2::254`、`metadata.google.internal`）/ multicast / reserved / unspecified / CGNAT（`100.64.0.0/10`）/ IPv6 ULA 等非全局地址一律拒绝；
  - 本地推理服务需显式设置 `INTELLECT_WEBUI_MODELS_ALLOW_PRIVATE=1` 开启；开启后仅额外允许 loopback（`127.0.0.0/8`、`::1`）与 RFC1918（`10/8`、`172.16/12`、`192.168/16`），元数据段与 CGNAT/ULA 等仍拒绝；
  - 禁止 3xx 重定向；响应字节上限 2 MiB；超时 8s；
  - 校验/抓取失败 fail-closed：记录 debug 日志并回退静态模型列表。

## 3. Provider 凭据与配额观测契约

- **凭据作用域**：每个 provider 的 key 独立存储/读取；live 缓存与配额快照（`api/rate_limits.py`）均以 profile + provider + 凭据指纹为键，不同 key 不共享数据。
- **响应头捕获**：`record_provider_rate_limit_headers()` 解析 `x-ratelimit-*`、`anthropic-ratelimit-*`、`retry-after`，对数值/重置时间做边界校验，异常输入静默忽略且永不抛错。
- **配额接口**：`get_provider_quota(provider)` 优先返回观测到的 rate-limit 窗口（含 `remaining_percent`、`reset_at`、`reset_after_seconds`）；OpenRouter 抓取失败时以观测快照兜底，仍失败则返回结构化 `unavailable`，不抛出异常。
