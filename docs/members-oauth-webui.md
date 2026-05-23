# Members and OAuth in Intellect WebUI

WebUI implements multi-user / multi-team features by **embedding** the
intellect-agent membership stack on port **9119**. It does **not** proxy to
`intellect dashboard` on port 9009.

## Login modes (`/login`)

| Mode | Config | `/login` shows |
|------|--------|----------------|
| **Single-user** | `members.enabled: false` | WebUI access password only (if configured). No Member OAuth. |
| **Multi-user** | `members.enabled: true` | Member OAuth + invite redeem. Production hosts: OAuth/redeem only. |
| **Multi-user (localhost)** | same + browser on `localhost` / `127.0.0.1` | Above **plus** local dev form: member id + WebUI access password. |

In multi-user mode, a valid **member session** (OAuth or redeem) satisfies the
WebUI gate on non-localhost hosts — the shared WebUI password is **not**
required in production even if it is still configured.

Single-user mode never shows member sign-in. Multi-user mode redirects unsigned
users from the main app to `/login` instead of an in-app overlay.

Public API for the login page: `GET /api/auth/login-context`.

## Enable in `config.yaml`

```yaml
members:
  enabled: true
  teams:
    enabled: true
  profile_admins:
    - alice
  oauth:
    enabled: true
    # Public URL of this WebUI (required behind reverse proxies):
    callback_base_url: http://127.0.0.1:9119
    providers:
      - id: github
        # ... provider fields per agent docs
      - id: feishu
        client_id: cli_xxxxxxxx
        client_secret_env: FEISHU_OAUTH_APP_SECRET
        domain: feishu          # feishu (China) or lark (international)
        # scopes:               # optional; grant in Feishu developer console first
        #   - contact:user.base:readonly
```

Bootstrap once:

```bash
intellect members bootstrap
```

## OAuth callback URL

The IdP redirect URI must be:

```text
{members.oauth.callback_base_url}/api/members/oauth/callback
```

Example for local WebUI on port 9119:

```text
http://localhost:9119/api/members/oauth/callback
```

**Gitee / GitHub / Feishu:** the redirect URI must match **exactly** (scheme, host, port). `localhost` and `127.0.0.1` are different — register `http://localhost:<port>/api/members/oauth/callback` for local dev. WebUI canonicalizes loopback `127.0.0.1` → `localhost` in the OAuth `redirect_uri` so either browser address works when Gitee is registered with `localhost`.

**Feishu / Lark:** create a **web app** at [open.feishu.cn](https://open.feishu.cn) (or [open.larksuite.com](https://open.larksuite.com) for `domain: lark`). Under **Security settings → Redirect URL**, add the callback above. Put the App ID in `client_id` and App Secret in `.env` as `FEISHU_OAUTH_APP_SECRET`. Member login uses invite + OAuth binding (`auto_provision: false` by default); identity is keyed by Feishu `union_id` (fallback `open_id`).

`members.oauth.callback_base_url` is the **origin only** (e.g. `http://localhost:9119`), not the full callback path. WebUI strips a mistaken full path suffix if present; on loopback it prefers the browser `Host` when the configured port differs.

Check **Settings → System → Members & OAuth** in WebUI for a live suggestion
based on your current browser origin.

Provider OAuth (Settings → Providers, LLM keys) is separate from **member**
OAuth (who is logged into WebUI).

## UI entry points

| Feature | Location |
|---------|----------|
| Sign in | **`/login`** — OAuth / redeem; localhost dev picker |
| Active team | Title bar team dropdown + `X-Intellect-Team` on API calls |
| Members admin | **Members** rail panel — invites, API tokens, identities |
| Teams | **Teams** rail panel — join, active team, admin approve |
| Chat context | `INTELLECT_MEMBER` / `INTELLECT_TEAM` injected per request |

See also [`docs/webui-vs-dashboard.md`](webui-vs-dashboard.md).
