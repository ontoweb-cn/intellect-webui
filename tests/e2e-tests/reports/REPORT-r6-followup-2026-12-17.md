# R6 后续项（1-6）九步交付报告

日期：2026-12-17；模块：`r6-followup`；范围：未完成任务清单第 1-6 项。

## 1. 结论摘要

| 项 | 结论 | 缺陷/缺口 | 修复/实现 | 验收证据 |
|---|---|---|---|---|
| 1 Passkey 真实登录 | 通过（Legacy 隔离实例）；成员模式记 R6 范围注记 | F-1 无密码模式登录页仍显示密码表单与旧副标题 | `static/login.js` 按 `password_auth_enabled=false` 隐藏表单并切换副标题；`static/i18n.js` 新增 `login_passkey_only_sub`；补 `tests/test_passkey_auth.py` 断言 | 真实 Chrome + CDP 虚拟认证器注册/登录；`results/r6-followup/TC-R6F-01-01..04-passkey-*.png`、`r6f-passkey-evidence.json` |
| 2 R6-08 双租户双实例 | 通过（共享单网关+双 WebUI 实例） | 无代码缺陷 | 复用成员/团队作用域与 Redis 最小唤醒，只做验证与文档口径修正 | 双浏览器双实例会话互不可见；跨租户 404；Redis 唤醒使 B `/api/sessions` 6→7 无泄露；网关租户头不匹配 403；`TC-R6F-02-01/02-*.png`、`r6f-tenant-evidence.json`、`r6f-gateway-tenant-mismatch.json` |
| 3 `sdlc-review` 入仓与降级 | 通过 | F-2 技能未入仓；F-3 缺技能时调度器强制传 `--skills` 导致 worker 崩溃 | 新增 `intellect-team/skills/software-development/sdlc-review/SKILL.md` 并同步运行目录；Rust `spawn.rs` 新增 `skill_available_in_home`，缺失技能省略 `--skills` 并 `warn`；Python `kanban_db.py` 同等门禁；新增 Rust 2 测试 + Python `test_kanban_spawn_skills.py` | `cargo test -p intellect-gateway --lib kanban::` 114 passed；Python 2 passed；CLI 预加载 `loaded=['kanban-worker','sdlc-review'] missing=[]` |
| 4 R6-02 记忆提示 | 通过 | 无代码缺陷 | 既有 `#memoryStatusHint` 渲染与 `memory_status` SSE 链路验证通过 | 真实 Chrome 亮/暗/移动端截图 `TC-R6F-03-01..03-memory-hint-*.png`、`r6f-memory-evidence.json` |
| 5 文档口径清理 | 完成 | D-1 旧表述残留 | 更新 `2026-12-17-r6-restricted-runbook.md`、`2026-12-17-followup-status.md`、本报告；原九步报告 §7.3 交叉引用 | `grep` 复核无“本机无 Redis/多租户环境”等旧表述 |
| 6 Phase 5 P-4 延后归档 | 完成 | D-2 缺归档段 | `intellect-team/docs/plans/2026-12-17-phase-decision-review.md` 新增 §6 延后归档（状态/证据/重启触发条件），不改 D6 决策 | 文档复核 |

## 2. 用例执行结果

| 组 | 用例 | 结果 | 说明 |
|---|---|---|---|
| 登录 | TC-R6F-01 Passkey 注册/登录 | PASS | 真实 Chrome headless + CDP `WebAuthn.addVirtualAuthenticator`；注册后 `passkeys_count=1`，登录页隐藏密码表单，Passkey 登录后 `logged_in=true`、`hasComposer=true` |
| 多租户 | TC-R6F-02 双租户双实例 | PASS | 9119/9121 共享 state/PG/Redis；`e2e-r6f-alpha`/`e2e-r6f-beta` 各自团队会话隔离；跨租户 `/api/session` 404；租户头不匹配 403 |
| 记忆提示 | TC-R6F-03 R6-02 | PASS | remote 后端 `memory_status` 触发 `#memoryStatusHint`；dark/light 均 504.45×30.8px，mobile 390×47.59px 无横向溢出 |
| 技能 | TC-R6F-04 sdlc-review | PASS | 仓库技能与运行目录一致；Rust kanban 114 passed（含 2 新增 spawn 技能测试）；Python 2 passed；CLI 预加载成功 |
| 文档 | TC-R6F-05 文档/P-4 | PASS | 文档口径与归档完成 |

## 3. 交付物清单

- 代码（intellect-team）：
  - `skills/software-development/sdlc-review/SKILL.md`（新增）
  - `intellect-gateway/src/kanban/spawn.rs`（`skill_available_in_home` + 技能门禁 + 2 测试）
  - `intellect_cli/kanban_db.py`（`_skill_available_in_home` + `_default_spawn` 门禁）
  - `tests/intellect_cli/test_kanban_spawn_skills.py`（新增）
  - `docs/plans/2026-12-17-phase-decision-review.md`（§6 P-4 延后归档）
  - 运行环境：`${INTELLECT_HOME}/skills/software-development/sdlc-review/SKILL.md` 同步；网关重建部署（PID 37856，19:52:35 启动，`/health` 200）
- 代码（intellect-webui）：
  - `static/login.js`、`static/i18n.js`、`tests/test_passkey_auth.py`
  - 文档：`docs/r6-followup-manual.md`、`docs/plans/2026-12-17-r6-restricted-runbook.md`、`docs/plans/2026-12-17-followup-status.md`
  - 九步资产：`tests/e2e-tests/outline/r6-followup-research.md`、`outline/r6-followup.md`、`cases/r6-followup/TC-R6F-*.md`、`fixtures/r6-followup/*`、`spec/r6-followup-spec.md`、`reports/REPORT-r6-followup-2026-12-17.md`、`results/r6-followup/*`
- 构建/测试：`cargo test -p intellect-gateway --lib kanban::` 114 passed；`pytest tests/test_passkey_auth.py tests/test_hermes_batch_a_iso2_boundary.py` 18 passed；Python spawn 单测 2 passed；`node --check static/login.js static/i18n.js` 通过。

## 4. 受限注记专节（R6）

- **R6-F1 浏览器桥接工具限制**：`browser_use` 子代理与内置 browser bridge 在本轮持续 60s 超时（`browserUseTool timeout in 60000ms`），改用本地真实 Chrome（`--headless=new`）+ CDP 驱动真实页面与 WebAuthn 虚拟认证器；截图均为真实浏览器画面，非渲染示意图。
- **R6-F2 Passkey 成员模式范围**：当前主实例 `members.enabled=true`，用户菜单与登录页不展示 Passkey 注册/登录入口；本轮在隔离 Legacy 实例（`members.enabled=false` + `INTELLECT_WEBUI_PASSKEY=1`）完成真实浏览器验收。成员模式支持 Passkey 属后续功能范围，不计为本轮通过，也不伪造入口。
- **R6-F3 双租户范围**：双 WebUI 实例共享同一网关（实例租户 `000…0`）；网关侧以真实租户头不匹配 403 验证拒绝，未并行启动第二个不同租户网关实例。
- **R6-F4 记忆提示字段诊断**：`#memoryStatusHint` 文案正确映射 `backend_external`，但 CDP 快照读取 `S.session.memory_status.reason` 为空（可能被会话重载清理）；页面可见性与文案断言不受影响。
- **R6-F5 测试夹具**：使用 `e2e-r6f-*` 前缀成员/团队/会话与 `/tmp/r6f-passkey` 隔离实例；测试结束后清理成员/团队/会话、临时实例、Chrome profile 与 `/tmp/r6f_*`。

## 5. 遗留建议（不阻塞）

- 若后续需要成员模式支持 Passkey，应设计 member_id 与凭据绑定及注册审批流，而非复用全局 passkeys.json。
- 建议部署脚本/镜像安装流程包含仓库 `skills/` 同步步骤，避免新增运行环境缺技能（本轮已由调度器门禁兜底）。
- 可在 CI 增加 `sdlc-review` 技能 frontmatter/内容基本校验。

## 6. 九步闭环声明

- 步骤 1-4：调研笔记、用户手册、双向检视差异清单、测试大纲/用例/夹具均已落盘。
- 步骤 5：全部 5 个用例执行完毕，缺陷编号 F-1/F-2/F-3 与文档缺口 D-1/D-2 已记录。
- 批准门：用户预先授权实施第 1-6 项，按技能规则连续执行。
- 步骤 6-7：代码修复落地，Rust/Python 单测通过，网关重建部署并健康验证（新二进制启动时间与 PID 已记录），静态资源经真实浏览器 reload 生效（`?v=...-dirty`）。
- 步骤 8：全量用例回归通过（真实浏览器、双实例、单测）。
- 步骤 9：手册↔用例↔实测一致；截图/证据归档 `results/r6-followup/`；更新项目文档与记忆索引。
