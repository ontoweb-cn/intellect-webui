# Insights 分层统计（个人 / 团队·项目 / Profile / 来源）— 设计方案

> 状态：📋 设计稿（待评审）  
> 日期：2026-06-07  
> 关联：`docs/plans/README.md`、`docs/webui-vs-dashboard.zh-CN.md`、`session-member-isolation-plan.md`、`groovy-jingling-perlis.md`（LLM Wiki 多租户）

---

## 1. 背景

### 1.1 现状

WebUI **Insights** 面板并行拉取多块数据：

| 区块 | API | 当前数据源 | 作用域 |
|------|-----|------------|--------|
| 用量统计（主卡片） | `GET /api/insights?days=N` | `INTELLECT_WEBUI_STATE_DIR/sessions/_index.json` | **无**（全索引聚合） |
| LLM Wiki | `GET /api/wiki/status` | 磁盘 wiki（project → team → member → global） | **有**（请求租户上下文） |
| Skill 分析 | `GET /api/analytics` | 当前 profile 的 `state.db` / PG | **无**（全库） |
| 系统健康 | `GET /api/system/health` | 本机 psutil | 主机级 |
| 搜索 / Vault | Settings 嵌入块 | `config.yaml` | 实例级 |

`GET /api/insights`（`_handle_insights`）遍历 `_index.json` 全部行，**不**调用 `apply_member_scope_to_session_rows`，**不**按 profile 过滤，**不**按 `source` 分组。

对比：`GET /api/sessions` 已具备：

- **Profile**：`_profiles_match` + 可选 `?all_profiles=1`
- **成员 / 团队**：`session_visibility.session_row_visible` + `members.session_isolation.*`（owner/admin 全员可见开关）

CLI / Gateway 的 `intellect insights` 与 `agent/insights.py` 读 **state.db**，按 `sessions.source` 可筛平台，但与 WebUI 面板是**两条独立链路**（`sync_to_insights` 默认 off）。

### 1.2 目标

| # | 维度 | 成功标准 |
|---|------|----------|
| G1 | **个人（Member）** | 多用户开启后，默认只统计当前登录成员的会话用量 |
| G2 | **团队 / 项目** | 可按当前 active team 过滤；可选按 `project_id` 过滤（需补齐 project 可见性） |
| G3 | **Profile** | 默认仅当前 active profile；owner/admin 可查看 Profile 级全量聚合 |
| G4 | **来源（Source）** | 用量可按来源拆分/筛选：WebUI、CLI、Gateway（Telegram/Slack/…）、Cron 等 |
| G5 | **统一口径** | WebUI Insights 与 agent `InsightsEngine` 在启用 `sync_to_insights` 时数字可对账 |
| G6 | **权限** | Profile 全量视图仅 owner/admin（与 `owner_sees_all_sessions` / `admin_sees_all_sessions` 策略对齐） |

### 1.3 非目标（本阶段）

- 替代 Agent Dashboard `/analytics` 全站监控
- 跨 Profile 的「超级管理员」控制台（除非后续单独 RFC）
- 历史数据回填迁移工具（可作为 follow-up PR）
- 按 workspace 路径统计（可记入 backlog）

---

## 2. 数据与字段

### 2.1 WebUI `_index.json`（已有字段）

`Session.compact()` 已写入索引，可直接用于过滤 / 分组：

- 租户：`member_id`、`team_id`、`project_id`、`profile`
- 来源：`source_tag`、`raw_source`、`session_source`、`source_label`、`is_cli_session`
- 用量：`input_tokens`、`output_tokens`、`estimated_cost`、`message_count`、`model`

### 2.2 Agent `state.db`（CLI / Gateway / 可选 sync）

`sessions` 表典型字段：`source`（`webui` | `cli` | `telegram` | …）、`member_id`（多用户）、`started_at`、token 列。

Skill 分析（`/api/analytics`）应随 Insights 作用域一并过滤。

### 2.3 来源归一化（建议）

| 展示分组 | 映射规则（初稿） |
|----------|------------------|
| **WebUI** | `source_tag == 'webui'` 或 `session_source == 'webui'` 或索引行无 CLI 标记且来自 WebUI 状态目录 |
| **CLI** | `is_cli_session` 或 `source` in (`cli`, `tui`) |
| **Gateway** | `source` in (`telegram`, `slack`, `discord`, `signal`, `whatsapp`, …) 或 `raw_source` 前缀 |
| **Cron** | `source_tag == 'cron'` 或 `session_id` 前缀 `cron_` |
| **Other** | 兜底 |

实现时集中为 `api/insights_scope.py`（或 `intellect_cli/insights_scope.py` 共享）单一 `normalize_session_source(row) -> str`。

---

## 3. API 设计

### 3.1 扩展 `GET /api/insights`

**查询参数（初稿）：**

| 参数 | 说明 | 默认 |
|------|------|------|
| `days` | 7–365 | 30（保持现状） |
| `scope` | `personal` \| `team` \| `project` \| `profile` | `personal`（members 关闭时等同 `profile`） |
| `source` | `all` \| `webui` \| `cli` \| `gateway` \| `cron` | `all` |
| `all_profiles` | `1` 时 Profile 级跨 profile 聚合 | 仅 owner/admin + profile 管理开启 |

**行为：**

1. 从请求解析 `member_id` / `team_id` / `project_id`（复用 `bind_request_member_context`）。
2. 加载 `_index.json` 行 + 可选合并 `state.db` 行（见 §4）。
3. 应用 `session_visibility` + profile 过滤（复用 `/api/sessions` 同款 helper）。
4. 按 `scope` 二次过滤；`scope=profile` 时要求 role gate。
5. 响应增加 `scope_applied`、`source_breakdown[]`、`filters` 元数据。

**响应片段示例：**

```json
{
  "ok": true,
  "period_days": 30,
  "scope_applied": { "kind": "personal", "member_id": "a1b2..." },
  "total_sessions": 12,
  "total_tokens": 450000,
  "sources": [
    { "source": "webui", "sessions": 8, "total_tokens": 300000 },
    { "source": "cli", "sessions": 3, "total_tokens": 120000 },
    { "source": "gateway", "sessions": 1, "total_tokens": 30000 }
  ],
  "models": [ "..."]
}
```

### 3.2 扩展 `GET /api/analytics`

接受相同 `scope` / `source` 查询参数；`collect_skill_analytics` 增加 SQL `WHERE`（member_id、source、时间窗）。

### 3.3 可选：`GET /api/insights/sources`

返回当前用户可见来源列表及会话计数（用于 UI 筛选器 populate）。

---

## 4. 数据路径统一（推荐）

```mermaid
flowchart LR
  subgraph inputs [输入]
    Idx[WebUI _index.json]
    DB[state.db sessions]
  end
  subgraph merge [合并层]
    M[insights_query_rows]
  end
  subgraph filters [过滤]
    SV[session_visibility]
    PF[profile match]
    SC[scope + source]
  end
  subgraph out [输出]
    API[GET /api/insights]
  end
  Idx --> M
  DB --> M
  M --> SV --> PF --> SC --> API
```

| 模式 | 行为 |
|------|------|
| **默认** | 仅 WebUI `_index.json`（与现网兼容，零 PG 依赖） |
| **`sync_to_insights: on`** | 合并 state.db 中 **非 webui** 来源行，去重 `session_id`（WebUI 行优先） |
| **members 关闭** | `scope=profile`，不过滤 member |

去重与对账规则须在测试中固定（避免双计数）。

---

## 5. UI 设计（Insights 面板）

在现有 `insightsPeriod` 下方增加 **作用域** 与 **来源** 控件：

```
[ 30 days ▼ ]
[ 个人 ▼ ]  个人 | 当前团队 | 当前项目 | 全 Profile（仅管理员）
[ 全部来源 ▼ ]  全部 | WebUI | CLI | Gateway | Cron
```

- **个人**：默认；普通成员仅此选项。
- **当前团队 / 项目**：依赖侧栏 active team/project；无绑定时禁用并提示。
- **全 Profile**：仅 `owner`/`admin` 且配置允许时显示；等价 API `scope=profile&all_profiles=1`。
- 来源筛选仅影响用量与 Skill 卡；Wiki / 系统健康保持现有逻辑。
- Footer 显示：`Showing personal usage · WebUI + synced CLI · last 30 days`。

i18n：en + zh 先行，parity 跟进 `test_insights_scope_i18n.py`（可选）。

---

## 6. 权限矩阵

| 角色 | personal | team | project | profile 全量 |
|------|:--------:|:----:|:-------:|:------------:|
| member | ✅ | ✅（本 team） | ✅（本 project） | ❌ |
| admin | ✅ | ✅ | ✅ | ✅ 若 `admin_sees_all_sessions` |
| owner | ✅ | ✅ | ✅ | ✅ 若 `owner_sees_all_sessions` |
| 未登录 / 单用户 | — | — | — | ✅（legacy unrestricted） |

Profile 全量视图**不**跨 intellect profile 目录（仍受 `INTELLECT_HOME` / cookie profile 约束），除非显式 `all_profiles=1` 且 profile 管理已恢复。

---

## 7. 实现分期

| 阶段 | 范围 | 仓库 | 预估 |
|------|------|------|------|
| **P1a** | `/api/insights` 接入 `session_visibility` + profile 过滤；`scope=personal` 默认 | webui | 1 PR |
| **P1b** | UI 作用域选择器 + i18n + 空态 | webui | 1 PR |
| **P2a** | `scope=team` / `project`；补齐 project 可见性（若缺） | webui + agent | 1 PR |
| **P2b** | `source` 分组 + 筛选；`normalize_session_source` | webui | 1 PR |
| **P3a** | `scope=profile` + owner/admin gate；`all_profiles` | webui | 1 PR |
| **P3b** | `sync_to_insights` 合并 state.db；对账测试 | webui + agent | 1 PR |
| **P3c** | `/api/analytics` 同 scope 过滤 | webui + agent | 1 PR |

**依赖：** `session-member-isolation-plan` ✅；LLM Wiki 多租户路径 ✅。

---

## 8. 测试

| 用例 | 类型 |
|------|------|
| member A 不见 member B 的 token 汇总 | API + pytest |
| `scope=team` 仅含同 `team_id` 行 | API |
| owner + `owner_sees_all_sessions` 可见全员 | API |
| `source=cli` 不含 webui 行 | API |
| `sync_to_insights` 合并无双计数 | 集成 |
| Insights UI 切换 scope 刷新图表 | browser-smoke 扩展（可选） |

---

## 9. 文档

- 更新 `docs/webui-vs-dashboard.zh-CN.md` §Insights 用量
- `TESTING.md` 补充隔离 trial 下的 Insights 手测步骤
- `CHANGELOG.md` 随首个可用户可见 PR 记录

---

## 10. 开放问题

| # | 问题 | 倾向 |
|---|------|------|
| Q1 | project 级 session 隔离是否独立于 team？ | 复用 `project_id` 字段 + 新 `session_row_visible` 规则 |
| Q2 | Gateway 子平台是否单独成组（Telegram vs Slack）？ | v1 统一 `gateway`；v2 用 `raw_source` 细分 |
| Q3 | Profile 管理关闭时是否隐藏「全 Profile」？ | 是；仅单 profile 聚合 |
| Q4 | 是否默认开启 `sync_to_insights`？ | 否；文档说明开启后可看 CLI/Gateway |
