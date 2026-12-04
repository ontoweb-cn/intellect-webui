# W-2 / W-3 调研笔记：WebUI 源码树耦合清理

- **模块**：`w2w3-agent-dir`（WebUI agent 目录解析 + python 镜像遗留脚本）
- **仓库**：`/Users/simon/workspace/intellect-webui`（分支 `simon`）
- **日期**：2026-12-04
- **关联计划**：`intellect-team/docs/plans/2026-12-04-python-rust-remaining-tasks.md` §5 W 组

## 1. 运行时拓扑

| 后端 | 是否用 Python agent 目录 | 解析入口 |
|---|---|---|
| `remote`（代码默认） | 否（`_AGENT_DIR = None`，`PYTHON_EXE="python3"`） | 不触发发现 |
| `rust` | 可选（membership/storage/版本探测用） | `api/config.py::_discover_agent_dir()` |
| `python`（维护档） | 必需（进程内 `import run_agent`） | 同上 + `bootstrap.py::discover_agent_dir()` |

`api/config.py:537-552` 在 import 期按 `_AGENT_BACKEND_MODE` 决定是否发现：
remote 跳过；rust/python 调 `_discover_agent_dir()` + `_discover_python()`。

## 2. W-2 耦合点（改动前）

`api/config.py::_discover_agent_dir()` 共 8 条候选路径：

1. `INTELLECT_WEBUI_AGENT_DIR`（显式，保留）
2. `$INTELLECT_HOME/intellect-team`（安装位，保留）
3. `REPO_ROOT.parent/intellect-team`（**同级 checkout 猜测**）
4. `REPO_ROOT.parent`（父目录本身，靠 `run_agent.py` 判定）
5. `~/.intellect/intellect-team`（安装位，保留）
6. `~/intellect-team`（历史安装位，保留）
7. `$XDG_DATA_HOME/intellect-team`（冗余猜测）
8. `/opt`、`/usr/local`、`/usr/local/share`（**系统前缀猜测**；容器已显式注入 env）

`bootstrap.py::discover_agent_dir()`（安装/启动引导）**已合规**：只认显式 env、
`$INTELLECT_HOME/intellect-team`、`~/.intellect/intellect-team`、`~/intellect-team`
与 `intellect` CLI shebang（带 home 信任边界），无同级探测。

`_discover_python()` 的 `.venv` 回退指向 **WebUI 自己的** venv，不属于跨仓耦合，保留。

## 3. W-3 遗留脚本盘点

| 文件 | 现役消费方 | 结论 |
|---|---|---|
| `scripts/build-python-image.sh` | 仅 `tests/test_vault_binary_packaging.py` 文本断言 | Python 独立镜像已停建 → 删除 |
| `docker/compiled/README.zh-CN.md` / `Dockerfile` / `check_image_leaks.sh` / `docker-compose.compiled.yml` | 仅互相引用，无 CI | Nuitka 编译链路已移除 → 标记 LEGACY |
| `ci/build.sh:204-205`（`import tools, tools.registry, python_tool_server`） | 发布镜像构建后自检 | **保留**：断言的是 toolkit wheel 安装齐全，不是源码树耦合 |
| `deploy/k8s/webui-python.yaml`、`deploy/Dockerfile.intewell` | 仅遗留测试读取 | 不在本次范围（另立项） |

## 4. 环境基线

- 本机有 team 同级 checkout：`/Users/simon/workspace/intellect-team`（可复现改前行为）。
- 本地运行 WebUI 的 venv：`.venv/bin/python`（Python 3.11）。
- 后端默认 `remote`，因此改前/改后差异只在 `rust` / `python` 档暴露。
- 无 PG、无 docker 场景下只能做进程级取证（import 期解析结果）。

## 5. 行为变更取证（真实进程）

```bash
# 改前（HEAD api/config.py）：同级 checkout 被自动采用
env -u INTELLECT_WEBUI_AGENT_DIR INTELLECT_WEBUI_AGENT_BACKEND=rust \
  INTELLECT_HOME=/tmp/e2e-home .venv/bin/python -c \
  "from api import config; print(config._AGENT_DIR)"
# → /Users/simon/workspace/intellect-team

# 改后：必须显式配置
env -u INTELLECT_WEBUI_AGENT_DIR INTELLECT_WEBUI_AGENT_BACKEND=rust \
  INTELLECT_HOME=/tmp/e2e-home .venv/bin/python -c \
  "from api import config; print(config._AGENT_DIR)"
# → None

# 改后 + 显式 env：恢复原能力
INTELLECT_WEBUI_AGENT_DIR=/Users/simon/workspace/intellect-team \
  INTELLECT_WEBUI_AGENT_BACKEND=rust ... → /Users/simon/workspace/intellect-team
```

证据文件：`tests/e2e-tests/results/w2w3-agent-dir/00-before.log`、`01-no-env.log`、`02-explicit-env.log`。

## 6. 受影响测试

- `tests/test_agent_binary_resolution.py`（既有同级目录守卫，缺 `api/config.py` 覆盖）
- `tests/test_agent_backend_config.py`（含「可能命中同级」的条件分支）
- `tests/test_vault_binary_packaging.py`（断言 `build-python-image.sh`）
- `tests/conftest.py`（**测试夹具**仍用同级探测定位 team，非产品代码，本次不改，记 R6）
