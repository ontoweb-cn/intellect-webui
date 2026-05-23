# Intellect WebUI 与 Agent Dashboard 对照

[English](webui-vs-dashboard.md)

本文对比 **Intellect WebUI**（本仓库，默认 `http://127.0.0.1:9119`）与
[intellect-agent](https://github.com/nousresearch/intellect-agent) 中 `web/` 自带的
**Intellect Agent 网页控制台**（`intellect dashboard`，默认 `http://127.0.0.1:9009`）。

二者是**互补**关系，而非互相替代：WebUI 是主要的 **聊天 + 工作区** 客户端；Agent Dashboard 是
**安装与运维控制台**（完整 `config.yaml` / `.env`、Gateway 概览、插件 Tab、可选嵌入式 TUI）。
需要时请直接访问 `http://127.0.0.1:9009` — WebUI 不会嵌入或链接到 Dashboard。

Agent 侧 Dashboard 行为详见上游文档：
[Web Dashboard](https://intellect-agent.nousresearch.com/docs/user-guide/features/web-dashboard)。

**图例**

| 符号 | 含义 |
|------|------|
| **主** | 该产品下的主要 / 首选入口 |
| **辅** | 有入口但能力较弱或只读 |
| **—** | 该产品无对等界面 |

---

## 导航速查

| 能力 | WebUI 面板 / 区域 | Agent Dashboard 路由 |
|------|-------------------|----------------------|
| 聊天 | **Chat**（主） | `/chat`（可选 PTY TUI） |
| 定时任务 | **Tasks** | `/cron` |
| 看板 | **Kanban**（侧栏内置） | `/kanban`（插件 Tab） |
| 技能 | **Skills** | `/skills` |
| 记忆文件 | **Memory** | — |
| 工作区注册 | **Spaces** | — |
| Agent 配置档案 | **Profiles** | `/profiles` |
| 会话内 Todo | **Todos** | — |
| 用量（WebUI 会话） | **Insights** | — |
| 用量（Agent 会话） | — | `/analytics` |
| 日志 | **Logs** | `/logs` |
| WebUI 偏好设置 | **Settings** | — |
| 完整配置 / 密钥 | 部分（Settings、引导） | `/config`、`/env` |
| 会话库 / 全文搜索 | 侧栏（偏聊天） | `/sessions` |
| 模型中心 | 输入区 + Settings | `/models` |
| 插件 | Settings → Plugins（只读） | `/plugins` + 插件 Tab |
| 成员 / 团队 | **Members** / **Teams** 面板 + `/api/members/*`（内嵌 agent 库）；OAuth/开发 session 首次登录强制设密弹层 | `/members` |
| 文档浏览 | — | `/docs` |
| 成就（插件） | — | `/achievements` |

---

## WebUI 独有

在 WebUI 中存在、且 Agent Dashboard **没有**对等页面的功能。

| 功能域 | 说明 | 入口 |
|--------|------|------|
| **原生 Web 聊天** | 三栏 SSE 聊天：流式输出、工具卡、审批/澄清弹窗、编辑/重试/分支/压缩等；对标 CLI，**不是** Dashboard 的 PTY TUI。 | `panelChat`，`/api/chat/*` |
| **会话侧栏** | 列表、搜索、项目分组、标签、复制/删除/清空、导入导出、会话级 profile/workspace。 | `sessions.js`，`/api/sessions*` |
| **工作区（Spaces）** | 注册/切换工作区；右侧文件树、预览、增删改、Git 状态。 | `workspaces` 面板，`workspace.js`，`/api/workspaces*`、`/api/file*` |
| **Memory 编辑** | 在浏览器中编辑 `MEMORY.md`、`USER.md`。 | `memory` 面板，`/api/memory*` |
| **Insights 用量** | 基于 WebUI 本地会话索引的统计（非 Dashboard Analytics API）。 | `insights` 面板，`GET /api/insights` |
| **Todos（当前任务）** | 从**当前打开会话**的工具消息中解析 agent 内置 todo 列表。 | `todos` 面板，`loadTodos()`（无独立 REST） |
| **Kanban（一等公民）** | 独立侧栏面板 + SSE 实时更新；与 agent kanban 插件**共用**数据库。 | `kanban` 面板，`/api/kanban/*` |
| **首次运行引导** | Provider、OAuth、就绪检测向导。 | `onboarding.js`，`/api/onboarding/*` |
| **Intellect 控制中心** | 侧栏底部弹窗：外观、偏好、会话导入导出、WebUI 密码等。 | `boot.js`，Settings |
| **Composer 输入区** | 模型/Profile/工作区、上下文环、附件、语音输入、斜杠命令。 | `ui.js`，`commands.js` |
| **聊天内审批 / 澄清** | SSE 推送，无需离开聊天界面。 | `/api/approval/*`、`/api/clarify/*` |
| **工作区终端** | 针对当前工作区的嵌入式终端（非全屏 TUI Chat）。 | `/api/terminal/*` |
| **WebUI 专属设置** | 皮肤、TTS、通知、API 脱敏、更新横幅等。 | `settings.json`，Settings 各 Tab |
| **插件（只读）** | 列出已装插件与注册的 hooks；**不能**安装或配置插件。 | Settings → Plugins，`GET /api/plugins` |

---

## 共有（两边都有，体验不同）

两侧都读写 `~/.intellect`（及 profile 目录）下的同一套 agent 状态，但 UI 与 API 层不同。

| 功能域 | WebUI | Agent Dashboard | 共享后端 |
|--------|-------|-----------------|----------|
| **对话** | **主**：HTML + SSE | **辅**：可选 PTY + xterm（`--tui` 或 `INTELLECT_DASHBOARD_TUI=1`） | 同一 agent 运行时 |
| **会话** | **主**：以聊天为中心的侧栏 | **主**：全库浏览、FTS 搜索、展开历史、▶ 恢复到 TUI | 同一会话存储 |
| **Cron** | **主**：Tasks 面板 | **主**：`/cron` | 同一套定时任务 |
| **Skills** | 浏览、搜索、**编辑/保存/删除** 技能文件 | 浏览、搜索、**开关启用**、Toolset 状态 | `~/.intellect/skills/` |
| **日志** | Logs 面板 | `/logs` | 同一日志文件 |
| **Profiles** | Profiles 面板（含 gateway 状态点） | `/profiles` | 同一 profile 机制 |
| **模型 / Provider** | Composer + Settings → Providers + 引导 | `/models` + `/env`（API 密钥） | `config.yaml`、`.env`、`auth.json` |
| **Kanban** | **主**：内置面板 + 写操作 + SSE | **辅**：`plugins/kanban` Tab | `kanban.db`、各 board 数据库 |
| **Gateway 状态** | Settings → System 卡片 | 状态首页 + 侧栏状态条 | 同一 gateway 进程 |
| **插件** | 只读 hooks 列表 | **主**：管理 UI + 插件导航 Tab | 插件 manifest |

### 共有功能的差异点

| 维度 | WebUI | Agent Dashboard |
|------|-------|-----------------|
| Skills | 偏**内容编辑**（Markdown 文件） | 偏**运行时开关**与 toolsets |
| 分析统计 | **Insights**（WebUI 会话索引） | **Analytics**（agent 会话/token/成本图表） |
| 配置 | Provider、引导、部分模型设置 | **完整** `config.yaml` 表单（150+ 字段、JSON 导入导出） |
| 密钥 | 引导 + Provider 卡片 | **完整** `.env` 分类编辑器 |

---

## 仅 Agent Dashboard

通过 `intellect dashboard`（或多容器 Compose 中的 dashboard 服务）提供、WebUI **未复刻**的能力。

| 功能域 | 说明 | 路由 / 备注 |
|--------|------|-------------|
| **安装状态总览** | 版本、Gateway、消息平台、活跃会话数、最近会话预览。 | `/sessions` 落地页上的 Status |
| **完整 Config 编辑** | `config.yaml` 全字段分类表单；重置、导出、导入 JSON。 | `/config` |
| **API 密钥 / `.env`** | 按类别管理 LLM、工具、消息平台凭证。 | `/env`（导航显示为 Keys） |
| **Analytics** | 多日 token、成本、按模型拆分、图表。 | `/analytics` |
| **Models 专页** | 集中的模型与 provider 配置。 | `/models` |
| **插件管理** | 安装、启用、配置插件（非只读）。 | `/plugins` |
| **Members / Teams** | 多成员 / 团队配置。 | `/members` |
| **文档浏览** | 应用内文档。 | `/docs` |
| **PTY Chat（TUI）** | WebSocket `/api/pty`，启动 `intellect --tui`；从 Sessions ▶ 恢复。 | `/chat`（需 `[web,pty]` extra） |
| **Achievements 插件** | `intellect-achievements` 成就界面。 | `/achievements` |
| **Kanban 插件 Tab** | 与 WebUI 同源数据；UI 在 Dashboard 插件壳内。 | `/kanban` |
| **系统操作** | Gateway 重启等（Dashboard 侧栏/页头动作）。 | 侧栏 / 页面操作 |

---

## 如何选择

```mermaid
flowchart LR
  subgraph webui [WebUI :9119]
    A[日常聊天与编码]
    B[工作区文件 / Memory / Kanban]
    C[Insights / Todos]
  end
  subgraph dash [Dashboard :9009]
    D[安装体检与 Gateway]
    E[config.yaml 与 .env]
    F[Analytics / Members / Plugins]
    G[可选 TUI 聊天]
  end
  A --> webui
  B --> webui
  C --> webui
  D --> dash
  E --> dash
  F --> dash
  G --> dash
```

- **日常用 WebUI**：聊天、工作区文件、Memory、Kanban、Cron、Skills 编辑、Insights。
- **安装与运维用 Dashboard**：完整配置、密钥、Analytics、Members、插件生命周期、可选终端式聊天。
- **Kanban、Cron、Skills、Profiles**：两边都能管；WebUI 适合「在对话里顺手操作」，Dashboard 适合「巡检或配置整个安装」。

---

## 维护说明

在以下情况请同步更新本文（及英文版）：

- WebUI 增删导航面板或主要 API；
- intellect-agent 调整 Dashboard 路由、插件 Tab 或默认端口；
- 共有后端发生分歧（例如 Kanban 合同变更）。

Agent Dashboard 内置路由以 intellect-agent 仓库中 `web/src/App.tsx` 为准；WebUI 面板见
`static/index.html`、`static/panels.js`、`api/routes.py`。
