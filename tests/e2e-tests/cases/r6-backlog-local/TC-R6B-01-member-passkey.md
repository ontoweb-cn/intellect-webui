# TC-R6B-01 成员模式 Passkey 注册与登录

- 截图目录：`tests/e2e-tests/results/r6-backlog-local/`
- 前置依赖：隔离成员模式 WebUI（`INTELLECT_HOME` 拷贝配置回调改为本端口，`INTELLECT_WEBUI_PASSKEY=1`，独立 `STATE_DIR`），e2e 成员夹具 `e2e-r6b-alpha`，Chrome CDP Virtual Authenticator（ctap2/internal/residentKey/UV）。
- 隔离声明：R3/R5，使用独立 state/home/端口 9138、e2e 前缀成员；用例结束后删除 state/home 与 e2e 成员团队。
- 原生弹窗约定：无系统弹窗；WebAuthn 由虚拟认证器自动确认，无用户接管。
- R6 现状口径：headless 无外网，CDP 屏蔽 `*cdn.jsdelivr.net*` 防止渲染阻塞；首次 `/api/onboarding/status` 约 20s，等待阈值 60s。

| 项 | 内容 |
|---|---|
| 目的 | 成员可注册绑定自身的 Passkey，并可在成员登录页用该 Passkey 登录回原成员 |
| 前置条件 | 服务已启动，`/api/auth/status` 初始 `passkeys_count=0` |
| 测试数据 | 夹具脚本 `r6f_create_fixtures.py --prefix e2e-r6b`；驱动 `r6b_member_passkey_cdp.py` |
| 优先级 | P0 |
| 关联手册章节 | `docs/r6-backlog-local-manual.md` §1.1-1.3 |

| # | 操作（UI） | 预期结果 | 截图文件名 |
|---|---|---|---|
| 1 | 打开 `/login?local=1`，在本地成员表单输入 e2e 成员与密码并提交 | 跳转主页，用户菜单显示 | - |
| 2 | 点击头像打开账号菜单，检查 Passkey 区块与密码区块 | Passkey 区块可见、注册按钮可见；成员模式密码区块隐藏 | `TC-R6B-01-01-member-passkey-entry.png` |
| 3 | 点击「Register passkey」，虚拟认证器自动确认 | `/api/auth/status.passkeys_count>=1`，`/api/user/profile.passkeys_count=1`；`passkeys.json` 仅一条且 `member_id` 为当前成员 | `TC-R6B-01-02-member-passkey-registered.png` |
| 4 | 清 Cookie 后打开 `/login?local=1` | 成员登录页显示，密码表单可见，`#passkey-login-multi` 可见 | `TC-R6B-01-03-member-passkey-login-page.png` |
| 5 | 点击 `#passkey-login-multi`，虚拟认证器自动确认 | 跳转主页，`/api/auth/status.logged_in=true`，`/api/members/status.actor_member_id` 等于原成员 id | `TC-R6B-01-04-member-passkey-login-home.png` |

证据：`results/r6-backlog-local/r6b-member-passkey-evidence.json`（`RESULT: PASS`）。
