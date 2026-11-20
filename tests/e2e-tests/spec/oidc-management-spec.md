# OIDC 管理 — Spec（缺陷清单与修复方案）

- 日期：2026-11-20
- 状态：已获用户预先授权（“调用九步交付技能开始实施”），按设计方案 v6 执行
- 设计：`docs/plans/2026-11-20-oidc-management-design.md`

## 1. 缺陷与修复

| 编号 | 缺陷 | 修复 | 证据 |
|------|------|------|------|
| F-OIDC-01 | discovery 未真正解析 | 新增 `agent/oauth/oidc_discovery.py`；`members_oauth` authorize/token 使用解析端点 | `tests/agent/test_oidc_discovery.py` 18 passed（含 verify） |
| F-OIDC-02 | claim/pkce 更新不生效 | `_update_oauth_provider` 白名单补齐；新增/更新持久化 | `tests/test_oidc_management.py` |
| F-OIDC-03 | ID Token 未验签 | 新增 `agent/oauth/oidc_verify.py`；`complete_login` 强制验签 | `tests/agent/test_oidc_verify.py` |
| F-OIDC-04 | 无 nonce | `OAuthSession.nonce`、state 存 `oidc_nonce`、authorize 发送、callback 校验 | 代码审查 |
| F-OIDC-05 | 无 OIDC 分组 UI | 新增 `static/oidc-settings.js` + 分组容器 | `node --check` |
| F-OIDC-06 | 无角色映射 | `_apply_oidc_role_mapping` + `sync_role_from_idp` | 单测 |
| F-OIDC-07 | 无单点登出 | `_post_oauth_logout` 返回 `logout_url`；`memberSignOut` 跳转 | 单测/代码审查 |
| F-OIDC-08 | 无 preview/resolve | `_discovery_preview` / `_resolve_provider` / `_dcr_register` | 单测 |

## 2. 取舍

- DCR 作为 P1 可选；v1 默认手工应用配置单。
- 不持久化 id_token；登出使用 `client_id` + 白名单回调。
- `groups` 映射只做全局成员角色，不动 Team/Project 角色。
- 无 schema 变更；复用 `oauth_providers`。

## 3. 验证命令

```bash
cd /workspace/intellect-team
python3 -m pytest tests/agent/test_oidc_discovery.py tests/agent/test_oidc_verify.py -q

cd /workspace/intellect-webui
INTELLECT_AGENT_ROOT=/workspace/intellect-team \
LD_PRELOAD=/usr/lib/aarch64-linux-gnu/libsqlite3.so.0 \
python3 -m pytest tests/test_oidc_management.py -q

node --check static/oidc-settings.js
```

## 4. 受限注记

- 本机无 PG 角色，`MembershipDB` 相关既有用例失败（非本次回归）。
- 无运行中的 WebUI，浏览器级用例未执行。
- 无运行中的 intellect-auth，真实 DCR/登录以 mock discovery 覆盖。
