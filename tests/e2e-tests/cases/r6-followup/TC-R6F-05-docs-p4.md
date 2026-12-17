# TC-R6F-05 文档口径清理与 Phase 5 P-4 归档

- 前置依赖：本轮 runbook / followup-status / 报告 / phase-decision-review 文档。
- 隔离声明：仅文档编辑，不改已生效决策。

| # | 检查项 | 预期结果 |
|---|---|---|
| 1 | 搜索 runbook 中「本机无 Redis/多租户环境」 | 无残留；改为真实 Redis + 双实例已验证口径 |
| 2 | 搜索 followup-status 中「R6-02 仍受限」「Passkey 登录仍受限」 | 更新为 R6-02 已通过、Passkey Legacy 实测通过（成员模式范围注记） |
| 3 | `intellect-team/docs/plans/2026-12-17-phase-decision-review.md` | 增补 Phase 5 P-4 延后归档专节（状态、证据、重启触发条件） |
| 4 | 本报告受限注记专节 | 覆盖工具限制（browser_use 超时→CDP）、成员模式 Passkey 范围、单网关双实例范围 |
