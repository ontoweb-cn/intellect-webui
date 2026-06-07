# Wiki / Vault 浏览面板 — 设计方案与测试计划

> 状态：✅ P1 已实现（P2 待办）  
> 日期：2026-06-07  
> 关联：`docs/plans/README.md`、`docs/plans/llm-wiki-init-vault-routing-ui.md`、`docs/plans/insights-scoped-analytics.md`、`docs/UIUX-GUIDE.md`、`intellect_cli/vault_build.py`

---

## 1. 需求摘要

| # | 需求 | 说明 |
|---|------|------|
| R1 | **左侧 Rail 增加 Wiki 图标** | 与 Chat / Kanban / Skills 同级入口 |
| R2 | **中间侧栏列出作用域** | 按 **个人 / 团队 / 项目** 分组；团队、项目显示**可读名称**（非仅 slug） |
| R3 | **右侧主区展示 Vault** | 选中某一作用域后，在主内容区嵌入已构建的 Quartz Vault |
| R4 | **构建中状态** | 未构建或正在构建时，显示说明 + 进度（在现有能力下尽量做确定性进度；否则分阶段/indeterminate） |
| R5 | **构建完成后自动展示** | 轮询 job 状态，完成后加载 iframe |

术语对齐（与本仓库布局一致）：

- **Rail**：最左竖条图标栏  
- **侧栏 Panel**（`panelWiki`）：Rail 右侧、会话列表同级的第二列 — 用户所称「中间 Panel」  
- **主区**（`mainWiki`）：侧栏右侧宽区域 — 用户所称「右边」Vault 展示区  
- **Workspace 右栏**（`rightpanel`）：本阶段**不占用**，保持文件树；Vault 在 `mainWiki` 全宽展示

---

## 2. 背景与可复用能力

### 2.1 已有后端

| 能力 | 位置 |
|------|------|
| Wiki 路径解析（project → team → member → global） | `intellect_cli.wiki_scaffold.resolve_wiki_target` |
| Wiki 状态元数据 | `GET /api/wiki/status`（单作用域，请求上下文） |
| Vault 静态站 | `GET /vault/`、`/vault/p/{slug}/`、`/vault/t/{slug}/`、`/vault/m/{id}/` |
| 触发构建 | `POST /api/wiki/build` |
| 构建 job 状态 | `GET /api/wiki/build/status?scope=&scope_id=&job_id=` |
| 作用域访问控制 | `_vault_access_check()` |
| 多租户 wiki 发现 | `discover_vault_build_targets()` |
| 团队 / 项目列表与名称 | `GET /api/teams`、`GET /api/member-projects`（members API） |

### 2.2 已有前端模式

- **Skills / Memory**：`panelSkills` 列表 + `mainSkills` 详情 — **本功能对齐此模式**
- **Insights**：Wiki 状态卡 + Rebuild 按钮 — 逻辑可抽到共享 `wiki.js` / `vault.js`
- **Kanban**：侧栏筛选 + 主区大画布 — 可参考 SSE/轮询

### 2.3 缺口

| 缺口 | 影响 |
|------|------|
| 无 **Wiki 面板** Rail / panel / main 壳 | R1–R3 |
| 无 **多作用域目录 API**（一次返回个人+团队+项目） | R2 |
| 构建 **无逐步进度**（subprocess 一次性完成） | R4 只能分阶段或 indeterminate |
| 无 **Vault 是否已构建** 的统一探测（除 `index.html` 存在性） | R3、R4 |
| iframe 内 Quartz 与 WebUI **CSP / base path** 需验证 | R3 |

---

## 3. 信息架构与交互

### 3.1 布局线框

```
┌──┬──────────────┬────────────────────────────────────────┬─────────────┐
│R │ panelWiki    │ mainWiki                               │ rightpanel  │
│a │              │                                        │ (workspace) │
│i │ ▼ Personal   │  ┌─ Header: Acme Team Wiki ─────────┐ │  unchanged  │
│l │   · You      │  │ [Rebuild] [Open tab] [Init wiki]  │ │             │
│  │ ▼ Teams      │  ├──────────────────────────────────┤ │             │
│W │   · Acme Eng │  │                                  │ │             │
│i │   · Design   │  │   <iframe src="/vault/t/acme/">  │ │             │
│k │ ▼ Projects   │  │                                  │ │             │
│i │   · webui    │  │                                  │ │             │
│  │              │  └──────────────────────────────────┘ │             │
└──┴──────────────┴────────────────────────────────────────┴─────────────┘
```

### 3.2 侧栏分组规则

| 分组 | 行内容 | 数据来源 | 可见性 |
|------|--------|----------|--------|
| **Personal** | 当前成员 display_name 或「My Wiki」 | `resolve_member_id` + wiki status | 始终 1 行 |
| **Teams** | 团队 **display_name**（副标题 slug） | `GET /api/teams` 过滤当前用户所属团队 | members 关闭时隐藏整组 |
| **Projects** | 项目 **name**（副标题 slug） | `GET /api/member-projects` | projects 关闭时隐藏 |

每行附带状态徽章（见 §3.4）。

**默认选中**：个人行；若个人 wiki `missing` 且仅有一个 project 有 wiki，可选智能选中（P2 优化）。

### 3.3 主区状态机

```mermaid
stateDiagram-v2
  [*] --> Loading
  Loading --> MissingWiki: wiki 目录不存在
  Loading --> NoVault: wiki 有内容, vault 未构建
  Loading --> Building: job queued/running
  Loading --> Ready: index.html 存在且无活跃 job
  Loading --> Failed: 最近 job failed
  MissingWiki --> Building: 用户 Init + build
  NoVault --> Building: 用户 Rebuild
  Building --> Ready: job done + index 存在
  Building --> Failed: job failed
  Ready --> Building: 用户 Rebuild
  Failed --> Building: 用户 Retry
```

| 状态 | UI |
|------|-----|
| `loading` | 侧栏骨架 + 主区 spinner |
| `missing_wiki` | 空态文案 + **Initialize Wiki**（复用 `initLlmWiki()`） |
| `no_vault` | 「Wiki 已就绪，Vault 尚未构建」+ **Build Vault** |
| `building` | 标题 + 说明 + **进度条**（§3.5）+ 可选取消（P2） |
| `ready` | 全高 `iframe` 加载 `/vault/{type}/{id}/` |
| `failed` | 错误摘要 + **Retry** + 链接 Logs |
| `forbidden` | 无权访问该作用域 vault |

### 3.4 行级徽章

| 徽章 | 条件 |
|------|------|
| `Ready` | `vault/index.html` 存在且 wiki 有页面 |
| `Building` | 当前 scope 有 `queued`/`running` job |
| `Empty` | wiki 无 entity 页 |
| `Missing` | wiki 目录不存在 |
| `Stale`（P2） | wiki mtime 新于 vault last_built |

### 3.5 进度条策略（现实约束）

当前 `quartz/build.sh` 通过 `subprocess.run(capture_output=True)` 执行，**无流式百分比**。

| 阶段 | 建议 UI | 依据 |
|------|---------|------|
| P1 | **分阶段步进条** | `queued` → 15%，`running` → 15–90%（时间估算 `build_timeout_seconds` 线性外推），`done` → 100% |
| P1 | 副文案 | `Building vault… (running 42s)` |
| P2 | **Indeterminate** 条 + 解析 `build.sh` stdout 关键字（若改为 `Popen` 流式） | 需改 `routes.py` `_run_build` |
| P2 | WebSocket/SSE `GET /api/wiki/build/stream?job_id=` | 可选 |

**不承诺** P1 精确百分比；文案明确「估算进度」。

### 3.6 自动刷新

- 选中作用域后：`loadWikiVaultViewer(scope)`
- 若 `building`：`setInterval` 每 **2s** 调 `GET /api/wiki/build/status?scope&scope_id`（或 `job_id`）
- `done` 且探测到 `index.html`：停轮询，`iframe.src = vaultUrl`
- 离开 Wiki 面板：清除 timer（同 Kanban ` _kanbanStopPolling`）

---

## 4. API 设计

### 4.1 新增 `GET /api/wiki/catalog`

一次返回当前用户可见的 Wiki/Vault 目录（侧栏数据源）。

**Query（可选）**

| 参数 | 说明 |
|------|------|
| `include_empty` | `1` 时包含无 wiki 的团队/项目，默认 `1` |

**响应（示例）**

```json
{
  "ok": true,
  "personal": {
    "scope": "member",
    "scope_id": "a1b2c3…",
    "label": "Simon",
    "wiki": { "status": "ready", "page_count": 12, "init_available": false },
    "vault": {
      "built": true,
      "last_built_at": "2026-06-07T10:00:00Z",
      "url": "/vault/m/a1b2c3…/",
      "build": { "status": "idle", "job_id": null }
    }
  },
  "teams": [
    {
      "scope": "team",
      "scope_id": "acme-eng",
      "label": "Acme Engineering",
      "wiki": { "status": "missing", "init_available": true },
      "vault": { "built": false, "url": "/vault/t/acme-eng/", "build": { "status": "running", "job_id": "build_abc" } }
    }
  ],
  "projects": [ "…" ],
  "global": {
    "scope": "global",
    "scope_id": null,
    "label": "Global",
    "visible": false
  }
}
```

**实现要点**

- 服务端：`resolve_member_id` → 团队/项目列表（复用 members store）→ 对每个 target 调共享 `_build_llm_wiki_status(member, team, project)` + vault 目录探测 + 活跃 job 查询
- **权限**：团队/项目行过滤 `_vault_access_check`；无权限的不返回或 `visible: false`
- **global 行**：仅 owner/admin 或单用户模式显示（可配置，默认 P2）

### 4.2 扩展 `GET /api/wiki/build/status`

增加字段（向后兼容）：

```json
{
  "last_built_at": "…",
  "vault_built": true,
  "current_job": {
    "job_id": "…",
    "status": "running",
    "started_at": "…",
    "progress_phase": "quartz_build",
    "progress_pct": 45
  }
}
```

`progress_pct` P1 由服务端按 `started_at` 与 `build_timeout_seconds` 估算。

### 4.3 复用现有端点

| 操作 | 端点 |
|------|------|
| 初始化 wiki | `POST /api/wiki/init` |
| 触发构建 | `POST /api/wiki/build` body `{ scope, scope_id }` |
| 浏览 vault | iframe `src` → 同源 `/vault/...` |

---

## 5. 前端实现计划

### 5.1 文件与注册

| 文件 | 变更 |
|------|------|
| `static/index.html` | Rail + mobile nav Wiki 按钮；`panelWiki`；`mainWiki` |
| `static/wiki-panel.js`（新） | `loadWikiPanel()`、`renderWikiCatalog()`、`selectWikiScope()`、`pollVaultBuild()` |
| `static/panels.js` | `switchPanel('wiki')`；`showing-wiki` class |
| `static/style.css` | `.wiki-catalog`、`.wiki-vault-frame`、`.wiki-build-progress` |
| `static/i18n.js` | `tab_wiki`、`wiki_*` 文案 |
| `api/routes.py` | `GET /api/wiki/catalog`、build status 扩展 |

Rail 图标建议：打开的书本 + 节点图（与 Insights 柱状图区分），或复用 Lucide `book-open`。

**位置**：Rail 上放在 **Insights 之前**（与知识/wiki 语义相邻）。

### 5.2 `switchPanel('wiki')` 行为

1. 激活 `panelWiki` / `mainWiki`；`main` 增加 `showing-wiki`
2. 调用 `loadWikiPanel()`
3. 可选：窄屏自动折叠 workspace `rightpanel`（与 Kanban 一致，读取现有 `toggleWorkspacePanel`）
4. 离开 wiki：停止 build 轮询

### 5.3 iframe 与安全

- **同源**：`iframe.src = location.origin + vaultUrl`（尊重 subpath `base href`）
- **CSP**：确认 `frame-src 'self'` 允许 `/vault/`（现有 CSP 需 grep 验证）
- **sandbox**（可选）：`sandbox="allow-scripts allow-same-origin allow-popups"` — Quartz 需要 JS
- **链接**：主区 header「在新标签打开」→ `window.open(vaultUrl)`

### 5.4 与 Insights 的关系

| 区域 | 职责 |
|------|------|
| **Wiki 面板** | 浏览 Vault、按作用域切换、构建状态 |
| **Insights** | 用量统计、Wiki 状态摘要、Rebuild 快捷入口 |

避免重复：Insights 卡可保留「Open Wiki panel →」链接，逐步弱化内嵌 rebuild（P2）。

---

## 6. 权限与多用户

| 场景 | 行为 |
|------|------|
| 单用户、members 关闭 | 仅 Personal + 可选 Global |
| 普通 member | Personal + 所属 teams/projects |
| owner/admin | 同上；Global 行可配置可见 |
| 访问他人 member vault | 侧栏不列出；直接 URL 仍被 `_vault_access_check` 拒绝 |
| 未登录 + auth 开启 | 401，与现有 API 一致 |

---

## 7. 实现分期

| 阶段 | 交付 | 预估 |
|------|------|------|
| **P1a** | Rail + 空壳 panel/main + `GET /api/wiki/catalog`（personal only） | 1 PR |
| **P1b** | 团队/项目分组 + 显示名称 + 权限过滤 | 1 PR |
| **P1c** | 主区 iframe + `no_vault` / `ready` 状态 | 1 PR |
| **P1d** | 构建触发 + 分阶段进度条 + 轮询自动展示 | 1 PR |
| **P2a** | `missing_wiki` Init、Global 行、Stale 徽章 | 1 PR |
| **P2b** | 构建 stdout 流式进度（改 subprocess） | agent + webui |
| **P2c** | 移动端：主区全屏 vault，侧栏抽屉 | 1 PR |

**跨仓库**：`discover_vault_build_targets` 可抽到 catalog 聚合以减少重复扫描。

---

## 8. 测试方案

### 8.1 自动化（pytest）

| ID | 用例 | 文件 |
|----|------|------|
| T1 | `GET /api/wiki/catalog` 单用户返回 `personal` | `tests/test_wiki_catalog_api.py` |
| T2 | 两成员：A 只见 A 的 personal，不见 B 的 member vault | 同上 |
| T3 | 团队成员只见所属 team 行，display_name 正确 | 同上 |
| T4 | 非项目成员无该项目行 | 同上 |
| T5 | `vault.built` 与磁盘 `vaults/.../index.html` 一致 | 同上 |
| T6 | 构建中 `current_job.status=running` 时 `vault.built` 仍为 false | `tests/test_wiki_build_status.py` |
| T7 | `handle_get` 注册 `/api/wiki/catalog` | 源码/路由测试 |
| T8 | `_vault_access_check` 拒绝跨 member 访问 | 已有 + 扩展 |

**夹具**：隔离 `INTELLECT_HOME` / `INTELLECT_WEBUI_STATE_DIR`；mock `quartz/build.sh` 快速成功/失败。

### 8.2 前端（轻量）

| ID | 用例 | 方式 |
|----|------|------|
| T9 | `switchPanel('wiki')` 注册，`panelWiki`/`mainWiki` 存在 | `tests/test_wiki_panel_shell.py` 读 html/js |
| T10 | 选中 team 行更新 `iframe.src` | jsdom 或 browser-smoke 扩展 |
| T11 | 构建轮询在 `done` 后停止 | mock `fetch` |

### 8.3 手动 QA 清单

**环境**：`bootstrap.py` + 可选 `members.enabled` + 至少 1 team、1 project。

1. **Rail**：点击 Wiki 图标 → 侧栏显示三组（或单用户仅 Personal）。
2. **名称**：团队行显示配置中的 display name，非 slug。
3. **Personal Ready**：选中个人 → 主区 iframe 加载 Quartz 首页，内链可点。
4. **No vault**：删除 `vaults/members/.../index.html` → 显示 Build + 点击后进入 building。
5. **Progress**：构建中显示进度条与文案；完成后自动出现站点（≤30s 内，视 wiki 大小）。
6. **Failed**：破坏 `build.sh` 权限 → failed 态 + Retry 可再次排队。
7. **Missing wiki**：无 wiki 目录 → Init 流程与 Insights 一致。
8. **权限**：成员 A 不可在 catalog 中看到成员 B 的 personal 行。
9. **Subpath**：挂载在 `/intellect/` 时 iframe 与「新标签打开」URL 正确。
10. **窄屏 / 移动**：侧栏可折叠，iframe 可用。
11. **离开面板**：构建中切换至 Chat，轮询停止（无后台泄漏）。

### 8.4 非功能

| 项 | 目标 |
|----|------|
| catalog API | p95 < 500ms（10 teams / 20 projects） |
| 轮询 | 单作用域最多 1 个 2s interval |
| iframe | 不阻塞主线程；加载失败有错误态 |
| a11y | 侧栏行 `role="treeitem"`，进度 `role="progressbar"` + `aria-valuenow` |

---

## 9. 开放问题（评审用）

| # | 问题 | 倾向 |
|---|------|------|
| Q1 | 是否在 Wiki 面板显示 **Global** wiki？ | P2；默认隐藏，owner 可见 |
| Q2 | 构建是否 **自动触发**（选中 missing vault 时）？ | 否；显式 Build/Init 按钮 |
| Q3 | 是否占用 **rightpanel** 显示 vault？ | 否；用 `mainWiki`，保留 workspace |
| Q4 | Quartz 主题是否与 WebUI skin 联动？ | P3；iframe 内独立主题 |
| Q5 | catalog 是否包含 **无 wiki 的空团队**？ | 默认包含，徽章 `Missing`，避免「团队消失」困惑 |

---

## 10. 文档与发布

- 更新 `docs/webui-vs-dashboard.zh-CN.md` §WebUI 独有 — 增加 **Wiki 面板**
- 更新 `CHANGELOG.md` 首个可用户可见 PR
- `TESTING.md` 追加 Wiki 面板手测小节

---

## 11. 与 Insights 分层统计的边界

| 功能 | Wiki 面板 | Insights |
|------|-----------|----------|
| 浏览 Vault | ✅ 主职责 | 仅链接 |
| 用量 / Token | ❌ | ✅ |
| 按作用域列表 wiki | ✅ catalog | 单上下文 status |
| 构建进度 | ✅ 主职责 | 摘要徽章 |

两者可共享 `GET /api/wiki/catalog` 的子集字段，避免双份扫描逻辑（抽取 `api/wiki_catalog.py`）。
