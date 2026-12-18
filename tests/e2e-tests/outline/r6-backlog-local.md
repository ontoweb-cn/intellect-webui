# r6-backlog-local 测试大纲与手册↔代码双向检视（2026-12-17）

配套：调研 `outline/r6-backlog-local-research.md`、手册 `docs/r6-backlog-local-manual.md`、用例 `cases/r6-backlog-local/TC-R6B-*.md`、夹具 `fixtures/r6-backlog-local/` 与参数化后的 `fixtures/r6-followup/`、证据 `results/r6-backlog-local/`、报告 `reports/REPORT-r6-backlog-local-2026-12-17.md`。

## 1. 手册↔代码双向检视差异清单

| # | 手册口径（修订前/待补） | 代码依据 | 处理 |
|---|---|---|---|
| D1 | 成员模式无 Passkey 注册入口，成员无法注册通行密钥 | `static/user-profile.js` 仅 `profile.mode==='legacy'` 显示密码/Passkey；`api/user_profile.py` 无 Passkey 字段 | 新增 `passkey_enabled/passkeys_count`，成员资料菜单新增 `#userProfilePasskeyBlock`/`#btnRegisterPasskey`，`panels.js` 抽出 `createPasskeyCredential` 与 `registerMemberPasskey`（不写 `_passwordless`） |
| D2 | 成员登录页没有 Passkey 登录按钮 | `api/routes.py` 登录模板 `#login-multi` 仅密码表单；`static/login.js` 仅绑定 `#passkey-login` | 模板新增 `#passkey-login-multi`，`login.js` 共用一个登录处理并随 `passkeys_enabled` 显示 |
| D3 | 注册凭据不绑定成员，登录只发全局 Cookie，无法识别成员身份 | `api/passkeys.py:registration_options/finish_registration/finish_login`；`api/routes.py` passkey 路由只调用 `webui_auth_cookie_lines` | `passkeys.py` 支持 `member_id` 绑定、按成员过滤与返回 `member_id`；路由注册按 `resolve_member_id` 绑定（成员模式无会员 403）、登录校验 `_member_login_allowed` 与成员启用状态并追加 `member_session_cookie_lines`；删除按归属校验 |
| D4 | 手册口径需补错误路径（未登录会员注册 403、成员停用 403、跨成员删除 404） | 上述路由分支 | 手册 §1.1-1.3 已补齐，用例 TC-R6B-01 覆盖 |
| D5 | R6 夹具硬编码本机绝对路径/端口/临时目录，换机不可用 | `fixtures/r6-followup/*.py` 顶部常量 | 新增 `r6f_common.py` + env/CLI 参数化（见手册 §2） |
| D6 | R6-08 仅共享单网关，未验证并行第二租户网关实例 | `intellect-gateway/src/config.rs` 租户断言 + `api_server` 租户头校验 | 新增 `r6b_second_gateway.py`，独立 PG 容器 + 新租户 + 独立 Redis DB + 端口 8643，双向 403/200 验证 |
| D7 | 三后端本地可运行性未确认 | `api/config.py` 仅 rust/remote/llm-service；`agent_bridge.py` 需 `intellect-agent-rust`；`llm_bridge.py` 需 `intellect_llm` | 新增 `r6b_backend_smoke.py`：remote 真实对话 PASS；rust/llm-service 启动后暴露真实缺依赖报错，记 R6 受限 |

## 2. 用例矩阵（五轴：正常/边界/错误/跨模块/直达入口）

| 用例 | 主题 | 优先级 | 覆盖轴 | 结果 |
|---|---|---|---|---|
| TC-R6B-01 | 成员模式 Passkey 注册 + 登录（真实 Chrome） | P0 | 正常/错误/跨模块/直达 | PASS |
| TC-R6B-02 | R6-08 第二隔离网关实例租户边界 | P0 | 正常/错误/跨服务 | PASS |
| TC-R6B-03 | 本地三后端冒烟（remote/rust/llm-service） | P0 | 正常/受限 | PASS（remote PASS；rust/llm 受限注记 R6-09/R6-10） |
| TC-R6B-04 | R6 夹具参数化与无硬编码校验 | P1 | 正常/边界 | PASS |

## 3. 环境与隔离声明

- 隔离声明（R3/R5）：e2e 数据统一 `e2e-r6b-` 前缀，运行后删除成员/团队与临时目录 `/tmp/r6b-run`；不改主 WebUI `STATE_DIR`、主网关 8642 配置。
- 原生弹窗：本模块无系统 `alert/confirm/file` 对话框；Passkey 使用 CDP Virtual Authenticator，无用户接管。
- R6 现状口径：外部 CDN 在无外网 headless 下阻塞，夹具通过 `Network.setBlockedURLs` 快速失败；隔离实例首次 `/api/onboarding/status` 约 20s，等待阈值 60s；rust/llm-service 缺本机依赖记受限。
