# TC-HFR-01 既有基线测试与配置泄漏修复

- 截图目录：N/A（终端/日志证据）
- 前置依赖：team `.venv`（pytest/yaml/cryptography）、本地仓库布局 `../intellect-team`、`../intellect-toolkit`
- 隔离声明：R3/R5，conftest 使用独立端口与临时 state 目录
- 原生弹窗约定：N/A
- R6 现状口径：无

| 项 | 内容 |
|---|---|
| 目的 | 退役 python 后端断言更新；members 配置泄漏与 auth 缓存失效修复 |
| 前置条件 | 仓库基线 `e1df6f5` |
| 测试数据 | 临时 `INTELLECT_HOME`；`members.enabled=false` 播种 |
| 优先级 | P1 |
| 关联手册章节 | `docs/hermes-followup-residual-manual.md` §2 |

| # | 操作 | 预期结果 | 证据文件名 |
|---|---|---|---|
| 1 | 运行 `tests/test_agent_backend_config.py` | 16 passed；`INTELLECT_WEBUI_AGENT_BACKEND=python` 回退 remote | `step8.log` [1] |
| 2 | 运行 `tests/test_user_profile.py` | 6 passed | `step8.log` [2] |
| 3 | 先运行 members 用例再运行 user_profile | 7 passed（无 multi_user 泄漏/无 401） | `step8.log` [3] |
