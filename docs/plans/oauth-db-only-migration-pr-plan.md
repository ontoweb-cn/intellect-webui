# OAuth「只配 DB、不配 YAML」迁移 PR 计划

> **Canonical copy lives in intellect-agent:**  
> [`intellect-agent/docs/plans/oauth-db-only-migration-pr-plan.md`](../../../intellect-agent/docs/plans/oauth-db-only-migration-pr-plan.md)

本文件为 **intellect-webui** 侧 stub。

---

## 修订摘要（2026-06-04）

Agent 主文档新增：

1. **内置登录 Provider 目录** — `agent/oauth/catalog/builtin_providers.json` + `icons/*.svg`
2. **企业微信 / 钉钉 / 飞书** — 作为 `usage=login` 内置行（`oauth2_wecom` / `oauth2_dingtalk` / `oauth2_feishu`）
3. **首次 `intellect setup`** — 与 `SessionDB` v19 迁移时幂等种子到 `oauth_providers`

详见主文档 **§3（数据结构）**、**§4（种子时机）**、**PR-A0**。

---

## WebUI PR 一览

| PR | 要点 | 依赖 |
|----|------|------|
| **W0**（建议） | 登录/Settings 图标优先用 API `logo_svg`；企业 provider 动态凭证表单 | agent **A0** |
| **W1** | 登录流 `OAuthEngine` 解析 | A1 |
| **W2** | authorize/callback 走 engine | A2 |
| **W3** | YAML 迁移横幅（Settings → Auth Services + `GET /api/oauth/providers` `yaml_migration`） | A3 ✅ 已实施 |
| **W4** | 模型 OAuth 接 DB（`has_token`、Codex 双写、disconnect 清 DB） | A4 ✅ |

---

## WebUI 与内置目录的关系

| 现状 | 目标 |
|------|------|
| `static/member-oauth-providers.js` 硬编码 wecom/dingtalk/feishu SVG | 以 `GET /api/members/status` / `/api/oauth/providers` 返回的 `logo_svg` 为主 |
| Settings 表单写死 auth_flow 字段 | 可选消费 API `credential_fields`（agent A0 清单定义） |

**联调：** 新环境只跑 `intellect setup`（无 YAML providers）→ Settings 启用 Feishu 并填 App ID/Secret → `/login` 出现飞书图标且 OAuth 可点。

完整步骤见 agent 主文档 §9。

---

## 后续：`auth.json` 弃用

见 [**auth-json-deprecation-pr-plan.md**](auth-json-deprecation-pr-plan.md)（WebUI stub；canonical 在 intellect-agent）。
