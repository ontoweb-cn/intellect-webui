# WebUI OIDC 管理功能设计方案（供评估）

- 日期：2026-11-20
- 修订：v6（按评审建议定稿：角色映射、单点登出、DCR、应用创建）
- 状态：已定稿 / 待实施
- 范围：`intellect-auth`（IdP 能力来源）+ `intellect-team`（主：OIDC 认证内核、discovery 解析与登录链路）+ `intellect-webui`（其设置 UI 与配置 API 适配）
- 目标读者：产品、后端、前端、测试、运维

> 职责边界：身份能力归属 `intellect-auth`，OIDC 认证内核归属 `intellect-team`；`intellect-webui` 只负责配置界面、Provider CRUD 适配与登录页渲染，不重复实现认证逻辑。

---

## 1. 目标与非目标

### 1.1 目标

1. 在 **Settings → Auth Services → Login Auth** 下新增 **OIDC** 分组，管理多个 OIDC Provider。
2. 每个 Provider 提供 **Enable** 开关（即 "Enable OIDC"），并配置：
   - Issuer / Discovery URL
   - Client ID、Client Secret
   - Scopes、PKCE、Token 端点认证方式
   - `sub` / `email` / `name`，以及 `unified_id` / `groups` 等扩展 Claim 映射
   - Logo、显示顺序、是否允许私网、TLS 校验
3. 提供 **intellect-auth 预设**、**接入配置单**、**测试 Discovery** 与 **重新解析端点**，保存时校验，保证"配了就能登"。
4. 最大化复用现有 `oauth_providers` 表与 `/api/oauth/providers` CRUD，不新增表、不新增平行资源 API。
5. Secret 加密、接口脱敏、仅 owner 可改、变更可审计。
6. 对 `intellect-auth` 作为首选 IdP 做完整适配：JWKS 验签、issuer 严格匹配、RP-Initiated Logout、子路径部署。

### 1.2 非目标

- 全局 kill-switch（"一键停用所有 OIDC"仅作为前端批量操作，不新增持久化开关）。
- SAML / LDAP / CAS（由 `intellect-auth` 上游承接，WebUI 不直接对接）。
- IdP `groups` 到 **Team/Project** 级角色的映射（v1 只做全局成员角色映射，见 §14.1）。
- 每 Provider 独立 Redirect URI（WebUI 只有一个回调端点）。
- 通用 OAuth Provider 表单重构。
- WebUI 直接管理 `intellect-auth` 的用户/组织/密钥（只管理自己的 OIDC 客户端配置）。

### 1.3 三方职责矩阵

| 能力 | `intellect-auth`（IdP） | `intellect-team`（RP 内核） | `intellect-webui`（设置 UI） |
|------|--------------------------|------------------------------|-------------------------------|
| 用户/CAS/组织 | 负责 | 不接触 | 不接触 |
| OIDC Application / Client | 负责创建与密钥 | 只读取 client_id/secret | 录入或触发注册 |
| Discovery / JWKS | 提供 | 解析、缓存、验签 | 测试与展示 |
| 授权码 / PKCE / Token | 提供 | 发起与兑换 | 无 |
| Claim 提取与身份绑定 | 提供 claims | 负责映射 | 展示映射配置 |
| 成员会话 | 提供 SSO 会话 | 负责成员会话 | 登录页/登出 |
| 配置存储 | 不存储 WebUI 配置 | `oauth_providers` | 设置接口/表单 |
| 登出 | `end_session_endpoint` | 调用/清理会话 | 触发登出 |

---

## 2. 现状结论（代码事实）

| 结论 | 证据 |
|------|------|
| 已有通用 OAuth Provider 管理，`auth_flow` 含 `oidc_discovery` | [oauth-providers.js](file:///workspace/intellect-webui/static/oauth-providers.js#L7-L15) |
| Provider 存于 `oauth_providers` 表，Secret 字段 `client_secret_encrypted`；已支持多行 | [intellect_state.py](file:///workspace/intellect-team/intellect_state.py#L406-L439) |
| `oidc_discovery_url`、`claim_sub/email/name`、`pkce` 均已有列 | 同上 L422-L429 |
| 更新接口白名单**未包含** `claim_*`、`pkce`；新增接口也未写入 | [oauth_providers.py](file:///workspace/intellect-webui/api/oauth_providers.py#L281-L329) |
| `oidc_discovery_url` **从未被真正解析**：authorize/token 仅硬编码 Google/Microsoft | [members_oauth.py](file:///workspace/intellect-team/agent/members_oauth.py#L439-L451)、[members_oauth.py](file:///workspace/intellect-team/agent/members_oauth.py#L492-L504) |
| 登录就绪判断只要求 `client_id`，不要求端点或 discovery 可用 | [members_oauth.py](file:///workspace/intellect-team/agent/members_oauth.py#L404-L420) |
| OAuth 总开关 DB-first：任一启用中的 `login` provider 即视为开启 | [members_oauth.py](file:///workspace/intellect-team/agent/members_oauth.py#L59-L116) |
| `callback_base_url` 仅在 config.yaml，UI 只展示提示 | [members-oauth-webui.md](file:///workspace/intellect-webui/docs/members-oauth-webui.md#L129-L153) |
| `/api/config` 仅允许 `members.*` 且要求 loopback | [routes.py](file:///workspace/intellect-webui/api/routes.py#L8802-L8821) |
| Provider CRUD 已要求 `Action.ADMIN`（owner），Secret 已 Fernet 加密 | [oauth_providers.py](file:///workspace/intellect-webui/api/oauth_providers.py#L30-L46) |

**关键结论：现有 `oidc_discovery` 只是标签。多 Provider 列表可以直接复用现有表和 CRUD，真正缺的是服务端 discovery 解析、OIDC 专用表单，以及针对 `intellect-auth` 的协议细则适配。**

### 2.1 `intellect-auth` 关键事实（影响方案）

| 事实 | 影响 | 证据 |
|------|------|------|
| Casdoor fork，子路径部署 `baseUrlPath=/auth`，issuer=`https://<host>/auth` | Issuer/端点必须带子路径；登录与 discovery 必须走同一对外域名 | [README.md](file:///workspace/intellect-auth/README.md)、[子目录部署.md](file:///workspace/intellect-auth/docs/子目录部署.md) |
| Discovery 提供 `authorization/token/userinfo/jwks/revocation/end_session`，`code_challenge_methods=[S256]` | 支持标准 RP + PKCE + 登出；可做 JWKS 验签 | [wellknown_oidc_discovery.go](file:///workspace/intellect-auth/object/wellknown_oidc_discovery.go#L181-L205) |
| Application 需精确配置 `redirectUris`、`grantTypes`、`scopes`；scopes 非空时逐项精确校验 | WebUI 申请的 scope 必须与应用配置完全一致，否则授权失败 | [token_oauth_util.go](file:///workspace/intellect-auth/object/token_oauth_util.go#L200-L210)、[Harbor-OIDC接入方案.md](file:///workspace/intellect-auth/docs/Harbor-OIDC接入方案.md#L70-L75) |
| `tokenFormat`：`JWT`/`JWT-Custom` 可含 `groups`/`roles`/`unified_id`；`JWT-Standard` 不含 | 需要扩展 claim 时必须选 JWT 系并配置 `tokenFields` | [Harbor-OIDC接入方案.md](file:///workspace/intellect-auth/docs/Harbor-OIDC接入方案.md#L70-L74) |
| ID Token：RS256、`sub=user.Name`、`aud=client_id`（shared 应用例外） | 可按标准验签；不要使用 shared 应用 | [token_jwt.go](file:///workspace/intellect-auth/object/token_jwt.go#L570-L592) |
| Claims 支持 `unified_id`、`groups`、`roles`、`isAdmin` | 可用于用户名/组映射，但 v1 不自动提权 | [wellknown_oidc_discovery.go](file:///workspace/intellect-auth/object/wellknown_oidc_discovery.go#L198) |
| RFC 7591 动态客户端注册 `/api/oauth/register`，受组织 `DcrPolicy` 控制（默认 disabled） | 可做"自动注册"，但需组织显式开启；否则手工创建 | [oauth_dcr.go](file:///workspace/intellect-auth/controllers/oauth_dcr.go#L51-L90)、[oauth_dcr.go](file:///workspace/intellect-auth/object/oauth_dcr.go#L71-L90) |
| 管理 API `/api/add-application` 需管理员/组织权限 | WebUI 不宜内置管理员凭据；推荐手工或 DCR | [application.go](file:///workspace/intellect-auth/controllers/application.go#L269-L290) |
| RP-Initiated Logout 支持 `id_token_hint` + `post_logout_redirect_uri`（后者须在应用 redirectUris 内） | 可实现单点登出 | [account.go](file:///workspace/intellect-auth/controllers/account.go#L530-L546) |
| `initDataNewOnly=true` 时 DB 为权威，改 `init_data.json` 不影响存量 | 应用配置变更需走管理 API/UI 或 SQL | [Harbor-OIDC接入方案.md](file:///workspace/intellect-auth/docs/Harbor-OIDC接入方案.md#L113) |

---

## 3. 方案决策

### 3.1 存储与 API：复用现有实现

| 方案 | 做法 | 评价 |
|------|------|------|
| A. 新建 `oidc_providers` 表 + `/api/oauth/oidc/*` | 独立资源 | 双真源、重复 Secret/绑定/登录逻辑，过度设计 |
| B. 复用 `oauth_providers` + `/api/oauth/providers` | 每 Provider 一行 | 零重复；多 Provider 天然支持；改动集中 | **采纳** |
| C. 仅 YAML | 写 config | 远端不可写；与 DB-first 冲突 | 否 |

**决策 D1：OIDC Provider = `oauth_providers` 中 `usage='login'`、`auth_flow='oidc_discovery'` 的一行。CRUD 复用现有 4 个端点。**

### 3.2 "Enable OIDC" 语义

**决策 D2：使用每个 Provider 现有的 `enabled` 字段，不新增全局开关。**
- 每个 OIDC 卡片上的 Enable/Disable 即 "Enable OIDC"。
- 页面顶部展示汇总：`已启用 N 个 OIDC 登录入口`。
- "全部停用" 仅作为前端批量调用（逐个 PUT），不落新配置。
- 理由：现有 `is_oauth_enabled()` 以"是否存在启用的 login provider"为准，新增全局开关会造成语义冲突与额外迁移。

### 3.3 Discovery 解析时机

| 方案 | 做法 | 风险 |
|------|------|------|
| A. 登录时实时解析 | 每次 authorize/token 拉取 | IdP 抖动导致登录失败；扩大 SSRF 面 |
| B. 保存/测试时解析并持久化 | 写入 `authorize_url/token_url/userinfo_url` | 端点轮换需重新解析（提供按钮） |

**决策 D3：采用 B。保存或"测试并解析"时拉取 discovery，成功后持久化端点；登录链路只读 DB。**
- `oidc_discovery_url` 作为来源保留。
- `extra_metadata.oidc` 存 `{issuer, jwks_uri, verified_at, fingerprint}`。

### 3.4 多 Provider 的 ID 与展示

**决策 D4：**
- `id` 为 slug：`^[a-z0-9][a-z0-9_-]{1,31}$`，全局唯一，且不得与内置 Provider 冲突。
- OIDC Provider 在 Login Auth 内以独立分组展示；通用 Provider 列表（非 OIDC）保持不变。
- 通用"添加"表单移除 `oidc_discovery` 选项，引导到 OIDC 分组，避免双入口。
- 已有 `oidc_discovery` 行自动进入 OIDC 分组；首次打开标记 `not_ready`，点击"重新解析"即可。
- 登录页按 `display_order`、`name` 排序展示多个按钮；Logo 可选。

### 3.5 Redirect URI

**决策 D5：全局只读展示 + 复制。**
- 由现有 `webui_oauth_callback_uri()` 计算（[members.py](file:///workspace/intellect-webui/api/members.py#L714-L743)）。
- 仅 loopback 客户端提供"编辑 `callback_base_url`"入口（复用 `POST /api/config`）；远端只展示指引。

### 3.6 Claim 与 ID Token

**决策 D6（v4 修订）：**
- `intellect-auth` 是受控的一方 IdP，**v1 即校验 ID Token**：RS256 + JWKS、`iss`、`aud`、`exp`、`iat`、`nonce`。
- userinfo 作为补充来源；若同时返回，`userinfo.sub` 必须与 `id_token.sub` 一致，否则拒绝登录。
- 复用现有 `state`，新增 `nonce`（生成、随 authorize 发送、回调校验）。
- Claim 默认映射：`sub`→`sub`、`email`→`email`、`name`→`name`；扩展映射 `username`→`unified_id`、`groups`→`groups`（仅存储，不自动提权）。

### 3.7 网络边界（SSRF）

**决策 D7：**
- 默认仅 `https://`；`http://` 仅 loopback。
- 默认拒绝私网/链路本地（10/8、172.16/12、192.168/16、169.254/16、fc00::/7）。
- 内网 IdP 需 Provider 级 `allow_private_network=true`（存 `tenant_config`），UI 标注风险。
- 支持自定义 CA（`tenant_config.ca_bundle`）与 `verify_tls` 开关；关闭校验需二次确认并记录审计。
- 超时 5s、响应上限 256KB、禁止跟随重定向。
- 若配置 issuer，则 discovery 返回的 `issuer` 必须**字符串完全一致**（含 `/auth` 子路径、无尾斜杠差异）。

### 3.8 `intellect-auth` 预设

**决策 D8：** 新增一个内置预设（不是新的 provider 类型，只是表单预填）：
- 名称：`统一认证（intellect-auth）`
- Issuer：部署实际值，示例 `https://ai.wust.edu.cn/auth`
- Discovery URL：自动推导为 `{issuer}/.well-known/openid-configuration`
- Scopes：`openid profile email`（不申请 `offline_access`，WebUI 不持有 refresh token）
- PKCE：开（S256）
- Token 端点认证：`client_secret_basic`（可切换 `client_secret_post`）
- Claim：`sub/email/name`，扩展 `unified_id`、`groups`
- 应用要求：非 shared、RS256、`tokenFormat=JWT`（或 `JWT-Custom` 且 `tokenFields` 含 `Name/DisplayName/Email/Groups/UnifiedId`）

### 3.9 OIDC 客户端注册方式

| 方案 | 做法 | 优点 | 缺点 | 结论 |
|------|------|------|------|------|
| A. 手工创建 + 配置单 | 管理员在 `intellect-auth` 建应用，WebUI 粘贴 client_id/secret | 最小权限、无需 IdP 凭据、可精确设置 scopes/tokenFields | 多一步人工 | **v1 默认** |
| B. RFC 7591 DCR | WebUI 调 `/api/oauth/register` 自动注册 | 无需管理员凭据；返回 client_id/secret/registration_token | 需组织开启 `DcrPolicy`；scopes 为空、tokenFormat 取组织默认，无法精细控制 | **可选增强（P1）** |
| C. 管理 API 直连 | WebUI 持有 `intellect-auth` 管理员凭据调 `/api/add-application` | 可完全自动化 | 高权限凭据进入 WebUI，风险过大 | 不采纳 |

**决策 D9：v1 采用 A，并在 UI 提供可复制的"应用接入配置单"；B 作为 P1 可选项，仅在 discovery 暴露 `registration_endpoint` 且组织已开启 DCR 时显示。**

### 3.10 登出与令牌生命周期

**决策 D10：**
- WebUI 登出时清理本地成员会话（现有逻辑不变）。
- P1 增加"同时退出统一认证"选项：跳转 `end_session_endpoint`，携带 `id_token_hint` 与 `post_logout_redirect_uri`；后者必须在应用 `redirectUris` 内。
- WebUI 不申请 `offline_access`，不持久化 refresh token；如未来需要代调推理 API，另立令牌代持方案。
- 支持的 token 端点认证方式：`client_secret_basic`（默认）/ `client_secret_post`，存 `tenant_config`。

### 3.11 Redirect URI 与子路径

**决策 D11：**
- Redirect URI 由 `webui_oauth_callback_uri()` 计算，必须与 `intellect-auth` 应用 `redirectUris` 完全一致。
- 子路径部署（WebUI 挂载 `/intellect` 或 `baseUrlPath=/auth`）时，issuer、discovery、authorize、token、userinfo、end_session 全部保留各自前缀；不做跨路径拼接。
- 禁止用内网服务名拉取 discovery（否则 issuer 与浏览器访问域名不一致）；必须使用对外 issuer。

---

## 4. 数据模型（无 DDL 变更）

复用 `oauth_providers`：

| 字段 | 取值 |
|------|------|
| `id` | slug（如 `corp-okta`） |
| `name` | 登录按钮文案 |
| `usage` | `login` |
| `auth_flow` | `oidc_discovery` |
| `enabled` | Enable 开关 |
| `client_id` | IdP Client ID |
| `client_secret_encrypted` | Fernet 密文 |
| `oidc_discovery_url` | Discovery URL |
| `authorize_url` / `token_url` / `userinfo_url` | 解析后持久化 |
| `scopes` | JSON 数组，默认 `["openid","profile","email"]` |
| `pkce` | 1/0，默认 1 |
| `claim_sub` / `claim_email` / `claim_name` | 默认 `sub` / `email` / `name` |
| `tenant_config` | `{"issuer": "...", "allow_private_network": false, "verify_tls": true, "ca_bundle": "", "token_endpoint_auth_method": "client_secret_basic", "claim_username": "unified_id", "claim_groups": "groups", "client_source": "manual"}` |
| `extra_metadata` | `{"oidc": {"jwks_uri": "...", "verified_at": ..., "fingerprint": "...", "issuer_checked": true, "id_token_alg": "RS256"}, "dcr": {"registration_client_uri": "...", "registration_access_token_encrypted": "..."}}` |
| `logo_svg` / `logo_type` | 可选 |
| `display_order` | 登录页排序 |

不新增表、不升级 schema。

---

## 5. API 契约

### 5.1 复用现有 CRUD

| Method | Path | 变更 |
|--------|------|------|
| `GET` | `/api/oauth/providers` | 无结构变化；前端按 `auth_flow` 分组 |
| `POST` | `/api/oauth/providers` | 新增支持 `claim_*`、`pkce`、`tenant_config.{issuer,allow_private_network,verify_tls,ca_bundle,token_endpoint_auth_method,claim_username,claim_groups,client_source}` |
| `PUT` | `/api/oauth/providers/{id}` | 同上；`client_secret` 留空保留原值 |
| `DELETE` | `/api/oauth/providers/{id}` | 不变 |
| `PUT` | `/api/oauth/providers/{id}/logo` | 不变 |

### 5.2 新增：Discovery 预览

`POST /api/oauth/providers/discovery-preview`（owner）

```json
{
  "issuer": "https://idp.example.com",
  "discovery_url": "https://idp.example.com/.well-known/openid-configuration",
  "allow_private_network": false
}
```

响应：

```json
{
  "ok": true,
  "issuer": "https://idp.example.com",
  "endpoints": {
    "authorization_endpoint": "...",
    "token_endpoint": "...",
    "userinfo_endpoint": "...",
    "jwks_uri": "...",
    "revocation_endpoint": "...",
    "end_session_endpoint": "...",
    "registration_endpoint": "..."
  },
  "capabilities": {
    "pkce_s256": true,
    "id_token_signing": ["RS256"],
    "scopes_supported": ["openid", "profile", "email"],
    "claims_supported": ["sub", "email", "name", "groups", "unified_id"]
  },
  "issuer_checked": true,
  "warnings": [],
  "error": null
}
```

不落库，供"测试 Discovery"按钮使用。`warnings` 覆盖：issuer 与配置不一致、缺少 JWKS、缺少 S256、`iss` 子路径异常、缺少 userinfo。

### 5.3 新增：重新解析单个 Provider

`POST /api/oauth/providers/{id}/resolve`（owner）

- 仅允许 `auth_flow='oidc_discovery'`。
- 用已存的 `oidc_discovery_url` / issuer 重新拉取，成功后覆盖 `authorize_url/token_url/userinfo_url` 与 `extra_metadata.oidc`。
- 失败返回 400，旧配置不变。
- 供"重新解析"按钮与端点轮换场景使用。

### 5.4 创建/更新校验（在现有 handler 内扩展）

顺序：

1. `id` 格式、唯一性、非内置冲突（仅创建）。
2. `auth_flow='oidc_discovery'` 时：`issuer` 或 `discovery_url` 至少一个。
3. URL 合法性 + D7 网络策略（含 `verify_tls` / `ca_bundle`）。
4. 拉取 discovery 成功，且含 `authorization_endpoint`、`token_endpoint`、`jwks_uri`。
5. `issuer` 与 discovery 返回的 `issuer` 字符串完全一致；`code_challenge_methods_supported` 含 `S256`。
6. `scopes` 必须含 `openid`；若配置了扩展 claim（`groups`/`unified_id`），提示需在应用侧配置 `tokenFields`。
7. `enabled=true` 时：`client_id` 非空，且（新 secret 非空 或 已有 secret）。
8. `tenant_config.role_mapping` 若存在：角色枚举合法、组名非空、`allow_owner` 为布尔值。
9. 可选联通性检查：JWKS 可拉取、至少含一个可用 `kid`；不通过则仅 warning（登录时仍会校验）。

失败统一 400 + `error_code`，不写库。

### 5.5 可选新增：DCR 自动注册（P1）

`POST /api/oauth/providers/dcr-register`（owner）

```json
{
  "issuer": "https://ai.wust.edu.cn/auth",
  "client_name": "Intellect WebUI",
  "redirect_uris": ["https://ai.wust.edu.cn/intellect/api/members/oauth/callback"]
}
```

- 先拉取 discovery，取 `registration_endpoint`；不存在则 400 `dcr_not_supported`。
- 调用 RFC 7591；成功返回 `client_id`、`client_secret`、`registration_access_token`、`registration_client_uri`。
- Secret 与 registration token 加密入库；`tenant_config.client_source="dcr"`。
- 需组织 `DcrPolicy` 已开启；否则 IdP 返回 `invalid_client_metadata`，UI 提示改用"手工配置单"。
- 不自动创建用户；仅创建 OIDC 客户端。

### 5.6 路由注册

- `/api/oauth/providers/discovery-preview`、`/{id}/resolve`、`/dcr-register` 在 [routes.py](file:///workspace/intellect-webui/api/routes.py#L7346) POST 分派处，先于 `/api/oauth/providers` 通用分支匹配。
- 现有 4 个 verb 分派位置不变。

---

## 6. 改动清单（精确到函数，按仓库职责）

### 6.1 `intellect-team`（主体：OIDC 认证能力）

1. **新增** `agent/oauth/oidc_discovery.py`
   - `discovery_url_from_issuer(issuer) -> str`
   - `is_url_allowed(url, *, allow_private_network) -> tuple[bool, str]`
   - `resolve_discovery(discovery_url, *, allow_private_network=False, timeout=5.0) -> dict`
   - `OIDCDiscoveryError(code, detail)`
   - 进程内 TTL 缓存 300s。
2. **新增** `agent/oauth/oidc_verify.py`
   - `fetch_jwks(jwks_uri, *, verify_tls=True, ca_bundle="") -> dict`（TTL 缓存 + `kid` 未命中时强制刷新一次）
   - `verify_id_token(id_token, *, issuer, audience, jwks, nonce) -> dict`：校验 RS256/RS512、`iss`、`aud`、`exp`、`iat`、`nonce`，返回 claims
   - `OIDCVerifyError(code, detail)`
   - 优先使用 `cryptography`（已是 WebUI/agent 依赖），不新增 PyJWT 依赖。
3. **修改** `agent/members_oauth.py`
   - `provider_oauth_login_ready()` L404：`oidc_discovery` 要求 client_id + secret + 端点或 discovery URL。
   - `build_authorization_url()` L423：删除 Google/Microsoft 硬编码；端点缺失时调用 `resolve_discovery`；透传 `nonce`。
   - `exchange_code_for_tokens()` L472：端点缺失时调用 `resolve_discovery`；支持 `client_secret_basic` / `client_secret_post`。
   - `extract_claims()` L723：按 `claim_sub/email/name` + `tenant_config.claim_username/groups` 取值；校验 `userinfo.sub == id_token.sub`。
   - 新增 `build_end_session_url(id_token, post_logout_redirect_uri, state)`。
4. **修改** `agent/oauth/__init__.py`
   - `OAuthSession` 增加 `nonce: str = ""`（不持久化 id_token；登出用 `client_id` 提示）。
5. **修改** `agent/oauth/login_flow.py`
   - `start_login_session()` 生成并保存 `nonce`；组开关/能力探测。
   - `complete_login()` 调用 `verify_id_token`，失败即拒绝。
6. **新增** `MembershipStore.sync_role_from_idp(member_id, role, *, actor, groups, provider_id)`（§14.1）
   - 角色枚举、优先级、`allow_owner`、最后 owner 护栏、审计。
7. **新增测试** `tests/agent/oauth/test_oidc_discovery.py`、`test_oidc_verify.py`、`tests/agent/test_role_sync.py`。

> 本仓是 OIDC 能力的主体实现：discovery 解析、JWKS 验签、登录链路与 claim 提取均在此完成；WebUI 仅调用。无 schema 变更。

### 6.2 `intellect-webui`（设置 UI 与配置 API 适配）

1. **修改** `api/oauth_providers.py`
   - `_update_oauth_provider()` L313 白名单增加 `claim_sub`、`claim_email`、`claim_name`、`pkce`、`device_code_url`、`revoke_url`
   - `_add_oauth_provider()` L250 支持 `claim_*`、`pkce`
   - 新增 `_validate_oidc_config(body, existing_row)`：§5.4 九步 + discovery 解析 + 端点合并
   - 新增 `_discovery_preview(handler, parsed, body)`：§5.2
   - 新增 `_resolve_provider(handler, parsed, provider_id)`：§5.3
   - 新增 `_dcr_register(handler, parsed, body)`：§5.5（P1）
   - `handle_post()`：优先匹配 `discovery-preview`、`{id}/resolve`、`dcr-register`
   - `_provider_to_public_dict()` L127：补充 `issuer`、`allow_private_network`、`verify_tls`、`client_source`、`verified_at`、`endpoints`、`capabilities`
2. **修改** `api/routes.py`
   - 确认 POST 分派处 `/api/oauth/providers/discovery-preview`、`/{id}/resolve`、`/dcr-register` 被 `handle_post` 覆盖。
3. **修改** `api/members.py`
   - `_post_oauth_logout()`：按 `member_sessions.platform` 定位 OIDC Provider，返回 `{ok, logout_url}`；无 `end_session_endpoint` 时只清会话。
   - 固定 `post_logout_redirect_uri` 白名单；`state` 随机并写 cookie。
4. **新增测试**
   - `tests/test_oauth_providers_claims.py`：claim/pkce/issuer/allow_private_network/verify_tls/token_endpoint_auth_method 更新生效
   - `tests/test_oidc_discovery_api.py`：preview 鉴权与错误码、resolve 成功/失败、失败不落库、issuer 不一致拒绝
   - `tests/test_oidc_dcr_api.py`：DCR 未开启 400、成功落库并加密、registration token 不泄露
   - `tests/test_oidc_logout_api.py`：OIDC/非 OIDC/无 end_session 三种路径
   - `tests/test_oidc_role_mapping_api.py`：role_mapping 结构校验与持久化

### 6.3 `intellect-auth`（IdP 侧配置，不改代码）

1. **新建 Application**（或在组织开启 DCR 后自动创建）：
   ```json
   {
     "owner": "admin",
     "name": "intellect-webui",
     "displayName": "Intellect WebUI",
     "organization": "dev",
     "clientId": "ia-intellect-webui",
     "clientSecret": "<随机高熵>",
     "grantTypes": ["authorization_code"],
     "redirectUris": [
       "https://<webui-host>/<mount>/api/members/oauth/callback",
       "https://<webui-host>/<mount>/login?signed_out=1"
     ],
     "tokenFormat": "JWT",
     "tokenFields": [],
     "scopes": [
       {"name": "openid"},
       {"name": "profile"},
       {"name": "email"}
     ],
     "expireInHours": 8,
     "cert": "cert-built-in",
     "tokenSigningMethod": "RS256",
     "isShared": false
   }
   ```
   - 若需 `groups`/`unified_id`，`tokenFormat` 用 `JWT-Custom`，`tokenFields` 至少含 `Name`、`DisplayName`、`Email`、`Groups`、`UnifiedId`。
   - 不要使用 `JWT-Standard`（不含 groups）。
2. **Redirect URI**：与 WebUI 计算的 `redirect_uri` 完全一致（协议、主机、端口、子路径）。
3. **DCR（可选）**：组织 `dcrPolicy` 显式开启后才可使用自动注册；默认保持 disabled。
4. **登出**：若启用单点登出，`post_logout_redirect_uri` 必须已在该应用 `redirectUris` 中。
5. **密钥轮换**：`clientSecret` 轮换需与 WebUI 同步；建议维护窗口内"先生成新密钥→更新 WebUI→验证→在 IdP 失效旧密钥"。

---

## 7. 前端改动清单

1. `static/index.html`
   - `#settingsPaneOauthProviders`（L1511-L1522）内、`#oauthProvidersList` 之前插入 `<div id="oidcSettingsCard"></div>`。
   - 引入 `<script src="static/oidc-settings.js"></script>`。
2. **新增** `static/oidc-settings.js`
   - `loadOIDCSettings()`：`GET /api/oauth/providers`，筛出 `usage=='login' && auth_flow=='oidc_discovery'`
   - `_renderOIDCCard(providers)`：汇总"已启用 N 个"、Provider 卡片、空态、Redirect URI 只读 + 复制
   - `toggleOIDCProvider(id, enabled)`：复用 `PUT /api/oauth/providers/{id}`
   - `showOIDCForm(id|null)`：新增/编辑共用；`id` 仅创建可填
   - `testOIDCDiscovery()`：`POST /discovery-preview`，展示 issuer + 端点
   - `resolveOIDCProvider(id)`：`POST /{id}/resolve`
   - `saveOIDCProvider(id)`：组装 body；secret 留空不修改
   - `deleteOIDCProvider(id)`：复用 `DELETE`
   - `applyIntellectAuthPreset()`：填充 issuer/端点/scope/claim 默认值
   - `_renderAppConfigSheet()`：展示并复制 `intellect-auth` 应用 JSON、Redirect URI、所需 scopes、tokenFields
   - `_renderHealthCheck(data)`：检查 issuer 一致、S256、JWKS、RS256、userinfo、end_session
   - `_renderRoleMappingEditor()`：开关、默认角色、`allow_owner`、规则增删、试算
   - `registerViaDCR()`：P1；仅当 `capabilities.registration_endpoint` 存在时显示
   - `_copyOIDCRedirect()`
3. `static/oauth-providers.js`
   - `renderOAuthProvidersPanel()`：通用列表跳过 `auth_flow=='oidc_discovery'` 的 login 行
   - `showOAuthAddForm()` L519：移除 `oidc_discovery` 选项，提示"请在 OIDC 分组添加"
4. `static/panels.js`
   - 进入 `oauth-providers` 分区时调用 `loadOIDCSettings()`
5. `static/member-auth.js`
   - `memberSignOut()`：先请求 `logout_url`，清本地会话后跳转；失败仍完成本地登出
   - 退出确认弹窗增加"同时退出统一认证"复选框（仅 OIDC 会话）
6. `static/i18n.js`
   - 新增约 60 个 EN/ZH 键（四套 locale 区块）
7. `static/style.css`
   - `.oidc-card`、`.oidc-grid`、`.oidc-badge`、`.oidc-warning`、`.oidc-config-sheet`、`.oidc-role-map`

---

## 8. 安全设计

| 项 | 措施 |
|----|------|
| 权限 | 复用 `_require_admin`；preview/resolve 同为 owner |
| Secret | Fernet 加密；接口只回 `has_client_secret`；日志禁明文 |
| 传输 | 默认 HTTPS；HTTP 仅 loopback；私网显式开关；支持自定义 CA；关闭 TLS 校验需二次确认 |
| SSRF | 禁重定向、5s 超时、256KB 上限、私网/链路本地拦截、issuer 字符串一致性 |
| CSRF | 复用 routes.py 现有校验；新增 POST 不绕过 |
| 登录安全 | `state` + `nonce`；PKCE S256 默认开；ID Token RS256 + JWKS 验签；`userinfo.sub == id_token.sub` |
| 登出 | 本地会话必清；P1 可选 IdP 单点登出；`post_logout_redirect_uri` 必须白名单 |
| DCR | 仅在组织显式开启时可用；registration token 加密存储；开放注册风险由 IdP 组织策略承担 |
| 非 ready Provider | 不展示登录按钮；authorize 直接拒绝并记录原因 |
| 审计 | `logger.info("oidc_provider_changed actor=%s id=%s fields=%s", ...)` |
| 降级 | discovery 失败不落库，保留旧配置 |
| 回滚 | 关闭 Provider 开关即隐藏入口；删除即恢复 |

---

## 9. 兼容与迁移

- **已有 `oidc_discovery` Provider**：进入 OIDC 分组；端点未持久化时标记 `not_ready`，点"重新解析"即可。
- **通用列表**：仅隐藏 OIDC 行；非 OIDC Provider 不受影响。
- **YAML `members.oauth.providers`**：若有 OIDC 条目，分组顶部提示，走 `intellect oauth migrate-from-config --write-config`。
- **`members.enabled=false`**：分组只读 + 提示。
- **无 schema 变更**：team 升级仅新增模块与函数，回滚无数据影响。

---

## 10. 测试与验收

### 10.1 自动化

| 层级 | 用例 |
|------|------|
| 单元（team） | discovery URL 归一化、私网拦截、超时、非 200、缺字段、issuer 不一致、缓存 |
| 单元（team） | ID Token 验签：RS256 正确/错误签名、`iss` 不符、`aud` 不符、过期、`nonce` 不符、JWKS `kid` 轮换 |
| 单元（team） | claim 映射：`sub/email/name/unified_id/groups`；`userinfo.sub != id_token.sub` 拒绝 |
| 单元（team） | 角色映射：优先级、默认角色、缺失 groups、owner 护栏、最后 owner 保护、审计 |
| 单元（webui） | claim/pkce/issuer/verify_tls/token_endpoint_auth_method/role_mapping 更新；创建校验；secret 留空保留；id 冲突 |
| API | preview 未授权 401/403；合法/非法 URL；resolve 成功覆盖端点；resolve 失败旧值不变；issuer 不一致 400 |
| API | DCR：未开启 400、成功落库、registration token 加密且不回显 |
| 集成 | 真实 `intellect-auth`：单 Provider 登录；两个 Provider 分别登录；未启用 Provider 不出现在登录页 |
| 集成 | 单点登出：本地会话清理 + `end_session` 跳转；`post_logout_redirect_uri` 白名单校验 |
| 回归 | GitHub/Google/飞书登录不受影响；通用列表不重复 |

### 10.2 手工验收

1. `members.enabled=false`：OIDC 分组只读。
2. 使用 `intellect-auth` 预设 → 测试 Discovery 成功（issuer 带 `/auth`）→ 保存并 Enable → 登录页出现"统一认证"→ 完整登录。
3. 在 `intellect-auth` 创建应用并确保 Redirect URI 与页面展示完全一致；故意改错一位 → 授权失败并可读提示。
4. 再添加第二个 OIDC Provider → 登录页两个按钮均可登录；Disable 一个不影响另一个。
5. 填错 discovery / issuer 子路径 → 保存 400，旧配置不变。
6. 私网 IdP 未勾选 → 400；勾选并配置 CA 后成功。
7. 远程访问：Redirect URI 只读可复制；`callback_base_url` 不可编辑。
8. 普通成员访问 preview/resolve/DCR → 403。
9. 需要 `groups`/`unified_id` 时，用 `JWT-Custom` + `tokenFields`，登录后身份详情可见。
10. 角色映射：配置 `intellect-admins→admin`，该组用户登录后为 admin；移出组后下次登录降级；审计可查。
11. 角色映射护栏：`allow_owner=false` 时 owner 组只得到 admin；最后一个 owner 不被降级。
12. 登出：默认勾选"同时退出统一认证"→ 跳转 IdP 登出并回到白名单地址；取消勾选只清本地。

### 10.3 命令

```bash
# team
cd /workspace/intellect-team
python -m pytest tests/agent/oauth/test_oidc_discovery.py tests/agent/oauth/test_oidc_verify.py -q

# webui
cd /workspace/intellect-webui
python -m pytest tests/test_oidc_discovery_api.py tests/test_oidc_dcr_api.py tests/test_oauth_providers_claims.py -q
python -m pytest tests/test_loopback_sensitive_api.py -q
```

---

## 11. 发布与回滚

- **发布顺序**：先发布 `intellect-team`（认证内核），再发布 `intellect-webui`（设置 UI）。
- team 未升级时，WebUI 保存 OIDC Provider 会因 discovery 不可用而 400；页面提示"后端不支持 discovery"，不影响已有非 OIDC 功能。
- **灰度**：未添加 OIDC Provider 时无行为变化。
- **回滚**：Disable/Delete Provider 即恢复；无 schema/数据迁移。
- **备份**：变更前备份 `state.db`；PG 走既有策略。

---

## 12. 风险与决策（已按建议定稿）

以下结论作为实施基线，不再作为开放问题：

| # | 事项 | 定稿结论 |
|---|------|----------|
| Q1 | 是否做"一键停用全部 OIDC"持久化开关 | **不做**；前端批量 Disable 足够 |
| Q2 | 私网/HTTP IdP | 默认禁止；Provider 级 `allow_private_network` 显式放开，HTTP 仅 loopback |
| Q3 | id_token 验签 | **v1 强制验签**：RS256 + JWKS + `iss`/`aud`/`exp`/`nonce` |
| Q4 | 多 Provider 上限 | **20 个** |
| Q5 | 通用列表的 `oidc_discovery` 入口 | 已有行保留可编辑；新增入口收敛到 OIDC 分组 |
| Q6 | 发布顺序 | `intellect-team` 主体先行，`intellect-webui` 设置 UI 随后并做能力探测 |
| Q7 | DCR 自动注册 | **v1 默认手工配置单**；DCR 仅在组织开启且满足 §14.3.9 条件时作为 P1 启用 |
| Q8 | IdP 单点登出 | **本期做**：默认勾选"同时退出统一认证"，可取消；本地登出必成功 |
| Q9 | `groups`→成员角色 | **P1 实现**：默认 `member`；`owner` 仅显式白名单 + 二次确认；`allow_owner=false` 时降级 admin |
| Q10 | 自定义 CA / 关闭 TLS 校验 | 允许 `ca_bundle`；关闭校验需二次确认并审计 |
| Q11 | `intellect-auth` 应用创建 | **IdP 管理员创建**；WebUI 只展示配置单/录入凭据，不持有管理员凭据 |
| Q12 | `sub=user.Name` 身份漂移 | 以 `sub` 为身份键，`unified_id` 为业务账号别名；变更走人工合并 |
| Q13 | 反代 Host 导致 issuer 不一致 | 部署检查：discovery `issuer` 必须等于对外访问 URL；禁止用内网服务名 |
| Q14 | 显示名冲突 / 缺 email | 冲突时追加 `unified_id` 后缀；email 可空，不作必填 |

---

## 13. 基于 `intellect-auth` 的完善清单

### 13.1 P0（不补则"配了也登不上/不安全"）

| # | 缺口 | 完善项 | 落点 |
|---|------|--------|------|
| P0-1 | 现有 discovery 是假解析 | 真实解析并持久化端点 | team `oidc_discovery.py` |
| P0-2 | issuer 子路径/域名不一致 | 强制 issuer 字符串完全一致；禁止内网服务名拉取 | team + UI 校验 |
| P0-3 | 未验签 | RS256 JWKS 验签 + `iss/aud/exp/nonce` | team `oidc_verify.py` |
| P0-4 | 应用 scopes 精确校验 | 配置单列出 `openid profile email`；保存时提示必须与 IdP 应用一致 | UI 配置单 |
| P0-5 | Redirect URI 精确匹配 | 只读展示 + 复制；保存前提示去 IdP 登记 | UI |
| P0-6 | `tokenFormat` 不含扩展 claim | 需要 `groups`/`unified_id` 时要求 `JWT` 或 `JWT-Custom` + `tokenFields` | UI 配置单 + 文档 |
| P0-7 | `sub` 语义 | 以 `sub=user.Name` 作为身份键；`unified_id` 作为业务账号展示 | team claim 映射 |

### 13.2 P1（体验与安全加固）

| # | 缺口 | 完善项 | 落点 |
|---|------|--------|------|
| P1-1 | 无单点登出（本期做） | 调用 `end_session_endpoint` + `post_logout_redirect_uri` | team + UI |
| P1-2 | 无自动注册（可选） | DCR；组织开启后一键注册 | webui API + UI |
| P1-3 | 无健康检查 | discovery/JWKS/issuer/alg 检查面板 | UI + API |
| P1-4 | 密钥轮换无流程 | 文档化轮换步骤 + `verified_at` 提示 | 文档 |
| P1-5 | CA/内网 | `ca_bundle`、`verify_tls`、`allow_private_network` | team + UI |
| P1-6 | 组信息未使用（本期做） | `groups`→全局成员角色映射 + 审计 | team + UI |
| P1-7 | 停用用户无感知 | 会话 TTL + 下次登录校验；SCIM 另立方案 | 产品/安全 |

### 13.3 P2（可选）

- 多组织/多租户映射（`intellect-auth` organization ↔ WebUI team）。
- 令牌代持（若 WebUI 需代调 `inference:invoke`）。
- 审计看板（按 Provider 统计登录成功/失败）。
- 自动同步 IdP 应用配置（需管理 API 凭据，风险高，暂不做）。

### 13.4 `intellect-auth` 接入检查清单

上线前逐条确认：

1. `https://<host>/auth/.well-known/openid-configuration` 可达，`issuer` 与 WebUI 配置**完全一致**（含 `/auth`，无尾斜杠）。
2. 应用 `redirectUris` 包含 WebUI 展示的完整回调地址（协议/主机/端口/挂载路径一致）。
3. 应用 `scopes` 包含 `openid profile email`（非空时逐项精确校验）。
4. `grantTypes` 含 `authorization_code`；`isShared=false`；`tokenSigningMethod=RS256`。
5. 需要 `groups`/`unified_id` 时，`tokenFormat` 为 `JWT` 或 `JWT-Custom`，且 `tokenFields` 含 `Name/DisplayName/Email/Groups/UnifiedId`。
6. WebUI 主机可访问 discovery、token、userinfo、JWKS；内网/自签 CA 已配置。
7. 反向代理透传 `Host`，且浏览器、WebUI、`intellect-auth` 使用同一对外 origin。
8. 客户端认证方式（basic/post）与应用配置一致。
9. 登出若启用，`post_logout_redirect_uri` 已在 `redirectUris` 中。
10. DCR 若启用，组织 `dcrPolicy` 已显式开启，并知晓开放注册风险。

---

## 14. 详细设计补充

### 14.1 `groups` → 成员角色映射

#### 14.1.1 目标与边界

- 把 `intellect-auth` 的 `groups` claim 映射为 WebUI **全局成员角色**：`owner` / `admin` / `member` / `guest`。
- 不映射 Team/Project 级角色（`leader`/`member`、`owner`/`member`），避免与现有团队审批流冲突。
- 映射在**登录时**执行；不在后台定时同步。
- 默认不授予高权限：未命中任何规则时使用 `default_role`（默认 `member`）。

#### 14.1.2 配置结构（存 `tenant_config.role_mapping`）

```json
{
  "enabled": true,
  "default_role": "member",
  "allow_owner": false,
  "on_missing_groups": "keep",
  "rules": [
    {"group": "intellect-owners",  "role": "owner"},
    {"group": "intellect-admins",  "role": "admin"},
    {"group": "intellect-members", "role": "member"},
    {"group": "intellect-guests",  "role": "guest"}
  ]
}
```

| 字段 | 说明 |
|------|------|
| `enabled` | 关闭时完全按现有流程，不修改成员角色 |
| `default_role` | 新成员默认角色；已有成员在 `on_missing_groups=default` 时使用 |
| `allow_owner` | 是否允许映射出 `owner`；默认 `false` |
| `on_missing_groups` | `keep`：无 groups claim 时保留现状；`default`：回落到 `default_role` |
| `rules[].group` | `intellect-auth` 组名，精确匹配（区分大小写） |
| `rules[].role` | `owner/admin/member/guest` |

#### 14.1.3 计算与优先级

1. 解析 `groups`：支持 JSON 数组、逗号分隔字符串、单个字符串；去空、去重、trim。
2. 逐条匹配规则；**取最高权限**：`owner > admin > member > guest`。
3. 结果：
   - 命中：`target_role = 最高权限规则`
   - 未命中且 `on_missing_groups=default`：`target_role = default_role`
   - 未命中且 `on_missing_groups=keep`：不修改
4. 安全护栏：
   - `target_role == "owner"` 且 `allow_owner != true` → 降级为 `admin` 并记 warning。
   - 若目标是最后一个 `owner` 且 `target_role != "owner"` → **拒绝降级**，记 warning。
   - 管理员手工改过的角色：`tenant_config.role_mapping.lock_manual=true` 时不被登录覆盖（可选）。
5. 仅当 `target_role != 当前角色` 时才写库，避免无意义更新与审计噪音。

#### 14.1.4 写入路径

- 新增 `MembershipStore.sync_role_from_idp(member_id, role, *, actor, groups, provider_id)`：
  - 校验角色枚举；
  - 执行上述护栏；
  - 更新 `members.role`；
  - 写审计 `member_admin_audit_log`（`action=role_sync`，`actor=oidc:<provider_id>`，记录命中组与旧/新角色，不记录 token）。
- 不直接复用 `set_member_role(actor_role="system")`，避免绕过 RBAC 且无审计。
- 新成员首次登录：先按现有 `auto_provision` 创建（默认 `member`），再执行映射；不允许首次即创建为 `owner`。

#### 14.1.5 会话与撤销

- 角色变更只影响**下一次请求**的权限判断（角色从 DB 读取），无需重新登录。
- 用户被移出高权限组后：
  - 下次登录立即降级；
  - 当前会话的权限在下次请求即按新角色生效（因为每次授权都读 DB）；
  - 如需强制踢出，P1 提供"撤销该成员全部会话"（现有能力）。
- `groups` 缺失与 `groups=[]` 区分：缺失按 `on_missing_groups`；空数组视为"无组"。

#### 14.1.6 Claim 前提

- `groups` 仅在 `tokenFormat=JWT` 或 `JWT-Custom` 且 `tokenFields` 含 `Groups` 时出现；`JWT-Standard` 不含。
- UI 在角色映射开启时检查该前提，不满足则阻断并提示修改应用配置。
- 不读取 `isAdmin` claim 直接提权；只认显式组规则。

#### 14.1.7 UI

- Provider 编辑页新增"角色映射"折叠区：
  - 开关、默认角色、`allow_owner`、`on_missing_groups`；
  - 规则行：组名（文本）+ 角色（下拉），支持增删；
  - 风险提示：`owner` 映射需二次确认；
  - "用当前 groups 试算"输入框，展示命中结果（不落库）。
- 成员详情页显示"角色来源：手动 / OIDC 组映射"与最近同步时间。

#### 14.1.8 测试

- 规则优先级、未知组、空数组、缺失 claim、`keep/default` 分支。
- `owner` 未授权时降级、最后一个 owner 不被降级。
- 审计记录字段完整且无 token。
- 组名大小写/空格/重复。
- `JWT-Standard` 无 groups 时的提示与不生效。

---

### 14.2 单点登出（RP-Initiated Logout）

#### 14.2.1 目标

WebUI 登出时，除清理本地成员会话外，同时结束 `intellect-auth` 的 SSO 会话，避免"退出 WebUI 后仍被其他应用自动登录"。

#### 14.2.2 流程

```
浏览器                 WebUI 后端                    intellect-auth
  | 点击退出               |                              |
  |-- POST /api/members/oauth/logout -->|                |
  |                       | 1. 查当前 member_session.platform
  |                       | 2. 取 provider 的 end_session_endpoint
  |                       | 3. 生成 state（随机，存 cookie）
  |                       | 4. 清本地会话 + cookie
  |<-- {logout_url} ------|                              |
  |-- 302 logout_url?client_id=&post_logout_redirect_uri=&state= -->|
  |                       |                              | 清 SSO 会话
  |<-- 302 post_logout_redirect_uri?state= --------------|
  | 显示已退出页           |                              |
```

#### 14.2.3 参数与端点

- 端点：discovery 的 `end_session_endpoint`（`intellect-auth` 为 `/auth/api/logout`），**不得自行拼接**。
- 参数：
  - `client_id`：当前 Provider 的 client_id（无 `id_token_hint` 时 IdP 用它定位应用并校验回调）。
  - `post_logout_redirect_uri`：WebUI 退出落地页，必须在应用 `redirectUris` 白名单内。
  - `state`：随机值，落地页校验后清除；防 CSRF/开放重定向辅助。
  - `id_token_hint`：v1 不强制；不持久化 id_token，降低泄露面。
- 若 discovery 无 `end_session_endpoint`：仅本地登出，前端直接回登录页。

#### 14.2.4 本地登出顺序

1. 先调用 IdP 登出 URL 的**构建接口**（不跳转），拿到 URL；
2. 清理本地成员会话（`DELETE /api/members/session` 等价逻辑）；
3. 清理 WebUI 访问密码 cookie；
4. 浏览器跳转 IdP 登出 URL；
5. IdP 回跳后展示"已退出"，不自动登录。

任何一步失败都以**本地登出成功**为准，IdP 登出失败只记 warning，不把用户留在半登录状态。

#### 14.2.5 Provider 选择

- 从 `member_sessions.platform`（`oauth:<provider_id>`）确定当前登录来源。
- 若同时绑定了多个身份，优先当前会话来源；没有则只做本地登出。
- 非 OIDC Provider（GitHub 等）不显示"同时退出统一认证"。

#### 14.2.6 白名单与安全

- `post_logout_redirect_uri` 只允许本站固定路径（如 `/login?signed_out=1`），不接受请求参数传入。
- IdP 侧仍需把该 URI 加入应用 `redirectUris`；未加入时 IdP 会拒绝并返回错误。
- `state` 与 cookie 比对失败：仍展示已退出页，但记录 warning。
- 禁止把 `logout_url` 做成开放重定向：只允许 discovery 返回的 origin。

#### 14.2.7 UI

- 退出确认弹窗增加复选框："同时退出统一认证（intellect-auth）"，默认勾选（仅 OIDC 会话时显示）。
- 未勾选：只清本地会话，回登录页。
- 登出落地页：`/login?signed_out=1`，显示"已退出统一认证"。

#### 14.2.8 测试

- 有 `end_session_endpoint`：构建 URL 参数完整、state 正确、回跳落地页。
- 无 `end_session_endpoint`：本地登出正常。
- IdP 返回错误/不可达：本地会话已清、提示可读。
- `post_logout_redirect_uri` 不在白名单：IdP 拒绝时前端提示。
- 非 OIDC 会话：不显示复选框。

---

### 14.3 启用 DCR（动态客户端注册）详解

#### 14.3.1 是什么

`intellect-auth` 实现 RFC 7591/7592：WebUI 可调用 `POST /auth/api/oauth/register` 自助创建 OIDC 客户端，无需 IdP 管理员提供 client_id/secret。

#### 14.3.2 前置条件

1. 组织 `dcrPolicy` 已开启（`intellect-auth` 默认 `disabled`，见 [oauth_dcr.go](file:///workspace/intellect-auth/object/oauth_dcr.go#L84-L90)）。
2. discovery 暴露 `registration_endpoint`。
3. WebUI 后端可访问该端点（网络与 TLS/CA）。
4. 组织 `defaultTokenFormat` / `defaultTokenFields` 已按需要配置（DCR 创建的应用继承它们）。
5. 明确接受"开放注册"风险：任何能访问该端点的人都能创建客户端。

#### 14.3.3 注册请求

```http
POST https://ai.wust.edu.cn/auth/api/oauth/register?organization=dev
Content-Type: application/json

{
  "client_name": "Intellect WebUI",
  "redirect_uris": ["https://ai.wust.edu.cn/intellect/api/members/oauth/callback"],
  "grant_types": ["authorization_code"],
  "response_types": ["code"],
  "token_endpoint_auth_method": "client_secret_basic",
  "application_type": "web",
  "scope": "openid profile email"
}
```

> `scope` 字段在 `intellect-auth` 当前实现中**不会写入应用 Scopes**；创建出的应用 `Scopes=[]`（表示不限制 scope）。这是 DCR 与手工创建的关键差异。

#### 14.3.4 响应

```json
{
  "client_id": "xxxxxxxx",
  "client_secret": "yyyyyyyy",
  "client_id_issued_at": 1730000000,
  "client_secret_expires_at": 0,
  "client_name": "Intellect WebUI",
  "redirect_uris": ["..."],
  "grant_types": ["authorization_code"],
  "token_endpoint_auth_method": "client_secret_basic",
  "registration_client_uri": "https://ai.wust.edu.cn/auth/api/oauth/register/xxxxxxxx",
  "registration_access_token": "zzzzzzzz"
}
```

- `client_secret_expires_at=0` 表示不过期。
- `registration_access_token` 用于后续 GET/PUT/DELETE（RFC 7592），必须加密存储，不返回前端。

#### 14.3.5 DCR 创建出的应用属性（当前实现）

| 属性 | 值 | 影响 |
|------|-----|------|
| owner / name | `admin` / `dcr_<random>` | WebUI 无法用名称管理，只能靠 client_id |
| organization | 请求 `?organization=`，默认 `built-in` | 必须显式传组织 |
| scopes | `[]` | 不限制 scope；无法通过 DCR 精确收紧 |
| tokenFormat / tokenFields | 继承组织默认 | 若默认 `JWT-Standard`，无 `groups`，角色映射失效 |
| grantTypes | 请求值，仅允许 authorization_code / refresh_token / device_code | 浏览器登录足够 |
| expireInHours / refreshExpireInHours | 168 / 168 | 可按组织默认调整 |
| category / type | Agent / MCP | 仅元数据 |
| redirectUris | 请求值 | 仍需与 WebUI 完全一致 |

#### 14.3.6 后续管理能力

- RFC 7592 支持更新：`client_name`、`redirect_uris`、`grant_types`、`logo_uri`、`client_uri`、`tos_uri`。
- **不能**通过 DCR 更新 `scopes`、`tokenFormat`、`tokenFields`；需要 IdP 管理员在管理台调整。
- 删除：`DELETE {registration_client_uri}` + Bearer registration token。
- 若 registration token 丢失，只能由 IdP 管理员删除应用。

#### 14.3.7 安全风险与控制

| 风险 | 控制 |
|------|------|
| 开放注册（任何人可建 client） | 组织默认 disabled；仅在受控网络/明确需求时开启；监控注册审计 |
| scope 不受限 | DCR 仅用于 WebUI 登录；不发放高价值 scope；必要时改手工创建 |
| tokenFormat 继承组织默认 | 开启 DCR 前把组织默认设为 `JWT`/`JWT-Custom` + 所需 `tokenFields` |
| registration token 泄露 | 加密存储；不写日志、不回显；丢失即删除重建 |
| secret 不过期 | 纳入轮换计划；记录 `verified_at` |
| 应用归属 admin | 由 IdP 管理员定期审计 `dcr_*` 应用 |

#### 14.3.8 WebUI 交互

- "自动注册（DCR）"按钮仅在 discovery 暴露 `registration_endpoint` 时显示。
- 点击后：二次确认（说明开放注册与 scope 不受限）→ 调用后端 → 展示 client_id、回调地址、应用属性 → 自动测试 discovery → 可选立即启用。
- 失败错误映射：
  - `dynamic client registration is disabled for this organization` → "组织未开启 DCR，请改用接入配置单"。
  - `invalid_redirect_uri` → "回调地址不合法"。
  - `organization not found` → "组织参数错误"。
- 成功后 `client_source=dcr`，页面提示"该客户端由 DCR 创建，scopes/tokenFormat 受组织默认值约束"。

#### 14.3.9 建议

- 当前 `init_data.json` 中 `dev` / `wust` 组织默认 `defaultTokenFormat=JWT`、`defaultTokenFields=[]`，因此 DCR 创建的应用默认会带 `groups`/`unified_id`；若某个环境改成 `JWT-Standard`，该结论不成立。
- **v1 默认手工创建**；DCR 作为 P1 可选，只在以下条件同时满足时开启：
  1. 组织明确需要 WebUI 自助接入；
  2. 组织默认 tokenFormat/tokenFields 已满足 `groups`/`unified_id` 需求；
  3. 网络边界受控，且接受开放注册风险；
  4. 有 `dcr_*` 应用审计与清理机制。

---

### 14.4 `intellect-auth` 应用由谁创建

#### 14.4.1 责任矩阵（RACI）

| 活动 | IdP 管理员/运维 | WebUI Owner | 安全 | 发布/平台 |
|------|------------------|-------------|------|-----------|
| 创建/修改 Application | **R/A** | C | C | I |
| 登记 Redirect URI / scopes / tokenFields | **R/A** | C | C | I |
| 提供 client_id/secret | **R** | I | I | I |
| 在 WebUI 录入并测试 | I | **R/A** | I | I |
| 启用 OIDC 登录 | C | **R/A** | C | I |
| 角色映射策略审批 | C | C | **A** | I |
| 密钥轮换 | **R/A** | R | C | I |
| 停用/删除应用 | **R/A** | R | C | I |
| DCR 组织策略开启 | **R/A** | I | **A** | I |

> 结论：应用由 **IdP 管理员/运维** 创建；WebUI Owner 只负责录入、验证与启用，**不持有 IdP 管理员凭据**。

#### 14.4.2 手工创建流程（v1 默认）

1. **WebUI Owner** 在 OIDC 表单填写 issuer（如 `https://ai.wust.edu.cn/auth`）、回调地址，点击"生成接入配置单"。
2. 配置单包含：
   - Application JSON（clientId、grantTypes、redirectUris、scopes、tokenFormat、tokenFields、RS256、isShared=false）；
   - 回调地址全文；
   - 所需 scopes；
   - 是否启用角色映射及所需 `tokenFields`。
3. **IdP 管理员** 登录 `intellect-auth` 管理台，在目标组织下创建应用，粘贴配置单；检查 Redirect URI 一字不差。
4. **IdP 管理员** 通过安全渠道（密钥管理器/一次性链接）把 `client_id` / `client_secret` 交给 WebUI Owner；禁止聊天/邮件明文。
5. **WebUI Owner** 录入并点击"测试 Discovery"→ 保存 → 启用。
6. 双方共同验证：登录、claims、角色映射、登出。
7. 记录变更：应用名、client_id、环境、创建人、时间、Redirect URI。

#### 14.4.3 环境与命名

- 每个环境（dev/staging/prod）独立应用与 secret，禁止复用。
- 命名建议：`intellect-webui-<env>`，clientId `ia-intellect-webui-<env>`。
- 组织选择：与用户来源一致（如 `dev`/`wust`），不要使用 `built-in` 除非明确。
- `isShared=false`，保证 `aud=client_id`。

#### 14.4.4 密钥轮换

`intellect-auth` 应用只有一个 `clientSecret`，无并行双 secret：
1. 在 IdP 生成新 secret；
2. 立即在 WebUI 更新（旧 secret 随即失效）；
3. 测试 Discovery + 登录；
4. 失败则回滚 IdP secret（需 IdP 管理员配合）。
- 建议在低峰窗口执行，并提前通知在线用户。
- 若要求零中断，可创建新应用做蓝绿切换（成本更高，非默认）。

#### 14.4.5 停用与离职

1. WebUI 先 Disable Provider（停止新登录）；
2. IdP 管理员删除/禁用应用；
3. 撤销该应用签发的 token（revocation）；
4. WebUI 保留成员与身份记录用于审计；
5. DCR 创建的应用由 IdP 管理员定期清理。

#### 14.4.6 DCR 模式下的责任变化

- IdP 管理员：只负责开启组织 `dcrPolicy`、配置组织默认 tokenFormat/tokenFields、监控 `dcr_*` 应用。
- WebUI Owner：自助注册、保存 registration token、启用/停用。
- 安全：审批 DCR 开启，定期审计注册列表与 scope 使用。

---

## 15. 定稿确认

已按评审建议确认，作为实施基线：

- [x] 产品：多 Provider、每 Provider Enable、上限 20、单点登出本期做、`groups` 角色映射 P1
- [x] 安全：默认禁私网/明文、v1 强制验签、角色映射护栏、DCR 风险与条件
- [x] 架构：复用 `oauth_providers`、无 schema 变更、三方职责矩阵
- [x] IdP/运维：应用由 IdP 管理员创建、Redirect URI 登记、密钥轮换流程
- [x] 发布：`intellect-team` 先行，`intellect-webui` 随后
- [x] 测试：第 10 节与 §14 验收范围

> 本文件为定稿方案，不含业务代码改动；下一步按任务清单进入实施。
