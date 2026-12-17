# TC-R6F-04 sdlc-review 技能入仓与缺技能降级

- 证据目录：`tests/e2e-tests/results/r6-followup/`
- 前置依赖：`intellect-team` 仓库；Rust 工具链；Python 环境（PYTHONPATH 含 `intellect-toolkit` 与 `intellect-team`）。
- 隔离声明：R3/R5——单测使用临时目录模拟 worker home，不写生产目录；本地 `~/.intellect` 仅同步仓库技能文件。
- 原生弹窗约定：无。
- R6 现状口径：R6-07 真实审核 worker 流程已在上一轮验证通过；本轮验证技能入仓 + 代码门禁 + 单测，不重跑完整 PG 看板。

| 目的 | 验证仓库内置技能可被解析、缺失技能被省略且不导致 worker CLI 启动失败 |
|---|---|
| 优先级 | P1 |

| # | 检查项 | 预期结果 |
|---|---|---|
| 1 | 仓库存在 `skills/software-development/sdlc-review/SKILL.md`，frontmatter 含 name/description | 文件有效，并同步到 `${INTELLECT_HOME}/skills/software-development/sdlc-review/SKILL.md` |
| 2 | `cargo test -p intellect-gateway --lib kanban::spawn::tests` | 含 `skill_available_in_home` 嵌套技能/缺 SKILL.md/路径穿越测试全通过 |
| 3 | `pytest -o addopts='' tests/intellect_cli/test_kanban_spawn_skills.py` | 2 passed：嵌套技能识别；`_default_spawn` 仅对 `sdlc-review` 传 `--skills`，跳过 `missing-skill` |
| 4 | `cargo test -p intellect-gateway --lib kanban::` | kanban 全量单测通过（用于回归） |
