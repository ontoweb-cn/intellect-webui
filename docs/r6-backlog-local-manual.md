# R6 本机可实施项操作手册（成员 Passkey / 网关第二实例 / 夹具与后端冒烟）

## 1. 成员模式 Passkey

### 1.1 注册 Passkey（成员已登录）

- 入口：成员登录后，点击右上角头像打开账号菜单。
- 操作：点击「注册通行密钥 / Register passkey」，按浏览器系统提示完成生物识别或设备 PIN 验证。
- 预期结果：
  - 菜单出现「Passkey」区块与提示文字，密码区块在成员模式下保持隐藏；
  - 注册成功后提示「通行密钥已注册」，`/api/user/profile` 返回 `passkey_enabled=true`、`passkeys_count>=1`；
  - 凭据仅绑定当前成员（服务端 `passkeys.json` 记录 `member_id`），不会影响全局 `_passwordless` 设置。
- 错误路径：
  - 浏览器不支持 WebAuthn：提示 `Passkeys are not supported in this browser`；
  - 用户取消系统弹窗：静默返回，不报错；
  - 未登录会员（或成员模式下无会员会话）：后端返回 403 `Sign in as a member before registering a passkey.`。

### 1.2 用 Passkey 登录（成员模式登录页）

- 入口：退出登录或打开 `/login`，成员模式显示登录页（`#login-multi`）。
- 条件：至少已注册一个 Passkey（功能开关开启且存在凭据）。
- 操作：点击密码表单下方「Sign in with a passkey」按钮，完成系统验证。
- 预期结果：
  - 验证成功后自动跳回主页，并建立 WebUI 会话 + 对应成员会话；
  - `/api/members/status` 的 `actor_member_id` 为凭据所属成员；
  - 仅允许 loopback 或 `members.allow_remote_login=true` 时的私网地址登录成员，否则 403。
- 错误路径：
  - 未注册任何 Passkey：按钮不显示；
  - 凭据所属成员被停用/删除：返回 403 `Member is not active`；
  - 验证失败/挑战过期：返回 401/400 错误，不发放 Cookie。

### 1.3 凭据管理（API）

- `GET /api/auth/status`：返回 `passkeys_enabled/passkeys_count`（登录页按钮依据）。
- `POST /api/auth/passkeys`（`{"id": "..."}`）：仅允许删除当前成员自己的凭据；跨成员或不存在的 id 返回 404；成员凭据删除不受「最后一个全局 Passkey」限制。
- 兼容：Legacy 模式仍使用原有全局 Passkey 流程（无 `member_id` 绑定）。

### 1.4 验证口令（真实浏览器）

在隔离成员实例（`INTELLECT_WEBUI_PASSKEY=1`）下运行 `tests/e2e-tests/fixtures/r6-backlog-local/r6b_member_passkey_cdp.py`；需先创建 e2e 成员夹具（见 §4）。截图与证据输出到 `tests/e2e-tests/results/r6-backlog-local/`。

## 2. R6 夹具参数化

- 公共模块：`tests/e2e-tests/fixtures/r6-followup/r6f_common.py`。
- 可覆盖环境变量：`R6_WEBUI_REPO`、`R6_TEAM_REPO`、`R6_TMP_DIR`、`R6_CHROME`、`R6_OUT_DIR`、`R6_BASE_URL`、`R6_BASE_URL_B`、`R6_DEBUG_PORT_BASE`、`R6_PROFILE_DIR`、`R6_FIXTURE_PATH`、`R6_MEMBER_PW_PATH`、`R6_REDIS_URL`。
- `r6f_create_fixtures.py` 支持 `--prefix`、`--fixture`、`--pw-file`、`--webui-repo`、`--team-repo`、`--help`；默认从仓库 `.env` 读取 `INTELLECT_HOME`/PG 等变量，不打印密钥。
- 默认行为与原硬编码脚本一致；无环境变量时使用仓库相对路径与系统临时目录。

## 3. 第二网关实例（R6-08）

- 命令：`.venv/bin/python tests/e2e-tests/fixtures/r6-backlog-local/r6b_second_gateway.py`。
- 行为：
  - 读取 `~/.intellect/config.yaml/.env`（可用 `R6B_SOURCE_HOME` 覆盖），启动隔离 PG 容器（`postgres:16-alpine`，默认 127.0.0.1:55432）；
  - 复制配置到临时 `INTELLECT_HOME`，DSN 指向新库，Redis 使用 DB7，设置新 32 位 hex 租户与 `INTELLECT_TENANT_STARTUP_ASSERT=1`；
  - 先引导迁移并清理默认租户，再启动第二实例（默认 8643，绑定 127.0.0.1）；
  - 验证：第二实例带自身租户头 `/v1/models` → 200；带主租户/默认租户头 → 403 `tenant_mismatch`；主实例 8642 带第二租户头 → 403 `tenant_mismatch`。
- 产物：`tests/e2e-tests/results/r6-backlog-local/r6b-second-gateway-evidence.json`。
- 清理：脚本 `finally` 内终止进程、删除容器、删除临时目录并 `FLUSHDB` Redis DB7。
- 可覆盖环境变量：`R6B_GATEWAY_BIN`、`R6B_SOURCE_HOME`、`R6B_PORT`、`R6B_PRIMARY_PORT`、`R6B_TENANT_ID`、`R6B_PG_PORT`、`R6B_PG_CONTAINER`、`R6B_PG_IMAGE`、`R6B_REDIS_DB`、`R6B_OUT_DIR`。

## 4. 三后端本地冒烟

- 前置夹具：先创建 e2e 成员（alpha/beta）：
  `R6_TMP_DIR=/tmp/r6b-run .venv/bin/python tests/e2e-tests/fixtures/r6-followup/r6f_create_fixtures.py --prefix e2e-r6b`
- 命令：`R6_TMP_DIR=/tmp/r6b-run .venv/bin/python tests/e2e-tests/fixtures/r6-backlog-local/r6b_backend_smoke.py`。
- 每个后端启动独立 WebUI（端口 9140/9141/9142，独立 state/home/workspace），真实 Chrome 登录 e2e 成员 → 新建会话 → 选择模型 → 发送「请只回复：ok」。
- 预期结果：
  - `remote`：真实模型返回 `ok`，截图与证据 PASS；
  - `rust`：2026-12-22 已在本机构建 `intellect-agent-rust` 并用本地 mock 关闭 R6B-02（见下条本地 mock 冒烟）；旧脚本无二进制时仍记录 `starting binary=intellect-agent-rust` 受限；
  - ~~`llm-service`：服务线程 `ModuleNotFoundError: No module named 'intellect_llm'`~~：**2026-12-22 已退役**，WebUI 移除 `intellect_llm` SDK 依赖，`_VALID_BACKENDS` 仅保留 `rust`/`remote`，旧值回退 `remote`；无需 SDK 复跑。
- **Rust 本地 mock 冒烟（2026-12-22，无需外网/API key）**：
  `R6B_PYTHON=<team .venv python> <team .venv python> tests/e2e-tests/fixtures/r6-backlog-local/r6b_rust_mock_smoke.py`
  - 自动启动本地 OpenAI 兼容 mock，生成隔离 legacy WebUI（临时 home/state/workspace），通过 `RUST_AGENT_BINARY`（默认 `../intellect-team/target/debug/intellect-agent-rust`，可用 `R6B_RUST_AGENT_BINARY` 覆盖）启动真实 Rust 代理并绕过本机 HTTP 代理访问 127.0.0.1。
  - 预期：`/health.agent_backend=rust`；浏览器发送「请只回复：ok」收到 `ok`；`mockRequests` 含 `/v1/chat/completions`；`verdict=PASS`。证据：`results/r6-backlog-local/r6b-rust-local-mock-evidence.json`、截图 `TC-R6B-03-2-backend-rust-local-mock.png`。
- 证据：`tests/e2e-tests/results/r6-backlog-local/r6b-three-backends-evidence.json` 与三张截图（历史记录）；rust 本地 mock 证据见上。

## 5. 清理约定

- 所有 e2e 成员/团队以 `e2e-r6b-` 前缀创建；脚本结束需删除 `members`/`teams`/`team_memberships`/`member_sessions` 及临时目录 `/tmp/r6b-run`。
- 不改动主 WebUI 的 `STATE_DIR` 与主网关配置；隔离实例均使用临时 `INTELLECT_HOME`/`STATE_DIR`/端口。
