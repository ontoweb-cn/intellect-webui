# OIDC 管理 — 步骤 1 调研笔记

- 日期：2026-11-20
- 模块：OIDC 管理（intellect-auth IdP + intellect-team RP 内核 + intellect-webui 设置 UI）
- 设计基线：`docs/plans/2026-11-20-oidc-management-design.md`（v6）
- 任务清单：`docs/plans/2026-11-20-oidc-management-tasks.md`

## 1. 运行时与仓库

| 项 | 结果 |
|----|------|
| `intellect-team` | `/workspace/intellect-team`，Python 3.12.14 |
| `intellect-webui` | `/workspace/intellect-webui`，Python 3.12.14 |
| `intellect-auth` | `/workspace/intellect-auth`，Casdoor fork（Go 1.25） |
| WebUI 运行库 | 本机未启动（9119 无监听），E2E 以单测/API 单测替代 |
| PG | 本机 `localhost:5432` 无 `intellect` 角色，DB 相关用例受限 |
| WebUI sqlite | 需 `LD_PRELOAD=/usr/lib/aarch64-linux-gnu/libsqlite3.so.0` 规避 Trae 自带旧 libsqlite |

## 2. 代码路径

### intellect-auth（IdP）

- Discovery：`object/wellknown_oidc_discovery.go`（issuer 带 `baseUrlPath=/auth`）
- DCR：`controllers/oauth_dcr.go`、`object/oauth_dcr.go`
- Token/claims：`object/token_jwt.go`（`sub=user.Name`、`aud=client_id`、RS256）
- 登出：`controllers/account.go`（`post_logout_redirect_uri` 须在 `redirectUris`）
- Application：`object/application.go`（scopes、tokenFormat、tokenFields、redirectUris）

### intellect-team（RP 内核）

- `agent/members_oauth.py`：discovery/authorize/token/claims/state
- `agent/oauth/login_flow.py`：登录编排
- `agent/oauth/provider_resolution.py`：DB → members 字典
- `agent/membership.py`：成员角色与审计
- 新增：`agent/oauth/oidc_discovery.py`、`agent/oauth/oidc_verify.py`

### intellect-webui（设置 UI）

- `api/oauth_providers.py`：Provider CRUD、preview/resolve/DCR
- `api/members.py`：OAuth authorize/callback、角色映射、登出
- `static/oidc-settings.js`：OIDC 分组 UI
- `static/oauth-providers.js` / `panels.js` / `member-auth.js`

## 3. 基线执行

```bash
# team
python3 -m pytest tests/agent/test_members_oauth.py tests/agent/test_oauth_login_flow.py tests/agent/test_oauth_engine.py -q
# 24 failed (PG role missing), 46 passed

# webui（需 sqlite preload）
LD_PRELOAD=/usr/lib/aarch64-linux-gnu/libsqlite3.so.0 python3 -m pytest tests/test_loopback_sensitive_api.py -q
# 11 passed, 9 skipped
```

## 4. 已知缺陷（基线）

| 编号 | 现象 | 根因 |
|------|------|------|
| F-OIDC-01 | 通用 OIDC IdP 无法登录 | discovery 从未真正解析，仅硬编码 Google/Microsoft |
| F-OIDC-02 | `claim_*`/`pkce` 更新不生效 | 更新白名单缺失 |
| F-OIDC-03 | ID Token 未验签 | `extract_claims` 直接解 payload |
| F-OIDC-04 | 无 nonce | state 仅存 PKCE verifier |
| F-OIDC-05 | 无 OIDC 分组 UI | 仅通用 Provider 列表 |
| F-OIDC-06 | 无角色映射 | `groups` 仅透传 |
| F-OIDC-07 | 无单点登出 | 仅清本地 cookie |
| F-OIDC-08 | 无 discovery 预览/重解析 | 无 API |

## 5. 环境受限注记

- R6-1：本机无 PG 角色，`MembershipDB` 相关用例失败，非本次代码回归。
- R6-2：WebUI 未启动，浏览器级 UI 用例未执行；以 `node --check` + 单测覆盖。
- R6-3：`intellect-auth` 真实实例未启动，DCR/真实登录以 mock discovery 单测覆盖。
