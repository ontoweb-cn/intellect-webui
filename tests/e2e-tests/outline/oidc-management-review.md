# OIDC 管理 — 手册↔代码双向检视

- 日期：2026-11-20
- 手册：[docs/oidc-management-manual.md](../../../docs/oidc-management-manual.md)

## 手册 → 代码

| 手册条款 | 代码依据 | 结论 |
|----------|----------|------|
| owner 才能管理 | `api/oauth_providers._require_admin`；`api/routes.py` POST/PUT/DELETE 分派 | 一致 |
| 添加/编辑 Provider | `_add_oauth_provider` / `_update_oauth_provider` | 一致 |
| 测试 Discovery | `_discovery_preview` + `agent/oauth/oidc_discovery.resolve_discovery` | 一致 |
| 接入配置单 | `static/oidc-settings.js#toggleOIDCConfigSheet` | 一致 |
| 重新解析 | `_resolve_provider` | 一致 |
| Enable 前置 | `_update_oauth_provider` 的 `incomplete_credentials` / `provider_not_ready` | 一致 |
| 角色映射 | `api/members._apply_oidc_role_mapping` + `MembershipStore.sync_role_from_idp` | 一致 |
| 单点登出 | `api/members._post_oauth_logout` + `static/member-auth.js#memberSignOut` | 一致 |
| DCR | `api/oauth_providers._dcr_register` | 一致 |
| Secret 不回显 | `_provider_to_public_dict` 仅 `has_client_secret` / `client_id` 脱敏 | 一致 |

## 代码 → 手册

| 用户可见行为 | 手册条目 |
|--------------|----------|
| OIDC 行从通用 Provider 列表移入分组 | §1 |
| 保存后状态 Ready/Not ready | §2、§4 |
| 角色映射规则行 | §5 |
| 登出默认勾选 | §6 |
| DCR 限制提示 | §7 |
| 错误码 | §8 |

## 差异与修正

- 手册初稿曾写“Role mapping P1 未实现”；实现后已改为“已实现（P1）”。
- 手册补充了 `post_logout_redirect_uri` 必须登记到 `redirectUris`。
- 手册补充了 DCR `scopes=[]` 与 tokenFormat 继承组织的限制。
