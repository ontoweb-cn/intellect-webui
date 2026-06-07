# Vault 定时构建（`build_trigger: scheduled`）— Phase 3 设计方案

> 状态：✅ 已实施（2026-06-07）  
> 日期：2026-06-07  
> 关联：`docs/plans/README.md` §LLM WIKI Phase 3、`docs/plans/llm-wiki-init-vault-routing-ui.md`、`intellect-agent/plugins/vault-builder/`、`quartz/build.sh`

---

## 1. 背景

### 1.1 已有能力

| 触发方式 | 配置 | 实现位置 | 状态 |
|----------|------|----------|------|
| **会话结束自动** | `vault.build_trigger: auto` | `vault-builder` 插件 `on_session_end` | ✅ 已实现（scoped 上下文有缺口） |
| **手动** | `manual` 或 UI/API | WebUI `POST /api/wiki/build`、Insights Rebuild | ✅ 已实现 |
| **定时** | `vault.build_trigger: scheduled` + `vault.build_schedule` | — | ❌ **仅配置占位，无运行时** |

`config.yaml` / `cli-config.yaml.example` 已定义：

```yaml
vault:
  build_trigger: scheduled   # auto | manual | scheduled
  build_schedule: "0 * * * *"   # 标准 5 段 cron（与 intellect cron 作业相同）
  build_throttle_seconds: 600
  build_timeout_seconds: 300
```

`vault-builder` 在 `build_trigger != "auto"` 时直接 `return`，**不会**处理 `scheduled`。

### 1.2 目标

| # | 目标 | 成功标准 |
|---|------|----------|
| G1 | **按 cron 触发构建** | `build_trigger: scheduled` 时，在 `build_schedule` 到达时刻自动对符合条件的 wiki 执行 Quartz 构建 |
| G2 | **多租户覆盖** | 扫描 global + `projects/*/wiki`、`teams/*/wiki`、`members/*/wiki`，而非仅当前会话 scope |
| G3 | **与现有约束一致** | 复用 `build_throttle_seconds`、`build_timeout_seconds`、`.last-build-state.json`；不与进行中的构建冲突 |
| G4 | **可观测** | 日志 + API 可查询上次/下次定时 tick 与 per-vault 结果 |
| G5 | **部署可预期** | 行为与现有「定时任务依赖 gateway」文档一致；提供无 gateway 时的备选路径 |

### 1.3 非目标（本阶段）

- `static/vault/` → `vaults/global/` 目录迁移（README Phase 3 另一项，独立 PR）
- `scheduled` + `auto` 同时启用（配置保持**互斥**三选一）
- 在 WebUI 进程内默认启动完整调度器（见 §4 备选，默认不做）
- 替换 Quartz / 改用其他 SSG

---

## 2. 方案对比

### 方案 A：挂接 Gateway Cron Ticker（推荐）

在 `gateway/run.py` 的 `_start_cron_ticker` 中，与 **Curator** 相同模式周期性调用 `maybe_run_vault_scheduled_builds()`：

- 每 60s（或每 N tick）**轮询**一次
- 函数内部用 `croniter` + 持久化 `last_scheduled_tick_at` 判断是否真的「到点」
- 到点后执行 wiki 发现 + 构建

| 优点 | 缺点 |
|------|------|
| 与现有 cron / curator 运维模型一致 | 需要 `intellect gateway` 常驻 |
| 不污染用户 `cron/jobs.json` | WebUI-only 部署默认定时不工作 |
| 单进程、无额外守护程序 | |

### 方案 B：注册隐藏 Cron 作业

在 `build_trigger` 切到 `scheduled` 时，向 `jobs.json` 写入系统作业 `__vault_rebuild__`。

| 优点 | 缺点 |
|------|------|
| 完全复用 cron 调度与 Tasks UI | 语义不符（非 agent 提示任务） |
| | 用户可见/可误删；多 profile 同步复杂 |

### 方案 C：WebUI 内置后台线程

WebUI `bootstrap.py` 启动时开线程跑 croniter。

| 优点 | 缺点 |
|------|------|
| 不依赖 gateway | 与「构建归 agent/gateway 侧」架构不一致 |
| | Gateway + WebUI 双开可能**重复构建** |
| | WebUI 重启会打乱调度锚点 |

### 方案 D：CLI + 外部 Cron（补充）

提供 `intellect vault tick`（或 `intellect wiki build --scheduled`），由 K8s CronJob / system crontab 调用。

| 优点 | 缺点 |
|------|------|
| 云原生、无 gateway 也可 | 需用户自行配置外部调度 |
| 适合 CI/运维 | 非开箱即用 |

### 推荐组合

**主路径：A（Gateway ticker）**  
**补充：D（CLI tick + 可选 `POST /api/vault/tick`）**  
**UI：扩展 Settings 的 vault 配置（`build_trigger` + `build_schedule`）**

---

## 3. 架构

### 3.1 模块划分（共享构建核心）

将构建逻辑从 `vault-builder` 与 WebUI `api/routes.py` 抽到 **intellect-agent**：

```
intellect_cli/
  wiki_scaffold.py      # 已有：路径解析 + init
  vault_build.py        # 新增：发现、排队、执行、状态
```

建议导出：

```python
@dataclass
class VaultBuildTarget:
    scope: str              # global | project | team | member
    scope_id: str | None
    wiki_path: Path
    vault_output: Path
    base_path: str          # /vault/p/foo 等
    title: str

def discover_vault_build_targets(intellect_home: Path) -> list[VaultBuildTarget]:
    """扫描磁盘上存在的 wiki 目录（见 §3.2）。"""

def should_build_vault(
    target: VaultBuildTarget,
    *,
    last_build_ts: float,
    wiki_mtime: float,
    throttle_seconds: int,
    force: bool = False,
) -> bool:
    """节流 + 是否有 wiki 变更（scheduled 默认跳过无变更的 vault）。"""

def run_vault_build(target: VaultBuildTarget, *, timeout: int) -> BuildResult:
    """调用 quartz/build.sh（同步，供线程池执行）。"""

def run_scheduled_vault_tick(
    vcfg: dict,
    *,
    intellect_home: Path,
    force: bool = False,
) -> ScheduledTickResult:
    """一次定时 tick：到点则 discover → filter → build。"""
```

WebUI `POST /api/wiki/build` 与 `vault-builder` 插件改为调用 `vault_build` 模块，避免三份重复逻辑。

### 3.2 Wiki 发现规则

在 `{INTELLECT_HOME}` 下扫描：

| 路径模式 | scope | vault 输出 |
|----------|-------|------------|
| `projects/{id}/wiki/` | project | `vaults/projects/{id}/` |
| `teams/{id}/wiki/` | team | `vaults/teams/{id}/` |
| `members/{id}/wiki/` | member | `vaults/members/{id}/` |
| global（见下） | global | `vaults/global/` 或 `static/vault/`（迁移前） |

**Global wiki 解析顺序**（与 `wiki_scaffold.resolve_wiki_target` 一致，无 tenant 上下文）：

1. `WIKI_PATH` env  
2. `skills.config.wiki.path`  
3. `~/wiki`

**目录准入条件**（满足其一即可列入候选）：

- 存在 `SCHEMA.md` 或 `index.md`，或  
- 存在任意 `entities|concepts|comparisons|queries/**/*.md`

**安全**：跳过 `safe_slug` 无效 id；不对 forbidden root 执行 build。

### 3.3 定时语义

**轮询 vs 触发**

- Gateway 每 **60s** 调用一次 `maybe_run_vault_scheduled_builds()`（`VAULT_SCHEDULE_POLL_EVERY = 1` tick，与 curator _poll_ 分离）
- 函数开头：若 `build_trigger != "scheduled"` → 立即返回
- 使用 `croniter(build_schedule, last_scheduled_tick_at)` 计算下次触发；若 `now >= next_due` → 执行 tick，并更新 `last_scheduled_tick_at = now`（先 advance 再 build，对齐 cron `advance_next_run` 防重入）

**单次 tick 内对每个 target**

1. 读 `.last-build-state.json[vault_key].last_build_ts`  
2. 计算 `wiki_mtime`（与 vault-builder 相同：wiki 下最新 `.md` mtime）  
3. 若 `wiki_mtime <= last_build_ts` 且非 `force` → **跳过**（定时只构建「有变更」的 vault，避免空跑）  
4. 若距上次构建 `< build_throttle_seconds` → 跳过  
5. 获取进程级 **build lock**（同一时刻最多 1 个 Quartz 构建，避免 CPU/IO 争抢）  
6. 执行 `run_vault_build`；更新 state

**默认 schedule** `0 * * * *` = 每小时整点；与 throttle 600s 共存（同一 vault 仍最少 10 分钟一次）。

### 3.4 三种 `build_trigger` 互斥行为

| 模式 | vault-builder `on_session_end` | Gateway scheduled tick | WebUI/API 手动 |
|------|:----------------------------:|:----------------------:|:--------------:|
| `auto` | ✅（有 wiki 变更时） | ❌ | ✅ |
| `manual` | ❌ | ❌ | ✅ |
| `scheduled` | ❌ | ✅（到点 + 有变更） | ✅（`force` 可选） |

手动 API 不受 `build_trigger` 限制（与当前 `POST /api/wiki/build` 行为一致）；仅自动路径受模式门控。

### 3.5 状态持久化

扩展 `{INTELLECT_HOME}/vaults/.last-build-state.json`：

```json
{
  "_scheduler": {
    "last_scheduled_tick_at": "2026-06-07T12:00:00Z",
    "last_scheduled_status": "ok",
    "last_scheduled_summary": "built 2/5 vaults, skipped 3 unchanged"
  },
  "/abs/path/to/vaults/projects/foo": {
    "last_build_ts": 1717776000.0,
    "status": "ok",
    "trigger": "scheduled"
  }
}
```

`trigger` 取值：`auto` | `scheduled` | `manual` | `api`，便于 Insights 展示。

### 3.6 Gateway 挂接点

```python
# gateway/run.py — _start_cron_ticker 内
VAULT_SCHEDULE_EVERY = 1  # 每 tick 轮询（60s）；内部 croniter 控制真实频率

if tick_count % VAULT_SCHEDULE_EVERY == 0:
    try:
        from intellect_cli.vault_build import maybe_run_vault_scheduled_builds
        maybe_run_vault_scheduled_builds()
    except Exception as e:
        logger.debug("Vault scheduled tick error: %s", e)
```

`maybe_run_vault_scheduled_builds()` 必须：

- 轻量返回（<10ms）当非 scheduled 或未到点  
- 构建在**后台线程**执行，不阻塞 cron ticker（与 curator 不同，Quartz 可跑数分钟）

### 3.7 无 Gateway 时的备选

| 部署 | 推荐做法 |
|------|----------|
| 本地开发 | `intellect gateway` 或手动 Rebuild |
| Docker 双容器 | gateway 容器常驻（与现有 Scheduled Jobs 文档一致） |
| 仅 WebUI 容器 | 文档说明 scheduled 不生效；或用 K8s CronJob 调 `POST /api/vault/tick` |
| K8s | CronJob → `intellect vault tick` 或 HTTP tick |

**Phase 3 可选 follow-up（非默认）**：`vault.scheduler_in_webui: true` 在 WebUI 起轻量线程——仅当检测到 gateway 未运行时启用，且需文件锁与 gateway 互斥。

---

## 4. API 与 UI（WebUI）

### 4.1 扩展 `GET/POST /api/vault/config`

**GET** 增加调度状态（从 state 文件读取）：

```json
{
  "routing": "context",
  "build_trigger": "scheduled",
  "build_schedule": "0 * * * *",
  "build_throttle_seconds": 600,
  "build_timeout_seconds": 300,
  "scheduler": {
    "active": true,
    "gateway_required": true,
    "last_tick_at": "2026-06-07T11:00:00Z",
    "last_tick_status": "ok",
    "last_tick_summary": "built 1, skipped 4",
    "next_tick_estimate": "2026-06-07T12:00:00Z"
  }
}
```

`next_tick_estimate` 由服务端 `croniter` 计算（需 `croniter` 依赖，与 cron 子系统相同）。

**POST** 扩展可写字段：

```json
{
  "routing": "context",
  "build_trigger": "scheduled",
  "build_schedule": "0 */6 * * *"
}
```

校验：

- `build_trigger ∈ {auto, manual, scheduled}`  
- `build_schedule` 仅在 `scheduled` 时必填且需通过 `croniter(schedule)` 验证  
- 保存后 `reload_config()`；**无需重启 gateway**（tick 函数每次读 config）

### 4.2 新增 `POST /api/vault/tick`（可选，建议 P3b）

供外部调度器或管理员手动触发**一轮** scheduled 逻辑（等价于 `force=False` 的 scheduled tick）。

```json
// 请求
{ "force": false }

// 响应
{
  "ok": true,
  "built": 1,
  "skipped": 4,
  "failed": 0,
  "details": [...]
}
```

鉴权：已登录 + loopback 或 admin（与敏感 config 同级）。

### 4.3 Settings › LLM Wiki & Vault UI

在现有 routing 控件下方增加：

```
Build trigger
  ○ Auto — rebuild after agent sessions when wiki changes
  ○ Manual — rebuild only via button/API
  ○ Scheduled — rebuild on a cron schedule (requires gateway)

Cron schedule (when Scheduled)
  [ 0 * * * * ]   (helper: "Every hour at minute 0")

Last scheduled run: 2026-06-07 11:00 · built 1, skipped 4
Next estimated run: 2026-06-07 12:00
⚠ Scheduled builds require intellect gateway (see docs/docker.md)
```

Insights 卡 footer 可显示 `Next vault build: ~12:00`（仅 scheduled 模式）。

---

## 5. CLI（方案 D）

```bash
intellect vault tick [--force] [--json]
```

- 行为：调用 `run_scheduled_vault_tick(load_config().vault, force=...)`
- 退出码：0 = tick 成功（含「未到点、跳过」）；非 0 = 有构建失败
- 挂到 `intellect_cli` 主命令树（或 `intellect wiki vault-tick` 别名）

便于：

```cron
0 * * * * intellect vault tick
```

---

## 6. 序列图

```mermaid
sequenceDiagram
    participant GW as Gateway cron ticker
    participant VS as vault_build.maybe_run_scheduled
    participant CFG as config.yaml
    participant ST as .last-build-state.json
    participant Q as quartz/build.sh

    loop every 60s
        GW->>VS: maybe_run_vault_scheduled_builds()
        VS->>CFG: read vault.build_trigger
        alt not scheduled
            VS-->>GW: no-op
        else scheduled
            VS->>ST: read last_scheduled_tick_at
            VS->>VS: croniter due?
            alt not due
                VS-->>GW: no-op
            else due
                VS->>ST: advance last_scheduled_tick_at
                VS->>VS: discover_vault_build_targets()
                loop each target
                    VS->>VS: should_build? (mtime, throttle)
                    alt yes
                        VS->>Q: run_vault_build (bg thread)
                        VS->>ST: update last_build_ts
                    end
                end
                VS-->>GW: summary logged
            end
        end
    end
```

---

## 7. 并发与失败处理

| 场景 | 行为 |
|------|------|
| 两个 gateway 实例 | 依赖 **文件锁**（可复用 `cron/scheduler.py` tick lock 或独立 `vaults/.build.lock`） |
| scheduled tick 时 manual build 进行中 | 共享 `_VAULT_BUILD_LOCK`（WebUI 侧）与 agent 侧 build lock；后者优先统一到一个 lock 文件 |
| `build.sh` 失败 | 记录 `status: error` + stderr 摘要；**不**更新 `last_build_ts`（下次 tick 重试） |
| `build.sh` 超时 | `build_timeout_seconds` 后 kill；记 error |
| wiki 目录消失 | 从 discover 结果自然消失；state 保留旧条目无害 |
| Node/Quartz 未安装 | 记 error，`doctor` 可增加 `vault build` 检查项（可选） |

**Phase 3 建议**：全局串行（一次只跑一个 Quartz build）。多 vault 按 discover 顺序依次排队；后续可配置 `vault.max_parallel_builds: 1`。

---

## 8. 测试计划

### 8.1 单元测试（intellect-agent）

- `discover_vault_build_targets`：project/team/member/global 各一 fixture  
- `should_build_vault`：节流、无 mtime 变更跳过、force 覆盖  
- `cron due`：mock 时间 + `last_scheduled_tick_at`，验证到点/未到点  
- `run_scheduled_vault_tick`：mock `subprocess`，断言 state 更新  

### 8.2 WebUI 测试

- `POST /api/vault/config` 接受 `build_trigger` + `build_schedule`；非法 cron 400  
- `GET /api/vault/config` 返回 `scheduler` 块  
- `POST /api/vault/tick`（若实现）loopback 门禁  

### 8.3 手动 QA

1. `build_trigger: scheduled`，`build_schedule: "*/5 * * * *"`，gateway 运行，修改 wiki，5 分钟内观察 `vaults/` 更新  
2. 无 wiki 变更时 tick 应 skipped（日志可见）  
3. 停 gateway → 确认无构建；`intellect vault tick` 仍可触发  
4. Docker 双容器：文档链接与 Insights 提示正确  

---

## 9. 实施分期

| 阶段 | 内容 | 仓库 | 估时 |
|------|------|------|------|
| **P3a** | `intellect_cli/vault_build.py` + 抽取现有构建逻辑 + 单元测试 | agent | 1 PR |
| **P3b** | `maybe_run_vault_scheduled_builds` + gateway ticker 挂接 | agent | 1 PR |
| **P3c** | WebUI config API/UI 扩展（trigger + schedule + status） | webui | 1 PR |
| **P3d** | `intellect vault tick` + 可选 `POST /api/vault/tick` | agent + webui | 1 PR |
| **P3e** | vault-builder 传 runtime_ctx + 与 `vault_build` 统一 | agent | 可并行 |

**依赖顺序**：P3a → P3b；P3c 可与 P3b 并行；P3d 依赖 P3a。

---

## 10. 开放问题（评审拍板）

1. **定时构建是否只构建「有变更」的 wiki？**  
   - 建议：**是**（默认）；`force=true` on tick/API 可全量重建。

2. **scheduled 是否扫描「全部租户」？**  
   - 建议：**是**（discover 全量）；不按当前登录用户过滤。实例级运维语义。

3. **WebUI 默认线程调度要不要做？**  
   - 建议：**否**（Phase 3）；仅文档 + gateway + CLI/HTTP tick。减少双调度风险。

4. **`build_schedule` 用 5 段还是 6 段 cron？**  
   - 建议：与 intellect cron **一致（5 段）**；UI 提示格式。

5. **state 文件与 WebUI in-memory `_VAULT_BUILD_JOBS` 如何统一？**  
   - 建议：长期以 **磁盘 state + 可选内存 job 表** 双写；Insights 读 API 合并两者。P3 至少写 state，WebUI job 表用于进行中的进度。

---

## 11. 评审清单

- [ ] 主路径：Gateway ticker + `intellect_cli/vault_build.py`  
- [ ] 发现规则与互斥 trigger 表  
- [ ] 开放问题 §10 拍板  
- [ ] 批准后进入 P3a 实现
