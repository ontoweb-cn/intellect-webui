# TC-W2W3：WebUI agent 目录解析与 python 镜像遗留脚本

> 执行方式说明（R6-02）：本模块无浏览器业务输入，取证为「真实进程 + 真实配置 + pytest」。
> 所有命令均在 `/Users/simon/workspace/intellect-webui` 下执行，日志落 `results/w2w3-agent-dir/`。

## TC-W2W3-01 无 env 时不再命中同级 checkout

| 项 | 内容 |
|---|---|
| 目的 | 证明拆仓后 WebUI 不因「隔壁有 checkout」而隐式绑定 |
| 前置 | 同级存在 `/Users/simon/workspace/intellect-team`；未设 `INTELLECT_WEBUI_AGENT_DIR` |
| 数据 | 无（读取真实目录） |
| 优先级 | P0 |
| 关联手册 | §2 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | `env -u INTELLECT_WEBUI_AGENT_DIR INTELLECT_WEBUI_AGENT_BACKEND=rust INTELLECT_HOME=/tmp/e2e-home .venv/bin/python -c "from api import config; print(config._AGENT_DIR)"` | 输出 `None` | `01-no-env.log` |
| 2 | 改前对照（`git stash` 暂存 `api/config.py` 后重复步骤 1，再恢复） | 输出 `/Users/simon/workspace/intellect-team` | `00-before.log` |

## TC-W2W3-02 显式 env 生效

| 项 | 内容 |
|---|---|
| 目的 | 显式配置仍被采用，行为不变 |
| 前置 | 同级 checkout 存在 |
| 优先级 | P0 |
| 关联手册 | §2 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | `INTELLECT_WEBUI_AGENT_DIR=/Users/simon/workspace/intellect-team INTELLECT_WEBUI_AGENT_BACKEND=rust … print(config._AGENT_DIR)` | 输出该路径 | `02-explicit-env.log` |
| 2 | 同时观察 `PYTHON_EXE` | 指向该目录 `.venv/bin/python` | 同上 |

## TC-W2W3-03 `$INTELLECT_HOME/intellect-team` 生效

| 项 | 内容 |
|---|---|
| 目的 | 标准安装位仍可被发现 |
| 前置 | 临时 `INTELLECT_HOME` 下建 `intellect-team/run_agent.py` |
| 优先级 | P1 |
| 关联手册 | §2 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | pytest `tests/test_agent_binary_resolution.py::test_config_agent_discovery_ignores_sibling_checkout`（覆盖 home 分支不命中假路径） | pass | `03-regression.log` |
| 2 | pytest `tests/test_agent_backend_config.py::TestIntellectFound::test_python_mode_found_depends_on_discovery` | pass（显式目录 found=True） | 同上 |

## TC-W2W3-04 目录缺标记文件时判定未找到

| 项 | 内容 |
|---|---|
| 目的 | 只有目录名、没有 `run_agent.py`/`intellect-agent` 时不得误判 |
| 优先级 | P1 |
| 关联手册 | §4 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | pytest `tests/test_agent_backend_config.py::TestVerifyIntellectImports::test_python_mode_reports_missing_when_no_importable` | `dir is None`、`verify_ok False`、`run_agent` 在缺失列表 | `03-regression.log` |

## TC-W2W3-05 remote 档不触发发现

| 项 | 内容 |
|---|---|
| 目的 | 默认 remote 行为不变（不读目录、不报错） |
| 优先级 | P1 |
| 关联手册 | §1 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | pytest `…::TestIntellectFound::test_remote_mode_unchanged` | `dir is None`、`found True` | `03-regression.log` |

## TC-W2W3-06 python 档未配置时不可用

| 项 | 内容 |
|---|---|
| 目的 | python 维护档缺目录时「显式不可用」而非崩溃 |
| 优先级 | P0 |
| 关联手册 | §4 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | pytest `…::test_python_mode_found_depends_on_discovery`（不存在路径分支） | `found False` | `03-regression.log` |

## TC-W2W3-07 删除 python 镜像构建脚本后遗留断言同步

| 项 | 内容 |
|---|---|
| 目的 | 死脚本删除后测试不再引用 |
| 优先级 | P1 |
| 关联手册 | §5 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | `test ! -e scripts/build-python-image.sh` | 退出 0 | `03-regression.log` |
| 2 | pytest `tests/test_vault_binary_packaging.py` | 除既有失败外全 pass，无「文件不存在」错误 | 同上 |

## TC-W2W3-08 `docker/compiled` 标记 LEGACY

| 项 | 内容 |
|---|---|
| 目的 | 遗留编译镜像目录不再被误用 |
| 优先级 | P2 |
| 关联手册 | §5 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | `grep -n "LEGACY" docker/compiled/README.zh-CN.md docker/compiled/check_image_leaks.sh` | 两文件均命中，且给出替代入口 | `03-regression.log` |
| 2 | `bash -n docker/compiled/check_image_leaks.sh` | 语法通过 | 同上 |

## TC-W2W3-09 现役镜像 import 自检保留

| 项 | 内容 |
|---|---|
| 目的 | 确认 `ci/build.sh` 的 `import tools, tools.registry, python_tool_server` 不是源码树耦合 |
| 优先级 | P1 |
| 关联手册 | §5 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | 阅读 `ci/build.sh:201-205` 注释与上下文 | 断言对象是 venv 内 toolkit wheel，保留 | `03-regression.log` |

## TC-W2W3-10 回归集无新增失败

| 项 | 内容 |
|---|---|
| 目的 | 改动不引入新失败 |
| 优先级 | P0 |

| # | 操作 | 预期结果 | 证据 |
|---|---|---|---|
| 1 | `.venv/bin/python -m pytest tests/test_agent_binary_resolution.py tests/test_agent_backend_config.py tests/test_vault_binary_packaging.py tests/test_bootstrap_discover_agent.py tests/test_bootstrap_python_selection.py tests/test_python_src_root_resolution.py tests/test_timeout_salvage_e2e.py tests/test_agent_runtime_adapter.py -q` | 57 passed / 2 failed（均为既有失败，见 R6-01） | `03-regression.log` |
