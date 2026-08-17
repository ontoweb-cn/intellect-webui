# Wiki 侧边栏迁移 RAG/KAG 知识库功能——设计方案

> 状态：已评审并修订，WebUI 侧已实施，完成首轮本机真机验证  
> 日期：2026-08-17  
> 关联文档：`docs/rag-kb-webui-analysis.md`、`tests/test_rag_kb_proxy.py`、`tests/test_rag_settings_panel_wiring.py`

> 评审确认（2026-08-17）：
> 1. 侧边栏采用 `WIKI / RAG` Tab 切换；
> 2. 不保留设置页旧入口；
> 3. RAG 分组沿用 Wiki 现有表述方式（个人/团队/项目/组织），保持文案统一；
> 4. 只显示有数据的分组。
>
> 技术评审：2026-08-17 完成，结论见第 10 节，正文（4.1/4.3/4.4/6/7/8）已按评审同步修订。

## 1. 目标

1. 将左侧导航与 Wiki 面板中的 “Wiki” 提示改为“知识库”，并同步其他语言。
2. 在 Wiki 面板的左侧边栏中新增一个 RAG 知识库分区，按 **个人 / 团队 / 项目 / 组织** 四个子菜单展示知识库列表（与 Wiki 现有表述一致）。
3. 把设置页 `Settings → RAG/KAG → Knowledge Bases` 的管理能力（列表、创建、文档列表、上传、删除、统计）迁移到该侧边栏与对应主内容区；设置页保留 RAG/KAG Provider 配置能力。
4. 仅做 UI 与 WebUI 聚合接口层迁移，不迁移底层知识库数据；知识库实体仍由远程 Agent 网关 / RAG 服务持有。

## 2. 现状

### 2.1 前端

- 左侧导航与面板文案：
  - `static/index.html:212` 桌面 Rail 的 `data-panel="wiki"`；
  - `static/index.html:235` 移动端 sidebar nav；
  - `static/index.html:342` `panelKb` 的 `panel-head`；
  - `static/wiki-panel.js` 的 `wiki_catalog_*` 分组标题。
- Wiki 侧边栏数据源为 `GET /api/wiki/catalog`，返回 `{ personal, teams, projects, global }`，前端在 `wikiCatalog` 中渲染。
- 主内容区 `mainKb` 已具备 wiki 初始化、Vault 构建、iframe 浏览等状态。
- 设置页 `settingsPaneRag`（`static/index.html:1462`）目前有 `Providers` / `Knowledge Bases` 两个 tab：
  - `Providers` 由 `static/rag-settings.js` 管理；
  - `Knowledge Bases` 调用 `GET /api/rag/kb`，并实现创建、文档列表/上传/删除、统计、删除 KB。

### 2.2 后端

- `api/routes.py` 已有 `/api/rag/kb` 系列代理：
  - `GET/POST /api/rag/kb`
  - `GET/PUT/DELETE /api/rag/kb/{id}`
  - `GET/POST/DELETE /api/rag/kb/{id}/documents*`
  - `GET /api/rag/kb/{id}/stats`
- 代理会转发 `X-Intellect-User/Team/Project` 身份头（`_rag_kb_identity_headers`，`api/routes.py:12618`）。
- 远程 RAG App 的列表接口支持 `visibility = tenant | team | project | private`，并支持按 `X-Intellect-Team` / `X-Intellect-Project` 过滤。
- 现有 `/api/rag/kb` 只使用“当前活跃 team/project cookie”，不能直接表达侧边栏里每个团队/项目的完整分组；因此需要新增聚合目录接口。

### 2.3 i18n

- `tab_wiki` 在 14 个语言块中目前均为 `Wiki`，需要全部改为“知识库”对应翻译。
- `settings_rag_kb_*` 目前只有简体中文有完整翻译，其他语言回退英文；新增侧边栏文案时需补齐。
- 仓库提供 `scripts/patch_i18n_parity.py` 可把新增英文 key 回填到各语言块。

## 3. 交互设计

### 3.1 侧边栏布局（已确认：`WIKI / RAG` Tab 切换）

`panelKb` 头部文案改为“知识库”，其下增加 `WIKI / RAG` 两个 tab，同一时刻只显示一个分区。内部标识固定为 `WIKI / RAG`；显示文案建议 `WIKI` tab 复用 `tab_wiki`（即“知识库”），`RAG` tab 使用 `rag_kb_section_title`（即“RAG”），避免“知识库”标题下再出现字面 `WIKI` 的重复。

```text
┌ 知识库 ──────────────────────────┐
│ [ WIKI ]  [ RAG ]                │
│                                  │
│ WIKI tab                         │
│ ▸ 个人 / 团队 / 项目 / 组织      │
│                                  │
│ RAG tab                          │
│ ▸ 个人                           │
│   [KB A · 12 文档]               │
│ ▸ 团队                           │
│   Team Alpha                     │
│     [KB B · 3 文档]              │
│ ▸ 项目                           │
│   Project X                      │
│     [KB D]                       │
│ ▸ 组织                           │
│   [KB E · 88 文档]               │
└─────────────────────────────────┘
```

要点：

- 默认进入 `WIKI` tab，保留现有 Wiki/Vault 列表行为。
- `RAG` tab 渲染知识库目录，分组沿用 Wiki 现有表述（个人/团队/项目/组织）。
- 团队/项目分组只显示当前成员可见的团队/项目，每个团队/项目下再列知识库。
- 只显示有数据的分组；若 RAG 全部分组为空，tab 内显示“暂无知识库”整体空态。
- tab 切换状态可存 `localStorage`，刷新后回到上次所在 tab。

### 3.2 主内容区

`mainKb` 同时承载两类内容：

| 选择对象 | 主内容区行为 |
|---|---|
| Wiki 作用域 | 保持现有 Vault 浏览/构建流程不变 |
| RAG 分组（个人/团队/项目/组织） | 展示该分组的知识库列表，并提供“新建知识库”入口 |
| 单个 RAG 知识库 | 展示知识库详情：名称、ID、可见性、文档数/分块数、文档列表、上传、删除、统计、删除知识库 |
| 未选择 | 显示“请从左侧选择知识库”空态 |

实现方式：

- 在 `mainKb` 内新增 `ragViewerEmpty`、`ragViewerGroup`、`ragViewerDetail`、`ragViewerError` 状态。
- 点击 Wiki 作用域时切回现有 `wikiViewer*` 状态；点击 RAG 条目时切到 `ragViewer*` 状态。
- `loadWikiPanel` 并行加载 Wiki catalog 与 RAG catalog（`Promise.allSettled`），RAG 网关不可用不能阻塞 WIKI tab。
- 进入 RAG 详情时停止 Wiki build 轮询并隐藏 iframe；切回 Wiki 时恢复/重新加载。
- 文档上传、删除、统计、创建等动作复用 `static/rag-settings.js` 已实现的逻辑，抽取为可接收目标容器/上下文的函数，避免两套实现。

### 3.3 设置页的迁移方式（已确认：不保留旧入口）

设置页 `Settings → RAG/KAG` 保留 Provider 配置：

- 保留 `Providers` tab 与 `ragProvidersSection`。
- 移除 `Knowledge Bases` tab 与 `ragKbSection` 中的管理表单/列表，不提供任何跳转入口，避免两套管理 UI 数据不一致。

### 3.4 DOM 命名（建议：`panelWiki` → `panelKb`）

为表达“知识库”语义，建议同时调整 UI 容器命名：

- `id="panelWiki"` → `id="panelKb"`；
- `id="mainWiki"` → `id="mainKb"`；
- `static/style.css` 中 `#mainWiki` 选择器同步改为 `#mainKb`；
- `static/panels.js` 增加面板视图 ID 映射（`wiki → panelKb`），在 `panelEl` 查找处先查映射、再回退到原拼接逻辑，保证 `switchPanel('wiki')` 仍能找到容器。

保留面板 key `wiki` 不变（`data-panel="wiki"`、`showing-wiki`、`tab_wiki`、`/api/wiki/*`、命令路由 `/wiki`）。原因是隐藏 tab 的 `localStorage` 和命令路由都以 `wiki` 为 key，改 key 需要迁移持久化数据；本次只做 UI 层命名，不改协议和存储。

`static/wiki-panel.js`、`loadWikiPanel` 等文件/函数名本次也暂不改名，保持改动面最小；如后续要做全量语义化命名，可再单独评估迁移。

## 4. 数据与接口设计

### 4.1 新增聚合目录接口：`GET /api/rag/kb/catalog`

目的：一次请求返回侧边栏所需的全部分组，避免前端为每个团队/项目发起多次请求。

建议响应：

> 响应中的 `doc_num / chunk_num` 是归一化后的字段；上游 RAG App 可能返回 `document_count / chunk_count`，后端负责转换。

```json
{
  "ok": true,
  "available": true,
  "personal": [ { "id": "kb-1", "name": "我的资料", "doc_num": 3, "chunk_num": 12 } ],
  "teams": [
    {
      "scope": "team",
      "scope_id": "team-alpha",
      "label": "Team Alpha",
      "kbs": [ { "id": "kb-2", "name": "团队手册", "doc_num": 1, "chunk_num": 4 } ]
    }
  ],
  "projects": [],
  "global": [ { "id": "kb-9", "name": "公共规范", "doc_num": 88, "chunk_num": 320 } ]
}
```

后端实现要点：

1. 通过 `resolve_member_id` 解析当前成员；非多用户模式退化为当前 profile/组织。
2. 检查 `remote_agent_url()`；未启用远程网关时返回 `{ "ok": false, "available": false, "error": "requires remote agent gateway" }`，前端显示 RAG 分区不可用，但不影响 Wiki 分区。
   - 非鉴权类不可用（未配置网关、网关不可达）统一返回 HTTP 200 + `available:false`，避免前端 `api()` 直接抛错；
   - 鉴权失败仍返回 401/403，不能伪装成“RAG 不可用”。
3. 分别拉取：
   - 个人/组织：调用 `GET /v1/rag/knowledge-bases`，只带 `X-Intellect-User`，**不携带当前活跃 team/project 身份头**；
   - 每个团队：带校验后的 `X-Intellect-Team=<team_id>`；
   - 每个项目：带校验后的 `X-Intellect-Project=<project_id>`。

   逐 scope 调用同时会让 RAG App 被动同步该团队/项目成员关系，避免一次无 scope 调用漏掉尚未同步的团队/项目知识库。
4. 通过 membership store 的 `list_teams_brief(actor)` / `list_projects_brief(actor)` 枚举当前成员可见团队/项目，与 Wiki catalog 的团队/项目来源保持一致。
5. 对知识库做服务端分类（规则见 4.2），并只把团队/项目条目放进当前成员确有权限的团队/项目分组，防止客户端伪造 `scope_id`。
6. 归一化 KB 字段：`id`、`name`、`description`、`visibility`、`doc_num`、`chunk_num`、`team_id`、`project_id`、`owner_user_id`；其中计数同时接受 `doc_num/chunk_num` 与 `document_count/chunk_count` 两套源字段。

### 4.2 分组规则

按后端 `visibility` 与归属字段归类，同一 KB 只出现在一个分组：

| 侧边栏子菜单 | 判定规则 | 备注 |
|---|---|---|
| 个人 | `visibility == "private"`，且 `owner_user_id` 为当前成员 ID、RAG 旧 UUID（tenant_id/fallback_user_id），或 `permission == "me"`（字段缺失时无 team/project 归属） | 私有 KB 只归个人 |
| 团队 | `visibility == "team"` 且 `team_id` 属于当前成员团队 | 若 `team_id` 缺失则无法归组，忽略或降级到组织 |
| 项目 | `visibility == "project"` 且 `project_id` 属于当前成员项目 | 同上 |
| 组织（global） | `visibility == "tenant"`；或 legacy KB 无 visibility/team/project 且非 private | 即租户级/组织级知识库 |

优先级：`private > project > team > tenant`。若某 KB 同时出现多个归属字段，按该优先级取第一个命中项。

兼容旧数据：

- 老 KB 可能只有 `permission=me|team` 或 `owner_user_id/team_id/project_id` 字段；
- 有 `team_id` 且无 `visibility` → 按团队；
- 有 `project_id` 且无 `visibility` → 按项目；
- `permission=me`，或 `owner_user_id` 等于当前成员 ID、RAG 旧 UUID（tenant_id/fallback_user_id）→ 按个人；
- 其余 → 按组织。

> 实现依赖：RAG App 列表接口需要返回 `visibility/team_id/project_id/owner_user_id` 用于精细分组。即使字段缺失，逐 scope 调用（见 4.4）也能借助服务端 `X-Intellect-Team/Project` 过滤保证团队/项目分组基本正确，但个人/组织分组仍需在实施前用真机确认。

### 4.3 支持按分组创建：`POST /api/rag/kb?scope=team&scope_id=team-alpha`

侧边栏在任意团队/项目分组内新建知识库时，不能依赖当前活跃 team/project cookie，因此：

- `POST /api/rag/kb` 增加可选 `scope` / `scope_id` 查询参数；
- 后端用 `resolve_member_id` + membership 校验后，把显式团队/项目写入 `X-Intellect-Team` / `X-Intellect-Project` 身份头再转发网关；
- `_rag_kb_identity_headers` 增加“显式 scope”模式：有显式 scope 时不读当前 cookie/header，个人/组织创建时不带 team/project 头；
- 个人/组织创建时不带 team/project 身份头；
- 请求体保持现有 `{ name, description, visibility }` 规范不变；
- 前端创建表单按分组固定 visibility：个人=`private`、团队=`team`、项目=`project`、组织=`tenant`，不再让用户手选。

> 注意：创建权限取决于实际网关实现（Python adapter 要求 profile key，Rust 网关允许 member + chat RBAC）。若线上使用 member token 且网关拒绝创建，需在实施时单独确认并解决。

### 4.4 逐 scope 获取（推荐主路径）

由于 RAG App 的 team/project 成员关系是“只有请求带 `X-Intellect-Team/Project` 时才被动同步”（见 `intellect-rag-app/api/utils/sync_membership.py`），目录接口应默认按 scope 拉取，而不是依赖一次无 scope 列表。实现时把 `_rag_kb_identity_headers` 扩展为支持显式 scope，并分别调用：

- 个人/组织：共用一次不带 team/project 头的调用，返回后按 `private` / `tenant` 分流；
- 每个团队：带 `X-Intellect-Team=<team_id>`；
- 每个项目：带 `X-Intellect-Project=<project_id>`；

该方案会产生 N+1 请求（1 个人 + 团队数 + 项目数 + 1 组织），建议：

- 用短 TTL 缓存（如 10–30 秒）降低重复加载成本；
- 团队/项目请求做受限并发；
- 分页循环直到取完 `total_datasets`，避免默认 50 条截断；
- 分页依赖网关透传 `page/page_size`：Rust 网关支持，Python adapter 忽略 query 且丢弃 `total_datasets`，实施前需确认线上实现；
- 单租户部署可依赖网关回退租户；多租户部署建议在身份头中显式透传 `X-Intellect-Tenant`。

### 4.5 文档与统计接口

`GET/POST/DELETE /api/rag/kb/{id}/documents*`、`GET /api/rag/kb/{id}/stats` 保持不变，因为它们只依赖知识库 ID 与成员身份，不依赖分组。

## 5. 文案与 i18n

### 5.1 “Wiki” → “知识库”

将以下 key 的展示文案改为知识库语义，并补齐 14 个语言块：

- `tab_wiki`（Rail tooltip、移动端 nav、panel header）
- `wiki_empty_title` / `wiki_empty_sub`
- `wiki_missing_wiki_title` / `wiki_missing_wiki_sub`
- `wiki_init_btn` / `wiki_init_confirm_body` / `wiki_init_domain_prompt`
- `wiki_build_btn` / `wiki_rebuild_btn` / `wiki_building_title`
- `wiki_badge_*`
- `wiki_catalog_global`：保持现有“Organization/组织”不变；RAG 分组复用该文案，不引入新措辞

推荐 `tab_wiki` 各语言值：

| 语言 | 值 |
|---|---|
| en | Knowledge Base |
| it | Knowledge Base |
| ja | ナレッジベース |
| ru | База знаний |
| es | Base de conocimientos |
| de | Wissensdatenbank |
| zh | 知识库 |
| zh-Hant | 知識庫 |
| pt | Base de conhecimento |
| ko | 지식 베이스 |
| fr | Base de connaissances |
| tr | Bilgi tabanı |

### 5.2 新增 RAG 侧边栏文案

建议新增 key（分组标题直接复用 `wiki_catalog_personal/teams/projects/global`，保证与 Wiki 一致）：

`WIKI` tab 显示文案复用 `tab_wiki`（迁移后为“知识库”），`RAG` tab 使用 `rag_kb_section_title`。

| key | en | zh |
|---|---|---|
| `rag_kb_section_title` | RAG | RAG |
| `rag_kb_empty` | No knowledge bases | 暂无知识库 |
| `rag_kb_unavailable` | RAG knowledge base is unavailable | RAG 知识库不可用 |
| `rag_kb_create` | Create KB | 新建知识库 |
| `rag_kb_detail_empty` | Select a knowledge base from the sidebar | 请从侧边栏选择一个知识库 |

复用现有 `settings_rag_kb_*` 的动作文案（上传、删除、统计、确认删除等），避免重复翻译。

## 6. 文件改动清单

### 前端

| 文件 | 改动 |
|---|---|
| `static/index.html` | Rail/sidebar/panel 的 Wiki 文案 fallback；`panelWiki` 改名 `panelKb` 并增加 `WIKI/RAG` tab 容器；新增 `ragCatalog` 容器；`mainWiki` 改名 `mainKb` 并增加 RAG viewer 状态；在 `panels.js`/`boot.js` 之前引入 `static/rag-kb-panel.js` |
| `static/wiki-panel.js` | 实现 `WIKI/RAG` tab 切换；渲染 RAG 目录；点击 RAG 条目切换主内容区；RAG 目录刷新与 tab 状态记忆 |
| `static/rag-kb-panel.js`（新增） | `loadRagKbCatalog`、`renderRagKbCatalog`、`selectRagKb`、`renderRagKbDetail`、创建/上传/删除/统计（从 `rag-settings.js` 抽取） |
| `static/rag-settings.js` | 保留 Provider 配置；KB 管理函数抽走或保留兼容包装 |
| `static/panels.js` | 增加面板视图 ID 映射（`wiki → panelKb`）；`switchPanel('wiki')` 仍调 `loadWikiPanel`；设置页 `rag` 只加载 Provider；离开/进入 RAG 视图时停止或启动 Wiki build 轮询 |
| `static/style.css` | `#mainWiki` 改为 `#mainKb`；`WIKI/RAG` tab 样式、RAG 目录行、RAG 主内容区状态样式 |
| `static/i18n.js` | 上述 key 的 14 语言翻译；运行 `scripts/patch_i18n_parity.py --write` 后人工修订非英文翻译 |

### 后端

| 文件 | 改动 |
|---|---|
| `api/routes.py` | 在通用 KB ID 匹配之前注册 `GET /api/rag/kb/catalog`；实现 `_handle_rag_kb_catalog`；扩展 `_rag_kb_identity_headers` 支持“无活跃 scope / 显式 scope”两种模式；`_handle_rag_kb_create` 支持 `scope/scope_id`；KB 计数字段归一化；目录分页与可选 `X-Intellect-Tenant` |
| `tests/test_rag_kb_catalog_api.py`（新增） | 路由顺序、分组规则、成员过滤、网关不可用、逐 scope 拉取、字段别名、分页、显式 scope 创建 |
| `tests/test_wiki_panel_shell.py` | 断言 `panelKb` / `mainKb` / `ragCatalog` / RAG viewer / 新脚本接线，并验证 `data-panel="wiki"` 与 ID 映射 |
| `tests/test_rag_settings_panel_wiring.py` | 若移除设置页 KB tab，同步调整断言；Provider 相关断言保留 |

## 7. 测试计划

1. **后端单元测试**
   - catalog 在远程网关未配置时返回 `available:false`；
   - `/api/rag/kb/catalog` 不会被通用 KB ID 路由捕获；
   - 个人/组织调用不带当前活跃 team/project 头，团队/项目调用带校验后的 scope 头；
   - catalog 正确按 personal/teams/projects/global 分类；
   - 团队/项目 KB 不会出现在当前成员无权访问的分组；
   - 显式 scope 创建会转发经过校验的 `X-Intellect-Team/Project`；
   - 旧数据（无 visibility）按 owner/team/project 降级归类。
   - `document_count/chunk_count` 与 `doc_num/chunk_num` 均能归一化。
   - 目录分页循环正确处理 `total_datasets`，并兼容网关不透传 query 的降级策略。
2. **前端接线测试**
   - `panelKb` 包含 `WIKI/RAG` 两个 tab；
   - `mainKb` 包含 RAG viewer 状态；
   - `switchPanel('wiki')` 通过 ID 映射能找到 `panelKb`；
   - 点击 RAG KB 能显示文档列表，并保留上传/删除/统计入口。
   - Wiki 与 RAG catalog 并行加载，RAG 不可用不阻塞 WIKI tab。
   - `rag-kb-panel.js` 在 `panels.js` / `boot.js` 之前加载。
3. **i18n 测试**
   - 所有 14 个语言块包含新增 key；
   - `tab_wiki` 不再是 `Wiki`（英文为 `Knowledge Base`，中文为 `知识库`）。
4. **回归**
   - Wiki/Vault 原有浏览、初始化、构建流程不受影响；
   - Settings → RAG/KAG Provider 配置不受影响；
   - 单用户模式：RAG 分区按“不可用/空”处理，不阻塞 Wiki。

## 8. 实施顺序

0. 确认线上网关实现（Rust/Python adapter）、RAG App 返回字段、分页透传与创建权限。
1. 后端：按路由顺序注册 `GET /api/rag/kb/catalog`，实现逐 scope 拉取 + 字段归一化 + 分页 + 显式 scope 创建，先跑通单元测试。
2. 前端：`panelKb` 增加 `WIKI/RAG` tab + RAG 目录渲染 + RAG 主内容区。
3. i18n：统一“知识库”文案与 RAG 新文案。
4. 设置页清理：移除 `Knowledge Bases` tab 与 KB 管理 UI，不保留旧入口。
5. 真机验证：使用远程网关 + RAG App 验证逐 scope 列表、分页、创建权限、上传、删除闭环。

> 真机验证的详细执行清单见 `docs/wiki-sidebar-rag-kb-verification-plan.md`。

## 9. 评审确认与剩余待确认

已确认：

1. 侧边栏采用 `WIKI / RAG` Tab 切换。
2. 不保留设置页旧入口，`Settings → RAG/KAG` 只保留 Provider 配置。
3. RAG 分组沿用 Wiki 现有表述（个人/团队/项目/组织），不改动 Wiki 现有文案。
4. 只显示有数据的分组；全部为空时显示整体空态。

仍需确认：

1. **RAG App 列表字段**：需在真机上确认列表返回 `visibility/team_id/project_id/owner_user_id`；团队/项目分组以 4.4 逐 scope 拉取为主，字段仅用于更精细的归属归类。
2. **线上网关实现与创建权限**：确认实际使用 Rust 网关还是 Python adapter；`POST` 创建在 member token 下是否可用。
3. **单用户模式**：非多用户部署是否要显示 RAG 分区？建议显示但标记不可用，避免用户以为功能消失。

## 10. 技术评审结论（2026-08-17）

总体结论：方案方向可行，交互与数据结构可以落地；但后端“一次无 scope 全量拉取”的假设不成立，且存在路由冲突、字段名不一致、分页/权限等实现风险。**本节结论已并入正文（4.1/4.3/4.4/6/7/8），此处作为评审留痕。**

### 10.1 高优先级（必须修订）

**1. `/api/rag/kb/catalog` 会被现有 KB ID 路由捕获**

`api/routes.py:7167` 的 `^/api/rag/kb/([^/]+)$` 会把 `catalog` 当成 `kb_id` 处理。新增目录接口必须注册在通用 KB ID 匹配之前，或把正则改为排除 `catalog`，否则目录请求会变成 `GET /v1/rag/knowledge-bases/catalog`。

**2. 目录接口不能只做一次无 scope 全量列表**

RAG App 的成员关系是“被动同步”的：只有请求携带 `X-Intellect-Team/Project` 时，`sync_membership_on_request` 才会 upsert 对应 team/project 成员关系（`intellect-rag-app/api/utils/sync_membership.py:10-15`）。一次只带 `X-Intellect-User` 的列表：

- 会同步 tenant 域；
- 不会同步所有团队/项目成员关系；
- `can_access_resource` 的团队/项目判断可能返回 false，导致用户其实可见的 KB 被漏掉。

因此 4.1/4.4 已改为：个人/组织一次调用，团队/项目逐个带校验后的 scope 头调用，并加短 TTL 缓存与受限并发。

**3. 目录/创建必须显式控制“当前活跃 scope”**

`_rag_kb_identity_headers`（`api/routes.py:12618`）目前总是从 cookie/header 解析并转发 team/project。目录中的个人/组织调用必须能关闭该行为；团队/项目调用必须只使用显式 scope。新增参数或独立 helper 时，所有 scope 都要先经过 membership 校验，不能信任客户端 query 直接透传。

### 10.2 中优先级（实施时一并处理）

**4. 文档数/分块数字段名不一致**

RAG App 通过 `remap_dictionary_keys` 返回 `document_count` / `chunk_count`（`intellect-rag-app/api/utils/api_utils.py:617-618`），而现有前端读取 `doc_num` / `chunk_num`（`static/rag-settings.js:150`）。目录归一化必须同时兼容两套字段名，否则侧边栏计数可能一直不显示；建议顺带修复原设置页 KB 列表的计数显示。

**5. Legacy 私有 KB 的 owner 判断**

旧数据可能把 `owner_user_id` 存成 RAG UUID（tenant_id）而不是 `mem_*`。个人分组不能只比较“等于当前 member_id”，还要兼容 `owner_user_id == tenant_id/fallback_user_id`，或使用 `permission == "me"` 兜底，否则迁移前的私有 KB 会被漏掉或错分。

**6. 分页与网关 query 透传**

- Rust 网关会透传 `page/page_size`（`intellect-gateway/src/platform/api_server.rs:6664-6678`）；
- Python adapter 的 `_handle_kb_list` 忽略请求 query，直接 `client.list_kbs(...)` 使用默认 50 条，且丢弃 `total_datasets`（`intellect-team/plugins/platforms/api_server/adapter.py:6912-6927`）。

实施前需确认线上网关实现；若使用 Python adapter，目录需要改网关或接受“只取默认 50 条”的限制。建议目录接口循环分页并在响应中返回 `total`，避免静默截断。

**7. 创建 KB 的权限取决于网关实现**

Python adapter 的 `POST /v1/rag/knowledge-bases` 要求 profile auth（`_require_profile_auth`），而 WebUI 的 remote client 在多用户模式下优先使用 member token（`api/config.py:133-139`）；Rust 网关则允许带 chat RBAC 的 member 创建。迁移后侧边栏“新建知识库”是否可用，取决于实际网关与部署 token。真机验证时需专门覆盖创建。

**8. 前端状态与加载顺序**

- `loadWikiPanel` 应并行加载 Wiki catalog 与 RAG catalog（`Promise.allSettled`），RAG 网关不可用不能阻塞 WIKI tab；
- 进入 RAG 详情时必须停止 Wiki build 轮询并隐藏 iframe，切回 Wiki 时反之；
- 新 `static/rag-kb-panel.js` 的加载顺序要放在 `panels.js` / `boot.js` 之前，避免启动期函数未定义。

### 10.3 低优先级（评审时明确即可）

**9. `X-Intellect-Tenant` 未透传**

`_rag_kb_identity_headers` 目前不发送 `X-Intellect-Tenant`，依赖网关按成员关系回退。单租户部署没问题；多租户部署可能选中错误租户。建议在实现时明确单租户假设，或从配置/成员关系解析后显式透传。

**10. Tab 文案**

面板头部已是“知识库”，若第一个 tab 字面显示 `WIKI` 会显得重复。建议内部保持 `WIKI/RAG` 标识，显示文案使用本地化“知识库 / RAG”；如果产品明确要求字面 `WIKI`，则按确认保留。
