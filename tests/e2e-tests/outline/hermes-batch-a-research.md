# 调研笔记：hermes-batch-a（ISO-1 / ISO-2 / SEC-1 / SEC-4）

- 日期：2026-12-17
- 仓库：`/Users/simon/workspace/intellect-webui`，分支 `simon`，基线 HEAD `62bc75e`
- 方案依据：`docs/plans/2026-12-17-hermes-updates-improvement-plan.md` §三 ISO-1/ISO-2、§四 SEC-1/SEC-4、§七批次 A
- 关联仓（只读核对，本期不修改）：`/Users/simon/workspace/intellect-team`、`/Users/simon/workspace/intellect-toolkit`

## 1. 入口与组件树定位

| 业务面 | 入口（UI/API） | 关键实现 |
|---|---|---|
| 并发会话运行 | 浏览器 `/api/chat/start` → 后台线程 | `api/routes.py:14068` 启动 `_run_agent_streaming`；`api/streaming.py:6109` 主体；`6588-6708` profile 解析 + 环境变量/技能模块补丁 + MCP 发现；`7296-7550` Agent 构造/缓存；`8672-8707` 内层 finally；`8916-8948` 外层 finally |
| 会话 profile 上下文 | Cookie `intellect_profile` | `server.py:370-372/454-456` `set_request_profile`；`api/profiles.py:288-351` 线程局部 `_tls.profile` / `get_active_intellect_home` |
| 上下文 home 覆盖 | 进程内 API | `api/intellect_home.py:31-58`（WebUI ContextVar）；`intellect-toolkit/intellect_toolkit/intellect_constants.py:20-101`（toolkit ContextVar，`run_agent.py:64/86`、`tools/skills_tool.py:91`、`tools/mcp_tool.py:96/420` 使用）；已有消费者 `api/storage_bridge.py:52-61`、`api/goals.py:64`、`api/provider_store.py:736` |
| 技能模块全局补丁 | 仅 profile 切换/后台 worker 有快照恢复 | `api/profiles.py:46-105` `snapshot/patch/restore_skill_home_modules`；`api/profiles.py:710-795` 后台 worker 正确快照/恢复；`api/streaming.py:6686-6687` 只 patch 未恢复 |
| 记忆状态/前端提示 | 会话 payload + SSE 事件 | `api/models.py:478-594` Session、`653-681` METADATA_FIELDS 持久化、`816-894` `compact()`；前端 SSE 监听 `static/messages.js:2329/2442`；i18n `static/i18n.js` |
| 跨 profile 写入面 | 记忆/技能/MCP/凭据 | `api/routes.py:17635` `/api/memory/write`；`17581` `/api/skills/toggle`；`18711-18808` `/api/mcp/servers/*`；`7805-7880` `/api/providers*`；`api/providers.py:718/2180/2417/2520` 用 active home |
| 归档上传/解压 | 聊天附件上传、`/api/upload/extract` | `api/upload.py:114` `handle_upload`；`150-258` `extract_archive`；`261-288` `handle_upload_extract`；`25` `_MAX_EXTRACTED_BYTES = 10 * MAX_UPLOAD_BYTES`；`api/config.py:917-918` `MAX_FILE_BYTES=200_000`、`MAX_UPLOAD_BYTES=20MB` |
| 技能链接文件读取 | 技能详情面板「链接文件」 | 前端 `static/panels.js:3886` `GET /api/skills/content?name=..&file=..`；后端 `api/routes.py:7168-7200`；技能发现 `_active_skills_dir` `routes.py:129-149`、`_find_skill_in_dirs` |
| 工作区文件预览 | 工作区面板读取文件 | 前端 → `GET /api/file/read` → `api/routes.py:11161-11176` `_handle_file_read` → `api/workspace.py:798-806` `read_file_content`；路径策略 `api/workspace.py:665-694` `safe_resolve_ws` |

## 2. 真实运行库 / 部署真源

- 当前本机运行实例（2026-12-17 核对）：
  - PID `11842`：`/Users/simon/workspace/intellect-webui/.venv/bin/python .../server.py`，监听 `127.0.0.1:9119`；
  - 健康 `GET /health` 返回 `status=ok`、`agent_backend=remote`、`webui_workers=1`；
  - 配置来自仓库 `.env`：`INTELLECT_HOME=/Users/simon/workspace/dev-loop/webui-home`、`INTELLECT_WEBUI_STATE_DIR=<home>/webui`、`INTELLECT_REMOTE_AGENT_URL=http://127.0.0.1:8642`；
  - 属源码运行模式，改代码后需重启该进程才会生效（步骤 7 部署真源）。
- 自动化测试真源：
  - `tests/conftest.py` 自动派生独立端口（20000-29999）与独立状态目录 `INTELLECT_HOME/webui-test-<hash>`，session 级 fixture 启动独立 `server.py` 子进程，测试结束清理；
  - 测试进程与子进程都用 `.venv/bin/python`；单测执行口令见 `fixtures/hermes-batch-a/run-batch-a.sh`。
- 上游 agent 真源：`intellect-team`/`intellect-toolkit` 以 editable/路径方式进入 WebUI venv；本仓库内 `run_agent`、`tools.skills_tool`、`tools.mcp_tool` 可被导入用于测试定位。

## 3. 代码事实（基线）

### ISO-1
- `streaming.py:6640-6688`：`with _ENV_LOCK` 内写入 profile `.env`/终端环境、`TERMINAL_CWD`、session 变量、`INTELLECT_HOME`，并 `patch_skill_home_modules`；锁在 6688 释放，Agent 在 7296+ 才构造 → 并发 run 可互相覆盖。
- `streaming.py:8672-8707` finally：仅恢复 `os.environ` 与 member 环境；未调用 `restore_skill_home_modules`，技能模块全局变量停留在最后一次 run 的 profile。
- `api/intellect_home.py` 与 toolkit `intellect_constants.py` 均已提供 ContextVar override，但流式线程未接入（该线程不继承请求线程 TLS/Context）。
- `tools/skills_tool.py:91-92` 在导入时快照 `INTELLECT_HOME/SKILLS_DIR`，后续函数读模块全局；并发下必须配合恢复/隔离策略。
- `streaming.py:6689-6706` 注释承认 `_servers` 进程级按名建键的 MCP 串用（跨仓上游限制）。

### ISO-2
- 无 `memory_status` 字段/事件；`Session.compact()`（`models.py:816-894`）与 `METADATA_FIELDS`（`653-672`）无该字段。
- 记忆/技能/MCP/凭据写入端点均未显式拒绝请求体/查询串里与当前激活 profile 不一致的 `profile` 字段。
- `api/helpers.py:406-460` 已有 `_redact_text`/`redact_session_data`；`api/providers.py` 保存/删除密钥走 active home。
- `/api/profile/active`（`routes.py:8740-8769`）已调用 `invalidate_models_cache()`（#1200），待作为回归验证项实跑确认。

### SEC-1
- `api/upload.py:150-258` 有 zip-slip/tar-slip 与解压总字节上限；无成员数上限、无路径长度/深度上限、无重复项检查、无符号链接/硬链接/设备成员显式拒绝、tar 用 `getmembers()` 一次性读全部头。
- 失败清理：`except` 中 `shutil.rmtree(dest_dir, ignore_errors=True)`（251-256）。
- 入口 `handle_upload_extract` 经 `get_session` 做请求会话访问校验。

### SEC-4
- `api/routes.py:7168-7200`：`(skill_dir / file_path).resolve()` → `relative_to(skill_dir.resolve())` → `is_file()` → `read_text()`；路径解析与读取分离（TOCTOU）、无大小上限、硬链接未拒、NUL 路径可触发 500、符号链接可指向目录外仅在 resolve 后恰好被 relative_to 拦住。
- `api/workspace.py:798-806`：`safe_resolve_ws` → `is_file()` → `stat().st_size` 与 `MAX_FILE_BYTES` → `read_text()`；硬链接/非普通文件未显式区分，路径与读取分离。
- 现有回归约束：`tests/test_issue1880_profile_scoped_skills.py`（profile 技能读取 linked file）、`tests/test_sprint23.py`（traversal/wildcard 拒绝）、`tests/test_pr2520_extract_attachment_dir.py`（解压落盘目录）。

## 4. 环境基线与测试约定

- Python：仓库 `.venv/bin/python`（项目记忆要求）。
- 测试隔离：pytest `tests/conftest.py` 自动起独立 test server；用例数据统一 `e2e-batcha-*` 前缀并在 finally 清理（R3/R5）。
- 本模块业务输入均为后端边界/运行时隔离（无需要用户点击的业务表单）；前端仅新增会话级记忆状态提示，取证采用「真实进程 + 真实 HTTP + 静态资源契约 + pytest」，浏览器实拍受环境限制部分记 R6 现状注记（详见报告）。
- 运行库重置/部署：源码模式实例，步骤 7 需重启 PID 11842 并健康检查 + 反查新代码生效。
