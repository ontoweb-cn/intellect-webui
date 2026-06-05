# WebUI OAuth 统一平台对接 — 实施记录

**日期**: 2026-06-02

## 概述

基于 `intellect-agent/docs/plans/oauth-unified-platform.md` 的统一 OAuth 平台设计，WebUI 完成了成员 OAuth 的紧急修复、平台对接、以及 Settings 管理面板的完整实现。

## 当前架构

### API 端点

| Method | Path | 功能 | 鉴权 |
|--------|------|------|------|
| `GET` | `/api/oauth/providers` | 列出所有 OAuth provider（含 logo、配置状态） | 成员登录 |
| `POST` | `/api/oauth/providers` | 添加自定义 provider | owner (Action.ADMIN) |
| `PUT` | `/api/oauth/providers/{id}` | 更新 provider 配置 | owner (Action.ADMIN) |
| `PUT` | `/api/oauth/providers/{id}/logo` | 上传 Logo (SVG/PNG) | owner (Action.ADMIN) |
| `DELETE` | `/api/oauth/providers/{id}` | 删除自定义 provider | owner (Action.ADMIN) |
| `GET` | `/api/members/oauth/providers` | 前端兼容端点（扩展字段） | 公开 |
| `GET` | `/api/members/oauth/authorize` | PKCE 授权启动 | 公开 |
| `GET` | `/api/members/oauth/callback` | OAuth 回调处理 | 公开 |
| `POST` | `/api/members/me/identities/link` | 身份链接 | 成员登录 |
| `DELETE` | `/api/members/me/identities/{p}/{e}` | 身份解绑（带守卫） | 成员登录 |

### Provider 来源优先级

```
1. DB (oauth_providers 表)     ← 9 个内置 + 自定义 provider
2. config.yaml                 ← 向后兼容
3. OAuthEngine 内置硬编码      ← 最终回退
```

### 双引擎状态

| 代码路径 | 使用的 API | 说明 |
|---------|-----------|------|
| Provider 列表 | `OAuthEngine.list_providers()` | DB 驱动，支持自定义 |
| OAuth 授权/回调 | `members_oauth.*` | 文件存储 state，跨请求持久化 |
| 身份管理 | `members_oauth.format_member_identities()` + 本地绑定 | `link_member_id` 直接调用 `store.bind_identity()` |

## Settings 管理面板

### 功能

- **3 个 TAB**：登录认证 / 基座模型 / 服务认证
- **Provider 卡片**：Logo（内置 SVG + 上传）、名称、Auth Flow、配置状态（已配置/不完整/未配置）、启用/禁用
- **动态表单**：根据 Auth Flow 类型显示不同字段
  - pkce_loopback: client_id, client_secret, authorize_url, token_url, userinfo_url, scopes
  - oidc_discovery: client_id, client_secret, oidc_discovery_url, scopes
  - device_code: client_id, client_secret, device_code_url, token_url, scopes
  - trusted_header: header_name, map_mode
- **Logo 管理**：9 个内置品牌 SVG + 上传 PNG/SVG 文件
- **Enable/Disable 开关**：即时切换
- **编辑/删除**：内置 provider 不可删除

### 权限

- 管理面板仅 owner 可见（后端 `Action.ADMIN` 鉴权）
- 所有 CRUD 操作需 CSRF 保护
- POST/PUT/DELETE 在 CSRF 检查之后才分派

## 安全增强

| 措施 | 位置 | 说明 |
|------|------|------|
| Admin 鉴权 | `api/oauth_providers.py` | CRUD 操作需 `Action.ADMIN`（仅 owner） |
| CSRF 保护 | `api/routes.py` | POST 移到 CSRF 检查之后 |
| Open redirect 防护 | `api/members.py` | `_sanitize_return_to` 拒绝外部 URL |
| Host 头清洗 | `api/members.py` | `split(",")[0].strip()` |
| 身份解绑守卫 | `api/members.py` | 最后身份 + 无密码 → 403 |
| PKCE 强制 | OAuth 流程 | `generate_pkce_pair()` |
| 异常日志 | 5 处 `except Exception` | `logger.exception()` |

## 修改文件清单

### 新建

| 文件 | 说明 |
|------|------|
| `api/oauth_providers.py` | Provider CRUD API + Logo 上传 |
| `static/oauth-providers.js` | Settings 管理面板（TAB/动态表单/Logo） |

### 修改

| 文件 | 说明 |
|------|------|
| `api/members.py` | 重写 6 个 OAuth handler + 本地辅助函数 + `link_member_id` 绑定 |
| `api/routes.py` | 4 条 OAuth provider 路由 + CSRF 修复 |
| `static/index.html` | 侧边栏 + 内容面板 + script 标签 |
| `static/panels.js` | `switchSettingsSection` 路由 + `loadProvidersPanel` 性能优化 |
| `static/i18n.js` | 54 个新增 EN/ZH 翻译键 |
| `static/style.css` | TAB 导航 + Logo 容器样式 |
| `static/login.js` | 嵌入 context 复用（消除重复 fetch） |
| `static/member-auth.js` | 登出并行化 + 使用原生 `fetch()` |

### Agent 修改

| 文件 | 说明 |
|------|------|
| `agent/membership.py` | `force_password_reset()` 清除 lockout + `set_member_role` raise ValueError |

## 已知限制

1. OAuth 流程未完全迁移到 OAuthEngine（session 持久化待解决）
2. ~~`registration_token` 未传递~~ — ✅ `create_oauth_state(registration_member_id=…)` + WebUI authorize query param
3. ~~模型 OAuth (`api/oauth.py`) 未与 `oauth_providers` 表集成~~ → **W4** ✅；全面弃用 `auth.json` → [**auth-json-deprecation-pr-plan.md**](auth-json-deprecation-pr-plan.md)（W5–W7）

**后续：** 成员登录 OAuth 迁为 DB 唯一真源（内置企微/钉钉/飞书目录 + `intellect setup` 种子 + 废弃 YAML `providers`）见 [`oauth-db-only-migration-pr-plan.md`](oauth-db-only-migration-pr-plan.md)（stub → intellect-agent 主文档 §3–§4、PR-A0）。
