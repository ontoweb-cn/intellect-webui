# WebUI 的 Agent 目录与后端模式：用户手册（W-2 / W-3）

> 面向部署与运维人员。描述「WebUI 去哪里找 agent」这件事在拆仓后的口径。
> 术语：**Agent 目录**指包含 `run_agent.py`（源码安装）或 `bin/intellect-agent`
> （二进制安装）的目录；**后端模式**指 `remote` / `rust` / `python`。

## 1. 三种后端模式

| 模式 | 何时使用 | 是否需要 Agent 目录 |
|---|---|---|
| `remote` | 默认；agent 在独立服务里，经 HTTP 调用 | 不需要 |
| `rust` | 用 Rust agent 跑对话；目录仅用于成员/存储/版本等可选能力 | 可选 |
| `python` | 维护档；进程内 `import run_agent` | **必需** |

入口：环境变量 `INTELLECT_WEBUI_AGENT_BACKEND`，其次 `config.yaml` 的
`webui.agent_backend`，都缺省时为 `remote`。

## 2. Agent 目录的查找顺序

按以下顺序，**命中即停**：

1. 环境变量 `INTELLECT_WEBUI_AGENT_DIR`（显式指定，优先级最高）
2. `$INTELLECT_HOME/intellect-team`
3. `~/.intellect/intellect-team`
4. `~/intellect-team`

**不再自动探测**：WebUI 旁边的 `../intellect-team`、WebUI 的父目录本身、
`$XDG_DATA_HOME`、`/opt`、`/usr/local` 等位置。原因：WebUI 与 agent 是独立仓库，
相邻目录不应成为隐式运行依赖。

补充：安装/启动引导（`bootstrap.py`）在上述 4 条之后再追加一条「`intellect` 命令
的 shebang 上溯」兜底，且受 home / `INTELLECT_HOME` / 显式声明根目录的信任边界限制
（与 `docs/ARCHITECTURE.md` §3 一致）。

Windows 口径：`start.ps1` 自 2026-12-04 起不再自行猜测目录，只校验显式
`INTELLECT_WEBUI_AGENT_DIR`；其余情况交给服务端同一套规则（`HOME` 在 Windows
由 `USERPROFILE` 提供）。

解释器查找顺序（与目录查找解耦）：

1. `INTELLECT_WEBUI_PYTHON`
2. `<agent_dir>/venv|.venv/{bin,Scripts}/python`
3. 本仓 `.venv`（仅 WebUI 自身依赖，供测试/本地工具使用）
4. 系统 `python3` / `python`

即：**venv 不是 python 档的硬性前置**，缺少时回退到本仓或系统解释器，
但 `run_agent` 仍须能从 agent 目录导入。

容器镜像不受影响：镜像内通过 `INTELLECT_WEBUI_AGENT_DIR=/opt/...` 显式注入。

## 3. 典型操作与预期

| 场景 | 操作 | 预期 |
|---|---|---|
| 本地开发（rust 模式） | `export INTELLECT_WEBUI_AGENT_DIR=~/workspace/intellect-team` | 启动日志/接口显示 agent 目录为该路径 |
| 本地开发（未配置） | 不设变量直接启动 | 以 `rust` 模式仍可运行；日志出现 `no agent directory configured … optional features stay disabled`，成员/存储等能力降级，不再静默绑定隔壁 checkout |
| python 维护档 | 配置目录（内含 `run_agent.py`），venv 可选；未配 venv 时依次回退本仓 `.venv`、系统 python | 启动自检通过；未配置目录时判为「未找到」，UI 提示不可用而不是崩溃 |
| 容器部署 | 由 Dockerfile/Helm 注入 env | 与旧行为一致 |

## 4. 错误路径

| 现象 | 原因 | 处理 |
|---|---|---|
| python 模式提示 `run_agent` 缺失 | 目录未配置或目录内无 `run_agent.py` | 设置 `INTELLECT_WEBUI_AGENT_DIR` |
| 配置了目录但仍报缺失 | 目录不满足标记（`run_agent.py` / `bin/intellect-agent`） | 确认路径指向安装根而非子目录 |
| 以前能跑、现在找不到 agent | 升级后取消同级自动探测 | 显式设置 `INTELLECT_WEBUI_AGENT_DIR` |

## 5. 发布侧（W-3）

- `scripts/build-python-image.sh` 已删除：Python 独立镜像不再构建。
- `docker/compiled/` 已标记 LEGACY：Nuitka 编译镜像链路不再由 CI 消费。
- 现役镜像仍执行 `import tools, tools.registry, python_tool_server` 自检，
  校验的是 toolkit wheel 安装完整性，不是源码树依赖。
