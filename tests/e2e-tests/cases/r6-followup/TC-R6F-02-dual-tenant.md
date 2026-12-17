# TC-R6F-02 双租户/双实例隔离与网关租户头

- 截图目录：`tests/e2e-tests/results/r6-followup/`
- 前置依赖：主 WebUI（9119）与第二 WebUI（9121）共享同一 state/PG/Redis；夹具成员 `e2e-r6f-alpha`（团队 `e2e-r6f-team-alpha`）与 `e2e-r6f-beta`（团队 `e2e-r6f-team-beta`）。
- 隔离声明：R3/R5——成员/团队/会话均带 `e2e-r6f-*` 前缀，结束时删除成员、团队、会话。
- 原生弹窗约定：无；两个独立 Chrome profile/调试端口模拟两个浏览器，真实成员登录。
- R6 现状口径：仅验证共享单网关（gw 实例租户 `000…0`）跨租户头拒绝与双 WebUI 实例；未启动第二网关实例。

| 目的 | 验证双成员/双团队会话隔离、Redis 跨实例唤醒不泄露数据、网关租户头拒绝 |
|---|---|
| 优先级 | P1 |
| 夹具/脚本 | `fixtures/r6-followup/r6f_create_fixtures.py`、`r6f_tenant_cdp.py` |

| # | 操作（真实 Chrome UI / 只读诊断） | 预期结果 | 截图/证据 |
|---|---|---|---|
| 1 | alpha 登录 9119，beta 登录 9121（本地成员密码） | 均进入主界面，会话列表仅本人作用域 | — |
| 2 | beta 经 UI 新建会话并发送消息；alpha 同样新建会话发送消息 | alpha 列表含 `90e07f1f1eb5`（team alpha）；beta 列表仅含 `0f93c80f7690`（team beta） | `TC-R6F-02-01/02-*.png` |
| 3 | 只读观察 beta 页面 Resource Timing 中 `/api/sessions` 次数 | alpha 新建会话后 beta `/api/sessions` 拉取 6→7（收到跨实例唤醒），列表仍无 alpha 会话 | `r6f-tenant-evidence.json` |
| 4 | beta 页内请求 `/api/session?session_id=90e07f1f1eb5&messages=0`；alpha 反向请求 beta 会话 | 均为 404 `Session not found` | 同上 |
| 5 | 以服务令牌请求 `GET /v1/models`：无租户头 / `X-Intellect-Tenant: aaaa0123456789abcdef0123456789ab` | 无头 200；不匹配头 403 `tenant_mismatch` | `r6f-gateway-tenant-mismatch.json` |
