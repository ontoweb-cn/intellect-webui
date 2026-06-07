# Global Wiki 贡献审核与合并 — 实现方案

> 状态：📋 设计稿（依赖 [`llm-wiki-scoped-path.md`](llm-wiki-scoped-path.md) P0 路径隔离）  
> 日期：2026-06-07  
> 触发场景：普通成员意图写入 Global 时改投个人 wiki 后，可选「提交 owner/admin 审核合并到 Global」（§3.4.1 步骤 5）

---

## 1. 目标

| 角色 | 能力 |
|------|------|
| **member** | 将个人 wiki 中指定页面（或本次会话产出）**提交审核**；查看自己的提交状态 |
| **owner / admin** | 在 **Contributions 收件箱** 预览 diff、批准合并 / 驳回 / 要求修改 |
| **全员** | 合并完成后在 Global Vault 阅读；`log.md` 保留 provenance |

**非目标（v1）：** 全自动 LLM 合并冲突、跨 team/project 提升到 Global（仅 **member → global**）。

---

## 2. 端到端流程

```mermaid
sequenceDiagram
    participant M as Member
    participant S as llm-wiki skill
    participant API as WebUI API
    participant ST as staging 目录
    participant A as Admin
    participant G as wiki/global

    M->>S: 加到全局 wiki
    S->>S: 改投 members/{id}/wiki
    S->>M: 已写入个人 wiki；是否提交 Global 审核？
    M->>S: 是
    S->>API: POST /api/wiki/contributions
    API->>ST: 复制页面快照 + 写 contribution.json
    API->>A: 收件箱 +1（面板徽章）
    A->>API: GET .../contributions/{id}/diff
    A->>API: POST .../contributions/{id}/review approve
    API->>G: wiki_merge 写入 + 更新 index/log
    API->>M: status=merged（可选通知）
    API->>API: POST /api/wiki/build scope=global
```

---

## 3. 分阶段交付

| 阶段 | 范围 | 说明 |
|------|------|------|
| **M0 — 零 API** | P0 联合 PR 可附带 | SKILL 仅在个人 `log.md` 记 `promotion_requested` + 聊天文案提示找 admin；**无收件箱** |
| **M1 — 核心闭环** | P2 建议 | DB 元数据 + 文件 staging + API + Admin Wiki 收件箱 + `wiki_merge` CLI |
| **M2 — 体验** | P3 | SSE 通知、Composer「提交 Global」按钮、Agent tool `wiki_submit_contribution` |
| **M3 — 可选** | 后续 | Gateway 推 Slack/邮件；team/project → global 扩展 |

**推荐：** P0 只做 M0 文案约定；**M1 作为独立 PR** 跟在 P0/P1 RBAC 之后，避免联合 PR 膨胀。

---

## 4. 数据模型

### 4.1 状态机

```
pending → approved → merged
        → rejected
        → changes_requested → pending（成员更新后 resubmit）
```

| 状态 | 含义 |
|------|------|
| `pending` | 等待 admin 审核 |
| `changes_requested` | admin 留言，成员可修改源页后 `resubmit` |
| `approved` | 短暂中间态（merge 进行中） |
| `merged` | 已写入 `wiki/global/` |
| `rejected` | 驳回，staging 保留 30 天可审计后 GC |
| `withdrawn` | 成员撤回 |

### 4.2 存储（M1）

**A. 元数据 — Membership DB 新表**（与 `member_admin_audit` 同库，便于 admin 查询）

```sql
CREATE TABLE wiki_contributions (
    id              TEXT PRIMARY KEY,          -- contrib_{uuid12}
    submitter_id    TEXT NOT NULL,
    source_scope    TEXT NOT NULL,             -- member
    source_scope_id TEXT NOT NULL,
    page_paths      TEXT NOT NULL,             -- JSON array, relative paths
    title           TEXT,
    summary         TEXT,
    note            TEXT,
    status          TEXT NOT NULL DEFAULT 'pending',
    reviewer_id     TEXT,
    review_note     TEXT,
    merge_strategy  TEXT,                      -- add_new | replace | skip_conflicts
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    merged_at       TEXT,
    FOREIGN KEY (submitter_id) REFERENCES members(id)
);
CREATE INDEX idx_wiki_contributions_status ON wiki_contributions(status);
CREATE INDEX idx_wiki_contributions_submitter ON wiki_contributions(submitter_id);
```

**B. 内容快照 — 文件系统 staging**（Vault **不**挂载、**不** serve）

```
{INTELLECT_HOME}/wiki/.contributions/
  {contrib_id}/
    manifest.json       # 与 DB 行同步的冗余副本（便于 CLI/doctor）
    snapshot/             # 提交时从 source wiki 复制的 markdown + raw 引用
      entities/foo.md
      ...
```

- `manifest.json` 含 `content_hash`（snapshot 目录 hash），防篡改校验。
- 批准后 `wiki_merge` 从 `snapshot/` 写入 `wiki/global/`；不直接读成员 live wiki（避免提交后成员又改）。

### 4.3 合并后在 Global 的 provenance

写入 Global 的页面 frontmatter 增补（不破坏现有字段）：

```yaml
---
title: Foo
# ... existing ...
contributors: [samgu]
promoted_from: members/samgu/wiki/entities/foo.md
promoted_contrib_id: contrib_a1b2c3d4e5f6
promoted_at: 2026-06-07
---
```

`wiki/global/log.md` 追加：

```markdown
- 2026-06-07 | merge | contrib_a1b2c3d4e5f6 | samgu → entities/foo.md | approved by admin_id
```

成员个人 wiki `log.md` 同步一条 `promotion_merged` 便于追溯。

---

## 5. API 设计（M1）

| 方法 | 路径 | 权限 | 说明 |
|------|------|------|------|
| `POST` | `/api/wiki/contributions` | 登录成员 | 创建提交；校验 `page_paths` ⊆ 本人 member wiki |
| `GET` | `/api/wiki/contributions` | 成员看自己的；admin 看全部 `?status=pending` | 列表 |
| `GET` | `/api/wiki/contributions/{id}` | 提交者或 admin | 详情 |
| `GET` | `/api/wiki/contributions/{id}/diff` | admin | 与 global 目标路径的 unified diff（文本，无 body 外泄） |
| `POST` | `/api/wiki/contributions/{id}/review` | `Action.ADMIN` | `{action, note?, merge_strategy?}` |
| `POST` | `/api/wiki/contributions/{id}/withdraw` | 提交者 | `pending` / `changes_requested` 可撤回 |
| `POST` | `/api/wiki/contributions/{id}/resubmit` | 提交者 | 从 **当前** member wiki 重新打 snapshot |

**`POST /api/wiki/contributions` body 示例：**

```json
{
  "page_paths": ["entities/new-topic.md", "concepts/related.md"],
  "title": "New topic for global KB",
  "summary": "One-line for admin inbox",
  "note": "Team agreed this should be org-wide",
  "include_raw_refs": true
}
```

**校验：**

- `page_paths` 经 `safe_slug` + 禁止 `..`；解析后必须在 `resolve_wiki_target(member)` 目录下。
- 单文件上限（如 512KB）、单次最多 N 个路径（如 20），防滥用。
- 不允许提交 `SCHEMA.md` / `index.md` 全量覆盖（仅 admin 可直接改 global 骨架）。

**`POST .../review` body：**

```json
{
  "action": "approve",
  "note": "LGTM",
  "merge_strategy": "add_new"
}
```

| `merge_strategy` | 行为 |
|------------------|------|
| `add_new` | 目标不存在则写入；存在则 **进入冲突子状态** 需 admin 选路径 |
| `replace` | 覆盖 global 同名文件（admin 确认） |
| `skip_conflicts` | 仅合并不存在路径，跳过冲突并写入 `review_note` |

批准后服务端调用 `intellect_cli.wiki_merge.merge_contribution(contrib_id)`，成功则 `status=merged` 并 `POST /api/wiki/build` global。

---

## 6. `intellect_cli/wiki_merge.py`（agent 包，M1）

```python
def merge_contribution(
    contrib_id: str,
    *,
    intellect_home: Path,
    merge_strategy: str = "add_new",
    reviewer_id: str,
) -> MergeResult:
    """Copy staged snapshot into wiki/global with provenance + log entries."""
```

| 步骤 | 说明 |
|------|------|
| 1 | 读 staging `manifest.json` + DB 行，校验 `status in (pending, approved)` |
| 2 | 确保 `wiki/global/` 已 init（`init_wiki` 若 missing） |
| 3 | 对每个 `page_path` 按 `merge_strategy` 写入 |
| 4 | 更新 `wiki/global/index.md`（仅追加条目，不整文件替换） |
| 5 | 双端 `log.md` + frontmatter provenance |
| 6 | 返回 `{merged_paths, skipped, conflicts}` |

冲突时 **不** 自动三路合并；返回 `conflicts[]` 供 admin 在 UI 下载两侧文件或开 Chat 用 agent 手工 merge（M2）。

CLI：`intellect wiki contributions list|review|merge` 与 API 共用同一模块（运维 / 脚本友好）。

---

## 7. WebUI（M1）

### 7.1 Wiki 面板扩展

| 区域 | 行为 |
|------|------|
| **Global 行（member）** | 只读 Vault + 文案「有内容想共享？写入个人 wiki 后可提交审核」 |
| **Contributions 入口** | Rail Wiki 侧栏底部或 Global 详情区；member 见「我的提交」；admin 见「待审核 (N)」徽章 |
| **收件箱列表** | 提交者、标题、时间、状态、page 数 |
| **详情页** | Markdown 预览（snapshot）；**diff** 相对 global；按钮 Approve / Reject / Request changes |
| **合并后** | Toast + 跳转 Global Vault 对应页 |

### 7.2 Chat / Skill（M0 → M2）

**M0（P0 SKILL 文案）：**

> 内容已写入你的个人 wiki。如需进入 **Global Wiki**，请告诉管理员或使用 Wiki 面板的「提交 Global 审核」（即将推出）。提交 ID 将记入 `log.md`。

**M1：** skill 在改投个人 wiki 成功后询问；用户确认则：

```bash
curl -sS -X POST "$INTELLECT_WEBUI_URL/api/wiki/contributions" \
  -H "Cookie: ..." -d '{"page_paths":["..."], ...}'
```

（WebUI worker 内可用内部 helper，避免 cookie 泄露给模型；**M2** 改为 `wiki_submit_contribution` tool，由服务端代发 API。）

**M2 Composer：** 会话结束后显示 chip「提交 N 个新页面到 Global 审核」。

---

## 8. 通知（M1 轻量 → M2 完整）

| 渠道 | M1 | M2 |
|------|----|----|
| Wiki 面板徽章 | admin 登录可见 `pending` 数 | 同左 |
| `member_admin_audit` | `wiki_contribution_submit` / `wiki_contribution_merge` | 同左 |
| SSE / 浏览器 Toast | admin 在线时 `wiki_contribution` 事件 | 同左 |
| Slack / 邮件 | — | gateway 可选 hook |

复用 `api/streaming.py` 已有 SSE 模式（参考 `approval` 事件），新增事件类型 `wiki_contribution`。

---

## 9. 安全与审计

| 风险 | 缓解 |
|------|------|
| 成员提交他人路径 | 服务端解析 `page_paths` 必须在 submitter 的 member wiki 下 |
| staging 路径遍历 | contrib_id 正则 `^contrib_[a-f0-9]{12}$`；snapshot 只读 |
| admin 误批恶意内容 | diff 预览 + 可选「仅 merge entities/ 子目录」配置 |
| 泄露私有 raw | `include_raw_refs` 默认 false；true 时复制 `raw/` 子集并记审计 |
| Vault 暴露 staging | `_handle_vault_serve` 禁止 `wiki/.contributions`；nginx 同源无静态映射 |

---

## 10. 测试计划

| 用例 | 期望 |
|------|------|
| member 提交本人页面 | 201 + staging 存在 |
| member 提交他人路径 | 403 |
| member 提交 global 路径 | 403 |
| admin approve `add_new` | global 有文件 + provenance + `merged` |
| 冲突 `skip_conflicts` | 部分 merged + note |
| member withdraw pending | staging 保留、status=withdrawn |
| 非 admin review | 403 |
| merge 后 vault build 排队 | job scope=global |

---

## 11. 与主方案关系

| 文档 / 阶段 | 关系 |
|-------------|------|
| `llm-wiki-scoped-path.md` §3.4.1 步骤 5 | 本方案是其实现细化 |
| P0 联合 PR | 仅 M0 SKILL 提示语，**不含** M1 API |
| P1 `wiki_guard` | 与 contributions 正交；合并写仍仅 admin 经 `wiki_merge` |
| `wiki-vault-browser-panel.md` | 扩展 Contributions UI |

---

## 12. 评审勾选

- [ ] 批准 M1 为 P2 独立 PR（DB 表 + API + wiki_merge + 收件箱 UI）
- [ ] M0 提示语纳入 P0 SKILL
- [ ] staging 目录 `wiki/.contributions/` 方案
- [ ] 冲突策略 v1：`add_new` + `skip_conflicts` + 手动，不做自动 merge
- [ ] M2：`wiki_submit_contribution` tool 是否纳入 agent toolset
