# LLM Wiki 多租户路径隔离 — 改进方案（v2.1 已批准）

> 状态：✅ 已批准（2026-06-07 评审闭环；待联合 PR 实施）  
> 日期：2026-06-07  
> 关联：`intellect-agent/skills/research/llm-wiki/SKILL.md`、`intellect_cli/wiki_scaffold.py`、`agent/runtime_context.py`、`agent/membership.py`、`docs/plans/llm-wiki-init-vault-routing-ui.md`、`docs/plans/wiki-vault-browser-panel.md`

---

## 1. 问题陈述

用户通过 `/llm-wiki` skill 读写知识库时，**实际使用的 wiki 目录未稳定按个人 / 团队 / 项目进行隔离**。此外需补齐：

| 需求 | 说明 |
|------|------|
| **R-隔离** | 默认会话写入 member / team / project wiki，互不干扰 |
| **R-全局** | 部署级 **Global LLM Wiki** 作为一等公民作用域存在 |
| **R-全局读** | 所有登录成员可 **查看** Global Wiki（Vault + skill 只读查询） |
| **R-全局写** | 仅 Profile 级 **`owner` / `admin`** 可向 Global Wiki **写入** |
| **R-skill** | `llm-wiki` skill 随版本升级时，有明确的 **包更新** 与 **wiki 数据迁移** 策略 |

常见故障表现：

| 场景 | 期望 | 实际 |
|------|------|------|
| 成员 `samgu`，无 active project | `~/.intellect/members/samgu/wiki/` | 常落到 `~/wiki` 或 profile `.env` 全局 `WIKI_PATH` |
| 已选 project `foo` | `~/.intellect/projects/foo/wiki/` | 同上 |
| 普通成员浏览 Global Wiki | Vault `/vault/g/` 可读；skill 可 query | 路径解析与 Agent 不一致；无写权限区分 |
| Admin 向 Global Wiki ingest | 写入 `{INTELLECT_HOME}/wiki/global/` | 无 RBAC；所有人可能写到同一全局目录 |
| `intellect update` 升级 skill | SKILL.md 自动/半自动同步 | 用户定制 skill 可能被静默覆盖或永久不更新 |

**结论：** 路径约定与 `resolve_wiki_target()` 已存在，但 **运行时注入未接通**；Global Wiki **缺 RBAC 与显式作用域**；Skill 更新 **缺与 wiki 数据契约的联动说明**。

---

## 2. 目标契约（评审基线）

### 2.1 作用域模型（五层）

| scope | 路径约定 | 默认会话写入 | 读取 | 写入 |
|-------|----------|--------------|------|------|
| `project` | `{INTELLECT_HOME}/projects/{slug}/wiki/` | ✅（有 active project 时） | 项目成员 | **项目成员全员可写（v1 已拍板）** |
| `team` | `{INTELLECT_HOME}/teams/{slug}/wiki/` | ✅（有 team、无 project） | 团队成员 | **团队成员全员可写（v1 已拍板）** |
| `member` | `{INTELLECT_HOME}/members/{id}/wiki/` | ✅（有个人上下文、无 team/project） | 本人 | 本人 |
| **`global`** | **`{INTELLECT_HOME}/wiki/global/`** | ❌ 非默认 | **所有成员** | **仅 `owner` / `admin`** |
| `legacy_global` | `skills.config.wiki.path` / `~/wiki` | 仅单用户模式 | 视部署 | 视部署 |

单用户（`members.enabled=false`）保持 **`legacy_global`** 为默认写入目标，行为与今日一致。

多用户模式下 **profile `.env` 的 `WIKI_PATH` 不再作为会话默认路径**（见 §2.4）；Global 使用固定目录 `wiki/global/`，与 Vault 输出 `vaults/global/` 对齐。

### 2.2 解析顺序（单一真相源）

全栈统一 `intellect_cli.wiki_scaffold.resolve_wiki_target()`，扩展支持 **显式 global 目标**：

```
1. 显式 WIKI_TARGET_SCOPE=global     →  {INTELLECT_HOME}/wiki/global/
2. project_id（active）              →  projects/{slug}/wiki/
3. team_id（active，无 project）     →  teams/{slug}/wiki/
4. member_id（无 project/team）      →  members/{id}/wiki/
5. 单用户 fallback                   →  skills.config.wiki.path → ~/wiki
```

**已拍板 — 目录语义：**

- 返回 **intended path**（目录可以尚不存在），**不**因「目录不存在」降级到下一层。
- 首次写入或 UI **Initialize Wiki** 时创建目录；`status=missing` 与 `scope=project` 可同时成立。

**默认会话**（未显式指定 global）：走 2→3→4，**不会**因 member wiki 不存在而自动写到 global。

### 2.3 运行时注入（每次 Agent / 工具调用前）

| 变量 | 含义 |
|------|------|
| `WIKI_PATH` | 当前 intended wiki 绝对路径 |
| `WIKI_SCOPE` | `project` \| `team` \| `member` \| `global` |
| `WIKI_SCOPE_ID` | slug/id；global 时为空 |
| `WIKI_WRITE_MODE` | `read_write` \| `read_only` |
| `WIKI_SKILL_VERSION` | 当前加载的 `llm-wiki` SKILL.md `version`（如 `2.2.0`） |

`llm-wiki` orientation 步骤必须打印 `WIKI_SCOPE` + `WIKI_PATH` + `WIKI_WRITE_MODE`。

**`WIKI_WRITE_MODE` 规则：**

| scope | 角色 | `WIKI_WRITE_MODE` |
|-------|------|-------------------|
| `global` | `owner`, `admin` | `read_write` |
| `global` | `member`, `guest` | `read_only` |
| `member` | 本人 | `read_write` |
| `team` / `project` | 成员资格内 | `read_write`（**v1 已拍板：全员可写**；v2+ 可收紧为 admin） |

**已拍板 — Docker：** `WIKI_PATH`、`WIKI_SCOPE`、`WIKI_SCOPE_ID`、`WIKI_WRITE_MODE` 加入 terminal 默认透传（`required_environment_variables` + `terminal.docker_forward_env` 默认列表），并 mount `{INTELLECT_HOME}` 或 scoped wiki 父目录进容器（与现有 `TERMINAL_DOCKER_MOUNT_CWD` 策略一致）。

### 2.4 全局 `WIKI_PATH` 与多租户（已拍板）

采用 **`skills.config.wiki.scoping: auto`**（默认）：

| 条件 | 行为 |
|------|------|
| `members.enabled=true` 且有 `member_id` | **忽略** profile 进程级 / `.env` 的 `WIKI_PATH` 作为会话默认；租户路径走 §2.2 |
| `members.enabled=false` | 尊重 `WIKI_PATH` / config / `~/wiki` |
| 显式 `WIKI_TARGET_SCOPE=global` | 使用 `{INTELLECT_HOME}/wiki/global/`，与 `.env` `WIKI_PATH` 无关 |

`doctor` 对「多租户 + profile `.env` 设了 `WIKI_PATH`」发出警告，建议迁到 `wiki/global/` 或移除。

---

## 3. Global Wiki RBAC 设计

### 3.1 产品行为

```mermaid
flowchart LR
    subgraph read [全员可读]
        V[Vault /vault/g/]
        Q[skill 只读 query]
        P[Wiki 面板 Global 行]
    end
    subgraph write [仅 owner/admin 可写]
        I[ingest / 新建页面]
        L[lint / 维护 log.md]
        B[POST /api/wiki/init scope=global]
    end
    M[member] --> read
    A[admin/owner] --> read
    A --> write
    M -.->|禁止| write
```

| 入口 | 普通成员 | owner / admin |
|------|----------|---------------|
| Wiki 面板 → Global | 浏览 Vault；徽章显示 **Read-only**；无 Init/Rebuild 按钮（或 Rebuild 只读提示） | Init / Build / Rebuild；写入 skill 会话 |
| Chat `/llm-wiki` 默认 | 写入 **自己的** scoped wiki | 同左 |
| Chat「写入全局 wiki」/ Composer 选 Global | **改投个人 wiki**（见 §3.4.1）；说明 Global 只读，请 admin 代投 | `WIKI_TARGET_SCOPE=global`，`read_write` |
| `GET /api/wiki/catalog` Global 行 | `can_write: false` | `can_write: true` |

### 3.2 权限判定（Profile 级 RBAC）

**v1 已拍板：复用 `Action.ADMIN`，不新增枚举。**

| 角色 | Global 写 | Team/Project 写（v1） |
|------|-----------|----------------------|
| `owner` | ✅ `authorize(role, Action.ADMIN)` | ✅ 成员资格内 `read_write` |
| `admin` | ✅ | ✅ |
| `member` / `guest` | ❌ | ✅（在 team/project 成员资格内） |

WebUI / API：`api/members.py` 的 `_actor_role(store, actor)` + `authorize(role, Action.ADMIN)` 判定 Global init/build/写。

> v2 若需把 Global 写权限从其它 `Action.ADMIN` 用例中拆出，再引入 `Action.WIKI_GLOBAL_WRITE`；v1 不增加 DB/矩阵表面积。

### 3.3  Enforcement 分层（深度防御）

| 层 | 机制 | 优先级 |
|----|------|--------|
| **L1 环境契约** | 注入 `WIKI_WRITE_MODE`；`llm-wiki/SKILL.md` 在 `read_only` 时禁止 mutate 步骤 | P0（软） |
| **L2 工具硬拦** | `file_tools` / `write_file` / terminal 重定向：目标路径在 `wiki/global/` 下且 `WIKI_WRITE_MODE=read_only` → 403 | P1 |
| **L3 API** | `POST /api/wiki/init`、`POST /api/wiki/build` 当 `scope=global` 时校验 `Action.ADMIN` | P1 |
| **L4 Vault** | `_vault_access_check(type=global)` 保持 **全员 true**（只读服务静态站） | 已有 |

L2 实现要点：

```python
# intellect_cli/wiki_guard.py（新模块，agent + webui 共用）
def assert_wiki_write_allowed(target_path: Path, *, write_mode: str, global_root: Path) -> None:
    if write_mode == "read_write":
        return
    if _is_under(target_path, global_root):
        raise WikiWriteForbidden("Global wiki is read-only for your role")
```

Agent 在 `apply_runtime_context_to_agent` 后注册 `wiki/global` root 与 `write_mode` 到 thread-local；`file_tools` 写前调用 guard。

### 3.4 显式切换到 Global 写入（Admin UX）

| 方式 | 说明 |
|------|------|
| **Wiki 面板** | Global 行对 admin 显示「Open in Chat」→ 带 `wiki_scope=global` query 或 session 元数据 |
| **Composer chip** | 显示当前 `WIKI_SCOPE`；admin 可切换 Global（普通成员不显示或可点但只读） |
| **用户自然语言** | admin：「加到全局 wiki」→ `WIKI_TARGET_SCOPE=global`；member：见 §3.4.1 |

### 3.4.1 普通成员请求「写入 Global」— 改投个人 Wiki（已拍板）

当 `WIKI_WRITE_MODE=read_only` 且用户意图为 **向 Global 写入** 时，Agent / `llm-wiki` skill **不得**尝试写 `wiki/global/`；执行以下流程：

```mermaid
flowchart TD
    U[用户: 加到全局 wiki] --> C{WIKI_WRITE_MODE?}
    C -->|read_write admin| G[写入 wiki/global/]
    C -->|read_only member| R[改投个人 wiki]
    R --> M["WIKI_PATH → members/{id}/wiki/"]
    M --> N[向用户说明: Global 只读，已写入个人 wiki]
    N --> O[可选: 请 owner/admin 审核后合并到 Global]
```

| 步骤 | 行为 |
|------|------|
| 1 | 检测意图为 Global 写入（自然语言 / 显式 scope） |
| 2 | 将 effective scope **改回 `member`**，`WIKI_PATH` 指向 `members/{actor_id}/wiki/` |
| 3 | 用简短说明告知：Global Wiki 仅管理员可写；内容已记入 **个人 wiki** |
| 4 | 继续 ingest / 建页流程（个人 wiki，`read_write`） |
| 5 | 可选：引导 **提交 Global 审核**（见 [`llm-wiki-global-contribution.md`](llm-wiki-global-contribution.md)） |

**SKILL.md 需写明此分支**（P0-5），避免模型在 `read_only` 下反复重试 Global 路径。

**审核合并实现：** M0（P0）仅聊天提示 + `log.md` 记 `promotion_requested`；M1（P2 独立 PR）提供 Contributions API、admin 收件箱与 `wiki_merge` — 详见 [`llm-wiki-global-contribution.md`](llm-wiki-global-contribution.md)。

**有 active project/team 时：** 若用户明确说「加到**全局**」仍改投 **个人** wiki（已拍板）；若说「加到项目/团队 wiki」则保持当前 project/team scope。

### 3.5 从 legacy `~/wiki` 迁移（P2，已拍板）

**不纳入 P0。** legacy 迁移以 **P2 可选 CLI** 交付，避免阻塞联合 PR。

| 场景 | 处理 |
|------|------|
| 单用户 → 开启 members | P2：`intellect wiki migrate-global` 将 `~/wiki` 复制到 `wiki/global/` |
| profile `.env` 有 `WIKI_PATH` | P0：`doctor` 警告；P2：migrate CLI + admin 删 `.env` 项 |
| Vault | `static/vault/` → `vaults/global/`（Phase 3 已有计划） |

---

## 4. 现状架构与根因

```mermaid
flowchart TB
    subgraph request [HTTP / Chat 请求]
        REQ[bind_request_member_context]
        CTX[RuntimeContext member/team/project]
    end

    subgraph worker [Streaming Worker]
        PUSH[push_member_runtime_env]
        ENV_ONLY[仅 INTELLECT_* 无 WIKI_PATH]
    end

    subgraph resolve [解析已实现 未注入]
        SNAP[build_env_snapshot]
        RESOLVE[resolve_wiki_target]
    end

    subgraph tools [工具执行]
        TERM[terminal_tool]
        FILE[file_tools]
    end

    REQ --> CTX --> PUSH --> ENV_ONLY --> TERM
    CTX -.->|未调用| SNAP --> RESOLVE
    TERM --> FILE
```

| # | 根因 | 影响 |
|---|------|------|
| 4.1 | `build_env_snapshot()` **未接入生产** | 子进程无 scoped `WIKI_PATH` |
| 4.2 | profile `.env` `WIKI_PATH` 覆盖租户 | 全员共用一个目录 |
| 4.3 | 无 Global RBAC / `WIKI_WRITE_MODE` | 无法「全员读、管理员写」 |
| 4.4 | `vault-builder` 无 `runtime_ctx` | scoped 会话结束不触发正确 vault 构建 |
| 4.5 | 遗留 `_llm_wiki_resolve_scoped_path()` | 存在性降级语义（已无调用方，应删除） |

---

## 5. llm-wiki Skill 更新策略

Skill 更新分 **两层**，不可混为一谈：

### 5.1 层 A — Skill 包（SKILL.md / 指令协议）

**来源：** `intellect-agent/skills/research/llm-wiki/`，经 `tools/skills_sync.py` 同步到 `~/.intellect/skills/`。

| 机制 | 行为 |
|------|------|
| **`intellect update`** | 调用 `sync_skills()`：新 skill 复制；未改动的 bundled skill 按 manifest hash **自动更新** |
| **用户未改 skill** | manifest `origin_hash == user_hash` → 安全覆盖更新 |
| **用户改过 SKILL.md** | 标记 `user_modified`，**跳过**自动更新；`intellect skills check` 提示 |
| **强制对齐** | `intellect skills reset research/llm-wiki`（或 restore 官方副本） |
| **版本字段** | frontmatter `version: x.y.z`；运行时注入 `WIKI_SKILL_VERSION` |

**联合发布规则（已拍板 — P0 intellect-agent 联合 PR）：**

1. 改 `SKILL.md` 协议（新 env 变量、步骤变更）→ **同一 release** 必须包含 `runtime_context` / `wiki_scaffold` / `file_tools` guard 等代码。
2. WebUI 仅消费契约（`WIKI_*` env、`can_write` API 字段），不单独改 skill 语义。
3. `CHANGELOG.md` + skill `version` minor bump 记录 breaking changes。

**WebUI 可观测（P2）：**

- Skills 面板：对 bundled `llm-wiki` 显示「有更新 / 已定制」徽章（复用 `skills check` 或 analytics）。
- Settings → Wiki：显示当前 `WIKI_SKILL_VERSION` 与 recommended 版本。

### 5.2 层 B — Wiki 数据（用户知识库内容）

Skill 升级 **不自动改写** 用户 wiki 页面；通过 **schema 版本** 管理：

| 构件 | 用途 |
|------|------|
| `SCHEMA.md` frontmatter `schema_version: N` | 标记 wiki 数据契约版本 |
| `intellect_cli/wiki_migrate.py`（新） | `intellect wiki migrate [--scope=]` 执行非破坏性迁移 |
| Skill orientation 步骤 | 若 `schema_version < SKILL_MIN_SCHEMA`，提示运行 migrate 或 admin 手动处理 |
| lint 规则变更 | 新版本 skill 可警告旧 frontmatter 字段，但不批量自动改文件 |

**迁移原则：**

- 默认 **非破坏性**（补字段、更新 `SCHEMA.md` 模板段、log 记录）。
- 破坏性变更（目录重组）需 major skill version + 显式 `intellect wiki migrate --apply`。
- 各 scope（member/team/project/global）**独立** migrate；Global 仅 admin 可执行 migrate。

### 5.3 升级操作手册（运维 / 用户）

```bash
# 1. 升级 agent + webui（联合 release）
intellect update

# 2. 检查 skill 是否落后或已定制
intellect skills check
intellect skills update research/llm-wiki   # 仅当未定制

# 3. 若 wiki schema 落后
intellect wiki migrate --dry-run
intellect wiki migrate --apply              # admin；global 需 Action.ADMIN

# 4. 重建 vault（各 scope）
# WebUI Wiki 面板 Rebuild，或 POST /api/wiki/build
```

### 5.4 Skill 更新与 Global RBAC 的交叉

- Skill 新增「向 Global ingest」步骤 → 必须检查 `WIKI_WRITE_MODE`（L1 + L2）。
- Skill `version` 升级若提高 `SKILL_MIN_SCHEMA`，Global wiki 的 migrate 同样仅 admin 可跑。
- 定制过 SKILL 的部署：在 `intellect skills check` 输出中附带 **wiki 契约变更摘要** 链接（release notes）。

---

## 6. 实施计划（分阶段）

**已拍板：** P0 以 **intellect-agent + intellect-webui 联合 PR** 交付；不单独立 WebUI 修补。

### Phase 0 — 联合 PR：运行时注入 + Global 路径 + Docker 透传

| ID | 仓库 | 任务 |
|----|------|------|
| P0-1 | agent | `inject_wiki_runtime_env(ctx, config)` 统一入口：设置 `WIKI_*` + `WIKI_WRITE_MODE` + `WIKI_SKILL_VERSION` |
| P0-2 | agent | `run_agent.py` / gateway / ACP：绑定 `RuntimeContext` 后调用 inject |
| P0-3 | webui | `push_member_runtime_env()` 调用同一 inject；`pop` 恢复 |
| P0-4 | agent | `resolve_wiki_target()` 增加 `wiki/global/`；`scoping: auto`；`WIKI_TARGET_SCOPE` |
| P0-5 | agent | `llm-wiki/SKILL.md`：`required_environment_variables`；删「目录不存在降级」；Global RBAC 说明 |
| P0-6 | agent | `terminal` 默认 `docker_forward_env` 含 `WIKI_*`；文档更新 `cli-config.yaml.example` |
| P0-7 | both | 测试：`test_runtime_context_wiki_path.py`、`test_wiki_global_rbac.py`、`test_terminal_wiki_env.py` |

**验收：**

- 成员 A 默认 `/llm-wiki` → `members/A/wiki/`；成员 B → `members/B/wiki/`。
- 普通成员 `echo $WIKI_WRITE_MODE` 在个人 wiki 为 `read_write`；显式 global 为 `read_only`。
- Admin 显式 global → `wiki/global/` 且 `read_write`。
- Docker terminal：`echo $WIKI_PATH` 与 host 一致。

### Phase 1 — 硬拦 + API + vault-builder

| ID | 任务 |
|----|------|
| P1-1 | `wiki_guard.py` + `file_tools` 写路径拦截 |
| P1-2 | `POST /api/wiki/init|build` global scope RBAC；catalog `can_write` |
| P1-3 | `vault-builder` 传入 session `runtime_ctx` |
| P1-4 | 删除 `_llm_wiki_resolve_scoped_path()` 死代码 |
| P1-5 | Global scope API：`authorize(role, Action.ADMIN)` 接线 |

### Phase 2 — UX + Skill 数据迁移 + doctor

| ID | 任务 |
|----|------|
| P2-1 | Wiki 面板 Global 行：Read-only 徽章；admin Init/Rebuild |
| P2-2 | Composer `WIKI_SCOPE` chip + admin 切换 Global |
| P2-3 | `intellect wiki migrate` + `SCHEMA.md` `schema_version` |
| P2-4 | `intellect doctor` 多租户 `WIKI_PATH` 警告；Skills 面板更新提示 |
| P2-5 | **`intellect wiki migrate-global`**（legacy `~/wiki` → `wiki/global/`，已拍板放 P2） |

---

## 7. 关键实现草案

### 7.1 `inject_wiki_runtime_env`（agent 侧单入口）

```python
# agent/runtime_context.py
def inject_wiki_runtime_env(
    runtime_ctx: RuntimeContext | None,
    config: dict | None,
    *,
    target_scope: str | None = None,  # 显式 "global" 等
    actor_role: str | None = None,
) -> dict[str, str]:
    """Set WIKI_* in os.environ; return snapshot for restore."""
    target = resolve_wiki_target(
        intellect_home=get_intellect_home(),
        member_id=runtime_ctx.member_id if runtime_ctx else None,
        team_id=runtime_ctx.team_id if runtime_ctx else None,
        project_id=runtime_ctx.project_id if runtime_ctx else None,
        target_scope=target_scope,
        env_wiki_path=_env_wiki_path_for_scoping(config),
        config=config,
    )
    write_mode = _wiki_write_mode(target.scope, actor_role, runtime_ctx, config)
    old = _snapshot_wiki_env_keys()
    os.environ["WIKI_PATH"] = str(target.path)
    os.environ["WIKI_SCOPE"] = target.scope
    os.environ["WIKI_SCOPE_ID"] = target.scope_id or ""
    os.environ["WIKI_WRITE_MODE"] = write_mode
    os.environ["WIKI_SKILL_VERSION"] = _loaded_llm_wiki_skill_version()
    return old
```

### 7.2 `resolve_wiki_target` 扩展签名

```python
def resolve_wiki_target(
    *,
    intellect_home: Path | str,
    member_id: str | None = None,
    team_id: str | None = None,
    project_id: str | None = None,
    target_scope: str | None = None,  # 显式 "global"
    env_wiki_path: str | None = None,
    config: dict | None = None,
) -> WikiTarget:
    if target_scope == "global":
        return WikiTarget(home / "wiki" / "global", "global", None, "global")
    # ... 既有 project → team → member → legacy_global
```

### 7.3 WebUI catalog 扩展

```json
{
  "scope": "global",
  "scope_id": null,
  "display_name": "Global Wiki",
  "can_read": true,
  "can_write": false,
  "write_mode": "read_only",
  "badge": "missing"
}
```

`can_write` 由 `_actor_role` + `authorize(role, Action.ADMIN)` 计算。

---

## 8. 测试计划

| 层级 | 用例 |
|------|------|
| 单元 | `resolve_wiki_target`：五 scope + `scoping:auto` + 无降级 |
| 单元 | `inject_wiki_runtime_env`：member/project + global 显式 + write_mode 矩阵 |
| 单元 | `wiki_guard`：global + read_only → 拒绝；member path → 允许 |
| API | catalog：member `can_write=false` on global；owner `true` |
| API | `POST /api/wiki/init scope=global`：member 403；admin 200 |
| 集成 | 联合 PR：streaming + terminal `echo $WIKI_PATH`（local + docker） |
| 集成 | skill sync：`intellect update` 后 `WIKI_SKILL_VERSION` 变化 |
| 手工 | 普通成员 Global Vault 可读；说「写入 global」→ 改投个人 wiki 并成功写入 |
| 手工 | admin global ingest 成功；team/project 成员均可写各自 scoped wiki |

---

## 9. 已拍板项（评审闭环 2026-06-07）

| # | 议题 | 决定 |
|---|------|------|
| 1 | 目录不存在时是否降级 | **否** — 统一 **intended path**，与 agent 一致 |
| 2 | P0 实施边界 | **intellect-agent + intellect-webui 联合 PR** |
| 3 | Docker terminal | **默认 forward `WIKI_PATH`、`WIKI_SCOPE`、`WIKI_SCOPE_ID`、`WIKI_WRITE_MODE`** |
| 4 | Global Wiki 写权限 | **仅 Profile `owner` / `admin`**；全员可读 |
| 5 | Global Wiki 路径 | **`{INTELLECT_HOME}/wiki/global/`**（多租户）；单用户仍可用 legacy |
| 6 | Skill 更新 | **包同步**（`skills_sync`）与 **数据迁移**（`wiki migrate`）分层 |
| 7 | Team / Project wiki 写权限（v1） | **成员资格内全员可写** |
| 8 | 普通成员「写入 global」 | **改投个人 wiki** + 说明 Global 只读（§3.4.1） |
| 9 | legacy `~/wiki` 迁移 | **P2** 可选 CLI `intellect wiki migrate-global`（不阻塞 P0） |
| 10 | Global 写权限判定 | **v1 复用 `Action.ADMIN`**，不新增 `WIKI_GLOBAL_WRITE` 枚举 |

---

## 10. 向后兼容

| 用户类型 | 影响 | 缓解 |
|----------|------|------|
| 单用户、无 members | 无变化 | — |
| 多成员 + profile `.env` `WIKI_PATH` | 会话默认不再跟 `.env` | doctor 警告 + 迁移到 `wiki/global/` |
| 已有 `~/wiki` 内容 | 不自动复制 | `intellect wiki migrate-global` |
| 定制 `llm-wiki` SKILL | 不自动覆盖 | `skills check` + 手动 merge release notes |

---

## 11. 与现有计划的关系

| 文档 | 关系 |
|------|------|
| `llm-wiki-init-vault-routing-ui.md` | init/build API；本方案补 Global RBAC + 运行时注入 |
| `wiki-vault-browser-panel.md` | catalog 增加 Global 行 `can_write` / Read-only UX |
| `vault-scheduled-build-phase3.md` | 定时构建扫描含 `wiki/global/` |
| `docs/plans/README.md` | Phase 1b 子项对齐本方案 |

---

## 12. 评审结论

- [x] 批准 **Phase 0 联合 PR** 范围（§6）  
- [x] Global Wiki：`wiki/global/` + owner/admin 写、全员读  
- [x] intended path、无存在性降级  
- [x] Docker 默认 forward `WIKI_*`  
- [x] Skill 更新双层策略（§5）  
- [x] Team/Project v1 全员可写；成员求写 Global → 改投个人 wiki  
- [x] legacy 迁移 P2；Global 写权限 v1 用 `Action.ADMIN`  
- [ ] 指定联合 PR owner 与 release 版本号（实施前填）
