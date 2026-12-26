# Intellect WebUI 部署操作手册

## 目录

1. [部署方式总览](#1-部署方式总览)
2. [方式一：二进制裸机部署](#2-方式一二进制裸机部署)
   - [2.1 编译二进制](#21-编译二进制)
   - [2.2 打包分发](#22-打包分发)
   - [2.3 部署运行](#23-部署运行)
   - [2.4 守护进程管理](#24-守护进程管理)
   - [2.5 冒烟测试](#25-冒烟测试)
3. [方式二：Docker 容器化部署](#3-方式二docker-容器化部署)
   - [3.1 源码镜像构建](#31-源码镜像构建)
   - [3.2 二进制镜像构建](#32-二进制镜像构建)
   - [3.3 Docker Compose（Team Edition）](#33-docker-composeteam-edition)
   - [3.4 容器启动流程详解](#34-容器启动流程详解)
4. [方式三：Kubernetes 部署](#4-方式三kubernetes-部署)
   - [4.1 镜像构建与推送](#41-镜像构建与推送)
   - [4.2 共享目录模式（Shared）](#42-共享目录模式shared)
   - [4.3 SSE 远程代理模式](#43-sse-远程代理模式)
   - [4.4 模式切换与卸载](#44-模式切换与卸载)
   - [4.5 Ingress 与 TLS](#45-ingress-与-tls)
5. [环境变量参考](#5-环境变量参考)
6. [CI/CD 流水线](#6-cicd-流水线)
7. [常见问题排查](#7-常见问题排查)

---

## 1. 部署方式总览

Intellect WebUI 支持三种部署方式，适用不同场景：

| 部署方式 | 适用场景 | 关键组件 | 运维复杂度 |
|---------|---------|---------|-----------|
| **二进制裸机** | 单机部署、开发测试、本地使用 | `server.bin` + `ctl.sh` | 低 |
| **Docker 容器化** | 单机/小团队生产、快速拉起 | Dockerfile + docker-compose | 中 |
| **Kubernetes** | 生产集群、大规模多租户 | K8S manifests + `deploy-k8s.sh` | 高 |

### 目录结构速览

```
intellect-webui/
├── build.sh                      # Nuitka 编译脚本
├── package.sh                    # 打包分发脚本
├── start.sh / start.ps1          # 本地直接启动
├── ctl.sh / ctl.ps1              # 守护进程管理
├── Dockerfile                    # 源码镜像
├── docker_init.bash              # 源码镜像 entrypoint
├── docker-compose.team.yml       # Team Edition 编排
├── deploy/
│   ├── Dockerfile.binary         # 二进制镜像
│   ├── docker_init_binary.bash   # 二进制镜像 entrypoint
│   ├── config-team.docker.yaml   # Team Edition 配置模板
│   └── k8s/                      # K8S  manifests
├── scripts/
│   ├── build-image.sh            # 编译+容器化+推送
│   ├── deploy-k8s.sh             # K8S 部署
│   └── smoke-test-package.sh     # 包冒烟测试
└── .github/workflows/            # CI/CD 工作流
```

---

## 2. 方式一：二进制裸机部署

### 2.1 编译二进制

使用 Nuitka 将 Python 代码编译为独立的原生二进制文件。支持 Linux 和 macOS（x86_64 和 arm64）。

**前置条件：**
- Python 3 环境
- Nuitka 已安装：`pip3 install nuitka`
- 依赖包已安装：`pip3 install -r requirements.txt`（需要 `yaml`、`cryptography>=50`）

**编译命令：**

```bash
# 独立目录模式（输出到 server.dist/）
./build.sh

# 单文件模式（输出 server.bin）——推荐用于分发
./build.sh --onefile

# 单文件 + 捆绑 agent（发布版本）
./build.sh --onefile --bundle-agent

# 清理后重新编译
./build.sh --onefile --clean
```

> **arm64/aarch64 说明：** 自 2026-08-16 起 `--bundle-agent` 在 arm64/aarch64 上同样支持（此前因 aarch64 `BL` 指令 ±128MB 跳转限制 + GNU ld 不插 long-branch veneer 会报 `relocation truncated to fit: R_AARCH64_CALL26` 而只做精简版）。现已改用 **mold 链接器**（自动为超范围内部调用插入 `adrp+add+br` veneer，已实测验证）解决该限制，因此 arm64 也能把 agent 编译进 server.bin。构建需在装有 mold 的编译镜像（`Dockerfile.ci-build-arm64` / `deploy/docker/build_nuitka_arm64.sh`）内进行。

**`--bundle-agent` 模式的额外要求（amd64 与 arm64 一致）：**
- `uv` 工具已安装
- `intellect-team` 源码仓库位于 `../intellect-team`（或通过 `INTELLECT_AGENT_REPO` 指定）

**环境变量：**

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `INTELLECT_AGENT_REPO` | intellect-team 源码路径 | `../intellect-team` |
| `INTELLECT_WEBUI_OUTPUT` | 单文件输出目录 | `.`（当前目录） |
| `INTELLECT_WEBUI_STATIC_DIR` | 静态文件目录 | `webui` |
| `HINDSIGHT_CLIENT_VERSION` | hindsight-client 版本 | `0.6.1` |

**产物：**
- `standalone` 模式：`server.dist/server.bin` + 完整 dist 目录
- `onefile` 模式：`server.bin`（单个可执行文件）

### 2.2 打包分发

将编译产物打包为可分发的压缩归档，支持 SHA256 校验和及 GPG 签名。

```bash
# 打包已有的 server.bin
./package.sh

# 编译后打包（一步到位）
./package.sh --build

# 编译 + 捆绑 agent + 打包
./package.sh --build --bundle-agent
```

> 在 arm64/aarch64 上，`./package.sh --build --bundle-agent` 会自动降级为**精简版**打包（二进制不含 agent，原因见 2.1 节）。

**环境变量：**

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `INTELLECT_WEBUI_VERSION` | 版本号 | `git describe --tags --always` |
| `INTELLECT_WEBUI_OUTPUT` | 输出目录 | `dist/` |
| `INTELLECT_WEBUI_GPG_KEY` | GPG 签名密钥 ID | 空（不签名） |

**产物（位于 `dist/` 目录）：**
```
intellect-webui-<version>-<platform>-<arch>.tar.gz        # 压缩包
intellect-webui-<version>-<platform>-<arch>.tar.gz.sha256 # SHA256 校验
intellect-webui-<version>-<platform>-<arch>.tar.gz.sig    # GPG 签名（可选）
```

**压缩包内容：**
- `intellect-webui` — 二进制文件（可执行）
- `.env.example` — 环境变量模板
- `README.md` — 说明文档
- `start.sh` — 启动脚本
- `ctl.sh` — 守护进程管理脚本
- `start.ps1` — Windows 启动脚本（跨平台参考）

### 2.3 部署运行

**直接启动（开发/测试）：**

```bash
# 使用启动脚本
./start.sh

# 或直接执行二进制
./server.bin

# 指定端口
./start.sh 8080
./server.bin 8080
```

`start.sh` 的工作流程：
1. 若以 root 运行，尝试自动切换到 `intellect` 用户
2. 加载 `.env` 文件中的环境变量（过滤掉只读变量 `UID`/`GID` 等）
3. 自动检测 Python3 解释器
4. 执行 `bootstrap.py --no-browser`

### 2.4 守护进程管理

使用 `ctl.sh` 以后台守护进程方式运行 WebUI。

```bash
# 启动守护进程
./ctl.sh start

# 指定端口启动
./ctl.sh start 8080
./ctl.sh start --host 0.0.0.0 9119

# 查看状态
./ctl.sh status

# 查看日志（默认 tail -f 最近100行）
./ctl.sh logs
./ctl.sh logs --lines 200
./ctl.sh logs --no-follow          # 不持续跟踪

# 重启
./ctl.sh restart

# 停止
./ctl.sh stop
```

**ctl.sh 的状态管理机制：**

| 文件 | 路径（默认） | 用途 |
|------|------------|------|
| PID 文件 | `~/.intellect/webui.pid` | 记录进程 PID |
| 日志文件 | `~/.intellect/webui.log` | 标准输出/错误日志 |
| 状态文件 | `~/.intellect/webui.ctl.env` | 持久化进程元信息（PID、绑定地址、Python 路径等） |

**环境变量：**

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `INTELLECT_HOME` | Intellect 主目录 | `~/.intellect` |
| `INTELLECT_WEBUI_PID_FILE` | PID 文件路径 | `$INTELLECT_HOME/webui.pid` |
| `INTELLECT_WEBUI_LOG_FILE` | 日志文件路径 | `$INTELLECT_HOME/webui.log` |
| `INTELLECT_WEBUI_STATE_DIR` | 状态目录 | `$INTELLECT_HOME/webui` |

**停止流程（优雅关闭 → 强杀）：**
1. **SIGTERM** — 向进程树（含子进程）发送终止信号
2. **等待 5 秒** — 每 0.1s 检查一次进程是否退出
3. **SIGKILL** — 若仍未退出，强制杀死
4. **验证** — 最终确认进程已消失；若仍存活（D 状态），报告 FATAL 并保留 PID 文件

**状态输出示例：**
```
● intellect-webui — running
  PID:     12345
  Uptime:  2-03:15:42
  Bound:   127.0.0.1:9119
  Log:     /home/user/.intellect/webui.log
  Health:  ok (3 sessions, 1 active streams)
```

### 2.5 冒烟测试

对打包好的二进制归档进行自动化冒烟测试。

```bash
# 测试打包产物
./scripts/smoke-test-package.sh dist/intellect-webui-v1.0.0-linux-amd64.tar.gz

# 自定义端口和超时
INTELLECT_WEBUI_SMOKE_PORT=29119 INTELLECT_WEBUI_SMOKE_TIMEOUT=30 \
  ./scripts/smoke-test-package.sh dist/intellect-webui-dev-linux-arm64.tar.gz
```

**测试步骤：**
1. 解压归档文件
2. 启动二进制（使用独立端口 19119 避免冲突）
3. 健康检查：验证 `/health` 返回 `{"status": "ok"}`
4. 静态文件：验证首页返回 HTTP 200
5. 关闭：SIGTERM 信号验证二进制优雅退出

### 2.6 Windows/WSL 自动启动

对于 WSL 环境，提供了自动启动机制：

**WSL 会话启动**（`scripts/wsl/intellect_webui_autostart.sh`）：
- 使用锁文件防止重复启动
- 通过 `/health` 端点探测已运行实例
- 可添加到 `~/.bashrc` 中自动触发

**Windows 任务计划程序**（`scripts/windows/setup_webui_autostart.ps1`）：
- 创建 Windows 计划任务，在用户登录时自动启动 WSL 中的 WebUI
- 详见 `docs/wsl-autostart.md`

---

## 3. 方式二：Docker 容器化部署

提供两种 Docker 镜像构建路径。

### 3.1 源码镜像构建

基于 `python:3.12-slim`，在镜像内预装所有 Python 依赖，运行时无需联网。

**构建命令：**

```bash
# 本地构建
docker build -t intellect-webui:latest .

# 指定版本号
docker build --build-arg INTELLECT_VERSION=v1.0.0 -t intellect-webui:v1.0.0 .

# 使用代理构建
docker build \
  --build-arg HTTP_PROXY=http://proxy:port \
  --build-arg HTTPS_PROXY=http://proxy:port \
  -t intellect-webui:latest .
```

**镜像特性：**
- 基础镜像：`python:3.12-slim`
- 运行时用户：`intellect` (UID 1024, GID 1024)
- 预装组件：`git`、`curl`、`rsync`、`openssh-client`、`uv`
- 构建时预装全部 Python 依赖到 `/app/venv/`，首次启动秒级响应
- 健康检查：`curl /health`，间隔 15s，启动宽限期 30s
- 暴露端口：`9119`

**运行容器：**

```bash
# 基本运行
docker run -d \
  -p 127.0.0.1:9119:9119 \
  -v intellect-home:/home/intellect/.intellect \
  -v $(pwd)/workspace:/workspace \
  -e WANTED_UID=$(id -u) \
  -e WANTED_GID=$(id -g) \
  intellect-webui:latest

# 查看日志
docker logs -f <container-id>

# 健康检查
curl http://localhost:9119/health
```

### 3.2 二进制镜像构建

基于预编译的 `server.bin`（Nuitka 单文件），不包含 Python/pip/uv，镜像更小，启动更快。

**前置条件：** 准备相邻的 Intellect Team 源码，并生成包含 Team 功能的 `server.bin`。

**构建命令：**

```bash
# 推荐：编译并构建镜像，同时打包 Team 插件
INTELLECT_AGENT_REPO=../intellect-team \
  ./scripts/build-image.sh --tag latest

# 已有 server.bin 时直接构建镜像
INTELLECT_AGENT_REPO=../intellect-team \
  ./scripts/build-image.sh --skip-build --tag v1.0.0

# 等价的直接 Docker 构建命令
docker build \
  --build-context intellect_plugins=../intellect-team/plugins \
  -f deploy/Dockerfile.binary \
  --build-arg INTELLECT_VERSION=v1.0.0 \
  -t intellect-webui:v1.0.0 .
```

**与源码镜像的对比：**

| 特性 | 源码镜像 (`Dockerfile`) | 二进制镜像 (`deploy/Dockerfile.binary`) |
|------|------------------------|----------------------------------------|
| 基础镜像 | `python:3.12-slim` | `debian:bookworm-slim` |
| 包含 Python | 是 | 否 |
| 包含 pip/uv | 是 | 否 |
| 启动方式 | `python server.py`（通过 venv） | `./server.bin`（直接执行） |
| 运行时依赖安装 | 需要（首次 venv + pip） | 不需要 |
| 镜像大小 | 较大 | 较小 |
| Entrypoint | `docker_init.bash` | `deploy/docker_init_binary.bash` |

### 3.3 Docker Compose（Team Edition）

完整的 Team Edition 部署栈，包含 PostgreSQL、Redis 和 WebUI。

**前置条件：**
- `intellect-team` 源码仓库在本地检出
- Docker 和 Docker Compose 已安装

**快速启动：**

```bash
# 1. 创建环境变量文件
cp .env.docker.team.example .env

# 2. 编辑 .env（必须修改的值）
#    - POSTGRES_PASSWORD=<强密码>
#    - INTELLECT_AGENT_SRC=/path/to/intellect-team
#    - UID=$(id -u)
#    - GID=$(id -g)

# 3. 启动
docker compose -f docker-compose.team.yml up -d

# 4. 查看状态
docker compose -f docker-compose.team.yml ps
docker compose -f docker-compose.team.yml logs -f intellect-webui

# 5. 首次启动后完成以下操作：
#    - 在浏览器打开 http://localhost:9119
#    - 完成 Provider 引导（API 密钥配置）
#    - 在 Settings → Members & OAuth 中引导成员系统
```

**服务架构：**

```
┌──────────────────────────────────────┐
│          Docker Network              │
│         intellect-team-net           │
│                                      │
│  ┌──────────┐  ┌────────┐  ┌──────┐ │
│  │postgres  │  │ redis  │  │webui │ │
│  │  :5432   │  │ :6379  │  │:9119 │ │
│  │ (PG 16)  │  │(Redis7)│  │      │ │
│  └────┬─────┘  └───┬────┘  └──┬───┘ │
│       │            │           │     │
│       └────────────┴───────────┘     │
│            WebUI 依赖                │
│        PG 存储 + Redis 缓存          │
└──────────────────────────────────────┘
```

**卷挂载详解：**

| 卷/挂载 | 容器内路径 | 用途 |
|---------|-----------|------|
| `intellect-home` | `/home/intellect/.intellect` | Team 状态（config、sessions、数据） |
| `config-team.docker.yaml` | `$INTELLECT_HOME/config.yaml:ro` | Team Edition 配置（只读） |
| `$INTELLECT_AGENT_SRC` | `$INTELLECT_HOME/intellect-team:ro` | Agent 源码（只读，供 pip install） |
| `$INTELLECT_WORKSPACE` | `/workspace` | 工作目录（文件浏览） |

**`.env` 核心配置项：**

| 变量 | 说明 | 必须 |
|------|------|------|
| `UID` / `GID` | 主机用户 UID/GID（用于卷权限对齐） | 是 |
| `POSTGRES_PASSWORD` | PostgreSQL 密码 | 是 |
| `INTELLECT_AGENT_SRC` | intellect-team 本地仓库路径 | 是 |
| `POSTGRES_USER` | PG 用户名 | 否（默认 `intellect`） |
| `POSTGRES_DB` | PG 数据库名 | 否（默认 `intellect`） |
| `INTELLECT_WORKSPACE` | 工作目录 | 否（默认 `$HOME/workspace`） |
| `INTELLECT_WEBUI_WORKERS` | WebUI 工作进程数 | 否（默认 `1`，确认 PG+Redis 正常后可增加） |
| `INTELLECT_WEBUI_PASSWORD` | WebUI 简单密码 | 否（Team Edition 主要用成员登录） |

### 3.4 容器启动流程详解

#### 源码镜像 Entrypoint（`docker_init.bash`）

启动分为两个阶段：

**阶段一：root 初始化**
1. 读取 `WANTED_UID` / `WANTED_GID`（支持从挂载卷自动检测）
2. 自动检测顺序：`$INTELLECT_HOME` → `/opt/data` → `/workspace`
3. 修改 `intellect` 用户的 UID/GID 匹配主机
4. 修正 `/home/intellect` 目录归属
5. 从 `/apptoo` rsync 源码到 `/app`（含正确权限）
6. 创建默认工作空间目录 `/workspace`
7. 保存环境变量，重新以 `intellect` 身份 exec

**阶段二：intellect 启动**
1. 验证 UID/GID 匹配预期
2. 加载 root 阶段保存的环境变量
3. 若 `/app` 为空，从 `/apptoo` 补充 seed
4. 验证 `/app`、`$INTELLECT_WEBUI_STATE_DIR`、`$INTELLECT_WEBUI_DEFAULT_WORKSPACE` 可写
5. 检测/安装 `uv`
6. 创建/复用虚拟环境 `/app/venv`
7. 若 `.deps_installed` 标记存在则跳过安装（快速重启路径），否则 `uv pip install`
8. 执行 `python server.py`

#### 二进制镜像 Entrypoint（`deploy/docker_init_binary.bash`）

流程大幅简化：
1. **root 阶段**：UID/GID 对齐（支持自动检测），目录权限修正，re-exec 到 intellect
2. **intellect 阶段**：seed `/app`，确保 state/workspace 目录存在，直接 `exec ./server.bin`

**关键差异：** 无 Python venv 创建、无 pip install、无 uv 检测——启动时间从分钟级降至秒级。

#### UID/GID 自动检测机制

当 `WANTED_UID` 未设置或为默认值 `1024` 时，entrypoint 自动探测：
1. **优先级 1**：遍历 `$INTELLECT_HOME`、`/opt/data` 等挂载目录，取第一个非 root 属主
2. **优先级 2**：检查 `/workspace` 挂载点的属主

这解决了 macOS（UID 通常从 501 开始）和不同 Linux 发行版之间的文件权限问题。

---

## 4. 方式三：Kubernetes 部署

### 4.1 镜像构建与推送

使用 `scripts/build-image.sh` 完成编译、容器化和推送一条龙。

```bash
# 仅编译 + 构建镜像（linux/amd64 或 linux/arm64）
./scripts/build-image.sh

# 编译 + 构建 + 推送到默认仓库（阿里云 ACR）
./scripts/build-image.sh --tag v1.0.0 --push

# 跳过编译（server.bin 已存在），直接构建镜像并推送
./scripts/build-image.sh --skip-build --push

# 使用自定义仓库
./scripts/build-image.sh --registry registry.example.com/intellect --push
```

**工作流程：**
1. 平台检查（必须 Linux）
2. 调用 `./build.sh --onefile --clean` 编译
3. 使用 `deploy/Dockerfile.binary` 构建镜像
4. 可选推送到 `$DOCKER_REGISTRY`

**默认仓库：** `crpi-okdl7kgk1p2exqcm.cn-hangzhou.personal.cr.aliyuncs.com/ontoweb/intellect-webui`

### 4.2 共享目录模式（Shared，legacy；W-4 后对话走 Gateway）

WebUI 与 intellect-team 共享 PVC；**W-4 已移除 WebUI 进程内 Python AIAgent 后端**，
对话经 Gateway（`INTELLECT_WEBUI_AGENT_BACKEND=remote`）处理。共享目录用于 Team
源码（W-5 期间的 `agent.*` 模块/技能同步/存储）与数据，不再用于同进程 Agent 构造。

**架构（兼容旧部署拓扑）：**
```
┌─────────────────────────────────────────┐
│              K8S Node                    │
│  ┌──────────────┐  ┌──────────────┐     │
│  │ intellect-   │  │ intellect-   │     │
│  │ gateway/team │  │ webui        │     │
│  │              │  │ (remote      │     │
│  │              │  │  backend)    │     │
│  └──────┬───────┘  └──────┬───────┘     │
│         │                 │              │
│         └────────┬────────┘              │
│                  │                       │
│     ┌────────────┴────────────┐          │
│     │  intellect-shared-data  │          │
│     │  PVC (ReadWriteOnce)    │          │
│     └─────────────────────────┘          │
│     ┌─────────────────────────┐          │
│     │  intellect-team-src    │          │
│     │  PVC (ReadWriteOnce)    │          │
│     └─────────────────────────┘          │
└─────────────────────────────────────────┘
```

**关键特性：**
- Pod 亲和性：确保 WebUI 和 intellect-team 调度到同一节点（ReadWriteOnce PVC）
- 共享 `/opt/data` 数据目录
- Team 源码通过 `intellect-team-src` PVC 挂载（只读；服务 W-5 兼容模块/技能同步）
- 对话经 `INTELLECT_REMOTE_AGENT_URL` 指向 Gateway（清单已默认该配置）
- 资源配置：256Mi/250m 请求，1Gi/1000m 限制

**部署命令：**

```bash
# 部署
./scripts/deploy-k8s.sh --mode shared

# 指定镜像 tag
./scripts/deploy-k8s.sh --mode shared --tag v1.0.0

# 预览（dry-run）
./scripts/deploy-k8s.sh --mode shared --dry-run
```

**部署过程：**
1. 检查 kubectl 连接
2. 确保 `intellect` namespace 存在
3. 清理对端模式残留 PVC
4. 应用 ConfigMap + Secret（共享基础设施）
5. 应用 `webui-shared-pvc.yaml`（PVC 声明）
6. 应用 `webui-shared-deployment.yaml`（Deployment + Service）
7. 等待 rollout 完成（超时 120s）
8. 打印 Pod/Service 状态和访问说明

**部署前需修改的配置：**
- `deploy/k8s/webui-shared-deployment.yaml` 中 `hostPath.path`：改为实际工作目录

### 4.3 SSE 远程代理模式

WebUI 通过网络（HTTP/SSE）连接到 intellect-team Gateway，Agent 由 Gateway 运行。

**架构：**
```
┌──────────────────────────────────────────┐
│              K8S Cluster                  │
│                                           │
│  ┌──────────────┐     HTTP/SSE   ┌──────┐│
│  │ intellect-   │◄──────────────►│webui ││
│  │ gateway      │   port 9091    │      ││
│  │ (runs agent) │                │      ││
│  └──────┬───────┘                └──┬───┘│
│         │                           │    │
│  ┌──────┴──────┐           ┌───────┴───┐│
│  │ team-data   │           │ webui-data││
│  │ PVC         │           │ PVC (5Gi) ││
│  └─────────────┘           └───────────┘│
└──────────────────────────────────────────┘
```

**关键特性：**
- 无共享存储，独立 PVC（5Gi）
- WebUI 作为纯前端/代理，Agent 在 Gateway 执行
- 支持独立扩缩容
- 通过 `REMOTE_AGENT_TOKEN` 鉴权

**部署命令：**

```bash
# 部署
./scripts/deploy-k8s.sh --mode sse

# 指定镜像 tag 和命名空间
./scripts/deploy-k8s.sh --mode sse --tag v1.0.0 --namespace intellect-prod

# 非交互模式（CI/CD 中跳过确认）
./scripts/deploy-k8s.sh --mode sse --yes
```

**前置条件：**
- intellect-team Gateway 已在同一 namespace 中部署并运行
- 若 `webui-secret.yaml` 中 `REMOTE_AGENT_TOKEN` 仍为 `CHANGE_ME`，脚本会发出警告并提示确认

**部署前必做：**

```bash
# 创建真实的 Secret（替换模板中的占位符）
kubectl create secret generic webui-secrets \
  --namespace intellect \
  --from-literal=REMOTE_AGENT_TOKEN=<your-real-token> \
  --from-literal=WEBUI_PASSWORD=<your-password> \
  --dry-run=client -o yaml | kubectl apply -f -
```

### 4.4 模式切换与卸载

**卸载部署：**

```bash
# 卸载共享目录模式
./scripts/deploy-k8s.sh --mode shared --delete

# 卸载 SSE 模式
./scripts/deploy-k8s.sh --mode sse --delete
```

删除操作会自动清理对应模式的 PVC 资源。

**从一种模式切换到另一种：**

```bash
# 从 shared 切换到 sse
./scripts/deploy-k8s.sh --mode shared --delete
./scripts/deploy-k8s.sh --mode sse

# 或直接部署新模式（脚本会自动清理旧模式 PVC）
./scripts/deploy-k8s.sh --mode sse   # 会检测并提示清理旧的 shared PVC
```

**两种模式对比：**

| 特性 | 共享目录 (Shared，legacy) | SSE 远程代理 |
|------|---------------------------|-------------|
| Agent 运行位置 | intellect-team Gateway（remote；W-4 已移除 in-process Python） | intellect-team Gateway |
| 数据共享 | 共享 PVC `/opt/data`（Team 源码/兼容模块） | 独立 PVC |
| 网络通信 | HTTP/SSE（Gateway 9091 端口） | HTTP/SSE（Gateway 9091 端口） |
| 调度限制 | 需与 team 同节点（Pod 亲和性） | 无限制 |
| 扩缩容 | 受限（共享存储，单副本） | 独立扩缩容 |
| 适用场景 | 兼容旧共享目录部署 | 生产/大规模多租户（推荐） |
| 前置条件 | Gateway 已部署且可访问 | Gateway 已部署且可访问 |

### 4.5 Ingress 与 TLS

项目中包含可选的 Ingress 配置（`deploy/k8s/webui-ingress.yaml`），但默认不自动应用。

**手动应用：**

```bash
kubectl apply -f deploy/k8s/webui-ingress.yaml
```

**Ingress 特性：**
- 使用 nginx-ingress controller
- 支持 cert-manager 自动签发 Let's Encrypt 证书
- SSE 兼容配置：`proxy-buffering: off`、`proxy-http-version: 1.1`、超时 600s
- 需将 `intellect.example.com` 替换为实际域名

**部署后访问：**

```bash
# 端口转发（开发/调试）
kubectl port-forward -n intellect svc/intellect-webui 9119:9119

# 健康检查
kubectl exec -n intellect <pod-name> -- curl -s http://localhost:9119/health

# 查看日志
kubectl logs -n intellect <pod-name> -f
```

### 4.6 K8S 资源清单

**ConfigMap（`intellect-webui-config`）：**

| Key | 值 | 说明 |
|-----|-----|------|
| `WEBUI_HOST` | `0.0.0.0` | 监听地址 |
| `WEBUI_PORT` | `9119` | 监听端口 |
| `INTELLECT_WEBUI_STATE_DIR` | `/opt/data/webui` | 状态目录 |
| `INTELLECT_WEBUI_DEFAULT_WORKSPACE` | `/workspace` | 默认工作空间 |

**Secret（`webui-secrets`）——模板，需替换：**

| Key | 用途 |
|-----|------|
| `REMOTE_AGENT_TOKEN` | SSE 模式 Gateway 鉴权 |
| `WEBUI_PASSWORD` | WebUI 密码保护（可选） |

**Probe 配置（两种模式通用）：**

| Probe 类型 | 路径 | 初始延迟 | 周期 | 超时 | 失败阈值 |
|-----------|------|---------|------|------|---------|
| liveness | `/health` | 30s | 15s | 5s | 3 |
| readiness | `/health` | 10s | 10s | 5s | 3 |

---

## 5. 环境变量参考

### 通用变量

| 变量 | 说明 | 默认值 | 适用场景 |
|------|------|--------|---------|
| `INTELLECT_WEBUI_HOST` | 绑定地址 | `127.0.0.1`（裸机）`0.0.0.0`（容器） | 全部 |
| `INTELLECT_WEBUI_PORT` | 绑定端口 | `9119` | 全部 |
| `INTELLECT_WEBUI_STATE_DIR` | 状态持久化目录 | `~/.intellect/webui` | 全部 |
| `INTELLECT_WEBUI_DEFAULT_WORKSPACE` | 默认工作目录 | `/workspace`（容器） | 全部 |
| `INTELLECT_HOME` | Intellect 主目录 | `~/.intellect` | 全部 |
| `INTELLECT_WEBUI_WORKERS` | Worker 进程数 | `1` | Team Edition |

### Docker 专属

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `WANTED_UID` | 容器内 intellect 用户 UID | `1024`（支持自动检测） |
| `WANTED_GID` | 容器内 intellect 用户 GID | `1024`（支持自动检测） |
| `UV_CACHE_DIR` | uv 缓存目录 | `/uv_cache` |

### K8S 专属

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `INTELLECT_WEBUI_AGENT_BACKEND` | Agent 后端模式 | `remote`（默认，shared/sse）/ `rust`；`python` 已退役并回退 `remote` |
| `INTELLECT_REMOTE_AGENT_URL` | Gateway SSE 地址（纯源站） | `http://intellect-gateway.intellect.svc:9091` |
| `INTELLECT_REMOTE_AGENT_BASE_PATH` | Gateway 挂载前缀；Gateway 与 WebUI 前缀不同时必须显式设置（如 `/intellect-gateway`）。未设置时回退 `INTELLECT_BASE_PATH`，显式空值表示 Gateway 在源站根路径 | 空（回退 WebUI 前缀） |
| `INTELLECT_REMOTE_AGENT_TOKEN` | Gateway 鉴权 Token | 从 Secret 注入 |
| `INTELLECT_WEBUI_AGENT_DIR` | Agent 源码路径 | `/opt/data/intellect-team` |
| `DOCKER_REGISTRY` | 镜像仓库 | 阿里云 ACR |
| `NAMESPACE` | K8S 命名空间 | `intellect` |

---

## 6. CI/CD 流水线

项目包含以下 GitHub Actions 工作流（`.github/workflows/`）：

| 工作流 | 触发条件 | 功能 |
|--------|---------|------|
| `release.yml` | `v*` 标签推送 | 跨平台编译 (linux-arm64, darwin-arm64) → 冒烟测试 → GitHub Release → 多架构 Docker 镜像推送 |
| `docker-smoke.yml` | PR 修改 Docker 相关文件 | docker-compose 配置验证 → 构建镜像 → 启动 Team 栈 → 健康检查 → 错误日志扫描 |
| `browser-smoke.yml` | PR 推送 | 启动 WebUI → Playwright 浏览器测试 |
| `native-windows-startup.yml` | PR 推送 | Windows 启动脚本验证（PowerShell guard 覆盖） |
| `tests.yml` | PR 推送 | Python 3.11/3.12/3.13 分片测试 + ruff lint + 覆盖率 |
| `security-scan.yml` | PR / 推送到 main / 每周一 | bandit (SAST) + pip-audit (依赖漏洞) + gitleaks (密钥扫描) |

> **依赖安全基线（2026-12-24）**：`requirements.txt` 要求 `cryptography>=50,<51`（上游 intellect-team `uv.lock` 钉 `50.0.0`，清除 46.0.7 的 7 条 advisory）；`pip-audit` 与 `bandit -ll` 为阻断门禁。本轮新增/整理的网关与 OIDC 出站调用点在 `urlopen` 前经 `api.helpers.is_http_url` 校验 http/https（历史 `# nosec B310/B323` 点位维持既有管理员配置口径；`verify_tls=false` 仅限管理员显式配置、自签 IdP 场景）。

---

## 7. 常见问题排查

### 7.1 编译问题

**问题：`nuitka not installed`**
```bash
# 解决方案
pip3 install nuitka
pip3 install -r requirements.txt
```

**问题：`intellect-team not found`（`--bundle-agent` 模式）**
```bash
# 确保 intellect-team 仓库在相邻目录
ls ../intellect-team/pyproject.toml
# 或指定路径
INTELLECT_AGENT_REPO=/path/to/intellect-team ./build.sh --onefile --bundle-agent
```

> 在 **arm64/aarch64** 上执行 `--bundle-agent` 时，该参数会被自动忽略（编译产物为精简版，无需准备 `intellect-team` 仓库，也不会有此报错）；完整 agent 功能请使用 `Dockerfile.intranet` / `Dockerfile` 纯 pip 镜像（见 2.1 节）。

### 7.2 Docker 问题

**问题：工作空间挂载后容器内文件不可见（Permission Denied）**

原因：容器内 intellect 用户的 UID 与主机用户不匹配。
```bash
# 解决方案：显式设置 UID/GID
docker run -e WANTED_UID=$(id -u) -e WANTED_GID=$(id -g) ...
# 或让 entrypoint 自动检测（需确保挂载卷的属主正确）
```

**问题：启动时 uv 下载超时（中国网络环境）**
```bash
# 构建时指定代理
docker build --build-arg HTTP_PROXY=http://proxy:port ...
# 或使用预装了 uv 的镜像（Dockerfile 默认预装）
```

**问题：容器日志出现 `EROFS`（Read-only file system）**

常见于 Podman 的 `read_only=true` 或只读 rootfs。Entrypoint 已处理此场景：
- 若 `/etc/passwd` 不可写且 UID/GID 已匹配，跳过 `usermod`
- 若完全不匹配且只读，entrypoint 会报错退出并提示修改配置

**问题：`Cannot modify /etc/group or /etc/passwd`**

```bash
# 容器 rootfs 为只读时，确保 WANTED_UID/WANTED_GID 与镜像预置值匹配
# 镜像默认值：UID=1024, GID=1024
docker run -e WANTED_UID=1024 -e WANTED_GID=1024 ...
```

### 7.3 Docker Compose 问题

**问题：`POSTGRES_PASSWORD is not set`**
```bash
# .env 文件中必须设置 POSTGRES_PASSWORD
echo "POSTGRES_PASSWORD=your-strong-password" >> .env
```

**问题：`INTELLECT_AGENT_SRC is not set`**
```bash
# 必须在 .env 中指定 agent 仓库路径
echo "INTELLECT_AGENT_SRC=/home/me/workspace/intellect-team" >> .env
```

**问题：容器内 `/workspace` 为空**

检查：
1. `$INTELLECT_WORKSPACE` 指向的路径是否存在
2. 主机 UID/GID 是否与 `.env` 中的一致
3. macOS 用户：UID 通常从 501 开始，不是 1000

### 7.4 K8S 问题

**问题：Pod 一直 Pending（共享目录模式）**

检查：
1. PVC 是否已创建且 Bound：`kubectl get pvc -n intellect`
2. Pod 亲和性是否能满足（team pod 是否在同一节点）
3. 是否有节点满足资源请求（256Mi/250m）

**问题：SSE 模式下 WebUI 无法连接 Gateway**

检查：
1. Gateway Service 是否存在：`kubectl get svc intellect-gateway -n intellect`
2. Secret 中的 `REMOTE_AGENT_TOKEN` 是否等于 Gateway 期望的值
3. 网络策略是否允许 WebUI → Gateway 的 9091 端口流量

**问题：`CHANGE_ME` 警告**

`webui-secret.yaml` 中的占位符未替换。解决方法：
```bash
kubectl create secret generic webui-secrets \
  --namespace intellect \
  --from-literal=REMOTE_AGENT_TOKEN=<real-token> \
  --from-literal=WEBUI_PASSWORD=<real-password> \
  --dry-run=client -o yaml | kubectl apply -f -
```

### 7.5 守护进程问题（ctl.sh）

**问题：`stop` 命令后进程仍存活**

若看到 `FATAL: Process(es) survived SIGKILL`：
- 进程可能处于 D 状态（不可中断 I/O）
- PID 和状态文件会被保留以便手动恢复
- 检查系统 I/O 状态并手动处理

**问题：`status` 显示 stopped 但端口被占用**

可能是非 ctl.sh 启动的进程占用了 9119 端口：
```bash
lsof -iTCP:9119 -sTCP:LISTEN
```

### 7.6 健康检查

所有部署方式都提供 `/health` 端点：

```bash
# 裸机/Docker
curl http://localhost:9119/health

# K8S（通过端口转发）
kubectl port-forward -n intellect svc/intellect-webui 9119:9119
curl http://localhost:9119/health

# K8S（直接 exec）
kubectl exec -n intellect <pod> -- curl -s http://localhost:9119/health
```

正常响应包含 `"status": "ok"`，以及当前会话数和活跃流数。

---

> **相关文档：**
> - [Docker 部署指南](docker.md) — Docker 安装和故障排查
> - [版本对比](editions.md) — Community vs Team Edition
> - [Team Edition 运维手册](team-edition-runbook.md) — 联合运维 checklist
> - [WSL 自动启动](wsl-autostart.md) — Windows/WSL 环境配置
