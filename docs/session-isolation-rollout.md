# 多用户会话隔离 — 上线检查清单

> **适用:** `members.enabled: true` 且已合并 session-member-isolation（A–E + E.6）。  
> **E.1 物理分目录** (`sessions/by-member/`) **暂缓** — 仍共用 `sessions/*.json` + `member_id` 元数据。  
> **关联:** [`plans/session-member-isolation-plan.md`](plans/session-member-isolation-plan.md)、[`members-oauth-webui.md`](members-oauth-webui.md)

---

## 1. 上线前盘点

在目标 profile 的 `INTELLECT_HOME` 下执行（默认 `~/.intellect`）：

```bash
# JSON 侧栏 transcript（WebUI 主读路径）
rg '"member_id":\s*null' ~/.intellect/sessions/*.json 2>/dev/null | wc -l

# 统一审计（JSON + SQLite / PostgreSQL）
intellect members sessions audit-null

# 全量 doctor（含隔离段）
intellect doctor

# 存储后端专项（PG / Redis HA 门禁 + 隔离段）
intellect doctor --storage
```

**期望（strict 模式）:** `audit-null` 与 doctor 均报告 **0** 条未归属会话。若存在遗留 NULL，见 §2。

**PostgreSQL:** `audit-null` / `migrate-ownership` 经 `SessionDB` 读写，与 SQLite 命令相同；勿再手工 `sqlite3 state.db`（PG 部署无该文件）。

---

## 2. 遗留会话迁移

| 场景 | 操作 |
|------|------|
| 单管理员实例，NULL 会话应归 owner | `intellect members sessions migrate-ownership --member-id <hex> [--team-id default] [--dry-run]` |
| 仅预览 | 加 `--dry-run` |
| 归档再 strict | 复制 `sessions/` → `sessions/.archive/pre-members/`，再 migrate |

迁移会同时更新：

- `{INTELLECT_HOME}/sessions/*.json` 的 `member_id`（及可选 `team_id`）
- 活动 session store（`state.db` 或 PostgreSQL `sessions` 表）

---

## 3. 配置核对

```yaml
members:
  enabled: true
  session_isolation:
    legacy_null_visibility: strict   # 默认；勿在生产长期用 legacy_shared_null
    owner_sees_all_sessions: true    # 可选
    admin_sees_all_sessions: false   # 默认
```

Bootstrap 后确认 `members.enabled` 仅在 bootstrap 成功时写入（WebUI Settings 或 `intellect members bootstrap`）。

---

## 4. 功能冒烟（多成员）

在 **两个浏览器 profile**（或普通 + 隐私窗口）各登录不同成员：

| # | 步骤 | 期望 |
|---|------|------|
| 1 | A 新建会话并发一条消息 | 侧栏仅 A 可见；JSON/DB 含 A 的 `member_id` |
| 2 | B 登录同一 WebUI | 侧栏不出现 A 的会话 |
| 3 | B 直接 `GET /api/session?session_id=<A的id>` | **404** |
| 4 | A 登出 → B 登录同浏览器 | 不恢复 A 的 `localStorage` 会话键 |
| 5 | Owner 登录（若 `owner_sees_all_sessions: true`） | 可见全员会话（产品策略） |

自动化回归：`cd intellect-webui && pytest tests/test_session_member_scope.py -q`

---

## 5. OAuth 注册联调（与隔离正交）

注册 OAuth 流将 `registration_token`（hex `member_id`）写入 OAuth state，回调后绑定 IdP 到预创建成员：

1. `POST /api/members/register/pending` → 取 `registration_token`
2. 浏览器打开 `/api/members/oauth/authorize?provider=<id>&registration_token=<token>`
3. 完成 IdP 授权 → 成员激活，可设密码（`password_change_required` 门禁）

Agent 单测：`tests/agent/test_members_oauth.py::TestOAuthState::test_state_with_registration_member_id`  
WebUI 单测：`tests/test_login_oauth_navigation.py::test_oauth_authorize_passes_registration_token`

OAuth DB 弃用联调（与 `auth.json` 无关）：见 agent [`auth-json-deprecation-pr-plan.md`](../../intellect-agent/docs/plans/auth-json-deprecation-pr-plan.md) §9。

---

## 6. 上线后监控

```bash
# 定期或发版后
intellect members sessions audit-null
intellect doctor --storage   # PG + 可选 Redis multi-worker 门禁
```

日志：跨成员访问被拒时 `enforce_session_access` 会打 **warning**（E.5）。

---

## 7. 回滚

- 将 `legacy_null_visibility` 临时设为 `legacy_shared_null`（**不推荐长期**）
- 或关闭 `members.enabled`（单用户模式）
- 勿删除已 stamp 的 `member_id` — 回滚可见性即可
