# R6 后续项（1-6）缺陷清单与修复 Spec

用户已在本轮指令中预先授权「调用九步交付技能实施 1-6 项」，按技能批准门规则，本 spec 记录批准范围后连续执行至完成。

## 1. 缺陷/缺口清单

| 编号 | 级别 | 来源用例 | 现象/证据 | 根因 |
|---|---|---|---|---|
| F-1 | 中 | TC-R6F-01 | 无密码模式（仅 Passkey）下登录页仍显示密码输入框与 Sign In 按钮，副标题仍为“输入密码继续使用” | `static/login.js::refreshPasskeyButton` 仅显示 Passkey 按钮，未根据 `password_auth_enabled=false` 隐藏密码表单 |
| F-2 | 高 | TC-R6F-04 / R6-07 | 网关 `spawn_review_workers` 强制 `--skills sdlc-review`，但仓库与部署均无该技能，worker 启动即 `Unknown skill(s): sdlc-review` 退出并触发 crashed 重试 | 技能资产未入仓；调度器未校验技能可解析性 |
| F-3 | 中 | TC-R6F-04 | 缺技能时 Rust/Python 调度器均盲目追加 `--skills`，把可降级问题放大为 worker 崩溃 | 无统一的 `skill_available_in_home` 门禁 |
| D-1 | 低 | TC-R6F-05 | runbook 仍写“本机无 Redis/多租户环境”；followup-status 仍写 R6-02/Passkey 受限 | 上轮补齐后未回写口径 |
| D-2 | 低 | TC-R6F-05 | Phase 5 P-4 仅表中一行“维持无排期”，缺少可追溯归档段 | 延后项归档缺失 |

## 2. 修复方案与取舍

1. **F-1**：`static/login.js` 在 `data.passkeys_enabled` 且 `data.password_auth_enabled === false` 时隐藏 `#login-form` 并把 `#login-single .sub` 文案设为新增 i18n key `login_passkey_only_sub`（en/zh，`static/i18n.js`）；在 `tests/test_passkey_auth.py` 增加源码断言。不改为成员模式 Passkey（范围外，记录 R6 注记）。
2. **F-2**：新增仓库技能 `intellect-team/skills/software-development/sdlc-review/SKILL.md`（审核流程：kanban_show → 核查验收 → kanban_comment → kanban_complete/kanban_block），同步到本机 `${INTELLECT_HOME}/skills/software-development/sdlc-review/SKILL.md`。
3. **F-3**：
   - Rust `spawn.rs`：新增 `skill_available_in_home(home, skill)`（直接根 + `skills/**` 嵌套扫描 + 路径穿越拒绝），`kanban-worker` 与任务级技能循环均按 worker home 门禁，缺失技能 `warn` 并省略 `--skills`；补 2 个单测。
   - Python `kanban_db.py`：新增 `_skill_available_in_home`，`_kanban_worker_skill_available` 复用，`_default_spawn` 的 `task.skills` 循环缺失跳过并 `_log.warning`；新增 `tests/intellect_cli/test_kanban_spawn_skills.py`。
4. **D-1/D-2**：更新 WebUI runbook/followup-status/报告，并在 `intellect-team/docs/plans/2026-12-17-phase-decision-review.md` 追加 Phase 5 P-4 延后归档专节；不改变既有 D6 决策。

## 3. 验收标准

- Passkey 隔离 Legacy 实例真实 Chrome：注册成功、登录页无密码表单、Passkey 登录后进入主界面（截图归档）。
- 双 WebUI 实例 + 双成员/团队：会话列表互不出现、跨租户读取 404、Redis 唤醒触发第二实例刷新且不泄露；网关租户头不匹配 403。
- R6-02：提示条在真实 `memory_status` 事件后于亮/暗/移动端均可见且布局正常。
- Rust `kanban::` 与 Python 新单测全绿；文档口径 grep 无旧表述残留。
