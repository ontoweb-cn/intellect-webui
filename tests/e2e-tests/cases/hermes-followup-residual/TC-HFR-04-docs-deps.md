# TC-HFR-04 文档口径同步与依赖探测

- 截图目录：N/A
- 前置依赖：无
- 隔离声明：只读探测
- 原生弹窗约定：N/A
- R6 现状口径：`intellect_llm` 模块缺失（R6B-03）

| 项 | 内容 |
|---|---|
| 目的 | 计划/followup/stats 口径统一；依赖现状可追溯 |
| 前置条件 | 无 |
| 测试数据 | `step5-dependency-probe.log` |
| 优先级 | P2 |
| 关联手册章节 | `docs/hermes-followup-residual-manual.md` §3 |

| # | 操作 | 预期结果 | 证据文件名 |
|---|---|---|---|
| 1 | 依赖探测 Python 脚本 | `intellect_llm=false`、`team_target_binary=true` | `step5-dependency-probe.log` |
| 2 | 检查计划顶部状态表/followup/runbook | R6-01/04/07/08/09、OPT-1~3、EXT-1、156/2 skipped 一致 | 文档 diff |
