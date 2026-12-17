# R6 后续功能用户手册（Passkey / 多租户 / 审核技能 / 记忆提示）

本手册面向部署与运维用户，描述本机 WebUI 与网关在 R6 后续项中的可见功能、操作方式与预期结果。

## 1. Passkey 登录（Legacy 单用户部署）

**入口**：登录页 `/login` 与主界面右上角用户菜单。

- **注册通行密钥**：在已登录（或未启用认证的本机回环）状态打开右上角用户菜单 → 点击「去密码 / Use passkey」→ 浏览器弹出通行密钥创建提示 → 使用系统认证器完成注册。成功后部署切换为无密码模式，用户菜单不再显示密码设置区块。
- **使用通行密钥登录**：访问 `/login` → 点击「使用通行密钥登录 / Sign in with a passkey」→ 完成本机认证。成功后跳转会话首页。
- **预期**：无密码模式下登录页不显示密码输入框与 Sign In 按钮，副标题显示“使用通行密钥继续登录”；登录状态接口返回 `auth_enabled=true`、`passkeys_enabled=true`、`passkeys_count>=1`、`passwordless_enabled=true`。
- **错误路径**：未启用特性时 Passkey 路由返回 403；未注册任何凭据时登录页不显示 Passkey 按钮；认证器取消或校验失败时停留在登录页并提示错误。
- **范围说明**：成员认证（多用户）部署不提供 Passkey 注册/登录入口，Passkey 仅用于 Legacy 单用户流程。

## 2. 多租户与多实例会话

**入口**：成员登录后的会话侧栏与网关 API。

- 不同成员/团队登录同一 WebUI 或不同 WebUI 实例（共享状态与 Redis）时，侧栏与 `/api/sessions` 只返回当前成员/团队作用域内的会话。
- 任一实例创建新会话只触发最小刷新事件（无会话正文）；其他实例收到刷新后只重新拉取本人作用域的会话列表，不出现其他租户会话。
- 直接访问其他租户会话读取接口应返回 404 `Session not found`。
- 网关请求携带非本实例租户头 `X-Intellect-Tenant`（或其别名）时返回 403 `tenant_mismatch`，不返回任何租户数据。

## 3. 审核 Worker 与 `sdlc-review` 技能

**入口**：看板 `review` 状态任务；网关 `spawn_review_workers` 自动分发，无需手工启动。

- **正常路径**：任务进入 `review` 后由网关领取并启动审核 worker；worker 预加载 `kanban-worker` 与 `sdlc-review`，按技能流程检查任务、写评论并调用 `kanban_complete`（通过）或 `kanban_block`（驳回）。
- **技能缺失降级**：当运行环境缺少 `sdlc-review`（或任务要求的其他技能）时，网关与 Python 调度器不再传入会导致 CLI 启动失败的 `--skills` 标志，而是记录告警并继续启动 worker。
- **预期**：仓库内置 `skills/software-development/sdlc-review/SKILL.md` 作为技能来源；部署时将其同步到运行用户 `${INTELLECT_HOME}/skills/software-development/sdlc-review/SKILL.md`。

## 4. 记忆状态提示

**入口**：聊天会话顶部、输入框上方的提示条。

- 在外部 Agent 后端（remote/rust/llm-service/binary）模式下发送首轮消息后，页面显示提示条：`Memory is managed by the external agent backend and is not verified by this WebUI.`（中文：`记忆由外部 Agent 后端管理，当前 WebUI 无法校验其状态。`）。
- 提示条在亮色、暗色主题与移动端宽度（390px）下均应可见、不截断、不产生横向溢出。
- **错误路径**：外部后端未返回/未触发 `memory_status` 时不显示空提示条；其他原因（禁用、provider 不可用、范围不一致）按对应文案显示。
