# TC-OIDC 用例集（01–12）

> 截图目录：`tests/e2e-tests/results/oidc-management/`
> 本轮环境：无运行中 WebUI / 无 PG；用例 01–06、09、11、12 以代码级/单测口径执行，07/08/10 以单测执行。

## TC-OIDC-01 添加 OIDC Provider（合法 discovery）

- 目的：验证 discovery 解析、端点和 Secret 落库。
- 前置：owner 登录；mock IdP 暴露 discovery。
- 数据：issuer `https://idp.example.com/auth`，client_id `ia-intellect-webui`，secret `s3cr3t`。
- 步骤：
  1. Settings → Auth Services → 点击 **+ Add OIDC Provider**。
  2. 填写 ID/Name/Issuer/Client ID/Secret，Scopes `openid profile email`。
  3. 点击 **测试 Discovery**。
  4. 点击 **Save**。
- 预期：预览返回 authorize/token/jwks；保存成功；GET 不回显 secret。
- 证据：`TC-OIDC-01-preview.png`、`TC-OIDC-01-saved.png`。

## TC-OIDC-02 缺 openid scope

- 步骤：Scopes 仅 `profile`，保存。
- 预期：400 `missing_openid_scope`，无落库。

## TC-OIDC-03 issuer 不一致

- 步骤：issuer 填 `https://other/auth`，discovery 填 mock URL，保存。
- 预期：400 `issuer_mismatch`，旧配置不变。

## TC-OIDC-04 私网 IdP

- 步骤：issuer `https://10.0.0.1/auth` 未勾选“允许私网 IdP”，保存。
- 预期：400 `url_not_allowed` / `private_address_blocked`；勾选后按可达性返回成功/网络错误。

## TC-OIDC-05 Enable 缺凭据

- 步骤：创建时 `enabled=false` 且不填 secret；之后点击 Enable。
- 预期：400 `incomplete_credentials`。

## TC-OIDC-06 重新解析

- 步骤：Provider 卡片点击“重新解析”。
- 预期：成功时端点/JSON `verified_at` 更新；失败时 400，旧端点不变。

## TC-OIDC-07 ID Token 验签

- 单测：`tests/agent/test_oidc_verify.py`。
- 覆盖：正确 RS256、错误签名、`aud`、`exp`、`nonce`、`kid` 不存在。
- 预期：仅正确 token 通过；其余抛对应 `OIDCVerifyError`。

## TC-OIDC-08 角色映射

- 单测：`tests/test_oidc_management.py`。
- 覆盖：优先级、`allow_owner=false` 降级、缺失 groups `keep`。
- 预期：命中最高权限；owner 规则降级 admin；缺失 groups 不写库。

## TC-OIDC-09 单点登出

- 步骤：OIDC 会话退出，勾选“同时退出统一认证”。
- 预期：返回 `logout_url`，含 `client_id`、`post_logout_redirect_uri`、`state`；本地会话已清。
- 边界：无 `end_session_endpoint` 时仅本地登出。

## TC-OIDC-10 DCR

- 步骤：组织未开启 DCR 时点击“自动注册”；开启后 mock 200。
- 预期：未开启返回可读 400；成功后保存 client_id/secret，registration token 不返回前端。
- 证据：`TC-OIDC-10-dcr-error.png`。

## TC-OIDC-11 通用列表不重复

- 步骤：创建 OIDC Provider 后查看 Login Auth 通用列表。
- 预期：OIDC 行只在 OIDC 分组出现，通用列表不重复。

## TC-OIDC-12 非 owner

- 步骤：普通成员调用 `/api/oauth/providers/discovery-preview`。
- 预期：403。

## 回归修订

> 2026-11-20：初始版本；UI 用例因无运行环境标记 R6 受限。
