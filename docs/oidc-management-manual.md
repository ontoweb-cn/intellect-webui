# OIDC 管理用户手册

- 模块：Settings → Auth Services → OIDC / 企业单点登录
- 适用：intellect-webui + intellect-team + intellect-auth
- 版本：2026-11-20

## 1. 入口与权限

1. 以 owner 登录 WebUI。
2. 打开 **Settings → Auth Services**，Login Auth 页签顶部可见 **OIDC / 企业单点登录** 分组。
3. 非 owner 访问管理 API 返回 `403`；分组不展示管理操作。

## 2. 添加 OIDC Provider

| 步骤 | 操作 | 预期 |
|------|------|------|
| 1 | 点击 **+ Add OIDC Provider** | 展开表单 |
| 2 | 填写 Provider ID（如 `corp-idp`）与显示名称 | ID 仅创建时可填 |
| 3 | 填写 Issuer（如 `https://ai.wust.edu.cn/auth`） | Discovery URL 可留空，自动推导 |
| 4 | 填写 Client ID / Client Secret | Secret 为密码框；保存后不再回显 |
| 5 | 确认 Scopes 含 `openid`（默认 `openid profile email`） | 不含 openid 时保存失败 |
| 6 | 点击 **测试 Discovery** | 展示 issuer、authorize/token/userinfo/jwks/end_session |
| 7 | 点击 **接入配置单** | 展示可复制的 Application JSON 与 Redirect URI |
| 8 | 点击 **Save** | 创建成功，卡片显示“Not ready/Ready” |

## 3. 启用 / 停用

- 卡片 **Enable**：调用现有 Provider 更新接口，将 `enabled=1`。
- 启用前置：client_id、client_secret、authorize_url、token_url 齐全；否则 `400 incomplete_credentials` / `provider_not_ready`。
- 停用立即从登录页移除入口；不影响其他 Provider。

## 4. 编辑与重新解析

- **Edit**：Secret 留空表示保留原 Secret；修改 issuer/discovery 会重新解析并覆盖端点。
- **重新解析**：仅对 OIDC Provider 有效，用已存 discovery URL 重新拉取端点；失败返回 400，旧配置不变。

## 5. 角色映射（P1）

- 勾选 **启用角色映射**。
- 规则格式：每行 `group:role`，role ∈ `owner/admin/member/guest`。
- 优先级：`owner > admin > member > guest`。
- 默认角色：未命中规则时使用（`member`）。
- 无 groups：`keep` 保留现状；`default` 回落到默认角色。
- **允许映射 owner** 默认关闭；关闭时 owner 规则降级为 admin；最后一个 owner 不会被降级。
- 角色来源与最近同步时间可在成员详情查看；审计动作 `role_sync`。

## 6. 单点登出

- 退出确认弹窗默认勾选 **同时退出统一认证**（仅 OIDC 会话显示）。
- 流程：后端按当前 `member_sessions.platform` 找到 Provider → 构造 `end_session_endpoint?client_id=&post_logout_redirect_uri=&state=` → 先清本地会话 → 跳转 IdP。
- `post_logout_redirect_uri` 固定为 `.../login?signed_out=1`，必须在 intellect-auth 应用 `redirectUris` 中。
- IdP 不可达/构建失败：本地登出仍成功，仅记录 warning。

## 7. DCR（可选，P1）

- 仅当 discovery 暴露 `registration_endpoint` 时可用。
- 前置：组织 `dcrPolicy` 已开启；组织默认 tokenFormat 满足 groups 需求。
- 行为：调用 `/auth/api/oauth/register?organization=<org>`，保存 client_id/secret/registration token。
- 限制：DCR 创建的应用 `scopes=[]`、tokenFormat 继承组织默认；不能通过 DCR 修改 scopes/tokenFields。
- 组织未开启：提示改用“接入配置单”。

## 8. 错误路径

| 场景 | 提示/状态 |
|------|-----------|
| ID 非法/重复 | 400 `invalid_id` / 409 already exists |
| Issuer 与 discovery 不一致 | 400 `issuer_mismatch` |
| 私网 IdP 未勾选 | 400 `url_not_allowed` / `private_address_blocked` |
| Scopes 缺 openid | 400 `missing_openid_scope` |
| 启用缺凭据 | 400 `incomplete_credentials` |
| Discovery 超时 | 400 `timeout` |
| DCR 未开启 | 400 `dynamic client registration is disabled...` |

## 9. 配置要求（intellect-auth）

- Redirect URI 精确登记：`https://<host>/<mount>/api/members/oauth/callback`。
- Scopes 非空时逐项精确匹配。
- 需要 `groups`/`unified_id`：`tokenFormat=JWT` 或 `JWT-Custom`，`tokenFields` 含 `Name/DisplayName/Email/Groups/UnifiedId`。
- `isShared=false`、`tokenSigningMethod=RS256`。
- 单点登出还需登记 `.../login?signed_out=1`。
