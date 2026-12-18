# 报告：r6-backlog-local（2026-12-17）

配套：调研 `tests/e2e-tests/outline/r6-backlog-local-research.md`、手册 `docs/r6-backlog-local-manual.md`、大纲 `tests/e2e-tests/outline/r6-backlog-local.md`、用例 `tests/e2e-tests/cases/r6-backlog-local/`、Spec `tests/e2e-tests/spec/r6-backlog-local-spec.md`、证据 `tests/e2e-tests/results/r6-backlog-local/`。

## 1. 结论摘要

| 能力缺口/缺陷 | 修复 | 用户级验收证据 |
|---|---|---|
| F-R6B-01 成员模式无 Passkey 注册/登录 | 凭据按 `member_id` 绑定；成员菜单注册入口；成员登录页 Passkey 按钮；登录发双 Cookie + 成员本地限制；删除归属校验 | 真实 Chrome + Virtual Authenticator 注册/登录 PASS，`r6b-member-passkey-evidence.json`，4 张截图；单测 18 passed |
| F-R6B-02 R6 夹具硬编码 | `r6f_common.py` + `R6_*`/CLI 参数化 | py_compile/--help/默认路径/无硬编码 grep 均通过；参数化创建 `e2e-r6b` 夹具成功 |
| F-R6B-03 R6-08 未验证第二网关实例 | 隔离 PG 容器 + 新租户/Redis DB 启动 8643 第二实例，双向租户头校验 | 第二实例自身租户 200、错租户 403 `tenant_mismatch`；主实例反向 403，`r6b-second-gateway-evidence.json` |
| F-R6B-04 三后端本地验证缺口 | 三后端隔离 WebUI + 真实浏览器消息冒烟 | remote 回复 `ok`（PASS）；rust 缺二进制、llm-service 缺 `intellect_llm` 均暴露真实报错并记受限 |

## 2. 用例执行结果

| 组 | 用例数 | PASS | 受限注记 | 说明 |
|---|---|---|---|---|
| TC-R6B-01 成员 Passkey | 5 步 | 5 | 0 | 注册→绑定→清 Cookie→Passkey 登录回原成员 |
| TC-R6B-02 第二网关 | 5 步 | 5 | 0 | 独立容器/库/租户/端口，清理完成 |
| TC-R6B-03 三后端 | 3 | 1 PASS + 2 受限预期 | 2（R6B-02/R6B-03） | remote 真实验收；rust/llm-service 记受限 |
| TC-R6B-04 夹具参数化 | 5 步 | 5 | 0 | 无硬编码路径检查通过 |

## 3. 交付物清单

- 产品源码（webui）：
  - `api/passkeys.py`（成员绑定、按成员过滤凭据、登录返回 `member_id`）
  - `api/routes.py`（成员 Passkey 注册/登录/删除鉴权与双 Cookie、`#passkey-login-multi` 登录页）
  - `api/user_profile.py`（`passkey_enabled/passkeys_count`）
  - `static/index.html`、`static/user-profile.js`、`static/panels.js`、`static/login.js`、`static/i18n.js`
  - `tests/test_passkey_auth.py`（新增成员绑定与接线测试）
- 测试资产（webui）：
  - `tests/e2e-tests/fixtures/r6-followup/r6f_common.py` + 四脚本参数化
  - `tests/e2e-tests/fixtures/r6-backlog-local/{r6b_env.py,r6b_member_passkey_cdp.py,r6b_second_gateway.py,r6b_backend_smoke.py}`
  - 证据：`results/r6-backlog-local/`（3 个 JSON + 7 张真实截图）
  - 文档：`docs/r6-backlog-local-manual.md`、本报告、outline/cases/spec 上述文件
- 数据清理：`e2e-r6b-*` 成员/团队/成员会话/团队关系已删除；`/tmp/r6b-run` 已删除；第二网关 Docker 容器已删除并清空 Redis DB7；主 WebUI state 与主网关配置未改动。
- 真实运行库部署：主 WebUI 9119 已按 `dev-loop/start-webui.sh` 重启（健康 200，`agent_backend=remote`），served 页面/`static/panels.js`/`static/index.html` 反查新串（`passkey-login-multi`、`registerMemberPasskey`、`btnRegisterPasskey`）均命中；主 `STATE_DIR` 无新增 passkeys 文件。

## 4. 受限注记（R6）

- **R6B-01 无外网 CDN 阻塞**：headless Chrome 在隔离实例首次加载时，jsdelivr 资源挂起导致 DOM 解析停滞；夹具通过 `Network.setBlockedURLs("*cdn.jsdelivr.net*")` 快速失败后完成真实登录与交互。属测试环境网络限制，不改变产品代码。
- **R6B-02 rust 后端缺二进制**：本机 `which intellect-agent-rust` 为空、team target 下无该二进制；隔离实例 `/health.agent_backend=rust` 正常，真实发消息后服务端日志仅 `[RustAgentBridge] starting binary=intellect-agent-rust`，界面停在 Waiting on model，14s 内无回复。失败现场截图 `TC-R6B-03-2-backend-rust.png`。
- **R6B-03 llm-service 后端缺 Python SDK**：webui `.venv` 未安装 `intellect_llm` 且本机无包源码；隔离实例启动与 `/health.agent_backend=llm-service` 正常，真实发消息服务线程抛 `ModuleNotFoundError: No module named 'intellect_llm'`，界面停在 Waiting on model。失败现场截图 `TC-R6B-03-3-backend-llm-service.png`。
- **R6B-04 隔离实例首启延迟**：新 state 的隔离 WebUI 首次 `GET /api/onboarding/status` 约 20.7s（环境探测）；夹具等待阈值调至 60s，不视为缺陷。
- **R6B-05 既有基线失败**：`tests/test_agent_backend_config.py` 3 例仍断言已退役的 `python` 后端（14 passed / 3 failed）；`tests/test_user_profile.py` 2 例因共享测试服务为 multi_user 模式失败；均非本轮改动引入，未在批准范围内修改。
- **R6B-06 python 后端**：WebUI 有效后端仅 rust/remote/llm-service，`python` 已退役；本轮按三有效后端冒烟，未覆盖 python。

## 5. 遗留建议（不阻塞）

1. 在具备 `intellect-agent-rust` 二进制与 `intellect_llm` SDK 的环境补跑 rust/llm-service 真实对话验收，并将 R6B-02/R6B-03 升级为全 PASS。
2. 后续可在成员资料菜单增加已注册 Passkey 列表与解绑按钮（当前删除走 `POST /api/auth/passkeys`，前端仅注册入口）。
3. 清理 `test_agent_backend_config.py` 中已退役的 python 旧断言，避免基线噪声。

## 6. 九步闭环声明

调研→手册→双向检视→大纲/用例/夹具→执行→Spec→修复→构建/单测/隔离部署与健康验证→回归→终检/报告/归档/记忆 均已执行；未提交代码，改动保留工作区待用户指示提交推送。
