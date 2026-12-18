# r6-backlog-local 调研笔记（2026-12-17）

范围：按 `docs/plans/2026-12-17-followup-status.md` §2/§3 中本机可实施项，补齐四块：成员模式 Passkey、R6 夹具参数化、R6-08 第二网关实例、本地三后端（rust/remote/llm-service）冒烟。运行库为本机真实服务：WebUI `http://localhost:9119`（`server.py`，venv）、网关 `http://127.0.0.1:8642`（launchd `ai.intellect.gateway`）、PG/Redis 容器。

## 1. 成员模式 Passkey 调研

- 存储：`api/passkeys.py` 读写 `STATE_DIR/passkeys.json`，记录字段 `id/label/public_key_pem/sign_count/created_at/last_used_at`。`STATE_DIR` 由 `api/config.py:376` 的 `get_state_dir()` 决定（受 `INTELLECT_WEBUI_STATE_DIR` 控制）。
- 选项：`registration_options(handler)` 传入固定 `rp` 与 `user{id=sha256(rp_id)[:16]}`；`authentication_options(handler)` 返回全部凭据。`finish_registration` 只写全局凭据；`finish_login` 只返回 `{ok, credential_id}`，路由只发全局 WebUI 会话 Cookie。
- 路由：`api/routes.py` `/api/auth/passkey/login|register/options|register|passkeys`；`_passkey_registration_forbidden` 依赖 `verify_session` 或 loopback。`/api/auth/status` 暴露 `passkeys_enabled/passkeys_count/password_auth_enabled/passwordless_enabled`。
- 成员链路：`api/members.py` 提供 `resolve_member_id`、`member_session_cookie_lines`、`_store().get_member`；成员登录路由 `/api/auth/login` 发放 `intellect_session` + `intellect_member_session` 双 Cookie，且本地限制 `_member_login_allowed`（loopback，`members.allow_remote_login` 时放行私网）。
- 前端：`api/routes.py` 登录页模板仅 `#login-single` 有 `#passkey-login`，`#login-multi` 只有密码表单；`static/login.js` 的 `refreshPasskeyButton` 只处理单一按钮；`static/panels.js:goPasswordless` 注册后写 `_passwordless:true`（会把全局密码关掉）；`static/user-profile.js` 仅 legacy 模式显示密码块，成员模式无注册入口；`api/user_profile.py` 无 Passkey 字段。
- 结论：需把凭据按 `member_id` 绑定；注册路由按会员会话绑定 `member_id`（成员模式下未登录会员拒绝）；登录凭据带 `member_id` 时复用 `_member_login_allowed` 校验并发放成员会话 Cookie；删除路由按归属校验；登录页 `#login-multi` 增加按钮；成员资料菜单增加注册入口且不触碰 `_passwordless`。

## 2. R6 夹具硬编码盘点

- `fixtures/r6-followup/` 下 `r6f_create_fixtures.py`、`r6f_passkey_cdp.py`、`r6f_memory_cdp.py`、`r6f_tenant_cdp.py` 硬编码 `/Users/simon/workspace/intellect-webui`、`/Users/simon/workspace/intellect-team`、`/Applications/Google Chrome.app/...`、`/tmp/r6f-*`、端口 `9119/9121/9137/9334-9337`。
- 参数化方案：新增 `r6f_common.py`，以 `R6_WEBUI_REPO/R6_TEAM_REPO/R6_TMP_DIR/R6_CHROME/R6_OUT_DIR/R6_BASE_URL/R6_DEBUG_PORT_BASE/R6_PROFILE_DIR/R6_FIXTURE_PATH/R6_MEMBER_PW_PATH/R6_REDIS_URL` 覆盖，默认值由 `__file__` 与 `tempfile` 推导；`r6f_create_fixtures.py` 增加 `--prefix/--fixture/--pw-file/--webui-repo/--team-repo` 并从仓库 `.env` 读取环境（不打印密钥）。

## 3. R6-08 第二网关调研

- 二进制 `intellect-team/target/debug/intellect-gateway`；配置来自 `INTELLECT_HOME/config.yaml` 及其 `.env`；租户 `INTELLECT_TENANT_ID`（32 hex）、`INTELLECT_TENANT_STARTUP_ASSERT=1` 要求 PG `tenants` 表仅 1 行且 id 匹配；API server 由 `API_SERVER_ENABLED/API_SERVER_PORT/API_SERVER_BIND_ADDRESS/API_SERVER_KEY` 控制；`/v1/models` 需要 Bearer token，并以 `X-Intellect-Tenant` 做租户校验，不匹配返回 403 `tenant_mismatch`。
- 现状：本机 8642 网关占用 prod PG（已 1 租户）；Docker 可用（本机镜像 `postgres:16-alpine`）。方案：脚本启动独立 PG 容器 + 新库（端口 55432），拷贝源 config 改 DSN 与 Redis DB 7；先以 `STARTUP_ASSERT=0` 引导迁移删除 seed 默认租户，再以 `STARTUP_ASSERT=1` 启动 8643 第二实例；验证双向 `/v1/models` 与租户头；结束时删容器/临时 home、清 Redis DB7。

## 4. 三后端调研

- `api/config.py`：`_VALID_BACKENDS={"rust","remote","llm-service"}`，环境变量 `INTELLECT_WEBUI_AGENT_BACKEND`，`python` 已退役（`test_agent_backend_config.py` 仍有 3 个 python 旧断言失败，属既有基线，不在本轮范围）。
- `remote`：走网关 8642（`INTELLECT_REMOTE_AGENT_URL` + `API_SERVER_KEY`），主实例 9119 即此模式，本地 Qwen3-30B 可见。
- `rust`：`api/agent_bridge.py` 需要 `intellect-agent-rust` 二进制（`RUST_AGENT_BINARY` 或 PATH）；本机 `which` 为空、team target 下无该二进制。启动后日志出现 `[RustAgentBridge] starting binary=intellect-agent-rust` 并停在 Waiting on model。
- `llm-service`：`api/llm_bridge.py` 需 Python 包 `intellect_llm`（`INTELLECT_LLM_SERVICE_URL/INTELLECT_LLM_API_KEY`）；webui `.venv` 未安装且本机无该包源码，服务线程报 `ModuleNotFoundError: No module named 'intellect_llm'`。
- 结论：三后端均可通过独立 WebUI 实例启动并暴露正确 `agent_backend`；remote 可完成真实对话验收，rust/llm-service 因本机缺二进制/缺 Python SDK 记为 R6 受限但记录真实报错。

## 5. 环境基线

- 主 WebUI（9119）与网关（8642）运行中；隔离实例使用 `R6B_*` 端口 9138/9140-9142/8643，结束后全部停止。
- 外部 CDN（jsdelivr）在无外网 headless 环境会阻塞渲染；CDP 用 `Network.setBlockedURLs(*cdn.jsdelivr.net*)` 快速失败，仅测试夹具措施。
- 隔离实例首次 `/api/onboarding/status` 约 20s（环境探测耗时），夹具等待阈值设为 60s。
