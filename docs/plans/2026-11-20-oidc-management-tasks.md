# OIDC 管理功能 — 实施任务清单（多 Provider，复用现有 API）

对应设计：[2026-11-20-oidc-management-design.md](./2026-11-20-oidc-management-design.md)  
状态：已定稿，按任务执行  
职责：`intellect-team` 为主体（OIDC 认证内核），`intellect-webui` 为其设置 UI  
执行顺序：T0 → T1（team 认证内核）→ T2（webui 配置 API）→ T3（webui 设置 UI）→ T4（集成）→ T5（文档）

---

## T0 前置确认（已按建议定稿）

- [x] 产品确认：多 OIDC Provider、每 Provider 独立 Enable、上限 20
- [x] 产品确认：不新增全局 OIDC 开关，"全部停用"仅前端批量操作
- [x] 架构确认：复用 `oauth_providers`，无 schema 变更
- [x] 安全确认：默认禁私网/明文；`allow_private_network` 显式放开；支持自定义 CA
- [x] 安全确认：v1 强制校验 id_token（RS256 + JWKS + iss/aud/exp/nonce）
- [x] 产品/安全确认：`groups`→全局成员角色映射（P1，默认 member，owner 需白名单）
- [x] 产品确认：单点登出纳入本期（默认勾选，可关闭）
- [x] 产品/安全确认：DCR 为 P1 可选，v1 默认手工配置单
- [x] 运维确认：`intellect-auth` 应用由 IdP 管理员创建，WebUI 只展示配置单
- [x] 发布确认：`intellect-team`（主体）先行；`intellect-webui` 设置 UI 随后并对 discovery 能力做探测提示

**完成标准**：10 项均已确认，作为实施基线。

---

## T1 intellect-team：OIDC 认证内核（主体）

### T1.1 新增 `agent/oauth/oidc_discovery.py`

- [ ] `discovery_url_from_issuer(issuer)`：去尾斜杠 + `/.well-known/openid-configuration`
- [ ] `is_url_allowed(url, *, allow_private_network)`：
  - 仅 `https`；`http` 仅 loopback
  - 拒绝 10/8、172.16/12、192.168/16、169.254/16、fc00::/7
  - 返回 `(ok, reason)`
- [ ] `resolve_discovery(url, *, allow_private_network=False, timeout=5.0)`：
  - 禁止重定向、响应上限 256KB
  - 校验 `issuer`、`authorization_endpoint`、`token_endpoint`
  - 返回 `{issuer, authorization_endpoint, token_endpoint, userinfo_endpoint, jwks_uri}`
  - 失败抛 `OIDCDiscoveryError(code, detail)`
- [ ] 进程内缓存 300s

### T1.2 新增 `agent/oauth/oidc_verify.py`

- [ ] `fetch_jwks(jwks_uri, *, verify_tls=True, ca_bundle="")`：TTL 缓存；`kid` 未命中强制刷新一次
- [ ] `verify_id_token(id_token, *, issuer, audience, jwks, nonce)`：
  - 仅接受 RS256/RS512（以 discovery `id_token_signing_alg_values_supported` 为准）
  - 校验 `iss`、`aud`、`exp`、`iat`、`nonce`
  - 返回 claims；失败抛 `OIDCVerifyError(code, detail)`
- [ ] 使用 `cryptography` 实现，不新增 PyJWT 依赖

### T1.3 修改 `agent/members_oauth.py`

- [ ] `provider_oauth_login_ready()` L404：`oidc_discovery` 要求 client_id + secret + 端点或 discovery URL
- [ ] `build_authorization_url()` L423：移除 Google/Microsoft 硬编码；端点缺失时调用 `resolve_discovery`；透传 `nonce`
- [ ] `exchange_code_for_tokens()` L472：端点缺失时调用 `resolve_discovery`；支持 `client_secret_basic` / `client_secret_post`
- [ ] `extract_claims()` L723：按 `claim_sub/email/name` + `tenant_config.claim_username/groups` 取值
- [ ] 校验 `userinfo.sub == id_token.sub`
- [ ] 新增 `build_end_session_url(client_id, post_logout_redirect_uri, state)`：使用 discovery 的 `end_session_endpoint`，不存 id_token

### T1.4 修改 `agent/oauth/__init__.py` / `login_flow.py`

- [ ] `OAuthSession` 增加 `nonce`
- [ ] `start_login_session()` 生成并保存 `nonce`
- [ ] `complete_login()` 调用 `verify_id_token`，失败即拒绝

### T1.5 新增角色映射 `MembershipStore.sync_role_from_idp`

- [ ] 解析 `groups`（数组/逗号分隔/单值），去空去重
- [ ] 规则优先级：`owner > admin > member > guest`
- [ ] `default_role` / `on_missing_groups`（`keep`/`default`）
- [ ] 护栏：`allow_owner=false` 时 owner 降级 admin；最后一个 owner 不允许降级
- [ ] 仅在角色变化时写库；写 `member_admin_audit_log`（`action=role_sync`，无 token）
- [ ] 新成员首登：先按现有流程创建（默认 member），再映射

### T1.6 测试

新增：`tests/agent/oauth/test_oidc_discovery.py`

- [ ] 合法 HTTPS 解析成功
- [ ] `http://` 非 loopback 拒绝
- [ ] 私网 IP 默认拒绝 / 开关放开
- [ ] 超时、非 200、缺字段、issuer 不一致 → 对应 code
- [ ] 缓存命中不重复请求

新增：`tests/agent/oauth/test_oidc_verify.py`

- [ ] 正确 RS256 签名通过
- [ ] 错误签名、错误 `iss`、错误 `aud`、过期、`nonce` 不符 → 拒绝
- [ ] JWKS `kid` 轮换后刷新并验签成功
- [ ] `userinfo.sub != id_token.sub` 拒绝

新增：`tests/agent/test_role_sync.py`

- [ ] 规则优先级、未知组、空数组、缺失 claim、`keep/default`
- [ ] `allow_owner=false` 时 owner→admin
- [ ] 最后一个 owner 不被降级
- [ ] 审计字段完整且无 token
- [ ] 角色未变化时不写库

**验证**

```bash
cd /workspace/intellect-team
python -m pytest tests/agent/oauth/test_oidc_discovery.py tests/agent/oauth/test_oidc_verify.py tests/agent/test_role_sync.py -q
python -m pytest tests/agent/oauth -q
```

**完成标准**：新增测试全绿；现有 OAuth 测试无回归。

---

## T2 intellect-webui：配置 API 适配

### T2.1 `api/oauth_providers.py`

- [ ] `_update_oauth_provider()` L313 白名单增加 `claim_sub`、`claim_email`、`claim_name`、`pkce`、`device_code_url`、`revoke_url`
- [ ] `_add_oauth_provider()` L250 支持 `claim_*`、`pkce`
- [ ] 新增 `_validate_oidc_config(body, existing_row)`：
  - id 格式、唯一、非内置冲突（仅创建）
  - issuer / discovery_url 至少一个
  - URL 策略（D7），含 `verify_tls` / `ca_bundle`
  - discovery 解析成功且含 authorization/token/jwks
  - issuer 字符串完全一致；`S256` 存在
  - scopes 含 `openid`
  - enabled 时 client_id + secret（或已有 secret）
  - `tenant_config.role_mapping` 结构校验：角色枚举、组名非空、`allow_owner` 布尔
  - 返回 `(updates, error_code)`
- [ ] 新增 `_discovery_preview(handler, parsed, body)`：`POST /api/oauth/providers/discovery-preview`
- [ ] 新增 `_resolve_provider(handler, parsed, provider_id)`：`POST /api/oauth/providers/{id}/resolve`
- [ ] 新增 `_dcr_register(handler, parsed, body)`：`POST /api/oauth/providers/dcr-register`（P1）
- [ ] `handle_post()`：优先匹配 `discovery-preview`、`{id}/resolve`、`dcr-register`，再走通用创建
- [ ] `_provider_to_public_dict()` L127：补充 `issuer`、`allow_private_network`、`verify_tls`、`client_source`、`verified_at`、`endpoints`、`capabilities`
- [ ] 审计日志：字段名，不含 secret

### T2.2 `api/routes.py`

- [ ] 确认 POST 分派（L7346 附近）已调用 `oauth_providers.handle_post()`；若长路径被通用分支截获，调整匹配顺序

### T2.3 单点登出接口 `api/members.py`

- [ ] `_post_oauth_logout()` 扩展：读取当前 `member_sessions.platform`，定位 OIDC Provider
- [ ] 有 `end_session_endpoint` 时返回 `{ok: true, logout_url: "..."}`；无则只清会话
- [ ] 参数：`client_id`、`post_logout_redirect_uri`（服务端固定白名单）、`state`（随机，写 cookie）
- [ ] 先构建 URL，再清会话与 cookie；任何失败都保证本地登出成功
- [ ] 非 OIDC 会话不返回 `logout_url`

### T2.4 测试

新增：`tests/test_oauth_providers_claims.py`

- [ ] PUT `claim_sub/email/name`、`pkce`、`tenant_config.issuer/allow_private_network/verify_tls/token_endpoint_auth_method` 生效
- [ ] `client_secret` 留空保留原值

新增：`tests/test_oidc_dcr_api.py`

- [ ] DCR 未开启（应用返回 `invalid_client_metadata`）→ 400 可读错误
- [ ] 成功注册：client_id/secret 落库加密；registration token 不返回前端
- [ ] 非 owner 403

新增：`tests/test_oidc_logout_api.py`

- [ ] OIDC 会话：返回 `logout_url`，含 `client_id`/`post_logout_redirect_uri`/`state`
- [ ] 无 `end_session_endpoint`：仅清会话
- [ ] 非 OIDC 会话：不返回 `logout_url`
- [ ] IdP URL 不可用/构建失败：本地会话仍被清理

新增：`tests/test_oidc_role_mapping_api.py`

- [ ] `role_mapping` 非法角色/空组名 → 400
- [ ] 合法配置可读写；`allow_owner=false` 持久化正确

新增：`tests/test_oidc_discovery_api.py`

- [ ] preview：未登录 401、member 403、owner 200
- [ ] preview：合法 URL 返回 authorize/token/userinfo/jwks 端点；非法/私网/超时返回 400 + error_code
- [ ] resolve：非 OIDC id 404；成功覆盖端点与 verified_at
- [ ] resolve：失败返回 400 且旧值不变
- [ ] 创建：id 冲突 409、非法 slug 400、内置 id 冲突 400
- [ ] 创建：discovery 失败无落库
- [ ] 创建/更新：`enabled=true` 缺 client_id/secret 400
- [ ] GET：响应不含 secret 明文

**验证**

```bash
cd /workspace/intellect-webui
python -m pytest tests/test_oidc_discovery_api.py tests/test_oidc_dcr_api.py tests/test_oidc_logout_api.py tests/test_oidc_role_mapping_api.py tests/test_oauth_providers_claims.py -q
python -m pytest tests/test_loopback_sensitive_api.py -q
```

**完成标准**：新增测试全绿；现有 provider 测试无回归。

---

## T3 intellect-webui：设置 UI

### T3.1 新增 `static/oidc-settings.js`

- [ ] `loadOIDCSettings()`：`GET /api/oauth/providers`，筛 `usage=='login' && auth_flow=='oidc_discovery'`
- [ ] `_renderOIDCCard(providers)`：汇总已启用数量、Provider 卡片、空态、Redirect URI 只读 + 复制
- [ ] `toggleOIDCProvider(id, enabled)`：复用 PUT
- [ ] `showOIDCForm(id|null)`：新增/编辑共用；id 仅创建可填
- [ ] `testOIDCDiscovery()`：POST `/discovery-preview`
- [ ] `resolveOIDCProvider(id)`：POST `/{id}/resolve`
- [ ] `saveOIDCProvider(id)`：secret 留空不修改；成功后刷新卡片与通用列表
- [ ] `deleteOIDCProvider(id)`：复用 DELETE
- [ ] `applyIntellectAuthPreset()`：填充 issuer/scope/claim/端点默认值
- [ ] `_renderAppConfigSheet()`：展示并复制应用 JSON、Redirect URI、scopes、tokenFields
- [ ] `_renderHealthCheck(data)`：issuer 一致、S256、JWKS、RS256、userinfo、end_session
- [ ] `_renderRoleMappingEditor()`：开关、默认角色、`allow_owner`、规则行增删、试算
- [ ] `registerViaDCR()`：P1；仅当 discovery 暴露 registration_endpoint 时显示；二次确认
- [ ] `_copyOIDCRedirect()`

### T3.2 修改现有文件

- [ ] `static/index.html`：插入 `#oidcSettingsCard`；引入脚本
- [ ] `static/oauth-providers.js`：通用列表跳过 OIDC 行；新增表单移除 `oidc_discovery` 选项
- [ ] `static/panels.js`：进入 `oauth-providers` 分区时加载 OIDC 卡片
- [ ] `static/member-auth.js`：`memberSignOut()` 先取 `logout_url`，清本地后跳转
- [ ] `static/i18n.js`：约 60 个 EN/ZH 键（四套 locale）
- [ ] `static/style.css`：`.oidc-card`、`.oidc-grid`、`.oidc-badge`、`.oidc-warning`、`.oidc-config-sheet`、`.oidc-role-map`

**验证**

```bash
cd /workspace/intellect-webui
node --check static/oidc-settings.js
node --check static/member-auth.js
grep -c "oidc_" static/i18n.js
```

手工：设计 §10.2 第 1、2、3、7、8、9、10 条。

**完成标准**：卡片可用；无 JS 语法错误；中英文案完整；通用列表无重复入口。

---

## T4 集成与回归

- [ ] 真实 `intellect-auth`：创建 `ia-intellect-webui` 应用，Redirect URI 与 WebUI 展示一致
- [ ] 使用 `intellect-auth` 预设完成 discovery（issuer 带 `/auth`）→ 登录成功
- [ ] ID Token 验签通过；篡改签名/`aud`/`nonce` → 拒绝
- [ ] 配置两个 Provider，分别完成登录；Disable 一个不影响另一个
- [ ] 未配置端点的旧 OIDC 行标记 not_ready，"重新解析"后可登录
- [ ] 需要 `groups`/`unified_id` 时使用 `JWT-Custom`，claim 可见
- [ ] 角色映射：命中 admin/member/guest 规则后角色生效；未命中回落默认
- [ ] 角色映射护栏：`allow_owner=false` 不提权；最后一个 owner 不被降级
- [ ] 用户被移出高权限组后，下次登录降级；审计记录可查
- [ ] 单点登出：默认勾选，跳转 `end_session` 并回到白名单地址；取消勾选只清本地
- [ ] P1：DCR 注册成功；组织未开启时给出可读提示
- [ ] GitHub / Google / 飞书 现有登录回归
- [ ] 远端访问下 `/api/config` 仍拒绝写
- [ ] team 未升级时，保存 OIDC 显示后端不支持提示，不崩溃

**验证**

```bash
cd /workspace/intellect-webui
python -m pytest tests/ -q -k "oauth or member"
```

**完成标准**：设计 §10.2 与 §14 的验收项全部通过。

---

## T5 文档

- [ ] `docs/members-oauth-webui.md` 增加 "OIDC 多 Provider 管理" 章节
- [ ] 增加 `intellect-auth` 接入说明：应用 JSON、Redirect URI、scopes、tokenFields、DCR、登出、密钥轮换
- [ ] 增加角色映射说明：配置结构、优先级、owner 护栏、撤销行为
- [ ] 增加应用创建责任与流程（IdP 管理员 / WebUI Owner / 安全 / 发布）
- [ ] `intellect-auth` 仓库文档补充"Intellect WebUI 接入"章节（或链接到本设计）
- [ ] 设计文档状态改为 Implemented，记录差异

---

## 审批记录

| 角色 | 结论 | 日期 | 备注 |
|------|------|------|------|
| 产品 | 已确认（按建议） | 2026-11-20 | 多 Provider / 上限 20 / 单点登出 / 角色映射 P1 |
| 架构 | 已确认（按建议） | 2026-11-20 | 无 schema 变更 / 三方职责 |
| 安全 | 已确认（按建议） | 2026-11-20 | 私网 / 强制验签 / DCR 风险 / 组映射护栏 |
| IdP/运维 | 已确认（按建议） | 2026-11-20 | `intellect-auth` 应用由 IdP 管理员创建 |
| 发布 | 已确认（按建议） | 2026-11-20 | `intellect-team` 主体先行 |
| 测试 | 已确认（按建议） | 2026-11-20 | §10 与 §14 |
