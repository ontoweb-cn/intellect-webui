# TC-R6B-04 R6 夹具参数化验证

- 证据：无截图；命令输出留档于报告执行记录
- 前置依赖：webui `.venv` Python；`fixtures/r6-followup/r6f_common.py`
- 隔离声明：R5，夹具路径/输出目录/端口由 `R6_*` 变量与 `tempfile` 推导，不写仓库外固定路径。
- 原生弹窗约定：不适用。
- R6 现状口径：不实际重跑旧全量 R6 夹具（依赖历史隔离环境），只做编译、`--help`、默认值解析与源码无硬编码检查。

| 项 | 内容 |
|---|---|
| 目的 | 确认 R6 夹具脚本无硬编码本机绝对路径，参数可由环境变量/CLI 覆盖 |
| 前置条件 | 修改后的 `r6f_common.py` 与四个脚本 |
| 测试数据 | `r6f_create_fixtures.py` 等 |
| 优先级 | P1 |
| 关联手册章节 | `docs/r6-backlog-local-manual.md` §2 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | `python -m py_compile` 五个文件 | 退出码 0 | 报告执行记录 |
| 2 | `r6f_create_fixtures.py --help` | 显示 `--prefix/--fixture/--pw-file/--webui-repo/--team-repo` | 报告执行记录 |
| 3 | 设置 `R6_TMP_DIR=...` 后导入 `r6f_common` 打印默认路径 | `REPO_ROOT`/`TEAM_REPO` 指向当前 checkout，`TEMP_ROOT` 为环境值 | 报告执行记录 |
| 4 | `grep -rn "/Users/simon\\|/tmp/r6f" fixtures/r6-followup` | 无匹配（退出码 1） | 报告执行记录 |
| 5 | 使用参数化 `r6f_create_fixtures.py --prefix e2e-r6b` 创建夹具 | 成功创建并供 TC-R6B-01/03 使用 | `r6f_fixture.json`（临时，已清理） |
