# Plan: 从 intellect-agent 项目中移除 Dashboard

## Context

Dashboard 是一个内嵌的 Web SPA（FastAPI 后端 + React 前端），提供 GUI 管理界面（配置、会话、日志、插件管理等）。本次移除的原因是项目聚焦于 CLI/Gateway 核心能力，Dashboard 作为独立子系统与其他模块无耦合，可以完整剥离。

**关键发现：** `intellect_cli/gateway.py` 与 Dashboard **完全独立**，无任何依赖关系（连反向依赖也没有）。Dashboard 的移除不影响 Gateway、CLI 工具、MCP 协议、Agent 运行时等任何核心功能。

---

## 移除范围

### 一、整目录删除（6 个目录）

| 目录 | 说明 |
|------|------|
| `intellect_cli/dashboard_auth/` | Dashboard 认证框架（OAuth、中间件、Cookie、审计等 10 个文件） |
| `web/` | Dashboard SPA 完整前端项目（React + Vite + i18n） |
| `plugins/dashboard_auth/` | PluginManager 插件，唯一功能是注册 Dashboard OAuth 认证 |
| `plugins/example-dashboard/` | Dashboard 插件示例（仅用于测试） |
| `plugins/intellect-achievements/dashboard/` | 成就系统 Dashboard 插件（manifest + API + 前端 dist） |
| `plugins/kanban/dashboard/` | 看板 Dashboard 插件（manifest + API + 前端 dist） |
| `docker/s6-rc.d/dashboard/` | s6 监管脚本 |

### 二、整文件删除（约 25 个文件）

**核心源码：**
- `intellect_cli/web_server.py` — Dashboard FastAPI 服务器（~3700 行），仅被 `main.py` 的 `cmd_dashboard` 调用
- `intellect_cli/pty_bridge.py` — PTY-over-WebSocket 桥接，仅被 web_server 使用

**测试文件（~20 个）：**
- `tests/intellect_cli/conftest_dashboard_auth.py`
- `tests/intellect_cli/test_dashboard_auth_*.py`（14 个文件）
- `tests/intellect_cli/test_dashboard_browser_safe_imports.py`
- `tests/intellect_cli/test_dashboard_lifecycle_flags.py`
- `tests/intellect_cli/test_dashboard_profiles_nav_label.py`
- `tests/intellect_cli/test_update_stale_dashboard.py`
- `tests/plugins/test_kanban_dashboard_plugin.py`
- `tests/plugins/dashboard_auth/`（目录）
- `tests/docker/test_dashboard.py`

**Docker：**
- `docker/s6-rc.d/user/contents.d/dashboard`

**文档：**
- `website/docs/user-guide/features/web-dashboard.md`
- `website/docs/user-guide/features/extending-the-dashboard.md`
- `website/i18n/zh-Hans/docusaurus-plugin-content-docs/current/user-guide/features/web-dashboard.md`
- `website/i18n/zh-Hans/docusaurus-plugin-content-docs/current/user-guide/features/extending-the-dashboard.md`

**其他：**
- `optional-skills/creative/concept-diagrams/references/dashboard-patterns.md`
- `skills/creative/baoyu-infographic/references/layouts/dashboard.md`

### 三、需要修改的文件（按模块）

#### 3.1 CLI 入口 — `intellect_cli/main.py`
- 删除 `cmd_dashboard` 函数（约 80 行）
- 删除 `"dashboard"` 子命令在 `_BUILTIN_SUBCOMMANDS` 中的注册
- 删除 `_parser.py` 中 dashboard 子命令的参数定义

#### 3.2 配置 — `intellect_cli/config.py`
- 删除 `dashboard` 配置节（`theme`, `show_token_analytics`, `oauth.*`, `public_url`，约 55 行）

#### 3.3 插件系统 — `intellect_cli/plugins.py`
- 删除 `register_dashboard_auth_provider` 函数及其在 PluginContext 上的绑定

#### 3.4 插件管理 — `intellect_cli/plugins_cmd.py`
- 删除 4 个 dashboard 专用函数：
  - `dashboard_install_plugin()`
  - `dashboard_set_agent_plugin_enabled()`
  - `dashboard_update_user_plugin()`
  - `dashboard_remove_user_plugin()`

#### 3.5 构建配置 — `pyproject.toml`
- 删除 `[web]` extra（fastapi、uvicorn、starlette 依赖）
- 从 `[all]` extra 中移除 `"intellect-agent[web]"`
- 从 `package-data` 中移除 3 行 dashboard manifest/dist 通配符
- 移除 `intellect_cli` 包数据中的 `"web_dist/**/*"`（如果 web_dist 仅用于 dashboard，需确认）

#### 3.6 Docker — 4 个文件
- `Dockerfile`：删除 `cd web && npm run build` 构建步骤，更新注释
- `docker-compose.yml`：删除 `dashboard:` 服务定义
- `docker-compose.windows.yml`：删除 `dashboard:` 服务定义
- 如果 `web_dist/` 目录存在，删除它

#### 3.7 CI/CD — 4 个文件
- `.github/workflows/upload_to_pypi.yml`：删除 "Build web dashboard" 步骤
- `.github/workflows/deploy-site.yml`：重命名 "Extract skill metadata for dashboard" → "Extract skill metadata"
- `.github/workflows/docs-site-checks.yml`：同上
- `.github/actions/intellect-smoke-test/action.yml`：删除 `intellect dashboard --help` 回归测试

#### 3.8 网站/Docusaurus — `website/`
- 更新 `website/sidebars.ts`（或对应配置文件），移除 dashboard 相关文档的侧边栏条目
- 检查 `website/src/` 中是否有 dashboard 相关的导航链接需要清理

---

## 不需要修改的部分

- **`intellect_cli/gateway.py`** — 完全独立，无 dashboard 依赖
- **`agent/i18n.py`** — 这是后端 Python 的 i18n 系统，与 web SPA 的 i18n 无关
- **`website/scripts/extract-skills.py`** — 脚本本身不依赖 dashboard，仅 CI 步骤名称包含 "dashboard" 字样
- **`plugins/intellect-achievements/`** 根目录的 `tests/`、`docs/`、`README.md`、`LICENSE` — 严格来说与 dashboard API 耦合，但作为项目历史文档可保留（或一并清理）
- **`plugins/kanban/systemd/`** — 已标记 DEPRECATED，可保留或顺带清理

---

## 验证步骤

1. `git grep -i dashboard` 确认无遗漏引用（排除 venv、node_modules、.git）
2. `python -m intellect_cli.main --help` 确认 `dashboard` 子命令已移除
3. `python -m intellect_cli.main gateway run --help` 确认 Gateway 功能正常
4. 运行现有测试：`python -m pytest tests/ -x --timeout=60`（排除已删除的 dashboard 测试）
5. Docker 构建验证：`docker build -t intellect-agent .` 确认镜像构建成功
6. `pyproject.toml` 语法检查：`python -c "import tomllib; tomllib.load(open('pyproject.toml','rb'))"`
