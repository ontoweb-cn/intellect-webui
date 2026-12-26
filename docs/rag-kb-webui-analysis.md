# WEBUI 下 RAG 知识库管理功能分析

> 分析日期：2026-08-04
> 修订日期：2026-08-07（rev7，Phase 4d：WebUI KB 管理前端 + 网关代理落地）
> 分析对象：`intellect-webui` 仓库（main 分支，HEAD `b0bd22f`）
> 分析范围：WEBUI 前端面板、`api/routes.py` 后端 API、`intellect-team` 包（源码在 **`intellect-team` 仓库** `plugins/rag/`，本仓库通过 pip 依赖该包）中的 RAG provider 插件、Agent 运行期集成。

> **修订记录**
> - rev8（2026-12-27）：统一 KB 入口改造（intellect-team v3 方案 W1–W4/C3/F1）：① `api/kb_endpoint.py` 本地 resolver（优先委托 `plugins.shared.kb_endpoint`），`_meta` 200=KB 模式 / 404=回退 / 5xx=503 不回退；② WebUI 会话 RAG 凭据、S3 存储配置、直连上传三处路径 KB-aware（`/kb/rag` + `Authorization` + `X-KB-Tenant/User`，不再发 `X-Intellect-*`）；③ RAG Settings 面板：`kb.key → INTELLECT_KB_KEY`、KB 模式 banner、`server.base_url`/`server.api_key` 只读派生、autosave 跳过只读字段；④ Plugins 面板（Gateway W1/W2）：env 覆盖徽标只读、secret 不回显 `(set)` 占位、`kb.*` 归入 KB 分组、保存提示 env 未覆盖/忽略字段；⑤ 部署 `deploy/k8s/webui-python.yaml` 注入 `INTELLECT_KB_URL/KEY/TENANT`（旧 RAG 两项保留回退）；⑥ 测试：`tests/test_kb_unified_endpoint_webui.py` 7 项 + 面板接线/代理用例。
> - rev7（2026-08-07）：① **Phase 4d 前端落地**——RAG 设置面板新增 Providers / Knowledge Bases 双 tab；KB 列表、创建、删除、文档列表/上传/删除、统计按钮；② **后端代理**——`api/routes.py` 新增 `/api/rag/kb*` 代理（GET/POST/PUT/DELETE + multipart 上传转发），`RemoteAgentClient` 补 `raw_put/raw_delete/raw_post_bytes`；依赖远程 agent 网关模式（否则 503）；③ 测试：`tests/test_rag_kb_proxy.py` 13 项 + 原面板 21 项，共 34 项全绿；④ 完整闭环仍需远程网关可访问（引擎镜像未发布，E2E 待复跑）。
> - rev6（2026-08-07）：① P3 修复——`_rag_env_is_set` 改为经 `_rag_secret_env_vars` 候选列表同时检查进程 env 与 `~/.intellect/.env`，`LIGHTRAG_API_KEY` / `LIGHTRAG_SERVER_API_KEY` 仅存于 `.env` 时面板不再误报未设置；② 死代码清理——删除已无生产调用的单数 helper `_rag_secret_env_var`，测试改断言候选列表；③ 测试 19 → 21 项（webui）。
> - rev5（2026-08-07）：① 状态同步——intellect-team 缺口评审 v4 已把 B2/B3/B4/B5/B6/B7/B8/B9/B11/B12/B13/B14/B15/B16 全部关闭（B3 关闭为「引擎外部化 + 部署前提文档化」决策），§四.3 剩余阻塞清单同步为 v4 状态，§六「执行状态」刷新为 rev5；② 修订元数据更新——修订日期、章节标题与修订记录保持一致。
> - rev4（2026-08-06）：① 密钥链路闭环——插件侧 `config.py load_config` 现读取 `INTELLECT_RAG_API_KEY`（进程 env + `~/.intellect/.env`，与 README/schema 声明一致），webui 侧 `_rag_secret_env_var` 只解析规范名（不再误读通用 `SERVER_API_KEY`）、新增 `_rag_env_is_set`（同时查 env 与 `.env` 文件，修「保存后面板仍显示未设置」）；② intellect-rag 保存语义收紧——save 只把「变更字段」传给 `save_config`（不再全量往返），插件侧 `save_config` 同步 `plugins.entries` 前先展平为点号键（密钥路由到 `.env`、不再明文写入 config.yaml），`load_config` 的 overlay 对历史嵌套条目逐叶合并并跳过空值（不再整棵替换 `server` 子树、不再清空文件内 api_key）；③ webui save 对未接线 provider 无条件 400（含空载荷，不再假成功）；④ 测试 17 → 19 项（webui），插件侧 `test_intellect_rag_config.py` 6 项全绿。
> - rev3（2026-08-06）：① 修订 rev2 过时表述——`2f0623e`（面板恢复 + set_active 校验 + KAG 泛化）**已合入 main**（`git merge-base --is-ancestor 2f0623e main` 为真）；② 执行状态刷新——§六 原待办 1–4 已实施（后端泛化覆盖 intellect-rag、B1 摄取外置、B10 RBAC、schema/README 一致性），见 §六「执行状态」（rev3 刷新，rev5 再刷新）；③ §四.3 intellect-rag 章节更新（8 工具、out-of-process 摄取、`pipeline.py` 引用移除）；④ 待办基线改指 team 仓库缺口评审文档 B2/B4/B11–B16。
> - rev2（2026-08-06）：① 纠正源码路径——原稿将 intellect-team 仓库源码写作本仓库 `.build-agent-src/plugins/rag/`，该路径在本仓库 git 历史中从未存在（`git log --all -- .build-agent-src` 为空），现统一标注为 `intellect-team` 仓库路径并复核行号；② 纠正 KAG 归属——`4c74d73` 实际只在旁支 `BT-integration`，被分析对象 main 上并无 KAG 读/写支持（见 §三）；③ 新增 §四.3「intellect-rag 插件」（原稿完全遗漏的目标后端）；④ §六 补执行状态（恢复分支 `2f0623e` 已实施原稿修复清单）；⑤ schema 字段数 29 更正为 27。

---

## 一、总体架构：三层配置 + Agent 运行期工具

本项目对「RAG 知识库管理」采取「**配置管理**（WEBUI 设置面板）＋「**知识库内容操作**（Agent 工具，由外部 RAG 服务承载）」的设计，代码分散在四层：

| 层 | 位置 | 职责 |
|---|---|---|
| 前端面板 | `static/rag-settings.js` + `index.html` + `panels.js` + `i18n.js` | Settings 里的 RAG/KAG 配置面板 |
| 后端 API | `api/routes.py` 的 `_handle_rag_*` 系列函数 | 读写 config.yaml / provider config.json |
| 提供商插件 | **`intellect-team` 仓库** `plugins/rag/`（lightrag / kag / intellect-rag） | 发现/加载 LightRAG、KAG、intellect-rag 等 provider |
| Agent 运行期 | **`intellect-team` 仓库** `agent/`（`rag_manager.py`、`agent_init.py`、`rag_provider.py`） | 每轮 prefetch、会话自动摄取、知识库工具暴露给 LLM |

> ⚠️ 仓库归属说明：上表后两层（提供商插件、Agent 运行期）位于**独立的 `intellect-team` 仓库**（约 `~/projects/intellect-team`），本仓库（webui）通过 pip 依赖该包。原稿误写作本仓库 `.build-agent-src/plugins/rag/`，该路径不存在于本仓库任何历史版本——下文所有 `plugins/rag/...`、`agent/...` 引用均指 intellect-team 仓库。

知识库的「实体数据」（文档分块、向量索引、图索引）**不在本仓库内**，由外部 RAG 服务持有，本系统只是它的客户端。当前存在两个候选后端：LightRAG（外部 HTTP 服务，默认 `http://127.0.0.1:9621`）与 intellect-rag（进程内引擎，见 §四.3）——**intellect-rag 是设计上的目标后端，LightRAG 是迁移源**（见 intellect-team `docs/plans/2026-07-14-intellect-rag-plugin-integration-design.md`）。

---

## 二、WEBUI 面板的三层配置设计

设置面板设计为「1 个提供商列表 + 2 层配置表单」（见 `static/rag-settings.js:1-4` 注释）。

### Layer 1 — 提供商列表与启用/禁用

- `loadRagPanel()`（`rag-settings.js:16`）→ `GET /api/rag/providers`，渲染每个 provider 一张卡片（`_buildRagProviderCard`，`rag-settings.js:72`），卡片上有可用性绿/红点 + 启用开关。
- 开关切换 → `_toggleRagProvider`（`rag-settings.js:120`）→ `POST /api/rag/providers`，后端写入 `config.yaml`：
  - `rag.enabled = true/false`
  - `rag.provider = "lightrag"`（启用时）

  （`routes.py:11802` `_handle_rag_provider_set_active`）。设计上**同一时刻只激活一个 RAG 提供商**。

### Layer 2 — 提供商插件配置（`config.json`）

- 展开激活的提供商 → `_expandRagProvider`（`rag-settings.js:156`）→ `GET /api/rag/providers/{key}`，返回该提供商的 **配置 schema + 当前值 + 环境变量状态**。
- 前端按 section 分组渲染 schema 驱动表单（`_renderRagProviderFields`，`rag-settings.js:186`；section 有 server/workspace/query/ingest/circuit_breaker/upload）。
- **自动保存**（500ms 防抖）：`_applyRagPluginConfig`（`rag-settings.js:424`）→ `POST /api/rag/providers/{key}`。前端把字段拆成 `fields`（嵌套 key，如 `server.base_url`）和 `secrets`（密码字段，如 `SERVER_API_KEY`，写入环境变量）。

LightRAG 的完整 schema 定义在 `intellect-team/plugins/rag/lightrag/config.py:125` `get_config_schema()`，27 个字段（rev2 更正，原稿误记 29），覆盖：

- `server.*`：base_url / api_key / timeout / api_prefix
- `workspace.*`：global / session_ / member_ / team_ / project_ 前缀（按会话/成员/团队/项目隔离知识库工作区）
- `query.*`：检索模式（mix/hybrid/local/global/naive）、rerank、上下文 token 上限
- `ingest.*`：会话自动摄取（off/summary/full）、摘要 token、会话结束最小轮数
- `circuit_breaker.*`：熔断阈值与冷却
- `upload.*`：解析引擎（legacy/native/mineru/docling）、多模态选项、分块策略（F/R/V/P）

### Layer 3 — Agent 级 RAG 行为（`config.yaml`）

- `_loadRagAgentConfig`（`rag-settings.js:239`）→ `GET /api/rag/agent-config`，渲染两块静态表单：
  - `rag.*`（`routes.py:11898`）：`prefetch_policy`（always/hybrid/keyword/never）、`prefetch_min_chars`、`prefetch_mode`、`max_prefetch_tokens`、`prefetch_keywords` —— 控制**每轮对话前是否做后台检索召回**。
  - `auxiliary.lightrag.*`（`routes.py:11907`）：provider/model/base_url/api_key/timeout/extra_body —— 指定一个**便宜模型**用于会话摘要摄入。
- 自动保存 → `POST /api/rag/agent-config`（`_handle_rag_agent_config_save`，`routes.py:11918`）。

---

## 三、后端 API 全貌（`api/routes.py`）

只有 4 组端点，**没有**知识库内容 CRUD 端点（没有文档列表/上传/删除的 WEBUI API）：

| 方法 + 路径 | 处理函数 | 说明 |
|---|---|---|
| `GET /api/rag/providers` | `_handle_rag_providers_list`（:11694） | 发现所有 provider，标记当前激活项 |
| `POST /api/rag/providers` | `_handle_rag_provider_set_active`（:11802） | 启用/禁用，写 `config.yaml` |
| `GET /api/rag/providers/{name}` | `_handle_rag_provider_get`（:11737） | 返回 schema + 当前值 + env 状态 |
| `POST /api/rag/providers/{name}` | `_handle_rag_provider_save`（:11833） | 保存插件配置，secrets 写环境变量 |
| `GET /api/rag/agent-config` | `_handle_rag_agent_config_get`（:11878） | 读 `rag.*` + `auxiliary.lightrag.*` |
| `POST /api/rag/agent-config` | `_handle_rag_agent_config_save`（:11918） | 写 `config.yaml` |

实现细节值得注意：

- **密钥处理**：`_handle_rag_provider_save`（`routes.py:11866`）把 `secrets` 通过 `intellect_cli.config.save_env_value` 写入环境变量；且 `intellect-team/plugins/rag/lightrag/config.py:108` 保存时**主动剥离 `server.api_key`**（`existing.get("server", {}).pop("api_key", None)`），避免密钥落盘。
- **⚠️ KAG 支持（rev2 纠正，rev3 状态刷新）**：原稿称 commit `4c74d73`（feat(kag)）已把读取逻辑泛化为 `_load_rag_provider_config`（routes.py:11772），**此说法与事实不符**：
  - `4c74d73` 仅存在于旁支 **`origin/BT-integration`**（作者 fenggao86，2026-07-29），**不是被分析对象 `7c145a6` 的祖先**，至今未合入 main；
  - `7c145a6` 的 `api/routes.py` 中**没有** `_load_rag_provider_config`，grep `kag` 仅命中 1 处无关文案（错误提示）。即被分析代码中 `_handle_rag_provider_get/save` 的读/写路径**只有 LightRAG 硬编码分支**，KAG 与任何第三方 provider 均不支持；
  - 该泛化逻辑（`_load_rag_provider_config` + kag 分支 + `LIGHTRAG_API_KEY`/`LIGHTRAG_SERVER_API_KEY` 历史别名保留）已由 **`2f0623e`**（`feat/rag-settings-panel-restore`）**合入 main**（2026-08-06），该分支还新增了 `_rag_secret_env_var` helper 与 set_active 的 provider 存在性校验（503/404）；
  - **当前 main（rev3 起）**：`_load_rag_provider_config` 与 `_handle_rag_provider_get/save` 覆盖 **lightrag / kag / intellect-rag** 三个内置 provider（T1），`_rag_secret_env_var`/`_rag_save_env_var` 处理各 provider 的密钥环境变量映射（含 `INTELLECT_RAG_API_KEY`）；已发现但未接线的 provider（如第三方 `_intellect_user_rag` 插件）在 get/save 时返回 **400**「no WebUI config support」而非假成功。

---

## 四、提供商插件机制（`intellect-team/plugins/rag/`）

### 发现机制

`intellect-team/plugins/rag/__init__.py`：

- `_iter_provider_dirs()`（:52）扫描**内置目录** `plugins/rag/<name>/` + **用户目录** `$INTELLECT_HOME/plugins/rag/` + `$INTELLECT_HOME/plugins/`（需含 `register_rag_provider` 或 `RAGProvider` 标识）。
- `discover_rag_providers()`（:108）读取每个插件 `plugin.yaml` 的 description，实例化 provider 并调用 `is_available()` 判断可用性。
- `load_rag_provider()`（:131）动态 import，支持 `register()` 注册或子类扫描两种模式。

### Provider 抽象

`intellect-team/agent/rag_provider.py` 的 `RAGProvider` 抽象基类定义生命周期：

```
initialize() → system_prompt_block() → prefetch()
→ sync_turn() → get_tool_schemas() → handle_tool_call()
→ on_session_end() → on_pre_compress() → shutdown()
```

### LightRAG 实现（`intellect-team/plugins/rag/lightrag/`）

`LightRAGRAGProvider` 是外部 lightrag-server REST API 的客户端，`handle_tool_call`（`__init__.py:199`）暴露 **7 个知识库工具**（schema 在 `tools.py`）：

- `lightrag_search` / `lightrag_query`：检索（支持 scope=auto 按成员/团队/项目隔离）
- `lightrag_insert_text`：插入文本
- `lightrag_upload_document`：上传文档（解析引擎、多模态分析、分块策略等参数，见 `upload.py:11` `build_process_options` 构造 `process_options` 字符串）
- `lightrag_list_documents` / `lightrag_delete_document` / `lightrag_clear_workspace`

`delete_document` 与 `clear_workspace` 有 RBAC 审计（必须提供 `reason`，`_check_admin_rbac`，`__init__.py:269`）。

### intellect-rag 实现（`intellect-team/plugins/rag/intellect-rag/`）【rev2 新增，rev3 刷新】

**原稿完全遗漏此插件，而它是设计上的目标后端**（intellect-team `docs/plans/2026-07-14-intellect-rag-plugin-integration-design.md`，Phase 0–4c 已完成，4d 待 webui 侧）：

- **集成方式（rev3 更新）**：**out-of-process**——插件是外部 intellect-rag 服务（intellect-kb-app，默认 `http://127.0.0.1:9380`）的 HTTP 客户端（`client.py` `RAGHttpClient`），服务端持有解析/分块/向量化/知识图谱。早期「进程内集成」（`pip install -e ../intellect-rag` 直调引擎库）已被 `3d0b24e`/`6bb9c5f` 的 out-of-process 统一方向取代；README 已同步纠正（rev3 T4）。`RAGManager` 强制「最多一个外部 RAG provider」（`agent/rag_manager.py:66`）。
- **工具（rev3 更新）**：**8 个**——只读 `intellect_search` / `intellect_list_kb` / `intellect_kb_stats` / `intellect_graph_query`，chat 级写 `intellect_create_kb` / `intellect_upload` / `intellect_insert_text`，admin `intellect_build_graph`（需审计 `reason`）。RBAC 已接线（rev3 T3，见下）。写操作另由 gateway API 层承载（Phase 4c：`_build_kb_provider_context` + 9 个 `APIServerAdapter` handler，`tests/gateway/test_api_server_kb.py` 20 测试）。
- **摄取（rev3 更新）**：`_upload_document`/`_insert_text` 已改为经 `RAGHttpClient` 直传服务端 `POST /api/v1/datasets/{kb_id}/documents`（B1 修复，见 §六-2）；`pipeline.py` 断链引用已移除。
- **迁移**：`intellect-team/scripts/migrate_lightrag_to_intellect_rag.py` 提供 LightRAG → intellect-rag 文档迁移（前提：原始文档文件在磁盘上 + LightRAG server 运行中）。
- **配置 schema**：`plugin.yaml` 的 `config_schema` 与 `config.py` `get_config_schema()` 双源且一致；支持 webui 面板 schema 驱动表单（server.base_url / server.api_key / llm.* / search.* / ingest.*），secrets（`INTELLECT_RAG_API_KEY`）走环境变量。
- **阻塞状态（rev5 起引用 intellect-team `docs/plans/2026-08-05-rag-chat-session-gap-review.md` v4，B1–B16）**：
  - **B1（P0）已修复**（rev3 T2 摄取外置）；**B10（P1·安全）已修复**（rev3 T3 RBAC 接线）；
  - **B2/B3/B4/B5/B6/B7/B8/B9/B11/B12/B13/B14/B15/B16 已全部关闭（gap review v4，2026-08-06）**：B2 网关原生 multipart 上传、B3 引擎外部化部署决策、B4 chat/completions 会话 RAG 配置透传/取回、B5 引擎 File 所有权列（migration 012）、B6 会话 hook 实现、B7 注入位置统一 user 消息、B8 工具命名映射、B9 `.env.example` 配置文档、B11 liveness + prefetch 降级标记、B12 `rerank_id` 进检索、B13/B15 `tenant_model_config` 消费、B14 k8s/compose RAG 部署、B16 RAG 代理端点身份/RBAC。
  - **历史快照（v2，2026-08-05）**：B2 为 P0（Rust 网关 `/v1/rag/*/documents` 仅透传 proxy，独立子项目），B3–B9、B11–B16 为开放项；该快照已被 v4 实施结果取代，仅作评审过程留痕。
- **对 WEBUI 面板的影响（rev3 更新）**：provider 列表显示 intellect-rag（发现机制通用），后端（§三）现支持 lightrag/kag/**intellect-rag** 三方读/写（rev3 T1）；其余可发现但未接线的 provider 显式返回 400 而非假成功。

### Agent 运行期集成（`intellect-team/agent/agent_init.py:1237-1303`）

- 若 `rag.enabled && rag.provider` 非空 → 创建 `RAGManager`，`load_rag_provider(name)` 实例化并 `add_provider()`。
- `RAGManager`（`agent/rag_manager.py:66`）强制「**最多一个外部 RAG provider**」，后续 provider 会被拒绝。
- 每轮对话 `prefetch_all()` 按 `prefetch_policy` 做后台召回（`plugins/rag/lightrag/prefetch.py`），按 `max_prefetch_tokens` 截断后注入。
- 会话摄取：`sync_turn` / `on_session_end` / `on_pre_compress` 三个钩子按 `ingest.auto_mode`（off/summary/full）把对话写入知识库，summary 模式用 `auxiliary.lightrag` 指定的廉价模型。

---

## 五、⚠️ 关键现状：当前 `main` 上 RAG 面板**未接线**

这是本次分析最重要的发现。RAG 面板最初由 commit `0dbfa75`（"feat: RAG settings panel + API enhancements"，2026-06-22）完整引入（前端 HTML + JS + CSS + API）。但随后合入的 **merge `f52af1c`（Merge PR #2: feat/KG-integration，来自 wustbd/intellect-webui）** 在解析冲突时把 `index.html`、`panels.js`、`style.css` 都采用了**对方分支版本**，导致这三处的前端接线全部丢失：

| 接线项 | `0dbfa75` 引入 | 当前 main |
|---|---|---|
| `index.html` 设置菜单 `data-settings-section="rag"` 项 | ✅ | ❌ 不存在 |
| `index.html` 的 `settingsPaneRag` 面板容器 | ✅ | ❌ 不存在 |
| `index.html` 中 `<script src="static/rag-settings.js">` | ✅ | ❌ 不存在 |
| `panels.js` `switchSettingsSection` 的 `'rag'` 分支 + `loadRagPanel()` 调用 | ✅ | ❌ 不存在 |
| `style.css` 的 `.rag-provider-card` / `.rag-toggle` 等样式 | ✅ | ❌ 不存在 |
| `static/rag-settings.js` 文件本身 | ✅ | ✅ 仍在（孤岛文件） |
| `api/routes.py` 的 `/api/rag/*` 端点 | ✅ | ✅ 仍在 |
| `static/i18n.js` 的 `settings_rag_*` / `rag_agent_*` 翻译 | ✅ | ✅ 仍在 |

验证方式：`git grep -c 'settingsPaneRag' HEAD -- static/index.html`、`git grep -c 'rag-settings.js' HEAD -- static/index.html`、`git grep -c "section==='rag'" HEAD -- static/panels.js` 均为 0；工作区 `static/style.css` 中 rag 样式类数量为 0。因此 **`static/rag-settings.js` 目前是永远不会被加载的死代码**，后端 6 个 `/api/rag/*` 端点也无人调用。设置页当前只有 conversation / appearance / preferences / providers / oauth-providers / system 六个入口。

此外还有一个**独立的** RAG 入口没有被破坏：`static/plugins-manage.js` 的插件管理页把 RAG 作为插件 `kind === 'rag'`（:132）做分类筛选，并用通用配置表单（:716 自动把 `server.base_url` 这类点号 key 分组）渲染 RAG 插件的 `plugin.yaml` 配置——但这是插件配置，不是上面那套「KB 管理」面板。

---

## 六、小结

- **设计意图**：WEBUI 负责「RAG 提供商开关 + 插件/Agent 两层参数配置」，知识库的**内容管理**（上传/检索/删除）交给 LLM 通过 Agent 工具（`lightrag_*` / `intellect_*`）在对话里完成，数据实体存在外部 RAG 服务里。
- **架构特点**：provider 插件化（lightrag / kag / intellect-rag 共享同一抽象）、配置分三层（启用状态 → 插件 config.json → Agent config.yaml）、secrets 走环境变量不落盘、会话可自动摄取为知识库、多租户按 session/member/team/project 工作区隔离。
- **当前风险**：main 分支上 RAG 设置面板因合并冲突回归而失联（`rag-settings.js` 成孤岛）。若要让面板恢复可用，需按 `0dbfa75` 把三处补回：
  1. `index.html`：设置菜单加 `data-settings-section="rag"` 项 + 加入 `settingsPaneRag` 面板容器 + 引入 `<script src="static/rag-settings.js">`
  2. `panels.js`：`switchSettingsSection` 增加 `'rag'` 分支（允许值、map、pane 循环）并在 `section==='rag'` 时调用 `loadRagPanel()`
  3. `style.css`：补回 `.rag-provider-card` / `.rag-toggle` / `.rag-config-section` 等面板样式

### 执行状态（rev5 刷新，2026-08-07）

- ✅ **面板恢复（rev2 项）已完成并合入**：commit `2f0623e`（"feat(settings): restore RAG panel wiring + set_active provider validation (P0-1)"）**已在 main 上**（rev2 称「未合入」已过时），按 §六 三步恢复接线，并新增 `tests/test_rag_settings_panel_wiring.py` 与 set_active 的 provider 存在性校验（503/404）；同时携入 §三 所述 KAG 泛化逻辑。
- ✅ **1. 后端 provider 泛化（T1）已完成，rev6 闭环修复**：`_load_rag_provider_config` 与 `_handle_rag_provider_get/save` 覆盖 lightrag / kag / **intellect-rag**；`_rag_secret_env_vars` 给出密钥候选名——intellect-rag 仅规范名 `INTELLECT_RAG_API_KEY`（rev4 起不再回退到通用 `SERVER_API_KEY`），LightRAG 含 `SERVER_API_KEY` / `LIGHTRAG_API_KEY` / `LIGHTRAG_SERVER_API_KEY` 三个候选；save 侧 `_rag_save_env_var` 映射前端 `SERVER_API_KEY` → `INTELLECT_RAG_API_KEY`；`_handle_rag_provider_get` 经 `_rag_env_is_set` 同时检查进程 env 与 `~/.intellect/.env`（rev6 起对所有候选名检查，修「legacy 别名仅存 `.env` 仍显示未设置」；`save_env_value` 只写文件、不更新 env，修「保存后仍显示未设置」）；intellect-rag 保存只传变更字段（不再全量往返，密钥/默认值/env 派生值不再回写 config.yaml `plugins.entries`，插件侧 `load_config` 已支持 `INTELLECT_RAG_API_KEY` env/.env 覆盖——面板密钥保存对运行期生效）；未接线 provider（第三方插件）get/save 均返回 **400**「no WebUI config support」而非假成功（rev4 起 save 无条件 400，含空载荷）。测试：`tests/test_rag_settings_panel_wiring.py` 21 项全绿（含 GET/save/400/密钥映射/`.env` 探测/legacy 别名用例），插件侧 `test_intellect_rag_config.py` 6 项全绿。
- ✅ **2. 摄取断链（T2，B1）已完成**：intellect-rag 插件 `_upload_document`/`_insert_text` 改为经 `RAGHttpClient` 直传外部服务（`POST /api/v1/datasets/{kb_id}/documents`），删除 `from .pipeline import` 断链路径与 `_identity_kwargs`；客户端未配置/HTTP 错误/缺 kb_id 均返回可操作错误；Python 网关 4c 原生上传（`adapter.py` `_handle_kb_document_upload`）自动受益。测试：`tests/plugins/rag/test_intellect_rag_plugin.py` 新增 `TestUploadInsertViaHttpClient` 9 项全绿；E2E fixture 陈旧 `IntellectRAGClient` 引用已修为 `RAGHttpClient`。
- ✅ **3. RBAC（T3，B10）已完成**：`agent/member_rbac.py` `_EXPLICIT_TOOL_ACTIONS` 补 8 个 `intellect_*` 条目（read×4 / chat×3 / admin×1，与 `tools.py` `TOOL_RBAC` 对齐）；插件 `handle_tool_call` 增 `_check_rbac`（镜像 kag/lightrag，admin 操作要求审计 `reason`）；`intellect_build_graph` schema 补 `reason` 必填。测试：`tests/plugins/rag/test_intellect_rag_rbac.py` 9 项全绿。
- ✅ **4. schema/README 一致性（T4）已完成**：`plugins/rag/intellect-rag/README.md` 全面修订——out-of-process 架构描述（移除「进程内取代 LightRAG」）、`search.backend` enum 收敛为 `[elasticsearch, milvus]`、`default_mode` enum 修正为 `[mix, hybrid, semantic, keyword]`、工具表 3 → 8（含 RBAC）、配置表补 `server.*` 并核对 `config.py` 真源。`plugin.yaml`/`config.py` 本就一致，未改。
- ⏳ **5. 跨仓库闭环（T5）**：webui 本分析文档（rev3）、team 设计文档 Phase 4d 注记、gap review B1 状态更新，已在两仓库文档中完成（见下）。
- ✅ **原「仍待修复」清单已全部关闭（2026-08-06，见 intellect-team gap review v4）**：B2 网关原生 multipart 上传、B4 chat/completions 会话 RAG 配置透传/取回、B11 liveness + prefetch 降级标记、B12 rerank_id 进检索、B3 引擎外部化部署决策、B5 File 所有权列（engine migration 012）、B14 k8s/compose RAG 部署、B6 会话 hook 实现、B7 注入位置统一 user 消息、B8 工具命名映射、B9 `.env.example` 文档、B13/B15 `tenant_model_config` 消费、B16 RAG 代理端点身份/RBAC。
- ✅ **Phase 4d（rev7 已实现，待真机验证）**：RAG 设置面板新增 Knowledge Bases tab——KB 列表/创建/删除、文档列表/上传/删除、统计按钮；webui 后端 `/api/rag/kb*` 代理到 agent 网关（依赖远程网关模式，未启用时 503）；4c 的 9 个 `/v1/rag/knowledge-bases*` REST 端点由网关承载。剩余：引擎镜像发布后跑通真实网关闭环 E2E。

### rev8：统一 KB 入口改造（2026-12-27）

方案事实源：`intellect-team/docs/plans/kb-unified-endpoint-team-changes-2026-12-26.md`（v3）。

- **kb 字段双源**：`intellect-team` 侧 `plugins/rag/intellect-rag/plugin.yaml config_schema` 与 `config.py get_config_schema()` 同步新增 `kb.url` / `kb.key`（secret）/ `kb.tenant`，`server.base_url`/`server.api_key` 标 `deprecated`；WebUI RAG 面板渲染 `kb` 分组（`_ragSectionLabel` → `Unified KB Entry`）。
- **env 覆盖展示**：`GET /api/rag/providers/intellect-rag` 返回 `kb` 信息（模式/探针/派生）与 `readonly_keys`；`kb.key` secret 映射 `INTELLECT_KB_KEY`（`_rag_secret_env_vars` / `_rag_save_env_var`），面板显示 env 徽标与只读；KB 模式下 `server.base_url`/`server.api_key` 只读并提示由 `kb.url` 派生。
- **autosave 不回写派生值**：`static/rag-settings.js` `_ragCollectPluginFields` 跳过 `dataset.ragReadonly === '1'` 与 disabled 字段；`_handle_rag_provider_save` 在 KB 模式剔除 `server.base_url`/`server.api_key`/`SERVER_API_KEY`；插件侧 `save_config` 同步剥离。
- **KB 面板 banner**：`_ragKbBanner(kb)` 展示门面 KB / 旧直连回退 / 不可用，回退时提示 `_meta` 404 告警。
- **直连路径 KB-aware**：`_intellect_rag_service_base`、`_fetch/_push_intellect_rag_storage`、`_rag_direct_base_url/_rag_direct_service_token`、`_rag_direct_call` 统一走 `api/kb_endpoint.py`；KB 模式过滤 `X-Intellect-*`/`X-MEM-*`，映射 `X-Intellect-User → X-KB-User`；unavailable 返回 503 `kb_door_unavailable`。
- **Plugins 面板（配合 Gateway W1/W2）**：env 覆盖字段只读 + `via env: VAR` 徽标、secret 不回填显示 `(set)` 占位、`kb.*` 归入 `KB` 分组、保存 toast 提示 env 覆盖保留与 `ignored_fields`。
- **部署**：`deploy/k8s/webui-python.yaml` 增 `INTELLECT_KB_URL`/`INTELLECT_KB_TENANT`/`INTELLECT_KB_KEY`（secretKeyRef `intellect-kb-access/tenant-key`, optional），旧 `INTELLECT_RAG_SERVICE_URL`/`INTELLECT_RAG_API_KEY` 保留回退。
- **测试**：`tests/test_kb_unified_endpoint_webui.py`（7 项）、`test_rag_settings_panel_wiring.py`（+1）、`test_plugins_panel.py`（+1）、`test_plugins_manage_runtime.py`（+1）。
