# TC-HFR-03 Hermes 回归套件复跑与脚本路径修复

- 截图目录：N/A
- 前置依赖：team `.venv`；`../intellect-toolkit`、`../intellect-team` 同级（或通过环境变量覆盖）
- 隔离声明：R3/R5，单进程串行，避免测试服务端口竞争
- 原生弹窗约定：N/A
- R6 现状口径：W-4 移除的旧 Python 流式路径模块显式 skip（2 项）

| 项 | 内容 |
|---|---|
| 目的 | 验证 `run-batches-b-e.sh` 去硬编码后可用，批次 A/B–E 全绿 |
| 前置条件 | 无 webui `.venv` 时用 `PYTHON`/`INTELLECT_WEBUI_PYTHON` 指定 team venv |
| 测试数据 | 仓库内置 hermes 批次测试数据 |
| 优先级 | P1 |
| 关联手册章节 | `docs/hermes-followup-residual-manual.md` §3 |

| # | 操作 | 预期结果 | 证据文件名 |
|---|---|---|---|
| 1 | 运行 `run-batch-a.sh` | 36 passed | `step8.log` [6] |
| 2 | 运行 `run-batches-b-e.sh` | 156 passed / 2 skipped；无旧 workspace 路径依赖 | `step8.log` [7] |
