# OAuth 后续任务清单（WebUI）

> Agent 主清单：[intellect-agent/docs/plans/oauth-follow-up-tasks.md](../../../intellect-agent/docs/plans/oauth-follow-up-tasks.md)

**基线：** `v0.4.2` @ `9afe875d`+（团队/项目管理员、企业 OAuth E2E、CSP、CI session sync、teams/projects i18n）

---

## 已完成（本仓）

| 项 | 说明 |
|----|------|
| DB OAuth 核心 | `api/oauth.py` — 持久化 / disconnect 清 pool + tokens |
| Onboarding | `api/onboarding.py` — `_provider_oauth_authenticated` 查 `state.db` |
| 成员登录 | `api/members.py` — OAuthEngine + `login_flow` |
| 企业 Provider UI | 登录 `logo_svg`；Settings `oauth-providers.js` — `credential_fields` + `tenant_config` |
| 企业 OAuth E2E | `test_login_feishu_oauth_e2e.py`、`test_login_enterprise_oauth_e2e.py` |
| 注册 OAuth | `registration_token` → `create_oauth_state(registration_member_id=…)` |
| 踢人 / 管理员 UI | `POST …/remove`；`teams.js` / `projects.js` 管理员名册、SOUL、link-team |
| CI | `test_member_db_session_sync.py` — workflow shard-0 + `ONTOWEB/intellect-agent` checkout |
| CSP | `helpers.py` + `server.py` — `font-src` 含 `https://cdn.jsdelivr.net` |
| i18n | teams/projects 块：ja/ko/es/ru/tr/de/it/pt/fr（`test_teams_projects_locale.py`） |
| 测试 | `test_oauth_disconnect_pool.py`、`test_oauth_model_tokens_webui.py`、`test_oauth_yaml_migration_banner.py` |

**近期提交（`v0.4.2`）：** `78a98c53` 踢人/管理员 · `23b12a16` SOUL/link-team/企微钉钉 E2E · `0f76b0a6` CSP/CI · `9afe875d` i18n

---

## 待办

| 任务 | 说明 |
|------|------|
| **联调 §9** | 与 agent 对照 [oauth-qa-signoff.md](../../../intellect-agent/docs/plans/oauth-qa-signoff.md) — **人工 8 项 + 真机 E1–E3** 📋 |
| **i18n 全量 parity** | teams/projects 已补；ja/ko 等仍缺 ~53 个 4 空格 key（成员审计/列表等） |
| **环境** | 修复本地 `~/.intellect/webui-test-*/config.yaml` YAML 错误以免 members 测试 ERROR |
| **规划文档** | `oauth-db-only-migration-pr-plan.md` WebUI stub 与 Settings 现状对齐（文档级） |

---

## P3 可选（不挡发版）

见 agent：[oauth-device-code-msal-p3.md](../../../intellect-agent/docs/plans/oauth-device-code-msal-p3.md) — 设备码流统一、Azure MSAL 原生。

---

## 未纳入 OAuth PR 的本地变更

- `static/vault/`、其它 `docs/plans/*` 计划草稿 — 单独 PR 或忽略
