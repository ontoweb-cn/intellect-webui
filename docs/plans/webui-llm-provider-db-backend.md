# WebUI LLM Provider 管理切换为共享数据库方案

> 创建日期: 2026-08-14
> 状态: v3.3(2026-08-16 复核+实施同步)—— 在 v3.2 基础上追加 §12.3(完善计划 T1-T9 落地)与 §12.4(跨仓库文档一致性说明);Step 2 主写切换、team Phase 2、迁移收尾、完善计划全部已在代码落地
> 约束: **WebUI 在设计上不依赖 Gateway**(不走 `/v1/admin` HTTP API)
> 相关分析: Settings → LLM Providers 与 intellect-llm 执行策略对比(2026-08-14 会话)
> 评审记录: 见 §10

---

## 1. 背景与问题

WebUI Settings → LLM Providers 面板当前采用**硬编码注册表 + 文件内省**策略:

- provider 全集 = `_PROVIDER_DISPLAY` / `_PROVIDER_MODELS` / `_PROVIDER_ENV_VAR` / `_OAUTH_PROVIDERS` 等硬编码表(`api/config.py:925`、`api/config.py:1394`、`api/providers.py:637/703`)∪ config.yaml `providers:` 段;
- key 状态靠读 `~/.intellect/.env` / 进程 env / config.yaml;
- 写路径 `set_provider_key()`(`api/providers.py:2068`)直接改写 `.env`(`_write_env_file`,providers.py:2108)。

由此产生两个已知问题:

1. **与 intellect-team 的 provider 注册表漂移**:team 的 29 个 `plugins/model-providers/` 插件中 13 个不在 WebUI `_PROVIDER_DISPLAY`;WebUI 表中 14 个无对应插件目录。按 `_PROVIDER_ALIASES`(config.py:970 起,`google→gemini`、`x-ai→xai`、`qwen→alibaba`)归一后,双向各缺约 11 个。注意 WebUI **内部自相矛盾**:alias 表把 `google` 归一到 `gemini`,但 DISPLAY/ENV_VAR 的 key 用 `google`/`x-ai`,且 `_PROVIDER_ENV_VAR` 同时存在 `google` 和 `gemini` 两个 key(providers.py:641-642)——三路合并时若不做 slug 归一会产生重复卡片。代码中已积累多个漂移补丁(#815、#1212、#1410、#1499/#1500、#1384)。
2. **可选的 gateway 委托模式违背约束**:`_use_gateway()`(`api/providers.py:2399`)在 `agent_backend() == "llm-service"` 时经 `api/llm_bridge.py` → `intellect_llm.admin.AdminClient` → Gateway `/v1/admin/*` 管理密钥。本方案要求 WebUI **不依赖 Gateway**。

**目标**:将 WebUI 的 LLM provider 管理切换为**基于共享 PostgreSQL 数据库**的方式,以数据库(schema)而非 HTTP API 作为集成契约。本版(v3)新增两项需求:

- **需求 1(多类型 provider)**:RAG 等插件需要的 provider 类型除通用 LLM 外,还包括 Embedding、VLM、ASR、Rerank、TTS 等——评估现有 schema 是否覆盖,并设计完善方案(§7);
- **需求 2(首跑导入)**:切换数据库后,WebUI 现有 provider 配置须作为初始数据在 first-run 时导入数据库,参考 OAuth 的实现机制(§8)。

术语澄清:`intellect_llm` 包本身不持有数据库(纯 HTTP SDK);数据库的所有者是 intellect-team 的 **intellect-storage(Rust crate)+ 共享 PG**,Gateway Admin API 只是其前面的薄壳。

## 2. 可行性事实(已逐条在代码中核实,含评审修正)

1. **共享 PG 已是现实(有条件)**:WebUI 通过 `agent.storage.postgres_backend.resolve_postgresql_dsn(load_config())` 连接同一个 `intellect` 库(`api/storage_api.py:112`、`api/storage_bridge.py:75` "D1 PG-only")——前提是该部署 `storage.backend == "postgresql"`(storage_api.py:110)。
2. **provider 域 schema 已存在**(intellect-storage migrations):
   - `inference_providers` / `inference_models` / `inference_provider_aliases` / `inference_provider_env_bindings` / `inference_provider_routing_rules` / `inference_runtime_profile` / `inference_fallback_chain` / `inference_auxiliary_bindings` / `inference_migration_state`(`20260615000004_oauth_inference.sql`);
   - `provider_api_keys`(`20260712000001_provider_api_keys.sql`)—— 加密密钥存储,含 verify 状态字段(last_status / last_verified_at / last_error),`provider_id` 有 FK 指向 `inference_providers(id)`;**无 `UNIQUE(provider_id, label)` 约束**。
3. **team 有 DB-first 路线图,但 Phase 2 尚未开始**:`agent/inference_registry.py:1-5` docstring 写明 Phase 1(facade)/ Phase 2(migrate + runtime DB-first)。评审确认:facade 方法覆盖 `inference_providers/models/aliases`(`list_providers` :80、`upsert_provider` :108、`seed_builtin_providers` :297 等),但**完全不覆盖 `provider_api_keys`**;facade **无任何调用方**;`experimental_inference_registry` flag(`agent/feature_flags.py:39`)已定义但全仓库无检查点;`agent/model_registry.py` 绕过 facade 裸写 SQL,且仅由手动 CLI `intellect model-migrate`(intellect_cli/main.py:2217)触发。
4. **Admin API 是纯写库,绕过它零行为丢失**:`intellect-gateway/src/platform/admin_api.rs:230` 的 `set_key` 仅 `store.set_key()`,无缓存失效/广播;verify 端点(:266)取首个 key → `GET {base_url}/models` → 回写 `last_status`(:312)。**全 Rust 仓库推理路径不消费 `get_decrypted_keys`**;gateway 推理 key 来自 `AGENT_API_KEY`/`OPENAI_API_KEY` env、config.yaml、`~/.intellect/.env`(intellect-config lib.rs:1729-1735、2290+),Python agent 同样从进程 env 读取。**推论:写入 `provider_api_keys` 的 key 在 team Phase 2 落地前对推理零效果。**
5. **加密格式**(intellect-storage/src/secret_crypto.rs):`enc:v1:{base64url-nopad(nonce‖ciphertext)}`,AES-256-GCM,12 字节 nonce;master key 来自 `INTELLECT_SECRET_KEY`(URL_SAFE_NO_PAD → STANDARD_NO_PAD → STANDARD 顺序解码,须恰好 32 字节)。降级行为:**加密出错**时落 `plain:v1:{key}`(api_keys.rs:49);**master key 未配置**时落**裸明文无前缀**(secret_crypto.rs:95-100)。已知 team bug:`decrypt_secret` 只特判 `enc:v1:`,`plain:v1:` 解密结果为带前缀脏串(secret_crypto.rs:132-135)——已上报,见 §10。**2026-08-15 已修复(team 202b60f):Rust 侧剥前缀,与 Python 移植版行为对齐。**全仓库 Python 代码无 `enc:v1` 实现(已核实;`agent/secret_store.py:537` 用的是 Fernet,不同算法)。

## 3. 目标架构:DB as the contract

```
                 ┌─────────────── PostgreSQL (intellect) ───────────────┐
                 │ inference_providers / inference_models / aliases     │
                 │ inference_provider_env_bindings / capabilities(新)   │
                 │ provider_api_keys (enc:v1 AES-256-GCM)               │
                 └──────────▲───────────────────────▲──────────────────┘
                            │                        │
        WebUI (psycopg2, 已有连接)            agent / gateway (各自进程)
        get_providers() → SELECT             inference_registry facade (Py)
        set_provider_key() → encrypt+upsert    ApiKeyStore (Rust)
```

- **读**:`get_providers()` 改为 DB ∪ 硬编码表 ∪ config.yaml 三路合并,合并键必须经 `_PROVIDER_ALIASES` 归一(否则 google/gemini 等出重复卡);
- **写**:`set_provider_key()` → 加密后 upsert `provider_api_keys`;provider 增删 → `inference_providers`;
- **访问层**:优先复用 team 的 `agent.inference_registry` facade——但 facade 当前**不覆盖 `provider_api_keys` / `env_bindings`**(见工件 4.2),覆盖前 WebUI 的相关 SQL 集中在单一模块(`api/provider_store.py`)内裸写并显式标注待迁移,其余表一律经 facade。

## 4. 工件清单(按依赖排序)

### 4.1 Python 版 `secret_crypto`(核心新增,约 50 行)

- 复刻 §2.5 格式;`plain:v1:` **剥前缀**(与 Rust 当前行为分叉,属有意修复,需与 team 对齐后同步);裸明文原样接受;
- 落点:intellect-team(如 `intellect_cli/secret_crypto.py`),WebUI import;
- **契约测试**:Rust→Python、Python→Rust 双向 round-trip 固定测试向量,覆盖 nonce/编码/key 解码三态;同时覆盖写入约定(f64 epoch 秒、uuid4 id、priority=100、last_status='unknown'、`CHECK(length<4096)`)。

### 4.2 facade 扩展(team 侧前置工件)

`agent/inference_registry.py` 增加 `provider_api_keys` 与 `inference_provider_env_bindings` 的读写方法(list_keys / upsert_key / update_verify_status / env binding 查询)。**这是"不裸写 SQL"成立的前提**,应与 team Phase 2 一并排期。

### 4.3 seeding 工件(Step 0 的前置,由 §8 首跑导入实现)

`inference_providers` 在现有部署中通常**为空**(仅手动 `intellect model-migrate` 或无人调用的 `seed_builtin_providers` 填充)。没有 seeding,DB 合并读不到任何东西。本工件的具体设计见 §8(首跑导入)。

### 4.4 `INTELLECT_SECRET_KEY` 分发与 DSN 一致性校验

- WebUI 进程需持有相同 master key;onboarding(`api/onboarding.py`)生成/校验,并在未配置时于 UI 明示"密钥明文存储";
- **DSN 互验**:Rust 侧读 `INTELLECT_PG_DSN`/`PG_DSN`/config.yaml dsn(intellect-config lib.rs:1770-1773);Python 侧读 `INTELLECT_PG_DSN`/config.yaml dsn/组件合成(postgres_backend.py:34-61,Python 不认 `PG_DSN` 但有组件兜底)。两端可能静默指向不同库——启动时对 `inference_providers` 做指纹互验(如行数/最大 updated_at 写入诊断日志)。
- **禁止 WebUI 执行任何 DDL**:包括 facade 的 `ensure_inference_schema`——Python DDL 的时间戳列是 `REAL`(float4),Rust migration 是 `DOUBLE PRECISION`;WebUI 若对空库先跑 ensure 会建出精度错误的列(epoch 秒 ~1.75e9 在 float4 下损失百秒级)。WebUI 只做 schema 版本校验(SELECT),不 CREATE。

### 4.5 凭证解析优先级

DB-first 后必须定义 DB 与 `.env`/config.yaml 的优先级(建议 **DB 覆盖文件,文件仅作导入源**)。这由 team Phase 2 定义,WebUI 跟随,不自行发明。

### 4.6 FK 与写者角色约定

`provider_api_keys.provider_id` 有 FK——写 key 前必须确保 `inference_providers` 行存在。对 webui-only provider(lmstudio、mistralai 等),WebUI 将成为 `inference_providers` 的写者,需与 team Phase 2 的迁移定义 id 冲突语义(建议:同一 slug 字典序定义、INSERT ... ON CONFLICT DO UPDATE 元数据合并)。

## 5. 风险清单(评审后修订)

| # | 风险 | 程度 | 缓解 |
|---|------|------|------|
| R1 | 加密格式耦合(Rust/Python 双实现) | 中 | 契约测试向量 + 版本号 prefix;格式变更须双端同步 |
| R2 | `provider_api_keys` upsert 为 delete+insert 非原子(api_keys.rs:55-70),无唯一约束,并发写产生重复/丢行 | 中 | **先加 `UNIQUE(provider_id,label)` migration**,再改 `ON CONFLICT` upsert(向 team 提);WebUI 写低频 |
| R3 | WebUI 与表结构耦合 | 中 | facade 覆盖前裸写集中在单一模块;注意 team 自己的 `model_registry.py` 也在绕过 facade,"耦合收敛到 facade"在 team 内部尚未成立 |
| R4 | OAuth token 表读写方在 team 侧 | 低 | WebUI 只读状态字段,写入仍走 `intellect_cli.auth` |
| R5 | master key 未配置时明文落库 | 低 | onboarding 强制校验 + UI 展示加密状态 |
| R6 | `get_decrypted_keys` 静默丢弃解密失败的行(api_keys.rs filter_map)——加密格式不匹配时 key 无声消失 | 中 | 契约测试覆盖;WebUI 端 decrypt 失败时记 warning 并计入面板状态 |
| R7 | provider/key 表无 `tenant_id`,与 team 多租户演进(`tenant_model_config`)存在张力 | 低 | 与现状(.env 全局)一致;team 加 tenant 维度时 WebUI 跟随迁移 |
| R8 | DB-only provider 可见但不可配置(`configurable` 依赖 `_PROVIDER_ENV_VAR` 映射,providers.py:1988/2091) | 中 | 读 `inference_provider_env_bindings`(依赖工件 4.2);覆盖前对 DB-only provider 置 configurable=false 并提示 |
| R9 | DB 写入不保证运行中进程即时生效(现状 .env 同样如此,仅 `invalidate_models_cache()`) | 低 | 文档与 UI 显式声明;消费端刷新策略随 team Phase 2 定义 |
| R10 | 多类型 schema 演进(§7)新增表/列需与 team 的 Phase 2 迁移协同,避免两边各自发明能力模型 | 中 | §7 方案作为提案先入 team 评审;migration 归 intellect-storage 单一所有 |

## 6. 分阶段落地(评审后修订,全程无需 Gateway 参与)

- **Step 0(DB 增强读,前置:§8 首跑导入完成)**:`get_providers()` 三路合并(DB ∪ 硬编码表 ∪ config.yaml),合并键经别名归一;DB-only provider 置 `configurable=false`(见 R8)。收益:完成首跑导入的部署上面板自动获得 team 新增 provider 可见性。**注意:未导入的现有部署此步无可见变化,不得宣称"根治漂移"。**
- **Step 1(双写 + 预填,前置:工件 4.1、4.4)**:`set_provider_key()` 写 `.env` 的同时加密 upsert `provider_api_keys`。**明确定位:DB 副本是 write-only 预填数据,team Phase 2 落地前无任何推理消费者**;面板不得展示"已生效"误导性状态,verify 状态字段由 WebUI 探测后回写或显示 unknown(见 §10-S7)。
- **Step 2(切换,前置:工件 4.2、4.5、4.6 及可探测信号)**:定义 team Phase 2 落地的**可探测标志**(候选:facade 新增运行时解析方法、feature flag 出现检查点、或 team 明确契约公告),满足后 WebUI 以 DB 为主写、文件降级为兼容导出;`_use_gateway()` 路径保留为可选。**2026-08-15 契约已定并随 Phase 2 落地(team 760dce8)**:team 以**信号行 `provider_runtime_db_first_v1`**(写入 `inference_migration_state`,由 CLI/gateway 启动的 `seed_builtin_catalog_if_absent` 幂等写入)+ **模式开关 `INTELLECT_PROVIDER_REGISTRY_MODE`(legacy|hybrid|db,默认 hybrid,env 优先、config `agent.provider_registry_mode` 兜底)**实现(非早前设想的 `runtime_resolution_ready()` 方法——契约已修订)。team docstring 明示:"WebUI Step 2 gates its DB-primary write switch on this row existing"。WebUI 侧探测:`api/provider_store.py::phase2_signal()` 检测信号行 → `"detected"|"not_detected"|"unavailable"`,`registry_status()` 增 `phase2` + `provider_registry_mode`,启动日志消费(与表存在性闸门同一等待模式,部署侧 seed 后自动翻转)。
- **Step 3(多类型,前置:§7 migration 在 team 落地)**:WebUI 按能力(联接表)渲染徽标/过滤,RAG 面板的 embedding/rerank 字段改为能力过滤下拉(§7.4)。

## 7. 多类型 Provider(Embedding / VLM / ASR / Rerank / TTS)支持

### 7.1 现状评估:现有 schema 是否考虑了不同 provider 类型?

**结论:只系统覆盖 chat 类;embedding/rerank 有端点但路由在注册表之外;VLM/ASR/TTS 完全未覆盖。**逐条核实:

1. **`api_mode` 是协议维度,不是能力维度**:对 29 个 `plugins/model-providers/` 插件实测,`api_mode` 只有 5 种取值,全部是 chat 协议族——`chat_completions`(8)、`anthropic_messages`(8)、`codex_responses`(4)、`copilot_acp`(2)、`bedrock_converse`(2)。没有任何 embedding/rerank/asr/tts 的模式表达。
2. **`inference_models` 只有 chat 向能力标志**:`supports_vision` / `supports_thinking` / `supports_fast_mode`;**无模型类型/模态字段**;计费只有 `pricing_input`/`pricing_output`(per-token),无法表达 ASR 按分钟、TTS 按字符、图像按张。
3. **embedding/rerank 端点存在,但路由与注册表无关**:gateway `llm_api.rs:68-179` 提供 `/v1/embeddings`(OpenAI 兼容)与 `/v1/rerank`(Cohere 兼容),路由逻辑是 `resolve_task_settings(state, "embedding"|"rerank")` → 读 **`tenant_model_config` 表的 per-tenant JSON**(base_url/api_key/model_id)→ 兜底**全局 chat 配置**(同一个 chat provider 的 base_url+key)。即:今天 embedding 请求默认打到 chat provider 上,注册表(`inference_*`)完全不参与。
4. **ASR/TTS 完全在注册表外**:gateway 无 `/v1/audio/*` 端点;TTS 在 `intellect-gateway/src/media.rs:29-62` 按 provider **硬编码**(ElevenLabs API 路径写死);STT 走 `tools/transcription_tools.py`。SDK 侧 `intellect_llm` 有 `embed()`/`rerank()` 客户端方法,无 asr/tts 方法。
5. **任务绑定表存在但无运行时消费者**:`inference_auxiliary_bindings(task_key → provider_id/model_id, max_tokens, reasoning_effort)` 全仓库仅 `intellect_state.py`(DDL)与 `agent/model_registry.py`(迁移写入)触碰,无任何运行时读取方。
6. **插件侧需求实证**:intellect-rag 消费 `llm.embedding_model` 与 `search.rerank_id`(plugins/rag/intellect-rag/__init__.py:483、240);lightrag 有 `enable_rerank`(:102)。这些字段今天是自由文本/插件私有配置,与 provider 注册表无关联。

### 7.2 完善方案:schema 演进(新 migration,归 intellect-storage 所有)

**设计原则:`api_mode` 保持协议语义;新增"能力"(capability)维度;能力特有属性进 metadata JSON,不为每种类型加专用列。**

**(a) 模型能力改为联接表(多值,一个模型可具备一到多个能力):**

```sql
CREATE TABLE IF NOT EXISTS inference_model_capabilities (
    model_id   TEXT NOT NULL REFERENCES inference_models(id) ON DELETE CASCADE,
    capability TEXT NOT NULL,              -- chat | embedding | rerank | vlm | asr | tts | image_gen | video_gen(可扩展)
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (model_id, capability)
);
CREATE INDEX idx_inference_model_caps_cap ON inference_model_capabilities(capability);

ALTER TABLE inference_models ADD COLUMN pricing_unit TEXT NOT NULL DEFAULT 'token';
```

- **为什么不用单值 `model_type` 列**:一个模型可同时具备多个能力——GPT-4o / Gemini 2.5 是 chat+vlm(视觉解析),Qwen-Omni 类模型是 chat+asr+tts,部分 embedding 模型兼具 rerank。单值列无法表达;且现有 schema 的能力哲学本就是多值的(`supports_vision`/`supports_thinking`/`supports_fast_mode` 为可叠加的正交布尔标志),联接表与之同构;
- `capability` 受控词表同上;存量行 seed 一条 `(model_id, 'chat')`,自动正确;
- **seed 规则**:`supports_vision=1` 的 chat 模型追加 `(model_id, 'vlm')` 能力(可承担文档/图像解析任务);独立 VLM 解析模型按其形态 seed `{vlm}` 或 `{vlm, chat}`;
- `supports_vision` 等布尔列保留原义(UI 徽标/协议细节),能力集合以联接表为准;
- 类型特有属性进 `metadata` JSON,建议约定键名:embedding → `{"dimensions": 1536, "max_batch": 96}`;rerank → `{"max_documents": 1000}`;asr → `{"languages": [...], "streaming": true}`;tts → `{"voices": [...], "formats": ["mp3","pcm"], "speed_range": [0.5, 2.0]}`;
- `pricing_unit`:`token`(默认)| `minute`(ASR)| `char`(TTS)| `image` | `second`(视频);`pricing_input/output` 复用为单价。

**(b) 新增 provider 能力表:**

```sql
CREATE TABLE IF NOT EXISTS inference_provider_capabilities (
    provider_id  TEXT NOT NULL REFERENCES inference_providers(id) ON DELETE CASCADE,
    capability   TEXT NOT NULL,              -- 同模型能力词表(chat | embedding | rerank | vlm | asr | tts | ...)
    api_mode     TEXT NOT NULL DEFAULT '',   -- 该能力的协议,如 openai_embeddings / cohere_rerank / whisper_asr / elevenlabs_tts
    endpoint_path TEXT NOT NULL DEFAULT '',  -- 相对 base_url 的路径,如 /v1/embeddings
    enabled      INTEGER NOT NULL DEFAULT 1,
    metadata     TEXT NOT NULL DEFAULT '{}',
    created_at   DOUBLE PRECISION NOT NULL,
    updated_at   DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (provider_id, capability)
);
```

必要性:同一 provider 的不同能力可能走**不同协议与端点**(OpenAI 的 embeddings 是 `openai_embeddings`;Jina/Cohere 的 rerank 协议不同;Whisper 兼容 ASR 与 ElevenLabs TTS 完全不同),`inference_providers.api_mode` 单值无法表达。provider 是否支持某能力以此表为准,`inference_model_capabilities` 做双向派生校验:provider 有 `(p, x)` 能力行 ⇒ 应至少有 1 个模型具备能力 `x`(seeding 时校验/告警);模型具备能力 `x` ⇒ provider 应存在 `(p, x)` 能力行(seeding 时自动补建)。

**(c) 启用任务绑定,定义 task_key 目录:**

`inference_auxiliary_bindings` 增加受控 task_key 命名空间(文档级约定,无需 DDL):

| task_key | 消费插件 | 说明 |
|---|---|---|
| `rag.embedding` | intellect-rag / lightrag | 向量嵌入(替代插件私有 `llm.embedding_model`) |
| `rag.rerank` | intellect-rag / lightrag | 检索重排(替代 `search.rerank_id`) |
| `rag.vlm_parse` | intellect-rag | 文档版面/图像解析 |
| `agent.summary` | agent | 会话摘要(现 auxiliary) |
| `meet.asr` | google_meet 等 | 会议转写 |
| `tts.default` | media/tts 工具 | 语音合成 |

**统一解析顺序**(任一有值即停):请求显式 model > `tenant_model_config`(per-tenant override,保留现状)> `inference_auxiliary_bindings[task_key]` > provider 能力默认(新表 metadata 或 `inference_providers.metadata.defaults.<capability>_model`)> 全局 chat 兜底(仅 chat 能力)。gateway `llm_api.rs` 的 embedding/rerank 路由按此顺序改造后,注册表即接入运行时——这也是 team Phase 2 的一部分,需与 team 对齐排期。

### 7.3 兼容性

- 新列带默认值、新表 `CREATE IF NOT EXISTS`,存量部署升级无损;联接表需随 migration 跑一次性数据 seed——存量模型行补 `(model_id, 'chat')`、`supports_vision=1` 追加 `'vlm'`(`INSERT ... SELECT ... ON CONFLICT DO NOTHING`,幂等);
- 未 seed 能力表的部署行为与今天完全一致(兜底链末端仍是全局 chat 配置);
- WebUI 只读这些表,不执行 DDL(§4.4 禁令同样适用)。

### 7.4 WebUI 消费点

- Providers 面板:按 `capabilities` 渲染徽标(chat / embedding / rerank…),DB-only provider 依能力分组;
- **RAG 面板直接受益**:`llm.embedding_model`、`search.rerank_id` 等字段从自由文本改为按能力过滤的下拉(数据源:`SELECT m.* FROM inference_models m JOIN inference_model_capabilities c ON c.model_id = m.id WHERE c.capability = 'embedding'`),消除拼写错误类配置故障;多能力模型(如 chat+vlm)可同时出现在多个下拉中,符合实际;
- 模型选择器可扩展能力过滤(chat 默认)。

## 8. 首跑导入(First-Run Import)设计 —— 参考 OAuth 机制

### 8.1 参考机制拆解(代码依据)

**OAuth 内置 provider seeding**(`agent/oauth/builtin_catalog.py`):

1. 代码内置 **catalog 文件** `builtin_providers.json`(含 `catalog_id` + `schema_version`);
2. `seed_builtin_oauth_providers(cursor, force_metadata=False)` **幂等**:新行 `ON CONFLICT (id) DO NOTHING`;已有行**保留用户的 `enabled` / `client_id` / `client_secret_encrypted`**;`force_metadata=True` 时仅刷新内置行的端点/scope/logo 等描述性元数据(仍不碰密钥与 enabled);
3. **catalog marker 文件**记录已 seed 的 catalog_id(`write_catalog_marker`),启动比对跳过;
4. `is_builtin` 标记区分内置/用户行(内置行禁止删除,webui `api/oauth_providers.py:382`);
5. 触发点:onboarding(`intellect_cli/setup.py:364`)、schema 初始化(`intellect_state.py:579`)、CLI 强制刷新(`intellect_cli/main.py:6578`)。

**model-migrate(用户配置迁移)**(`agent/model_registry.py:340-440`):

- **source_checksum 幂等**:计算 config.yaml 内容 checksum,与 `inference_migration_state.key='yaml_to_db_v1'` 记录比对,一致则跳过(`--force` 除外);
- **导入前备份** config.yaml,路径记入 `rollback_snapshot_path`;
- 事务内执行四类迁移(providers / model 配置 / fallback 链 / auxiliary 绑定),支持 dry-run。

**两者合并 = 首跑导入的完整语义:catalog 幂等 seed(系统数据)+ checksum 幂等迁移(用户数据)+ 备份回滚。**

### 8.2 首跑导入流程(WebUI 启动 / onboarding,四步有序)

```
启动 → schema 版本校验(§4.4,只读)
     → Step1 目录 seed(系统数据)
     → Step2 用户配置导入(文件→DB)
     → Step3 密钥导入(.env→provider_api_keys)
     → Step4 标记完成,写 onboarding 状态
```

**Step 1 — 目录 seed(系统数据,对应 OAuth 机制):**
- catalog 来源:team `plugins/model-providers/*` 的 `ProviderProfile`(catalog_id = team 版本号/commit),由 team 侧生成 `builtin_model_providers.json` 随包发布;
- 幂等 upsert `inference_providers` / `inference_provider_aliases` / `inference_provider_env_bindings` / `inference_models`(静态目录部分):新行 `ON CONFLICT DO NOTHING`;已有行保留用户改动(`enabled`、`base_url`、密钥);`force_metadata` 仅在 catalog 版本升级时刷新描述性字段(display_name、模型清单、能力表);
- 若 §7 落地,同步 seed `inference_provider_capabilities`(由 profile 的 api_mode + 模型目录推导);
- 写 catalog marker;`is_builtin` 语义复用(若 `inference_providers` 无此列,进 metadata 或随 §7 migration 补列——见 §10 遗留项)。

**Step 2 — 用户配置导入(对应 model-migrate):**
- 源:config.yaml 的 `model` / `providers` / `custom_providers` / `fallback_providers` / `auxiliary` 段 → `inference_runtime_profile` / `inference_providers`(custom)/ `inference_fallback_chain` / `inference_auxiliary_bindings`;
- 幂等:`inference_migration_state.key='webui_first_run_v1'` + source_checksum;checksum 一致直接跳过;
- 导入前备份 config.yaml(复用 `_backup_config_yaml` 语义),路径记入 `rollback_snapshot_path`;
- **优先复用 team 的 `model_registry` 迁移函数**,WebUI 不重复实现(它也是 `intellect model-migrate` 的同一代码路径)。

**Step 3 — 密钥导入(本方案新增):**
- 源:`~/.intellect/.env` 的 `*_API_KEY`(含 `_PROVIDER_ENV_VAR_ALIASES` 别名)→ 按 `inference_provider_env_bindings`(或硬编码 `_PROVIDER_ENV_VAR` 兜底)映射到 provider → `secret_crypto` 加密 → `provider_api_keys`(`label='default'`,metadata 记 `source='env_import'`);
- FK 依赖:provider 行须已由 Step 1/2 建好;无对应 provider 行的 key 记入 warning 不丢弃;
- 幂等:`ON CONFLICT (provider_id, label)` 语义(依赖 R2 的唯一约束 migration;落地前用"存在即跳过");
- **不删 `.env`**:兼容期内文件仍是运行时的真实来源(§2.4),DB 副本为预填(§6 Step 1);Step 2 切换后 `.env` 降级为导出。

**Step 4 — 标记与重入安全:**
- 每步独立幂等(ON CONFLICT / checksum),任意步骤失败可整体重入;
- 全部完成才写 `inference_migration_state.key='webui_first_run_v1'` 终态与 onboarding 状态;部分失败在面板显示可重试的导入卡片。

### 8.3 冲突语义

- **DB 已有数据优先,文件仅补缺**(与 OAuth seed 的 DO NOTHING 一致)——已在 gateway/team 侧初始化的部署不会被 WebUI 首跑覆盖;
- checksum 变化(用户后来又改了 config.yaml)触发的再导入需显式 force 或用户确认,避免静默覆盖 DB 中的后续编辑;
- webui-only provider(lmstudio、mistralai 等)按 §4.6 的 id 冲突约定插入。

### 8.4 与三阶段计划的关系

- 首跑导入 = §6 Step 0 的真正前置(实现工件 4.3 的 seeding);
- Step 1 双写生效后,后续启动走"checksum 差量导入"(用户改了文件才再迁移);
- Step 2 切换后,首跑导入反向:以 DB 为源导出 `.env`(兼容旧 agent)。

## 9. 关键文件索引

| 侧 | 文件 | 说明 |
|---|---|---|
| webui | `api/providers.py:1831` | `get_providers()` 读路径(三路合并 + slug 归一) |
| webui | `api/providers.py:2180` | `set_provider_key()`(Step 1 双写 / Step 2 DB-primary) |
| webui | `api/providers.py:2670` | `_use_gateway()` 现有 gateway 委托 |
| webui | `api/config.py:925,971,1394` | 硬编码表与 `_PROVIDER_ALIASES` |
| webui | `api/storage_api.py:103-115` | 现有共享 PG 连接(条件:backend=postgresql) |
| webui | `api/oauth_providers.py:382` | 内置 OAuth provider 禁删(is_builtin) |
| webui | `api/provider_store.py` | inference_* DB 访问唯一入口(`get_registry:111`、`seed_catalog:158`、`registry_status:309`、`run_first_run_import:1012`) |
| webui | `api/routes.py:6046,7498` | `GET /api/providers/status`、`POST /api/providers/import`(T4) |
| team | `agent/inference_registry.py` | `inference_*` facade(**已覆盖 keys/env_bindings/能力表**;`list_providers:128`、`seed_providers_if_absent:865`、`provider_registry_mode:1108`、`seed_builtin_catalog_if_absent:1218`) |
| team | `agent/model_registry.py:395` | YAML→DB 迁移(非破坏模式 + checksum 幂等 + 备份),`intellect model-migrate` |
| team | `agent/oauth/builtin_catalog.py:221,306,315` | OAuth 内置 provider 幂等 seed(首跑导入的参考实现) |
| team | `agent/feature_flags.py:39` | `experimental_inference_registry`(无检查点) |
| team | `providers/__init__.py` | model-provider 插件注册表(29 个插件) |
| team | `intellect-storage/migrations/20260615000004_oauth_inference.sql` | `inference_*` 全表 DDL |
| team | `intellect-storage/migrations/20260712000001_provider_api_keys.sql` | `provider_api_keys` 表 DDL(加密密钥存储) |
| team | `intellect-storage/migrations/20260814000002_provider_api_keys_unique.sql` | UNIQUE(provider_id,label) 预去重 + 原子 upsert 前置 |
| team | `intellect-storage/migrations/20260815000001_model_provider_capabilities.sql` | 能力联接表 + pricing_unit(§7.2) |
| team | `intellect-storage/src/secret_crypto.rs` | `enc:v1` AES-256-GCM(Rust) |
| team | `intellect-storage/src/api_keys.rs:40` | `ON CONFLICT (provider_id,label) DO UPDATE` 原子 upsert;`plain:v1:` 降级 |
| team | `intellect-gateway/src/platform/admin_api.rs:230,266` | Admin API set_key(纯写库)/ verify(回写状态) |
| team | `intellect-gateway/src/platform/llm_api.rs:146-293` | /v1/embeddings、/v1/rerank 路由(auxiliary bindings → provider + key) |
| team | `intellect-gateway/src/platform/audio_api.rs` | /v1/audio(meet.asr / tts.default 任务绑定) |
| team | `intellect-gateway/src/media.rs:29-62` | TTS 硬编码(ElevenLabs),注册表外的现状(旧路径保留) |

## 10. 评审记录

**2026-08-14 技术评审(独立评审员,对照双仓库代码逐条核查)— 结论:request-changes(已并入 v2)**

事实核查:9 条声明中 7 条 confirmed,2 条修正——
- 修正 1:`agent.inference_registry` facade **不覆盖 `provider_api_keys`**,"复用 facade 不裸写 SQL"当前不可行 → 新增工件 4.2,R3 升为"中";
- 修正 2:`plain:v1:` 因果写反(加密出错→`plain:v1:`;未配置 key→裸明文无前缀),且 Rust `decrypt_secret` 不能解 `plain:v1:`(team 现存 bug,**建议单独上报**——**2026-08-15 已修复**,team 202b60f,含回归测试 test_plain_prefix_stripped)。

设计缺陷(严重度排序,S1-S3 为高):
- S1:写入 DB 的 key 在 team Phase 2 前无推理消费者,Step 1"观察一致性"无可观察对象;Step 2 切换条件无可探测信号(flag 无检查点)→ Step 1 重定位为"预填",Step 2 增加可探测标志;
- S2:`inference_providers` 在现有部署通常为空,Step 0 收益依赖缺失的 seeding 工件(→4.3,v3 由 §8 实现);合并缺 slug 归一(重复卡)与 DB-only provider 不可配置(→R8);
- S3:见修正 1;
- S4:Python DDL `REAL` vs Rust `DOUBLE PRECISION` 精度陷阱 → 4.4 显式禁止 WebUI 执行 DDL;
- S5:Rust/Python DSN 解析不对称(`PG_DSN`、组件兜底)→ 4.4 启动互验;
- S6:FK 前置、写入约定、唯一约束缺失 → 4.6、R2;
- S7:WebUI 的 verify 探测不回写 DB,状态字段将陈旧 → Step 1 说明;
- S8:运行时不感知 → R9。

**2026-08-14 v3 深化(本次)**:

- §7 多类型 provider:评估结论——现有 schema 只覆盖 chat 类(`api_mode` 实测 5 种值全为 chat 协议;`inference_models` 无类型字段;embedding/rerank 路由在 `tenant_model_config` 与全局兜底,注册表不参与;ASR/TTS 硬编码在注册表外);完善方案——新表 `inference_model_capabilities`(多值能力联接表)+ `pricing_unit` 列、新表 `inference_provider_capabilities`、启用 `inference_auxiliary_bindings` 受控 task_key 目录与统一解析顺序。
- §8 首跑导入:融合 OAuth catalog 幂等 seed(`builtin_catalog.py`)与 model-migrate checksum 幂等迁移(`model_registry.py`)两套现成机制,定义四步流程(目录 seed → 用户配置导入 → 密钥导入 → 标记)与"DB 已有数据优先"冲突语义。

**2026-08-14 v3.1 修正(多值能力)**:

- 核查确认:v3 的 `model_type` 单值列**不满足**"一个模型可具备一到多个能力(chat+vlm、chat+asr+tts 等)"的要求;且现有 schema 的能力哲学本是多值(`supports_*` 正交布尔标志可叠加),单值列属设计退化。代码侧无 `model_type` 任何实现(纯提案),仅文档消费逻辑(§7.4 下拉、§7.2(b) 校验)按单值写,已全部改写;
- 修正:§7.2(a) 改为联接表 `inference_model_capabilities(model_id, capability)`,与 provider 级 `inference_provider_capabilities` 同构;seed 规则——存量行补 `chat`,`supports_vision=1` 追加 `vlm`;§7.4 查询改 JOIN;§7.2(b) 校验改双向(有能行⇒有模型,有模型⇒补能行)。
- **v3.1 遗留待评审项**:
  1. §7.2(b) `inference_provider_capabilities` 与 `inference_model_capabilities` 的双写一致性(seeding 双向校验规则)需 team 评审确认——**2026-08-15 已批准并落地**(team 2e30aef:migration 20260815000001 + Rust/Python 双写,if-absent 单调、撤销显式化);
  2. `inference_providers` 无 `is_builtin` 列,首跑 seed 的"内置行保护"需补列或进 metadata(§8.2 Step 1);
  3. §7 task_key 目录与 gateway `llm_api.rs` 路由改造属 team Phase 2 范畴,需与 team 对齐排期(R10)。

---

## 11. 任务分解与执行计划(2026-08-14 细化;经独立评审 request-changes 后修订为 v2)

### 11.0 执行范围界定

**本轮执行**:§6 Step 0(增强读)+ Step 1(双写预填)及其前置工件——§4.1(Python secret_crypto)、§4.2(facade 扩展)、§4.3/§8(首跑导入)、R2(唯一约束)、§4.6(FK 约定落地)。**§4.4 本轮收窄为**:INTELLECT_SECRET_KEY 检查 + 启动 WARNING + 状态 API 暴露加密状态 + DSN 指纹诊断日志;**onboarding 生成 master key 列为 follow-up**(评审 P8)。

**本轮明确不执行**(阻塞或超出授权):
- §7 多类型 schema migration(v3.1 遗留项 1/2 需 team 评审;属 Step 3);
- Step 2 主写切换(无 team Phase 2 可探测信号,§6);
- Rust `decrypt_secret` 不能解 `plain:v1:` 的 bug(§2.5,已单独上报 team);
- gateway `llm_api.rs` embedding/rerank 路由改造(team Phase 2);
- 存量 `plain:v1:`/裸明文行的重加密(team 数据治理)。

**细化与评审阶段核实的代码事实(影响任务设计)**:

- F1:facade `upsert_provider` 是 `ON CONFLICT (id) DO UPDATE` **全列覆盖(含 enabled/base_url**,inference_registry.py:135-145);`seed_builtin_providers`(:297)基于它。∴ seeding 必须用新的 if-absent 方法,不能复用现有 seed 函数(评审 confirmed)。
- F2:team venv 有 `cryptography 46.0.7`,但 pyproject **未声明直接依赖**(仅传递依赖)——A1 须补显式声明(评审 P6)。
- F3:`ensure_inference_schema`(REAL 列 DDL 陷阱,§4.4)全仓库无调用方;webui `_ensure_pg_schema_once` 调的 `init_postgresql_schema` docstring 明确不建表,ddl_postgresql.py 无 inference_* 表。禁令落地形式:WebUI 新代码不得调 ensure;导入前做 **schema 存在性只读校验**(表不存在 → 跳过 + 日志)。
- F4:facade 的 `db` 参数可直接用 `agent.membership.MembershipStore`(具备 `._conn`/`._execute_write`,membership.py:742-768);**非单例,每次构造新建连接池**——webui `api/members.py:247-250` 已有连接池耗尽教训,`get_registry()` 必须进程级缓存(仿 api/members.py:241-279,评审 P9)。另:构造 SessionDB 在 migration 未应用时抛 RuntimeError(intellect_state.py:698-703),B2 catch 后返回 None 的降级与之兼容。
- F5:`inference_provider_env_bindings` 无 UNIQUE(provider_id,env_var)——check-then-insert(B5 文件锁兜底竞态)。
- F6:`migrate_yaml_to_db(home, *, dry_run=False, force=False)`(model_registry.py:323),state key `'yaml_to_db_v1'`,内部自建 MembershipStore,含备份。**但评审 P1/P2 发现其直接复用有破坏性,见 A4/B3 修订**。
- F7(评审 P1):`migrate_yaml_to_db` 成功后 `_clear_migrated_yaml_sections`(:295-315,:442-446)**物理删除 config.yaml 的 model/providers/custom_providers/fallback_providers/fallback_model/auxiliary 六段**;`_migrate_providers` 对已有行 UPDATE 且 **api_mode 硬编码 'chat_completions'**(:102-109);`_migrate_fallback_chain` 先全表 DELETE(:232)。team Phase 2 未落地前运行时仍读 config.yaml——直接调用会改变 agent 运行行为并违反 §8.3。
- F8(评审 P2):B3 必经路径两个 team 现存 bug:custom_providers INSERT 引用不存在的 `source` 列(:144-150);`_upsert_model` INSERT 漏 NOT NULL 的 `updated_at`(:183-189)。
- F9(评审 P3):双内置源冲突——插件 Profile 实测 **36 个**(29 目录,minimax/volcengine 等多 Profile 插件)vs `intellect_cli.auth.PROVIDER_REGISTRY` 41 项(含 spotify 等非 LLM),同 id 取值不同。决议:**B1 catalog 是内置 provider 唯一 seed 源**;A4 非破坏模式只迁用户段、不 UPDATE 已有 provider 行。
- F10(评审):B1 生成器必须钉死 INTELLECT_HOME 到干净目录(用户插件会覆盖内置 Profile,providers/__init__.py:163-171);ProviderProfile **无 `default_model`/`priority` 字段**——派生规则:default_model = fallback_models[0] or '',priority = 0;`inference_models.id` 命名空间沿用 model_registry 的 `f"{provider_id}:{model}"`(:156);`custom` 插件(用户自定义占位)**不入册**。

### 11.1 WBS(依赖序,v2)

| # | 任务 | 仓库 | 依赖 | 验收 |
|---|------|------|------|------|
| A1 | Python `secret_crypto` 移植 + pyproject 声明 cryptography | team | — | 双向固定向量 + 三态 key 解码测试通过 |
| A2 | R2 migration:`UNIQUE(provider_id,label)`(预去重) | team(storage) | — | SQL 审查通过 |
| A3 | facade 扩展(keys/env_bindings/seed-if-absent) | team | A1、A2 | minimal-fake 单测通过 |
| A4 | model_registry 非破坏模式 + P2 两个 SQL bug 修复 | team | A3 | 非破坏模式 + bug 回归测试通过 |
| B1 | model-provider catalog 生成器 + JSON | team | — | 29 目录全发现、36 Profile 断言;INTELLECT_HOME 钉死 |
| B2 | webui `api/provider_store.py`(DB 唯一入口,进程级缓存)+ 目录 seed | webui | A3、B1 | seed 幂等/保留用户改动测试通过 |
| B3 | 用户配置导入(A4 非破坏模式) | webui | A4、B2 | 不删 config.yaml 段 + checksum 幂等测试通过 |
| B4 | 密钥导入(.env→provider_api_keys,含 webui-only 建行) | webui | A1、A3、B2 | 存在即跳过/无行则建/告警测试通过 |
| B5 | 首跑编排 + §4.4 收窄项(key WARNING/DSN 指纹/状态 API) | webui | B2-B4 | 启动集成测试通过 |
| C1 | Step 0:`get_providers()` 三路合并(slug 归一) | webui | B5 | 归一/DB-only/降级测试通过 |
| C2 | Step 1:`set_provider_key()` 双写(slug 归一建行) | webui | A1、A3、B5 | 双写/失败降级测试通过 |
| C3 | webui 测试套件 + 现有 providers 测试全量回归 | webui | B2-C2 | 全绿 |

### 11.2 任务卡(v2)

**A1 — Python 版 `secret_crypto`(team,`intellect_cli/secret_crypto.py`,新增 ~90 行)**
- 复刻 Rust 语义(§2.5):`enc:v1:{base64url-nopad(nonce‖ct‖tag16)}`、12B nonce(`os.urandom`)、AES-256-GCM(`cryptography.hazmat.primitives.ciphers.aead.AESGCM`,tag 16B appended,AAD=None —— 评审实测与 Rust `aes-gcm` crate 二进制兼容)、key 三态解码(URL_SAFE_NO_PAD→STANDARD_NO_PAD→STANDARD,恰好 32B;**忠实复刻 NO_PAD 语义:含 `=` 的输入在前两态须判负**,Python base64 需自行处理)、已加密输入幂等、master key 未配置→裸明文返回;
- **有意分叉**:`plain:v1:` 输入剥前缀返回(注释标注"与 Rust 当前行为分叉,待 team 修复 decrypt_secret 后对齐");
- pyproject.toml 补 `cryptography` 显式依赖(P6);
- 测试 `tests/intellect_cli/test_secret_crypto.py`:已知答案向量(Rust 测试常量 `TEST_KEY_B64`(secret_crypto.rs:197)+ 执行时用 Rust 侧生成/验证一组固定 (nonce, pt, ct);cargo 不可用则 Python 生成常量 + 格式论证,并在 Rust 侧补一个对应 decrypt 断言测试待跑)、key 三态(含 padded 拒绝)、坏 key 长度、`plain:v1:`、裸明文、未配置 key、round-trip。

**A2 — R2 migration(team,`intellect-storage/migrations/20260814000001_provider_api_keys_unique.sql`)**
- 预去重:同 (provider_id,label) 保留 `updated_at` 最大者,并列取 id 大者;再 `ADD CONSTRAINT provider_api_keys_provider_label_key UNIQUE (provider_id, label)`;
- Rust `api_keys.rs::set_key` 改 `ON CONFLICT (provider_id,label) DO UPDATE`:跑 `cargo check -p intellect-storage` 验证;编译不可用则记 follow-up 不阻塞(facade ON CONFLICT 在约束落地后安全)。

**A3 — facade 扩展(team,`agent/inference_registry.py`)**
- 新增(写入约定对齐 api_keys.rs:f64 epoch 秒、uuid4 id、priority=100、last_status='unknown';与 Rust API 按 key id 不同,本组按 (provider_id,label),docstring 注明):
  - `list_keys(provider_id=None)`(**不含密文**)、`has_key(provider_id, label='default')`;
  - `upsert_key(provider_id, api_key, label='default')`——**内部调 A1 加密**,`ON CONFLICT (provider_id,label) DO UPDATE api_key_encrypted, updated_at`(依赖 A2);
  - `insert_key_if_absent(provider_id, api_key, label='default', source='')`——`ON CONFLICT DO NOTHING`,返回是否插入(首跑导入专用,§8.3);metadata 无列,source 不入库(表无 metadata 列,以评审核实为准——若有列则写);
  - `delete_key(provider_id, label)`、`update_verify_status(provider_id, label, status, error='')`;
  - `list_env_bindings(provider_id=None)` / `add_env_binding_if_absent(provider_id, env_var, kind='api_key')`(F5 check-then-insert);
  - `ensure_provider_if_absent(provider_id, **fields)`——单行 if-absent 建行(§4.6 FK 前置、C2/B4 复用);
  - `seed_providers_if_absent(providers, force_metadata=False) -> stats` **(F1)**:`inference_providers`/`inference_models`(先 provider 后 model,FK)/`aliases` 全 DO NOTHING;`force_metadata=True` 时已有行仅刷 display_name/metadata/模型清单,**绝不碰 enabled/base_url/default_model**。
- 测试 `tests/agent/test_inference_registry_keys.py`:**新建 minimal fake**(只有 `_conn`/`_execute_write` 两件套的内存实现,按 SQL 语义模拟;P5——仓库无现成 facade 测试,真实 PG fixture 模式过重,单测用 fake;PG 集成留给 team 既有 pg_backend fixture 模式后续补)。

**A4 — model_registry 非破坏模式 + P2 bug 修复(team,`agent/model_registry.py`)**
- bug 修复(回归测试必须复现后再修):
  1. custom_providers INSERT 去掉不存在的 `source` 列(:144-150);
  2. `_upsert_model` INSERT 补 `updated_at`(:183-189);
- `migrate_yaml_to_db(..., destructive: bool = True)` 新增参数(webui 调 `destructive=False`):
  - 跳过 `_clear_migrated_yaml_sections`(F7);
  - `_migrate_providers`:已有行**不 UPDATE**(if-absent),且只处理用户段来源(custom_providers/providers),不经 PROVIDER_REGISTRY 覆盖 catalog 已 seed 的行(F9);
  - `_migrate_fallback_chain`:表非空则整体跳过 + warning(不 DELETE);
  - `_migrate_model_config`/`_migrate_auxiliary_bindings`:ON CONFLICT DO UPDATE 保留(这两表无 catalog 源,首次导入语义等价;checksum 幂等防重复)。
- 测试 `tests/agent/test_model_registry_nondestructive.py`:六个段不被删除、已有 provider 行不被覆盖、两个 bug 修复、checksum 幂等。

**B1 — catalog 生成(team,`scripts/generate_model_provider_catalog.py` + `agent/data/builtin_model_providers.json`)**
- 钉死 `INTELLECT_HOME` 到临时空目录后 `providers.list_providers()`(F10);断言 29 个插件目录全部发现、Profile 数 ≥29(当前 36);
- 导出:`id/display_name/api_mode/auth_type/base_url/aliases/env_vars/signup_url`,`default_model=fallback_models[0] or ''`,`priority=0`,`models[]` 由 fallback_models 展开为 `{id: f"{pid}:{model}", model, display_name: model}`(F10 命名空间);`custom` 插件跳过(F10);
- 文件头:`catalog_id`(team 包版本)、`schema_version:1`;生成器可重复跑(diff 即审查)。

**B2 — webui `api/provider_store.py`(新模块)+ 目录 seed(§8 Step 1)**
- **WebUI 侧全部 inference_* DB 访问唯一入口**;`get_registry()`:**进程级缓存**(仿 api/members.py:241-279,config 指纹失效;P9),构造 MembershipStore → InferenceRegistry;backend≠postgresql / ImportError / RuntimeError(migration 未应用,F4)/ 表不存在(F3 `_inference_tables_exist` 只读校验)→ None;
- `seed_catalog(registry)`:读 team 包 JSON → `seed_providers_if_absent(force_metadata=marker 不一致)`(P9)→ env_bindings(F5)→ 写 marker `STATE_DIR/.provider_catalog_marker`(catalog_id 一致且无 force 则跳过);
- `is_builtin`:写进 provider metadata(`{"is_builtin": true, "source": "catalog"}`,v3.1 遗留 2 决议,不补列)。

**B3 — 用户配置导入(webui,§8 Step 2,v2 修订)**
- 调 A4 `migrate_yaml_to_db(home, destructive=False)`;**前置**:确保 `INTELLECT_HOME`/override 与传入 `home` 一致(参照 api/storage_bridge.py 的 override 机制);**结果判定**:检查 `result.ok`/`result.errors` 而非仅 catch 异常(P1);
- 验收含"config.yaml 六段原样保留"断言。

**B4 — 密钥导入(webui,§8 Step 3,v2 修订)**
- 源:`~/.intellect/.env` ∪ 进程 env 的 `*_API_KEY`(含 `_PROVIDER_ENV_VAR_ALIASES`);
- 映射:`facade.list_env_bindings()` → 兜底 `_PROVIDER_ENV_VAR`;slug 一律先 `_resolve_provider_alias` 归一(P4);
- provider 行缺失:`ensure_provider_if_absent`(display_name 取 `_PROVIDER_DISPLAY`,metadata `{"source":"webui_import"}`)后导入(P4 修订——openai/mistralai 等 webui-only key 不再只 warning);建行失败才 warning 计数;
- 写入:`insert_key_if_absent`(DB 优先);不删 .env。

**B5 — 首跑编排 + §4.4 收窄项(webui,`server.py`)**
- 触发:`_ensure_pg_schema_once` 之后(**不依赖其返回值**——失败也返 True,server.py:594;以 B2 表存在性校验为实际闸门,P8);文件锁 `.provider_import.lock`;串行 B2→B3→B4;
- 失败写 `.provider_import_failed` marker + 启动 WARNING;成功写 `inference_migration_state['webui_provider_import_v1']`(catalog 版本摘要,编排态);
- §4.4 收窄:`INTELLECT_SECRET_KEY` 未配置 → 启动 WARNING + 状态 API `encryption: "plaintext"|"aes-256-gcm"|"unavailable"`;DSN 指纹 `SELECT count(*), max(updated_at) FROM inference_providers` 写诊断日志;onboarding 生成 key 列 follow-up;
- 降级路径:任何一步不可用 → 跳过且不改变现有行为。

**C1 — Step 0 三路合并(webui,`api/providers.py::get_providers`)**
- DB 源:`get_registry()` 非 None 时 `list_providers(enabled_only=False)` + `has_key()`;**所有来源 id 先经 `_resolve_provider_alias` 归一**再并入 known_ids(消除 google/gemini 重复卡;P4);
- DB-only provider:`configurable=false`(R8),`key_source: "db"`;display_name 优先级:硬编码 `_PROVIDER_DISPLAY` > DB;
- 无 DB → 与现状逐字节一致(快照测试)。

**C2 — Step 1 双写(webui,`api/providers.py::set_provider_key`)**
- .env 写成功后:registry 可用则 **`_resolve_provider_alias` 归一**(P4——:2079 仅 lower,不归一会把重复固化进 DB)→ `ensure_provider_if_absent` → `upsert_key(label='default')`;
- DB 写失败不阻断,返回体加 `db_synced: false` + warning;删除 key(api_key=None)同步 `delete_key`;
- 面板不展示任何"已生效"误导(仅状态字段)。

**C3 — webui 测试(`tests/test_provider_store.py`、`tests/test_providers_db_merge.py`)+ 回归**
- MagicMock/fake registry 注入;覆盖:seed 幂等与保留 enabled、marker 不一致触发 force_metadata、key 导入跳过已有/建行、合并归一(google/gemini 单卡)、DB-only configurable=false、双写失败降级、无 PG 降级逐字节一致、secret key 未配置告警;
- `pytest tests/test_provider*.py tests/test_providers*.py` 全量 + 既有套件回归。

### 11.3 评审记录(任务分解)

**2026-08-14 独立评审(对照双仓库代码逐条核查)— 结论:request-changes → 已并入 v2**

事实核查:F1-F6 全部 confirmed(含评审员实测:36 Profile、AESGCM 与 Rust 二进制兼容 round-trip 通过、MembershipStore 接口匹配、ensure 零调用方);A3 卡一处 refuted(仓库无 facade 测试可参照,P5)。

问题清单(严重度排序)与处置:
- P1(高)`migrate_yaml_to_db` 直接调用会删 config.yaml 六段 + 覆盖语义违反 §8.3(F7)→ **A4 非破坏模式**,B3 改调 `destructive=False` + result.ok 判定 + INTELLECT_HOME 对齐前置;
- P2(高)B3 路径两个 team SQL bug(F8:`source` 列不存在、`updated_at` 漏列)→ **A4 显式修复 + 回归测试**;
- P3(中)双内置源冲突(F9:36 Profile vs PROVIDER_REGISTRY 41 项)→ 决议 B1 catalog 为唯一内置 seed 源,A4 非破坏模式不 UPDATE 已有 provider 行;
- P4(中)C2/B4 slug 未归一会把重复 provider 固化进 DB;B4 对 webui-only provider 只 warning 不入库 → 两卡统一先 `_resolve_provider_alias` 再 `ensure_provider_if_absent`;
- P5(中)A3 测试卡引用不存在的 facade 测试 → 改 minimal fake;WBS 补 A3←A1 依赖边与 C3 行;
- P6(中)cryptography 仅传递依赖 → A1 补 pyproject 显式声明;
- P7(低)B1 验收口径(36 Profile)、INTELLECT_HOME 钉死、default_model/priority 派生、model id 命名空间、custom 不入册 → 已写入 B1/F10;
- P8(低)B5 触发语义(`_ensure_pg_schema_once` 失败也返 True)→ 改以 B2 表存在性校验为闸门;§4.4 收窄,onboarding key 生成列 follow-up;
- P9(低)`get_registry()` 进程级缓存(连接池耗尽教训)+ marker 不一致 → force_metadata 重 seed → 已写入 B2。

**2026-08-15 执行记录(Step 0/1 已落地)**:

- A1 `intellect_cli/secret_crypto.py`:Rust bit-compatible port;双向固定向量契约测试(Python 固定 nonce 向量嵌入 Rust `test_cross_language_python_generated_vector`,真实 Rust 随机 nonce 输出嵌入 Python 测试);`plain:v1:` 剥前缀分叉已注释标注;pyproject 补 `cryptography==46.0.7` 显式声明 + uv.lock 重生成。18 测试通过。
- A2 `20260814000001_provider_api_keys_unique.sql`(预去重 + UNIQUE 索引);`api_keys.rs::set_key` 改原子 `ON CONFLICT ... RETURNING id`(保持新鲜行语义:id/created_at 稳定,verify 状态重置)。`cargo check`/`cargo test -p intellect-storage`(86 通过)/`cargo check -p intellect-gateway` 全绿。
- A3 facade 扩展:`list_keys/has_key/upsert_key(内部加密)/insert_key_if_absent/delete_key/update_verify_status/list_env_bindings/add_env_binding_if_absent/ensure_provider_if_absent/seed_providers_if_absent`;测试用 SQLite shim(%s→? 翻译,真实 SQL 引擎验证 ON CONFLICT 语义,非字符串匹配)。12 测试通过。
- A4 `migrate_yaml_to_db(..., destructive=?)`:非破坏模式跳过清段/PROVIDER_REGISTRY pass/provider+model UPDATE/fallback DELETE;顺带修复 P2 两个 SQL bug(不存在的 `source` 列、`_upsert_model` 漏 `updated_at`)。9 测试通过(含 e2e:六段保留、checksum 幂等、破坏性模式行为不变)。
- B1 `scripts/generate_model_provider_catalog.py` → `agent/catalog/builtin_model_providers.json`(catalog_id=0.6.9,35 providers/36 models,custom 排除);`load_builtin_model_catalog()` 加载器入 facade;pyproject package-data 补 `catalog/**/*`。3 测试通过。
- B2-B5 `api/provider_store.py`(webui 唯一 DB 入口):进程级缓存(60s 不可达重试)、只读表存在性闸门(零 DDL)、`seed_catalog`(marker/force_metadata/is_builtin 进 metadata)、`import_user_config`(destructive=False + INTELLECT_HOME 对齐 + result.ok 判定)、`import_env_keys`(绑定优先/硬编码兜底/别名归一/webui-only 建行/DB 优先)、`run_first_run_import`(文件锁/失败 marker/`webui_provider_import_v1` 编排态)、`startup_warnings`(§4.4 收窄:明文 WARNING + 加密状态 + DSN 指纹日志);server.py 启动挂载(不依赖 `_ensure_pg_schema_once` 返回值)。19 测试通过。
- C1 `get_providers()`:三路合并 + **硬编码表自身 slug 去重**(google+gemini 双卡为预存在缺陷,执行中发现并一并归一——保留硬编码覆盖最富的 id);DB-only 只读卡(configurable=false、`db_only` 标记、team 禁用行隐藏);DB key 增强 has_key。C2 `set_provider_key()` 双写:别名归一建行 + upsert/delete 同步,DB 失败 `db_synced=false` 不阻断。9 测试通过。
- 回归:webui providers 相关 13 个测试文件逐一 stash 对照——8 个失败全部预存在;team 侧被触模块无既有测试引用;全量套件失败集与基线逐项 diff 见会话记录。
- 遗留 follow-up:onboarding 生成 INTELLECT_SECRET_KEY(§4.4 完整版);R2 的 Rust 侧已改但部署侧需跑 migration 才生效(B2 的表存在性闸门天然等待);~~Step 2 可探测信号未定~~(2026-08-15 契约已定,见 §6 Step 2:`runtime_resolution_ready()` + webui `phase2_signal()`)。
- 2026-08-15 追加(S7 verify 回写 + Step 2 闸门):① `api/provider_store.py::probe_and_update_verify_status()`——`set_provider_key` 双写成功后后台 daemon 线程复用 `probe_provider_endpoint`(onboarding)探测 `<base_url>/models`,按 gateway verify 词表回写 `ok|auth_error|unknown`(base_url 解析:param → `_PROVIDER_BASE_URL_ENV_VAR` env → config.yaml `providers.<id>.base_url`;无 base_url 则跳过、状态保持 unknown——§6 明确允许);保存绝不阻塞、探测异常降级 unknown、写回失败仅告警。② `api/provider_store.py::phase2_signal()` + `registry_status()["phase2"]`(见 §6 Step 2 契约)。测试:store 套件 31(新增 8 条 verify + 6 条 phase2)、merge 套件 11 全绿。

**2026-08-15 team 侧执行追加记录(上表"明确不执行"项的 team 部分落地)**:

- Rust `decrypt_secret` plain:v1: bug 修复(team 202b60f):剥前缀 + PLAIN_PREFIX 导出常量,api_keys.rs 引用;Python 移植版分叉注释更新为已对齐;cargo test 87 通过(新增 test_plain_prefix_stripped)。
- §7 多类型 schema 落地(team 2e30aef):migration 20260815000001(两表 + pricing_unit 列 + 幂等存量 seed);真实 PG 16 一次性库验证全链迁移与 seed 语义;Rust InferenceStore 能力 API + upsert_model 双写、InferenceModel 补 pricing_unit;facade 能力方法组 + seed 双写;model_registry._upsert_model 双写;webui 表存在性闸门扩展为三表(未迁移部署整体降级文件模式,"闸门天然等待");新增 8 条 shim 测试 + 4 条真实 PG 集成测试。
- 存量明文重加密治理工具交付(team 41d96a0):scripts/reencrypt_secrets.py,dry-run 默认/--apply 写入/无 key abort(exit 2)/单行失败整体回滚/密钥永不打印;真实 PG e2e 验证(dry-run→apply→幂等→解密还原)。
- facade PG 集成测试补齐(team 25fe74f):一次性库 + 全链迁移;conftest DSN 支持 INTELLECT_TEST_PG_DSN 覆盖,run_tests.sh env -i 白名单放行。
> ⚠️ **历史状态提示**:以下"仍未做"条目属于 2026-08-15 时点判断,已于 2026-08-16 全部落地(team Phase 2、Step 2 主写切换、webui 能力消费、部署工具),现状以 §12 为准。
- 仍未做(维持原决议):team Phase 2 本体(运行时 DB-first / gateway embedding/rerank 路由改造 / task_key 目录启用,需对齐排期 R10);Step 2 主写切换(等 Phase 2 可探测信号);~~Step 3 webui 能力徽标/过滤与 RAG 面板下拉(§7.4,schema 已就绪)~~(2026-08-15 已落地,见下);部署侧跑迁移与重加密工具(运维项)。

**2026-08-15 执行追加记录(Step 3 落地 + team 侧两项)**:

- Step 3 webui 能力消费(§7.4):`api/provider_store.py` 新增 `provider_capabilities()`(单查询、enabled-only 分组排序)与 `capability_field_suggestions()`(embedding/rerank 两字段、**裸模型名为 value**——当前 RAG 运行时按裸名解析,registry id 为 provider:model 命名空间、按 provider 去重);`api/providers.py` provider 卡片增 `capabilities` 键(硬编码卡走别名归一查 canonical id,db_only 卡直查;**无 registry 时键整体缺省**,降级路径字节级不变);`api/routes.py::_handle_rag_provider_get` 对命中 schema key 注入 `suggestions`,best-effort。前端:`rag-settings.js` datalist 组合框(自由输入保持合法)、`panels.js` 卡片能力徽标、`style.css` `.provider-card-cap`(含 dark)。测试:store 侧 4 条、merge 侧 2 条、routes 注入 2 条(含失败不动 schema);providers/RAG 套件 34+35 全绿。
- team 侧:catalog 视觉能力富化(team a1ade5a,`_VISION_MODEL_RE` 保守启发式,6/36 模型标 supports_vision,seed 时落 vlm 能力行);migration 嵌入陈旧绊线(team 7950b1c,build.rs 逐文件 rerun-if-changed + cargo:warning + `test_migration_embedding_guard.py` 一次性库运行时校验 max(_sqlx_migrations.version)==磁盘 max——已负向验证陈旧时大声失败)。
- 遗留 follow-up 更新:~~onboarding 生成 INTELLECT_SECRET_KEY(§4.4 完整版)~~(2026-08-15 已落地,见下);其余维持上表。

**2026-08-15 执行追加记录(§4.4 完整版:onboarding master key 生成)**:

- `api/onboarding.py` 新增 `ensure_master_key()`:解析序 env → .env → 生成(`secrets.token_bytes(32)` + URL_SAFE_NO_PAD,即 Rust/Python 解码序第一顺位);**已有 key 永不覆盖**(轮换会使全部 enc:v1: 行失读),operator 设置的无效 key 只报告不替换;生成后写 .env 并同步 `os.environ`(本进程立即生效,同 provider key 的 belt-and-braces 模式);key 材料绝不入日志/返回值。挂载点:`init_onboarding_pg_database` 成功路径(响应带 `secret_key` 段,best-effort 不拖垮 DB 步骤)+ `apply_onboarding_setup`(覆盖 dbUseExisting 跳过 init 的路径,仅 PG 配置时)。
- `_get_database_status` 增 `secret_key_status`(env-only 读取,与进程内写者实际所见一致);前端 database 步骤 notice:invalid → 警告(可行动态),unset + 连接可用 → 提示 init 将自动生成;i18n 中英键各 2 条。
- 测试:tests/test_onboarding_master_key.py 11 条——生成格式、三类已存在语义、写盘失败不抛、team 模块缺失降级,及与**真实** intellect_cli.secret_crypto 的契约测试(生成的 key 过真实 get_master_key 32 字节校验)。回归:8 个 onboarding/provider 套件 150 通过,3 个失败经 stash 基线对照为预存在 e2e 项。
- 2026-08-15 追加(code review 硬化 3 项):① `ensure_master_key` 写失败时 `os.environ.pop` 清理幽灵 key——`_write_env_file` 在原子落盘**前**激活 env,失败后若残留,本进程会用重启即失的 key 加密 DB 行(重启后不可读,劣于无 key 的明文回退),新增回归测试(真实 `_write_env_file` 于 `os.replace` 处失败);② `apply_onboarding_setup` 生成 key 后失效 DB status 缓存(避免接口立即返回陈旧 `secret_key_status: "unset"`);③ zh i18n 标点半角 `;` → `；`。另:`tests/conftest.py` `_free_test_port` 由 `fuser -k` 改纯 Python /proc 端口回收(WSL2 上 fuser /proc 扫描可进入不可中断 D 态,`subprocess.run(timeout=5)` 无法回收该子进程,整个测试会话永久挂起——本环境实际复现并以此修复)。


**2026-08-15 执行追加记录(S7/Step 2 二次评审硬化,11 条发现全修)**:

- ① **探测外泄向量(高危)**:`_provider_base_url`(env/config.yaml 解析)整体删除——任意已认证用户可经 `set_provider_key {base_url}` 无校验持久化 URL,后续真实 key 保存会被解析到该 URL 并外泄。**探测仅限同请求显式 base_url**(`start_key_verify`),无显式 URL 则跳过、状态保持 unknown;`_provider_base_url` 相关解析缺口/类型强转问题(发现 4/8)随之消失。
- ② **verify 写回守卫**:per-provider 单调代数计数(保存时 bump,写回前校验,陈旧代数跳过)——慢探测不再覆盖新 key 的状态;`BoundedSemaphore(8)` 限制并发探测线程(满则跳过、状态 honest unknown)。
- ③ **状态映射收紧**:`ok` 需 2xx **且** 解析出模型目录(2xx 本身在 Ollama/LM Studio 等不鉴权端点无意义);`auth_error` 仅 401/403;404/405/429/5xx/网络错误一律 `unknown`(端点问题≠坏 key,避免误轮换)。
- ④ **env 幽灵回滚归位**:`_write_env_file` 失败路径回滚本次激活的 env 变量(值相等守卫,`_ENV_LOCK` 内);`ensure_master_key` 的锁外无条件 pop 移除(并发失败写者不再可能擦掉并发成功写者刚持久化的 key → 消除静默明文降级竞争)。
- ⑤ **conftest 端口回收加固**:外层 `/proc` 扫描加 OSError 防护(不可读不再拖垮整个会话)、`os.getpid()` 排除。
- ⑥ **registry_status 单次注册表 + 消费端**:`phase2_signal(registry)` 接受已取 registry;`startup_warnings` 启动日志消费 gate 状态(detected/unavailable/not_detected + mode)——探测损坏不再无声。
- ⑦ **phase2_signal 契约修订**:检测 team 实际信号行 `provider_runtime_db_first_v1`(见 §6 Step 2),`registry_status` 增 `provider_registry_mode`。
- 测试:store 41(新增 404/5xx/无 models/代数/信号灯/semaphore 边界 6 类)、merge 11 全绿;文档 §6 契约同步修订。

---

## 12. 执行记录补充(2026-08-16 双仓库复核)

### 12.1 代码状态:Step 2 主写切换与 team Phase 2 已落地

- webui `a6272f4`:`set_provider_key` 在 `db_primary_active()` 为真时改为 **DB 先写、`.env` 兼容导出**;新增 `export_env_from_db()`(DB→.env 反向导出 + 吊销传播)与 `sync_auxiliary_bindings()`(RAG embedding/rerank 字段镜像到 `rag.embedding`/`rag.rerank` 任务绑定)。
- team `760dce8`(Phase 2 运行时 DB-first)+ `da465e1`(迁移收尾 B/C/D/E/F + 评审修复):`INTELLECT_PROVIDER_REGISTRY_MODE=legacy|hybrid|db`、`seed_builtin_catalog_if_absent()`、`provider_runtime_db_first_v1` 信号行、Python/Rust 双端运行时从 `provider_api_keys` 解析凭据;gateway `llm_api.rs` 与新增 `audio_api.rs` 消费 `inference_auxiliary_bindings`。
- 由此,**§6 Step 2 的"主写切换"与 §11.3 中"team Phase 2 未做"的表述均已过时**,以本节为准。

### 12.2 第二轮复核发现(对应验证报告与完善计划)

- **catalog marker 路径不一致**:webui 原写 `STATE_DIR/.provider_catalog_marker`(默认 `<intellect_home>/webui/`),team 写 `<intellect_home>/.provider_catalog_marker`。已统一为 team 路径(webui `provider_store._marker_path` 改用 base `get_intellect_home()`),旧路径保留回退读取。
- **首跑编排部分失败仍写完成态**:`run_first_run_import` 现要求 `seed/user/keys` 全部成功才写 `webui_provider_import_v1`(§8.2 Step 4 语义收紧)。
- **onboarding 写库闭环**:`apply_onboarding_setup` 成功后调用 `_import_onboarding_provider_to_db()`,PG 模式下当前进程即导入 Provider/Key,消除 `db` 模式"完成即不可聊"窗口。
- **状态可观测**:新增 `GET /api/providers/status`(registry_status 含 `import` 段)与 `POST /api/providers/import`(幂等重试);Providers 面板失败导入显示告警 + 重试按钮。
- 验证报告:`intellect-team/docs/2026-08-16-webui-llm-provider-db-backend-verification.md`;完善计划:`intellect-team/docs/2026-08-16-webui-llm-provider-db-backend-完善计划.md`。

### 12.3 完善计划 T1-T9 实施与代码评审(2026-08-16)

- T1 首跑编排终态收紧:`run_first_run_import` 要求 seed/user/keys 全部成功才写 `webui_provider_import_v1`;部分失败写 `.provider_import_failed`。评审加固:非列表 errors 防护。
- T2 marker 统一:`provider_store._marker_path` 改用 base `get_intellect_home()/.provider_catalog_marker`,旧 `STATE_DIR` marker 仅回退读取;team docstring 同步修正。
- T3 onboarding 写库:`apply_onboarding_setup` 成功后调用 `_import_onboarding_provider_to_db()`(PG 模式才执行,失败仅告警)。
- T4 状态路由:`GET /api/providers/status`(registry_status 增 `import` 段)与 `POST /api/providers/import`(幂等重试)。
- T5 重试 UI:Providers 面板失败告警 + 重试按钮;评审加固:401 重定向导致的 `undefined` 不再误判成功,成功后刷新状态条。
- T6 计划文档同步:本文件升级至 v3.3(§12 系列)。
- T7 部署 runbook:`intellect-team/docs/provider-db-deployment-runbook.md`(模式矩阵、迁移、重加密、db 模式检查清单、回滚)。
- T8 聊天下拉 DB-only:`/api/models` 合并 enabled + `has_key` 的 DB-only Provider,选项 `@provider:model`,尊重 `providers.only_configured`;评审附带修复面板过滤条件(`p.db_only` 可见)。
- T9 状态徽标:面板渲染加密/Phase 2/DB 主写/导入状态条(与 T5 共用端点)。
- 代码评审(第三轮)发现并修复:非列表 errors、401 误判、状态条陈旧、DB-only 卡不可见;观察项:import 端点任意已认证成员可触发(幂等)、status 错误文本截断 500 字符。

### 12.4 跨仓库文档一致性说明(2026-08-16 技术评审)

- **本文件**为 webui 侧计划基线,历史执行记录(§10/§11)保留原貌,过时条目均加"历史状态提示";现状以 §12 为准。
- **intellect-team 侧配套文档**(验证报告、完善计划、执行记录、部署 runbook)与本节同步:验证报告 §2.3/§7 已标注 T1-T7 实施状态,§4.2/§5.2/§6.2 已按 T3/T8 更新;完善计划验收清单已全部勾选;执行记录含各轮评审。
- **既有 team 文档**(`docs/plans/2026-06-02-provider-registry-db-unification-design.md`、`docs/plans/2026-06-02-model-registry-agent-implementation.md`)为 2026-06 历史规划,其未勾选条目不代表现状;已在文档头部加状态指引,指向本节与 team 侧配套文档。
- **`docs/db-management-mode-migration.md`** 的 migration 清单补充 20260814-20260815 条目,总数仍为 27。
- 一致性命中项:marker 路径(§12.2/§12.3 与 provider_store 实现一致)、首跑终态语义(§8.2 Step 4 与 run_first_run_import 一致)、onboarding 写库(§8/§12.3 与 onboarding.py 一致)、状态端点(§12.3 与 routes.py 一致)。
