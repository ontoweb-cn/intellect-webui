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
| **联调 §9** | 与 agent 对照 [auth-json §9](auth-json-deprecation-pr-plan.md)（agent 主文档） |
| **W0 企业 Provider UI** | 登录/注册：`member-oauth-providers.js` 已优先 `logo_svg`；Settings Model Auth 动态 `credential_fields` 仍待做 |
| **成员 session 测试** | `tests/test_member_db_session_sync.py` — 单元 5 项 ✅；members 集成套件待修本地 YAML |
| **注册 OAuth** | `registration_token` 需 agent `create_oauth_state` 扩展 |
| **环境** | 修复本地 `~/.intellect/webui-test-*/config.yaml` YAML 错误以免 members 测试 ERROR |

---

## 未纳入 OAuth PR 的本地变更

- `static/vault/`、其它 `docs/plans/*` 计划草稿 — 单独 PR 或忽略  
