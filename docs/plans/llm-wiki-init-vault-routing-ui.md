# LLM Wiki 初始化 & Vault Routing 配置 — 设计方案

> 状态：✅ 已实施（2026-06-07）  
> 日期：2026-06-07  
> 关联：`docs/plans/README.md`（LLM Wiki / Quartz Vault Phase 2–3）、`intellect-agent/skills/research/llm-wiki/SKILL.md`

---

## 1. 背景与目标

### 1.1 现状

Insights 面板已有 **LLM Wiki** 状态卡（`GET /api/wiki/status`），展示 scope、条目数、Vault 构建状态，并在 wiki 就绪时提供 **Rebuild Vault** 按钮。

当 wiki 目录不存在时，API 返回 `status: "missing"`、`available: false`，UI 显示 **Unavailable** 徽章，提示用户手动设置 `WIKI_PATH` 或 `skills.config.wiki.path`——**没有一键初始化路径**。

`vault.routing`（`context` | `explicit`）已在 `config.yaml` 中定义并由 `_handle_vault_serve()` 读取，但 WebUI **没有配置入口**，用户只能手改 YAML。

### 1.2 目标

| # | 能力 | 成功标准 |
|---|------|----------|
| G1 | **Wiki 初始化** | 当状态为 Unavailable（`missing`）或部分缺失时，用户可在 UI 一键创建符合 llm-wiki skill 约定的目录骨架 |
| G2 | **`vault.routing` 配置** | 用户可在 Settings 中切换 `context` / `explicit`，保存到 `config.yaml` 后立即生效（无需重启） |
| G3 | **安全与多租户** | 不覆盖已有 wiki、不泄露页面正文、scoped init 尊重 member/team/project 边界 |
| G4 | **与现有流程衔接** | 初始化后可选用现有 `POST /api/wiki/build` 触发首次 Vault 构建 |

### 1.3 非目标（本阶段不做）

- `vault.build_trigger` / `build_schedule` / throttle 等其余 vault 字段的 UI（可预留 API 字段，UI 仅做 routing）
- 交互式 domain 采集后由 Agent 写定制 `SCHEMA.md`（UI 使用通用 starter 模板；深度定制仍通过对话完成）
- Phase 3 全局 vault 从 `static/vault/` 迁移到 `vaults/global/` 的实施本身
- 修复 `has_config` / `toggle_available` 与 `/api/wiki/toggle` 的既有不一致（可作为附带小修，非阻塞）

---

## 2. 面板落点 — 方案对比

### 方案 A：全部放在 Insights

- **优点**：上下文集中，用户看到 Unavailable 即可操作  
- **缺点**：`vault.routing` 是全局实例配置，与「用量分析」语义不符；Settings 用户难以发现

### 方案 B：全部放在 Settings › System

- **优点**：配置类能力统一  
- **缺点**：用户不在 Insights 时看不到 wiki 不可用；初始化是「针对当前 scope 的操作」，与 analytics 卡片耦合更自然

### 方案 C（推荐）：拆分职责

| 功能 | 主面板 | 辅助入口 |
|------|--------|----------|
| Wiki 初始化 | **Insights › LLM Wiki 卡** — `Initialize Wiki` 主 CTA | Settings › System › **LLM Wiki & Vault** 区块重复同一按钮（仅当 unavailable） |
| `vault.routing` | **Settings › System › LLM Wiki & Vault** — 单选 / 分段控件 | Insights 卡 footer 显示当前 routing 模式 +「在 Settings 中修改」链接 |

**推荐理由**：操作型（init、build）放 Insights；实例级配置（routing）放 System，与 Search config、MCP 列表模式一致。

---

## 3. 功能一：LLM Wiki 初始化

### 3.1 「初始化」定义

按 `llm-wiki` skill 的 **Initializing a New Wiki** 节，在目标路径创建：

```
wiki/
├── SCHEMA.md          # 通用 starter（见 §3.4）
├── index.md           # 空 catalog + 创建记录
├── log.md             # 首条 creation 日志
├── raw/
│   ├── articles/
│   ├── papers/
│   ├── transcripts/
│   └── assets/
├── entities/
├── concepts/
├── comparisons/
└── queries/
```

**不**预置实体/概念页面（初始化后 `status: "empty"`，徽章 **Empty**，与现有逻辑一致）。

### 3.2 目标路径解析（新后端 helper）

现有 `_llm_wiki_resolve_scoped_path()` 在 scoped 目录**不存在**时会回退到 global 路径，导致多租户下 Insights 显示的 scope 与真实 init 目标不一致。需新增：

```python
def _llm_wiki_intended_path(
    member_id, team_id, project_id, *, for_init: bool = False
) -> tuple[Path, str, str | None, str]:
    """
    计算「应当」使用的 wiki 路径，不要求目录已存在。
    优先级（for_init=True 时）：
      1. WIKI_PATH env → global（显式覆盖，禁止 tenant init 覆盖 env）
      2. project_id 有效 → {INTELLECT_HOME}/projects/{id}/wiki
      3. team_id 有效     → {INTELLECT_HOME}/teams/{id}/wiki
      4. member_id 有效   → {INTELLECT_HOME}/members/{id}/wiki
      5. skills.config.wiki.path / wiki.path → global
      6. ~/wiki → global
    返回: (path, scope, scope_id, path_source)
    """
```

`GET /api/wiki/status` 应补充字段（见 §5），使 UI 展示的 scope 与 init 目标一致。

### 3.3 API 契约

#### `POST /api/wiki/init`

**请求体**

```json
{
  "scope": "global | project | team | member",
  "scope_id": "optional-slug-or-id",
  "domain": "optional human-readable domain label for SCHEMA.md",
  "trigger_build": true
}
```

- `scope` / `scope_id` 默认从请求上下文（cookie/header）推断，与 `/api/wiki/status` 一致；body 可覆盖（管理员调试）。
- `domain` 可选；缺省写入 `"General knowledge"`。
- `trigger_build` 默认 `true`；若 `vault.build_trigger == "manual"` 则忽略并返回 `build_skipped_reason`。

**成功响应** `200`

```json
{
  "ok": true,
  "status": "empty",
  "scope": "member",
  "scope_id": "abc123",
  "path_hint": "~/.intellect/members/abc123/wiki",
  "files_created": ["SCHEMA.md", "index.md", "log.md", "raw/articles", "..."],
  "build": { "queued": true, "job_key": "..." }
}
```

**错误响应**

| HTTP | 条件 | `error` 示例 |
|------|------|----------------|
| 400 | 路径已存在且含 `SCHEMA.md` 或 `index.md` | `wiki_already_exists` |
| 400 | `scope_id` 含 `..` / `/` 等 | `invalid_scope_id` |
| 403 | 非 owner/admin 初始化他人 scope | `forbidden_scope` |
| 403 | 目标路径落在 forbidden root | `forbidden_path` |
| 500 | 磁盘写入失败 | 异常消息（不含敏感路径细节） |

**鉴权**：与 `POST /api/wiki/toggle`、`POST /api/wiki/build` 同级——已登录 session；scoped init 校验调用者对 `scope_id` 的成员/管理员权限（复用 projects/teams 现有 ACL helper）。

#### 状态 API 扩展

`GET /api/wiki/status` 增加：

```json
{
  "init_available": true,
  "init_block_reason": null,
  "target_path_hint": "~/.intellect/members/x/wiki",
  "has_config": true,
  "enabled": true
}
```

- `init_available`: `status == "missing"` 且目标父目录可写、非 forbidden root；`WIKI_PATH` 已设时仍允许 init 到该路径。
- `init_block_reason`: 不可 init 时的人类可读原因（如 `wiki_exists`、`permission_denied`、`WIKI_PATH_locked`）。
- `enabled` / `has_config`: 从 `skills.config.wiki.enabled` 与 path 配置读取，修复 Insights Enable/Disable 按钮永远不显示的问题。

### 3.4 Starter 模板策略

**原则**：UI 初始化提供**最小可用**骨架，避免 Agent 会话才能创建目录；domain 深度定制仍通过对话 + skill 完成。

- `SCHEMA.md`：从 skill 模板抽取，将 `## Domain` 替换为 `domain` 参数，Tag Taxonomy 使用通用 10 条 starter（Models, People, Concepts, …）。
- `index.md`：标准分节标题 + `## Recent` 空节 + 创建说明一行。
- `log.md`：首条 `## [YYYY-MM-DD] wiki-initialized | webui`。
- 文件内容**不**通过 status API 返回；测试断言 response 中无正文。

**实现位置（已拍板：共享 scaffold）**：

- **Canonical 实现**：`intellect-agent/intellect_cli/wiki_scaffold.py`（或 `intellect_cli/wiki/scaffold.py`）
  - 导出 `init_wiki(path: Path, *, domain: str = "General knowledge") -> InitResult`
  - 内含目录树创建 + `SCHEMA.md` / `index.md` / `log.md` starter 模板（与 `llm-wiki` SKILL.md 对齐）
  - 幂等：已存在的关键文件不覆盖
- **WebUI**：`POST /api/wiki/init` 解析目标路径后 **import 并调用** `intellect_cli.wiki_scaffold.init_wiki`
- **长期**：CLI 可增加 `intellect wiki init` 复用同一函数；Agent skill 初始化步骤也可引用该模块（非本 PR 必须）
- **依赖**：WebUI 已依赖 `intellect_cli.config`；新增 import 不引入新包，仅要求 agent 版本携带该模块

### 3.5 初始化后行为

1. 刷新 Insights 卡（`loadInsights()` / `refreshInsights()`）。
2. 若 `trigger_build` 且 wiki 非空目录结构已就绪：调用现有 `_handle_vault_build` 逻辑入队（与 Rebuild Vault 相同）。
3. Toast：`Wiki initialized. Vault build started.` / `Wiki initialized.`。

### 3.6 Insights UI 变更

**显示条件**：`!status.available && status.init_available`（或 `status === 'missing'`）。

```
┌─────────────────────────────────────────────────────┐
│ LLM Wiki                          [Unavailable]     │
│ Knowledge-base observability · Personal             │
│ No wiki directory found at ~/.intellect/members/…   │
│ ┌─────────────────────────────────────────────────┐ │
│ │ Scope │ Enabled │ Entries │ …                  │ │
│ └─────────────────────────────────────────────────┘ │
│ [Initialize Wiki]  Docs                             │
└─────────────────────────────────────────────────────┘
```

- 点击 **Initialize Wiki** → 轻量确认对话框：
  - 展示 `target_path_hint`（脱敏）
  - 可选输入 **Domain**（placeholder: "e.g. AI research, product notes"）
  - 复选框「Build vault after init」（默认勾选）
- 进行中：按钮 disabled + spinner；防重复提交。
- `init_block_reason` 存在时：显示 muted 说明，无按钮。

**Empty 状态**：不显示 Initialize（目录已存在）；保留 Rebuild Vault。

### 3.7 边界情况

| 场景 | 行为 |
|------|------|
| 目录存在但为空（无 SCHEMA/index） | 视为可 init：`init_available=true`，init 补写缺失文件（幂等：已存在文件 skip） |
| 目录存在且有部分页面但无 SCHEMA | `status: empty` 或 `ready`；**不**提供 init（避免破坏用户数据） |
| `WIKI_PATH` 指向 `/etc` 等 forbidden root | `init_available=false`，`init_block_reason=forbidden_path` |
| 多用户：member A 尝试 init member B | 403 |
| Global `~/wiki` 已存在非 wiki 文件 | 若已有 `SCHEMA.md`/`index.md` → 拒绝；否则补 scaffold |
| Docker / 只读 home | 写入失败 → 500 + 明确错误 |

---

## 4. 功能二：`vault.routing` 配置

### 4.1 配置语义（已有实现）

```yaml
vault:
  routing: context   # 默认
  # routing: explicit
```

| 值 | `/vault/` 行为 |
|----|----------------|
| `context` | 按当前 project → team → member 上下文 302 到 `/vault/p|t|m/...` |
| `explicit` | `/vault/` 仅服务 global vault；scoped 需显式路径 |

读取点：`_vault_config()` → `_handle_vault_serve()`，**每次请求**合并 defaults，故保存后无需重启。

### 4.2 API 契约

#### `GET /api/vault/config`

```json
{
  "routing": "context",
  "build_trigger": "auto",
  "build_schedule": "0 * * * *",
  "build_throttle_seconds": 600,
  "build_timeout_seconds": 300,
  "defaults_applied": ["build_schedule"]
}
```

返回 merged 值 + 哪些字段来自 default（便于 UI 标注）。

#### `PATCH /api/vault/config`

**请求体**（本阶段仅接受 `routing`；其余字段忽略并返回 400 若传入未知键，防止误写）

```json
{ "routing": "explicit" }
```

**成功**

```json
{ "ok": true, "routing": "explicit" }
```

**实现模式**：对齐 `POST /api/search/config` — `_load_config()` → 更新 `cfg["vault"]["routing"]` → `intellect_cli.config.save_config` → `reload_config()`。

**鉴权**：已登录；建议限制为 **instance admin / owner**（与修改 `config.yaml` 的敏感项一致）。若当前无统一 admin 角色，首版可与 wiki toggle 相同（任意已登录 loopback 用户），文档标注后续收紧。

### 4.3 Settings › System UI

在 MCP Servers 区块**上方**新增：

```
── LLM Wiki & Vault ──────────────────────────────
Vault URL routing
  ○ Context-aware — /vault/ opens your active project/team wiki
  ○ Explicit only — /vault/ opens global wiki; use /vault/p/… for scoped

[Save routing]   (或并入现有 Save Settings — 推荐独立即时保存，与 search config 一致)

Routing affects all users on this instance. Changes apply immediately.

(当 wiki unavailable 时显示 Initialize Wiki 按钮，调用同一 init 流程)
```

**控件**：两个 radio 或 segmented control；变更后调用 `PATCH /api/vault/config`，成功 toast。

**Insights 联动**：wiki 卡 footer 增加一行小字：`Vault routing: Context-aware` + 链接 `openSettings('system')`（若已有 helper）。

### 4.4 i18n

新增 keys（`static/i18n.js`，全 locale 至少 en + zh-Hans）：

| Key | EN 示例 |
|-----|---------|
| `wiki_init_btn` | Initialize Wiki |
| `wiki_init_confirm_title` | Create wiki directory? |
| `wiki_init_confirm_body` | This will create the standard LLM Wiki folder structure at {path}. |
| `wiki_init_domain_label` | Domain (optional) |
| `wiki_init_build_after` | Build vault after initialization |
| `wiki_init_success` | Wiki initialized. |
| `vault_routing_title` | Vault URL routing |
| `vault_routing_context` | Context-aware |
| `vault_routing_context_desc` | `/vault/` opens the wiki for your active project or team. |
| `vault_routing_explicit` | Explicit paths only |
| `vault_routing_explicit_desc` | `/vault/` opens the global wiki; scoped wikis use `/vault/p/…`, `/vault/t/…`, or `/vault/m/…`. |
| `vault_routing_saved` | Vault routing saved. |

---

## 5. 数据流（总览）

```mermaid
sequenceDiagram
    participant U as User
    participant I as Insights Card
    participant S as Settings System
    participant API as WebUI API
    participant FS as Filesystem
    participant CFG as config.yaml

    U->>I: Open Insights
    I->>API: GET /api/wiki/status
    API-->>I: missing, init_available=true
    U->>I: Initialize Wiki
    I->>API: POST /api/wiki/init
    API->>FS: mkdir + write SCHEMA/index/log/raw/...
    API->>API: optional POST build queue
    API-->>I: ok, status=empty
    I->>I: refresh card → Empty + Rebuild Vault

    U->>S: Open System settings
    S->>API: GET /api/vault/config
    API->>CFG: read vault.routing
    API-->>S: routing=context
    U->>S: Select explicit + Save
    S->>API: PATCH /api/vault/config
    API->>CFG: write vault.routing
    API->>API: reload_config()
    API-->>S: ok
```

---

## 6. 文件改动清单（实现阶段）

| 区域 | 文件 | 改动 |
|------|------|------|
| API | `api/routes.py` | `POST /api/wiki/init`；`GET/PATCH /api/vault/config`；扩展 `_build_llm_wiki_status` |
| Agent | `intellect-agent/intellect_cli/wiki_scaffold.py` | **共享** `init_wiki()` + starter 模板 |
| API | `api/routes.py` 或薄封装 `api/wiki_init.py` | `_llm_wiki_intended_path`；init 路由委托 agent scaffold |
| UI | `static/panels.js` | `_renderLlmWikiStatus` init 按钮；`initLlmWiki()`；`loadVaultConfig()` / `saveVaultRouting()` |
| UI | `static/index.html` | Settings System 新 section `#vaultConfigCard` |
| UI | `static/style.css` | routing 控件、init 对话框（若需） |
| i18n | `static/i18n.js` | 新 keys |
| 测试 | `tests/test_wiki_init.py` | scaffold、幂等、forbidden path、ACL |
| 测试 | `tests/test_vault_config_api.py` | GET/PATCH routing、reload |
| 测试 | `tests/test_issue1257_llm_wiki_status.py` | 扩展 status 字段断言 |
| 文档 | `CHANGELOG.md` | 用户可见条目 |

---

## 7. 测试计划

### 7.1 自动化

- `_llm_wiki_intended_path`：project/team/member/global 各一条；env override 优先。
- `POST /api/wiki/init`：创建完整树；二次 init 返回 400；response 无 markdown 正文。
- Forbidden root / `invalid_scope_id` 拒绝。
- `PATCH /api/vault/config`：`explicit` 持久化；`GET` 回读；非法值 400。
- `_handle_vault_serve` 集成：routing 切换后 `/vault/` 重定向行为不变（现有测试可扩）。

### 7.2 手动 QA

1. 孤立 `INTELLECT_HOME` 下 member wiki 不存在 → Insights Unavailable → Initialize → Empty → Rebuild Vault → Browse Vault 可打开。
2. `routing: explicit` 后，登录用户访问 `/vault/` 落在 global，不自动跳转 project。
3. `routing: context` 恢复后，有 active project 时 `/vault/` 跳转 `/vault/p/{slug}/`。
4. 窄屏 / 移动端 Insights 卡按钮可点。
5. zh-Hans locale 文案完整。

---

## 8. 实施分期

| 阶段 | 内容 | 估时 |
|------|------|------|
| **P0** | `_llm_wiki_intended_path` + status 扩展 + `POST /api/wiki/init` + Insights 按钮 | 1 PR |
| **P1** | `GET/PATCH /api/vault/config` + Settings UI + i18n | 1 PR |
| **P2** | Settings 镜像 init 按钮 + Insights routing 摘要 + ACL 收紧（若需要） | 可选 follow-up |

---

## 9. 开放问题（评审时确认）

1. **Global init 是否自动写入 `skills.config.wiki.path`？**  
   - 建议：若当前无任何 path 配置且 init 到 `~/wiki`，可选 `write_config_path: true` 写入 config，避免下次仍显示 missing。默认 **true**（仅 global scope）。

2. **Init 是否必须弹 domain 输入？**  
   - 建议：可选字段，默认通用 domain，降低摩擦。

3. **`vault.routing` 修改权限**  
   - 建议首版：任意已登录用户（与 toggle 一致）；若 multi-tenant 上线后收紧为 owner/admin。

4. **是否与 intellect-agent 共享 init 模块？**  
   - ✅ **已实施**：`intellect_cli/wiki_scaffold.py` + `tests/intellect_cli/test_wiki_scaffold.py`；WebUI `POST /api/wiki/init` 调用 `init_wiki()`。

---

## 10. 源码分析：团队 / 项目级 LLM Wiki 现状（2026-06-07）

> 结论：**路径约定与 Vault 服务已具备，但「按租户隔离的 wiki 实例」尚未端到端打通；目录不会自动创建，WebUI 与 Agent 解析行为不一致。**
>
> **后续：** 可执行改进方案见 [`llm-wiki-scoped-path.md`](llm-wiki-scoped-path.md) v2（运行时注入、Global Wiki RBAC、Skill 更新策略、P0 联合 PR、已拍板项）。

### 10.1 已具备的能力

| 层级 | 约定路径 | Agent `WIKI_PATH` | Vault 静态站输出 | Vault URL |
|------|----------|-------------------|------------------|-----------|
| Project | `{INTELLECT_HOME}/projects/{slug}/wiki/` | ✅ 有 active project 时指向此路径 | `vaults/projects/{slug}/` | `/vault/p/{slug}/` |
| Team | `{INTELLECT_HOME}/teams/{slug}/wiki/` | ✅ 有 active team 时指向此路径 | `vaults/teams/{slug}/` | `/vault/t/{slug}/` |
| Member | `{INTELLECT_HOME}/members/{id}/wiki/` | ✅ 有 member 时指向此路径 | `vaults/members/{id}/` | `/vault/m/{id}/` |
| Global | `~/wiki` 或 config | ✅ fallback | `static/vault/` 或 `vaults/global/` | `/vault/` |

依据：

- **Agent** `agent/runtime_context.py` → `_resolve_wiki_path()`：有 `project_id` / `team_id` / `member_id` 时**直接返回对应 wiki 路径，即使目录尚不存在**（便于 Agent 首次写入时创建）。
- **WebUI** `api/routes.py` → `_llm_wiki_resolve_scoped_path()`：仅当 scoped 目录**已存在**时才选用；否则回退 global（`WIKI_PATH` env → config → `~/wiki`）。
- **WebUI** `_handle_vault_serve()`：`vault.routing: context` 时 `/vault/` 按 project → team 302 重定向。
- **WebUI** `_vault_dir_for_scope()`：scoped vault 输出目录映射正确。
- **文档 / Skill**：`llm-wiki/SKILL.md` 与 `docs/plans/README.md` Phase 1–2 已记录多租户路径。

### 10.2 尚未具备 / 有缺口的部分

1. **无自动建目录**  
   创建 team/project/member 时**不会**创建 `wiki/` 子目录；需用户、Agent 写入或 UI init 显式创建。

2. **WebUI 状态与 Agent 行为不一致**  
   用户已选 active project，但 `projects/{slug}/wiki/` 不存在时：
   - Agent 会话：`WIKI_PATH` 仍指向 project wiki（可写时自动 mkdir）
   - Insights `GET /api/wiki/status`：scope 显示 **global**，徽章常为 **Unavailable**（看 global 路径是否存在）

3. **`POST /api/wiki/build` wiki 路径 bug**  
   `_handle_vault_build()` 从上下文解析 `scope`/`scope_id`，但 `wiki_path` 调用 `_llm_wiki_resolve_scoped_path()` **未传入** `member_id`/`team_id`/`project_id`，可能用 global wiki 去构建 scoped vault。

4. **`vault-builder` 插件未传 runtime context**  
   `plugins/vault-builder/__init__.py` 中 `_resolve_wiki_path()` 调用 `runtime_context._resolve_wiki_path()` **无参数**，`runtime_ctx=None` 时落到 `~/wiki`，scoped 自动构建基本无效。

5. **无 scoped 自动化测试**  
   `tests/test_issue1257_llm_wiki_status.py` 仅覆盖 global `WIKI_PATH`；无 project/team/member fixture 测试。

6. **无独立管理 UI**  
   除 Insights scope 徽章与 Vault 链接外，Settings / Teams / Projects 面板**没有** per-tenant wiki 配置或 init 入口。

### 10.3 对 init 设计的影响

- **必须**新增 `_llm_wiki_intended_path()`（或 WebUI 复用/对齐 agent `_resolve_wiki_path(runtime_ctx, …)`），使 status / init / build 三者目标路径一致。
- **init 应支持** `scope: project | team | member`，在 `{INTELLECT_HOME}/{projects|teams|members}/{id}/wiki/` 调用共享 `intellect_cli.wiki_scaffold.init_wiki()`。
- **建议顺带修复**：`_handle_vault_build` 与 status API 传入相同租户上下文；vault-builder 传入 session `runtime_ctx`（可作为 follow-up PR，不阻塞 init UI）。
- **共享 scaffold 放置于 agent**：`_resolve_wiki_path` 与 `init_wiki` 同包，避免两套路径逻辑分叉。

---

## 11. 评审结论

- [ ] 面板落点（方案 C）批准  
- [ ] API 形状批准  
- [ ] 开放问题 §9 拍板  
- [ ] 可进入 `writing-plans` / 实现
