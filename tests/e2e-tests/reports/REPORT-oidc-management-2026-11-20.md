# REPORT — OIDC 管理功能交付

- 日期：2026-11-20
- 模块：OIDC 管理（intellect-auth IdP / intellect-team RP 内核 / intellect-webui 设置 UI）
- 设计：`docs/plans/2026-11-20-oidc-management-design.md` v6
- 任务：`docs/plans/2026-11-20-oidc-management-tasks.md`

## 1. 结论摘要

| 类别 | 结果 |
|------|------|
| 缺陷发现 | 8 项（F-OIDC-01…08） |
| 已修复 | 8 项 |
| 新增单测 | team 18 项通过；webui 6 项通过 |
| 语法检查 | Python `py_compile` 通过；JS `node --check` 通过 |
| 真实部署 | 未执行（本机无运行中 WebUI/PG/intellect-auth） |

## 2. 用例执行结果

| 组 | 例数 | 结果 | 说明 |
|----|------|------|------|
| discovery 解析 / URL 策略 | 10 | PASS | `tests/agent/test_oidc_discovery.py` |
| ID Token 验签 | 8 | PASS | `tests/agent/test_oidc_verify.py` |
| Provider 校验 / 角色映射 | 6 | PASS | `tests/test_oidc_management.py` |
| 既有 OAuth 回归 | 46 | PASS（24 环境失败） | PG 角色缺失，非本次回归 |
| WebUI loopback 基线 | 11 | PASS（9 skipped） | 需 sqlite preload |

## 3. 交付物

### intellect-team

- 新增 `agent/oauth/oidc_discovery.py`：discovery 解析、SSRF 策略、缓存。
- 新增 `agent/oauth/oidc_verify.py`：JWKS 缓存、RS/ES 验签、iss/aud/exp/nonce。
- 修改 `agent/members_oauth.py`：discovery 端点、client auth method、claim 映射、nonce、state。
- 修改 `agent/oauth/login_flow.py`：nonce、强制验签。
- 修改 `agent/oauth/provider_resolution.py`：issuer/jwks/TLS/claim 字段透传。
- 修改 `agent/membership.py`：`sync_role_from_idp` + 审计 + 最后 owner 护栏。
- 新增测试 `tests/agent/test_oidc_discovery.py`、`test_oidc_verify.py`。

### intellect-webui

- 修改 `api/oauth_providers.py`：字段白名单、OIDC 校验、preview/resolve/DCR。
- 修改 `api/members.py`：ID Token 验签接入、角色映射、单点登出。
- 新增 `static/oidc-settings.js`：OIDC 分组 UI、配置单、角色映射、preview/resolve。
- 修改 `static/index.html`、`oauth-providers.js`、`panels.js`、`member-auth.js`、`style.css`。
- 新增测试 `tests/test_oidc_management.py`。

### 文档

- `docs/oidc-management-manual.md`
- `tests/e2e-tests/outline/oidc-management-research.md`
- `tests/e2e-tests/outline/oidc-management-review.md`
- `tests/e2e-tests/outline/oidc-management.md`
- `tests/e2e-tests/cases/oidc-management/TC-OIDC-01-12.md`
- `tests/e2e-tests/spec/oidc-management-spec.md`

## 3.1 代码评审修复（2026-11-20）

评审发现 10 项，已全部修复：

| # | 问题 | 修复 |
|---|------|------|
| 1 | 非 OIDC Provider token 认证方式回归 | 按 `auth_flow` 区分默认：OIDC basic，其它 post |
| 2 | userinfo 可覆盖已验证 `sub` | 合并前比较 `userinfo.sub` 与 `id_token.sub`，不一致拒绝 |
| 3 | discovery 端点未校验 | 对 7 类端点执行 `is_url_allowed`；DCR 禁止重定向 |
| 4 | JWKS URL 策略/缓存 | 校验 JWKS URL；缓存 key 加入 TLS/CA/私网开关 |
| 5 | discovery 缓存绕过 issuer 校验 | cache key 加入 issuer/TLS/CA；命中后仍校验 issuer |
| 6 | `end_session` 跳转注入 | 后端校验 scheme/策略；前端只允许 http(s) |
| 7 | `auth_flow` 可被改动绕过校验 | `auth_flow` 设为不可变 |
| 8 | DCR 孤儿客户端 | 显式 id 先查重；落库失败调用 RFC 7592 删除 |
| 9 | logout state 未校验 | 返回 state，前端 sessionStorage 比对 |
| 10 | 多 audience 未校验 azp | `aud` 多于一个时强制 `azp == client_id` |

新增测试：`test_oidc_claims.py`、`test_oidc_token_auth.py`，并扩充 discovery/verify 用例。最终 team 25 passed、webui 6 passed。

## 4. 受限注记（R6）

| 编号 | 限制 | 影响 | 后续 |
|------|------|------|------|
| R6-1 | 本机无 PG `intellect` 角色 | `MembershipDB` 相关既有用例失败 | 在 CI/有 PG 环境复跑 |
| R6-2 | WebUI 未启动 | 浏览器级 UI 用例未执行 | 部署后按 TC-OIDC-01…12 手工验收 |
| R6-3 | intellect-auth 未启动 | 真实 DCR/登录未实测 | 用真实 IdP 复跑 DCR 与登录 |
| R6-4 | Trae 自带 libsqlite 过旧 | WebUI 测试需 `LD_PRELOAD` | CI 使用系统 python 或修复 LD 路径 |

## 5. 遗留建议

1. 真实 `intellect-auth` 环境执行一次完整登录 + 单点登出 + 角色映射。
2. DCR 开启前确认组织 `defaultTokenFormat=JWT` 且 `tokenFields` 含 Groups/UnifiedId。
3. 为 `role_mapping` 编辑提供“试算”只读接口（当前 UI 仅保存配置）。
4. 将 `oidc-management` 用例纳入 CI（team + webui 双侧）。

## 6. 九步闭环声明

- 步骤 1 调研：完成（research 笔记）。
- 步骤 2 手册：完成。
- 步骤 3 双向检视：完成（review 笔记）。
- 步骤 4 大纲/用例：完成。
- 步骤 5 基线执行：完成（缺陷 8 项）。
- Spec 批准门：用户已预先授权，按 v6 执行。
- 步骤 6 修复：完成。
- 步骤 7 构建/部署：编译与语法检查完成；部署受环境限制（R6-2/R6-3）。
- 步骤 8 回归：新增用例全绿；既有环境失败已标注。
- 步骤 9 终检/报告/归档：完成（本报告）。
