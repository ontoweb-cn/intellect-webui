# OAuth 后续任务清单（WebUI）

> Agent 主清单：[intellect-agent/docs/plans/oauth-follow-up-tasks.md](../../../intellect-agent/docs/plans/oauth-follow-up-tasks.md)

**基线：** `v0.4.1` @ `9dea4568`+（W5–W7 `b2575ecb`；跟进清单 `9dea4568`）

---

## 已完成（本仓）

- `api/oauth.py` — DB 持久化 / disconnect 清 pool + tokens  
- `api/onboarding.py` — `_provider_oauth_authenticated` 查 `state.db`  
- `api/members.py` — OAuthEngine 登录流（`login_flow`）  
- `tests/test_oauth_disconnect_pool.py`、`test_oauth_model_tokens_webui.py`、`test_oauth_yaml_migration_banner.py`  
- `static/oauth-providers.js` — Model Auth `has_token`  
- `CHANGELOG.md` — A10 / W7 说明  

---

## 待办

| 任务 | 说明 |
|------|------|
| **联调 §9** | 与 agent 对照 [auth-json §9](auth-json-deprecation-pr-plan.md)（agent 主文档）— 10 项手工 QA 📋 |
| **W0 企业 Provider UI** | ✅ 登录 `logo_svg`；Settings `oauth-providers.js` 消费 API `credential_fields` + `tenant_config` PUT |
| **成员 session 测试** | ✅ `test_member_db_session_sync.py` — CI shard-0 + `intellect-agent` checkout |
| **CSP font-src** | ✅ `helpers.py` + `server.py` — `https://cdn.jsdelivr.net` |
| **注册 OAuth** | ✅ `registration_token` → `create_oauth_state(registration_member_id=…)`；单测 agent + `test_oauth_authorize_passes_registration_token` |
| **环境** | 修复本地 `~/.intellect/webui-test-*/config.yaml` YAML 错误以免 members 测试 ERROR |

---

## 未纳入 OAuth PR 的本地变更

- `static/vault/`、其它 `docs/plans/*` 计划草稿 — 单独 PR 或忽略  
