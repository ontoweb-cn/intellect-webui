# TC-R6F-01 Passkey 真实登录

- 截图目录：`tests/e2e-tests/results/r6-followup/`
- 前置依赖：隔离 Legacy WebUI 实例（端口 9137，`INTELLECT_HOME=/tmp/r6f-passkey/home`，`state=/tmp/r6f-passkey/state`，配置 `passkey-isolated-config.yaml` 中 `members.enabled=false`，环境 `INTELLECT_WEBUI_PASSKEY=1`）。
- 隔离声明：R3/R5——隔离状态目录 + `/tmp/r6f-passkey`，不触碰主实例设置与凭据；结束后清理。
- 原生弹窗约定：WebAuthn 由 Chrome CDP 虚拟认证器自动响应（`WebAuthn.addVirtualAuthenticator`，ctap2/internal，UV verified），不弹系统对话框。
- R6 现状口径：主实例为成员模式，不提供 Passkey 入口；本用例验证 Legacy 单用户路径，成员模式范围注记见报告。

| 目的 | 验证 Passkey 注册、无密码模式登录页、Passkey 登录及登录后主界面 |
|---|---|
| 优先级 | P1 |
| 夹具/脚本 | `fixtures/r6-followup/r6f_passkey_cdp.py`、`passkey-isolated-config.yaml` |

| # | 操作（真实 Chrome UI / CDP） | 预期结果 | 截图 |
|---|---|---|---|
| 1 | 打开 `http://localhost:9137/`（无密码认证关闭） | 主界面加载，用户菜单可展开，显示「Use passkey」注册按钮 | `TC-R6F-01-01-passkey-before-register.png` |
| 2 | 点击 `#btnGoPasswordless` | 虚拟认证器完成注册；`/api/auth/status` 返回 `passkeys_count>=1`、`auth_enabled=true` | `TC-R6F-01-02-passkey-registered.png` |
| 3 | 跳转 `/login` | 显示 Sign in with a passkey 按钮；密码表单隐藏；副标题为 Sign in with your passkey to continue | `TC-R6F-01-03-passkey-login-page.png` |
| 4 | 点击 `#passkey-login` | 认证器签名校验通过；跳转 `/`；`/api/auth/status` `logged_in=true`、`passwordless_enabled=true`；聊天输入区可见 | `TC-R6F-01-04-passkey-login-home.png` |
