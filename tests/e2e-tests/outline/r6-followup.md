# R6 后续项测试大纲与手册↔代码双向检视

## 1. 覆盖范围（第 1-6 项）

| 项 | 内容 | 用例 |
|---|---|---|
| 1 | Passkey 真实浏览器注册/登录与无密码登录页 | TC-R6F-01 |
| 2 | 双成员/双团队 + 双 WebUI 实例跨实例唤醒与租户隔离、网关租户头 | TC-R6F-02 |
| 3 | `sdlc-review` 技能入仓 + 缺技能降级（Rust/Python 门禁） | TC-R6F-04 |
| 4 | R6-02 记忆提示真实浏览器（亮/暗/移动端） | TC-R6F-03 |
| 5 | 文档口径清理（runbook / followup-status / 报告） | TC-R6F-05 |
| 6 | Phase 5 P-4 延后项归档 | TC-R6F-05 |

截图/证据目录：`tests/e2e-tests/results/r6-followup/`；夹具：`tests/e2e-tests/fixtures/r6-followup/`；spec：`tests/e2e-tests/spec/r6-followup-spec.md`。

## 2. 五轴覆盖说明

- 正常：Passkey 注册+登录；双实例各建会话；记忆提示展示；审核技能解析。
- 边界：无密码仅 Passkey 登录页（无密码表单）；移动端 390px；跨租户读取；技能缺失。
- 错误：跨租户请求 404；网关租户头不匹配 403；技能路径穿越/缺 `SKILL.md` 被拒。
- 跨模块：WebUI↔Redis↔第二 WebUI 实例；网关↔CLI worker；登录页↔Passkey 存储。
- 直达入口：`/login?local=1`、`/login`、`/api/auth/passkey/*`、`/api/sessions`、`/api/session`、`/v1/models`。

## 3. 手册↔代码双向检视差异清单

| 手册条目 | 代码依据 | 差异/处置 |
|---|---|---|
| Passkey 无密码登录页隐藏密码表单 | `static/login.js::refreshPasskeyButton` | 原代码只显示按钮，未隐藏密码表单/旧副标题 → 已修复，补断言 |
| Passkey 只支持 Legacy 部署 | `static/user-profile.js:246-267` `profile.mode === 'legacy'` | 成员部署无入口 → 写入 R6 范围注记，不伪造成员模式通过 |
| 跨租户会话 404 | `api/session_visibility.py::apply_member_scope_to_session_rows`、`routes.py` `/api/session` | 一致；真实双实例验证通过 |
| Redis 唤醒只含最小刷新 | `api/session_events.py:119`、`api/gateway_watcher.py` | 一致；双实例验证 B 拉取次数+1 且无 A 会话 |
| 网关租户头拒绝 | `intellect-core/src/identity.rs:105-161`、`api/auth/mod.rs:580` | 一致；真实 `403 tenant_mismatch` 验证通过 |
| 缺技能不阻断 worker | `spawn.rs::skill_available_in_home`、`kanban_db.py::_skill_available_in_home` | 原代码强制 `--skills` 导致 CLI 致命退出 → 已修复 |
| 记忆提示主题/移动端 | `style.css:5746-5757`、`static/ui.js:3810-3818` | 一致；真实事件触发后三视图通过 |
| Phase 5 P-4 延后归档 | `docs/plans/2026-12-17-phase-decision-review.md` | 原表仅一行结论，无归档段 → 增补复核归档与触发条件 |
