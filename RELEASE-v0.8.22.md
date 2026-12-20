# v0.8.22 发布注记（2026-12-20）

随 intellect-team v0.8.22（b26d9035，Phase 5 启动版）同号发版。

- webui 业务代码与 v0.8.21（`18f7fe0` 系）一致：本版本无前端/API 行为变更。
- 新增 `tests/test_release_entry_declaration.py`：O-05 前置守卫——固化两份发版
  入口的「有意分工」声明（单架构快速通道 vs 双架构入口），防 team 式无意识漂移。
- 发版流水线内将验证 team v0.8.22 的 semver 别名阶段（TC-RL-06 闭环标签）。
