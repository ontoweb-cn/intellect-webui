# Intellect WebUI 编译镜像与双镜像运行

> ⚠️ **LEGACY（2026-12-04）**：Nuitka 编译链路已从发布流水线移除，WebUI 现以
> 「Python 源码后端 + 静态前端」源码镜像交付，本目录的编译镜像编排与
> `check_image_leaks.sh` 不再由 CI 消费，仅作历史参考保留。新增工作请勿复用本目录。

本目录用于 WebUI 编译镜像和双镜像运行编排。构建文件位于 WebUI 仓库内；WebUI 镜像通过 `AGENT_IMAGE` 消费已经编译/裁剪过的 Agent 镜像，不从外层 workspace 复制后端源码。

## 1. 构建 WebUI 编译镜像

先在后端仓库构建 Agent 镜像，然后在 `intellect-webui` 仓库根目录执行：

```bash
AGENT_TAG="v0.6.7-4-g1a97dc46-compiled"  # 按 intellect-team 的 git describe 替换
WEBUI_TAG="$(git describe --tags --always)-compiled"
docker build \
  --build-arg "AGENT_IMAGE=intellect-agent:${AGENT_TAG}" \
  -f docker/compiled/Dockerfile \
  -t "intellect-webui:${WEBUI_TAG}" \
  .
```

网络较慢时可加 mirror/proxy 参数：

```bash
AGENT_TAG="v0.6.7-4-g1a97dc46-compiled"  # 按 intellect-team 的 git describe 替换
WEBUI_TAG="$(git describe --tags --always)-compiled"
docker build --network=host --progress=plain \
  --build-arg "AGENT_IMAGE=intellect-agent:${AGENT_TAG}" \
  --build-arg APT_MIRROR=http://mirrors.aliyun.com/debian \
  --build-arg APT_SECURITY_MIRROR=http://mirrors.aliyun.com/debian-security \
  -f docker/compiled/Dockerfile \
  -t "intellect-webui:${WEBUI_TAG}" \
  .
```

例如当前构建使用 `intellect-agent:v0.6.7-4-g1a97dc46-compiled` 和 `intellect-webui:v0.5.7-compiled`。

WebUI 镜像会复用 Agent 镜像中的 `/opt/intellect/.venv`，以保证 `run_agent*.so` 的 Python ABI 一致；WebUI 自身依赖会安装到同一个 venv，并通过 `/app/venv` 软链接复用。

## 2. 单镜像 smoke

```bash
docker run -d --name intellect-webui-compiled-test \
  -p 9119:9119 \
  -e INTELLECT_WEBUI_HOST=0.0.0.0 \
  -e INTELLECT_WEBUI_PORT=9119 \
  -e INTELLECT_WEBUI_AGENT_DIR=/opt/intellect \
  -e PYTHONPATH=/app:/opt/intellect \
  "intellect-webui:${WEBUI_TAG}"

curl -fsS http://127.0.0.1:9119/health
```

## 3. 双镜像 Compose 运行

默认镜像名：

- `INTELLECT_AGENT_IMAGE=intellect-agent:<intellect-team-git-describe>-compiled`
- `INTELLECT_WEBUI_IMAGE=intellect-webui:<intellect-webui-git-describe>-compiled`
- `POSTGRES_IMAGE=postgres:16-alpine`
- `REDIS_IMAGE=redis:7-alpine`

启动：

```bash
docker compose -f docker/compiled/docker-compose.compiled.yml up -d
```

本地验证或镜像站覆盖示例：

```bash
POSTGRES_IMAGE=docker.1panel.live/library/postgres:16-alpine \
REDIS_IMAGE=docker.1panel.live/library/redis:7-alpine \
INTELLECT_AGENT_IMAGE=intellect-agent:v0.6.7-4-g1a97dc46-compiled \
INTELLECT_WEBUI_IMAGE=intellect-webui:v0.5.7-compiled \
INTELLECT_WEBUI_PORT=9120 \
INTELLECT_GATEWAY_PORT=8643 \
GATEWAY_ALLOW_ALL_USERS=true \
intellect_KANBAN_DISPATCH_IN_GATEWAY=false \
docker compose -f docker/compiled/docker-compose.compiled.yml -p intellect-compiled-f5 up -d
```

验证：

```bash
docker compose -f docker/compiled/docker-compose.compiled.yml -p intellect-compiled-f5 ps -a
curl -fsS http://127.0.0.1:9120/health
curl -fsS http://127.0.0.1:9120/api/skills >/tmp/intellect-skills.json
docker compose -f docker/compiled/docker-compose.compiled.yml -p intellect-compiled-f5 logs --tail=200 intellect-agent intellect-webui
```

Compose 服务说明：

- `postgres` / `redis`：Team Edition 运行依赖。
- `postgres-init`：一次性初始化 PostgreSQL core/kanban/FTS schema，并 seed OAuth providers。
- `intellect-webui`：运行 WebUI，挂载同一个 `intellect-home` 卷。
- `intellect-agent`：运行编译后的 Gateway。

启动顺序是 `postgres/redis` → `postgres-init` → `intellect-webui` → `intellect-agent`。这样不修改 WebUI/Agent 业务代码，也不改变各自原始初始化逻辑。

WebUI 服务默认在 PostgreSQL DSN 上追加 `?options=-c%20lock_timeout%3D2000`，只用于限制 WebUI 原有 SessionDB/DDL 兼容路径在 Gateway 读事务后面的等待时间，避免 `/api/skills` 等接口被无限期锁等待卡住。需要覆盖时可设置：

```bash
# 禁用该 DSN query（保留上游原始数据库等待行为）
INTELLECT_WEBUI_PG_DSN_QUERY=

# 或改成其他 libpq query
INTELLECT_WEBUI_PG_DSN_QUERY='?options=-c%20lock_timeout%3D5000'
```

默认端口只绑定到 `127.0.0.1`。如果要远程访问，请结合反向代理、SSH tunnel 或显式修改端口绑定，并设置访问控制。

## 4. 泄露检查

检查 WebUI 镜像中的嵌入 Agent 运行时：

```bash
docker/compiled/check_image_leaks.sh "intellect-webui:${WEBUI_TAG}"
```

该脚本重点检查 `/opt/intellect` 中的编译 Agent 产物：

- 不应存在 `/opt/intellect/run_agent.py`
- 不应存在 Agent `.c`、`.pyx`、`.pxd`
- 不应存在 `.git`
- 不应存在 `.env` / `.envrc`
- 不应存在 Agent 构建目录 `docker/compiled`
- 不应存在未 allowlist 的核心 Agent Python `.py`
- 不应存在核心 Agent `docs/` / `doc/` 目录（skills/vendor 例外）

WebUI 自身 Python 源码会保留在镜像中；前端/WebUI 源码保护不属于本轮重点。

## 5. 已知日志

正常 smoke 里可能看到：

- `WARNING gateway.run: No messaging platforms enabled.`：未配置消息平台时的预期提示。
- 部分 plugin 没有 `register()` 的提示。
- 部分可选 tool import warning，例如未安装某些可选平台依赖。

以下不应出现：

- `ModuleNotFoundError: No module named 'redis'`
- `relation "oauth_providers" does not exist`
- `Session store unavailable`
- `kanban.storage != unified`
- `intellect: not found`
- Python traceback 或 SQL syntax error

## 6. 已知限制

- 当前 WebUI 仍是 in-process 导入 `run_agent.AIAgent` 的低改动方案，并非完全改造成 Gateway API 客户端。
- WebUI 镜像含 WebUI Python 源码；源码保护重点是后端 Agent 核心 Python。
- Agent 镜像仍保留部分动态 `.py` 资产（skills/plugins/tool shims）和 Rust/Node/TUI 相关 source-like/runtime 资产；如需“所有语言源码零可见”，需要后续进一步裁剪。
