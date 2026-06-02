# Members and OAuth in Intellect WebUI

WebUI implements multi-user / multi-team features by **embedding** the
intellect-agent membership stack on port **9119**. It does **not** proxy to
`intellect dashboard` on port 9009.

## Login and registration

| Mode | Config | Pages |
|------|--------|-------|
| **Single-user** | `members.enabled: false` | **`/login`** — WebUI access password only (if configured). No member OAuth. |
| **Multi-user** | `members.enabled: true` | **`/login`** — tabbed sign-in: OAuth, member id/password, and (on localhost) local dev. **`/register`** — new members via local account (admin approval), OAuth, or invite code (member id, display name, password). |
| **Multi-user (localhost)** | same + browser on `localhost` / `127.0.0.1` | **`/login`** also shows local dev form: member id + WebUI access password. |

In multi-user mode, a valid **member session** (OAuth, password login, or post-registration) satisfies the WebUI gate on non-localhost hosts — the shared WebUI password is **not** required in production even if it is still configured.

Multi-user **`/login`** uses three tabs: **Account** (member id + password), **OAuth** (Gitee/GitHub/etc.), and **Local dev** (localhost only — member id + WebUI access password).

Single-user mode never shows member sign-in. Multi-user mode redirects unsigned users from the main app to `/login` instead of an in-app overlay.

Public APIs:

- `GET /api/auth/login-context` — `/login` page
- `GET /api/auth/register-context` — `/register` page
- `GET /api/members/register/check` — member id / display name availability
- `POST /api/members/register/local` — local self-registration when `local_requires_approval` is true: creates member with `enabled=0`, `registration_pending=1` (password hashed server-side)
- `POST /api/members/register` — invite-code registration (`MembershipStore.register_from_invite`; honors `reserved_member_id` on the invite)
- `POST /api/members/register/pending` — OAuth pre-registration (returns `registration_token` embedded in OAuth `state`; does **not** use the local approval queue)
- `POST /api/members/login` — member id + password sign-in
- `POST /api/members/me/password` — set or change member password (required on first login when none set)
- `GET /api/members/registrations/pending` — profile admin: members with `enabled=0` **and** `registration_pending=1`
- `POST /api/members/registrations/{id}/approve` — profile admin: `enabled=1`, `registration_pending=0` (404 if not a pending row)
- `POST /api/members/registrations/{id}/reject` — profile admin: **DELETE** pending row; JSON `status: "deleted"` (404 if not pending)
- `DELETE /api/members/{id}` — profile admin (`Action.ADMIN`): permanent delete with agent-side cascade

Legacy `POST /api/members/redeem` is deprecated (410); use `/register` instead.

## Invite registration

1. Profile **owner or admin** creates an invite (Members panel or agent `intellect members invite`).
2. Optional **reserved member id** (`reserved_member_id` in `member_invites`) — registrant must use that id.
3. User opens **`/register`** → invite tab → `POST /api/members/register` with code, member id, display name, password.
4. Agent validates code, hashes password, creates active member (`enabled=1`), marks invite consumed.

Invite TTL defaults from `members.registration.invite_ttl_hours` (168h). CLI: `intellect members register <code>`.

## Local registration approval

When `members.registration.local_requires_approval: true` (default in agent `DEFAULT_CONFIG`; WebUI Settings may persist `members_local_requires_approval`):

| Field | Pending local signup | Deactivated account | Active |
|-------|----------------------|---------------------|--------|
| `enabled` | 0 | 0 | 1 |
| `registration_pending` | 1 | 0 | 0 |

Only **local** `/register/local` sets `registration_pending=1`. OAuth signup uses `register/pending` + `registration_token` in OAuth state — not listed in the pending queue unless you add a separate product flow.

Profile admins (`members.profile_admins` in config — **login names**, not member ids) can **approve or reject** local sign-ups and **create invite codes**, same as global owner/admin for those actions. They cannot delete members or grant owner. Reject removes the DB row (response status label `deleted`); it is not the same as `deactivate`.

**Display names** must be unique within the profile: `/api/members/register/check?display_name=` returns unavailable when taken, and registration rejects duplicates.

## Member account passwords

Member **account** passwords (stored in `state.db` as `members.password_hash`) are separate from the optional **WebUI access password** (`INTELLECT_WEBUI_PASSWORD` / Settings → System). Account passwords power:

- **`/login` → Account** tab (member id + password)
- **Invite / local registration** flows that collect a password at sign-up
- Optional **Members panel → Account password** changes after sign-in

### Forced first-time setup (WebUI)

When a member signs in with **OAuth** or the **localhost dev session picker** (`POST /api/members/session`) and their account has **no** password hash yet, WebUI shows a **blocking in-app modal** (not a separate page). Until they set a password:

- `GET /api/members/status` reports `password_change_required: true` and `member_has_password: false`
- Most `/api/*` calls return **`403`** with `error_code: "password_change_required"`
- These paths stay allowed: `GET /api/members/status`, `POST /api/members/me/password`, `DELETE /api/members/session`, `POST /api/auth/logout`, static assets, and the app shell (`/`, `/index.html`, `/health`)

After a successful `POST /api/members/me/password` (new password + confirm, no current password), the gate clears and normal API access resumes.

**Exempt from the gate:** requests authenticated with a member **API bearer token** (`Authorization: Bearer imt_…`) or **trusted-header SSO** — automation and proxied enterprise login are not forced through the browser modal.

Password login (`POST /api/members/login`) always implies the member already has a password; the login response sets `password_change_required: false`.

Minimum length comes from intellect-agent (`min_password_length()`, default **8**). Changing an existing password requires the **current** password (rate-limited like login).

## Enable in `config.yaml`

```yaml
members:
  enabled: true
  teams:
    enabled: true
  profile_admins:
    - alice
  registration:
    local_requires_approval: true   # WebUI Settings can override via members_local_requires_approval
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

**Feishu / Lark:** create a **web app** at [open.feishu.cn](https://open.feishu.cn) (or [open.larksuite.com](https://open.larksuite.com) for `domain: lark`). Under **Security settings → Redirect URL**, add the callback above. Put the App ID in `client_id` and App Secret in `.env` as `FEISHU_OAUTH_APP_SECRET`. New members register at `/register` (OAuth tab completes binding after IdP login; `auto_provision: false` by default). Identity is keyed by Feishu `union_id` (fallback `open_id`).

`members.oauth.callback_base_url` is the **origin only** (e.g. `http://localhost:9119`), not the full callback path. WebUI strips a mistaken full path suffix if present; on loopback it prefers the browser `Host` when the configured port differs.

Check **Settings → System → Members & OAuth** in WebUI for a live suggestion
based on your current browser origin.

Provider OAuth (Settings → Providers, LLM keys) is separate from **member**
OAuth (who is logged into WebUI).

### Provider metadata (`members.oauth.providers[]`)

Each provider entry may include:

| Field | Description |
|-------|-------------|
| `id` | Preset id (`github`, `gitee`, `feishu`, …) or custom slug |
| `enabled` | `true` to expose in login/register/link UI (default `true`) |
| `client_id` / secret env | Required for the provider to appear (`list_enabled_providers` skips incomplete entries) |
| `client_secret` / `app_secret` | Inline secret; Feishu/Lark often use `app_secret` (or set `FEISHU_OAUTH_APP_SECRET` in `.env`) |
| `icon` | Icon key for built-in SVG art (defaults to `id`; use `sso` for generic) |
| `icon_url` | Optional custom icon URL (overrides built-in SVG when set) |

Example:

```yaml
      - id: gitee
        client_id: your-app-id
        enabled: true
        icon: gitee
      - id: my-company
        client_id: ...
        icon: sso
        icon_url: https://intranet.example/icons/sso.png
```

## UI entry points

| Feature | Location |
|---------|----------|
| Sign in | **`/login`** — OAuth icon grid / account password / localhost dev tabs |
| Register | **`/register`** — local account (when enabled), OAuth icons, or invite code |
| First-time password | **Blocking modal** after OAuth or dev session when no account password is set |
| Change password | **Members** panel → **Account password** (current + new + confirm when a password exists) |
| Pending registrations | **Members** panel — profile admins approve/reject local sign-ups |
| Active team | Title bar team dropdown + `X-Intellect-Team` on API calls |
| Members admin | **Members** rail panel — invites, API tokens, identities |
| Teams | **Teams** rail panel — join, active team, admin approve |
| Chat context | `INTELLECT_MEMBER` / `INTELLECT_TEAM` injected per request |

End-user guide (Docusaurus): [Teams, Projects & Members](https://github.com/ONTOWEB/intellect-agent/blob/main/website/docs/user-guide/features/teams-and-members.md) in the intellect-agent repo.

## OAuth Provider Management (Settings → Auth Services)

**Access**: Settings → Auth Services (认证服务). Only visible to the profile **owner**.

### Features

- **3 tabs**: Login Auth (登录认证), Model Auth (基座模型), Server Auth (服务认证)
- **Provider cards**: Logo, name, auth flow type, config status (Configured/Incomplete/Not configured), enable/disable toggle
- **Built-in providers** (9): GitHub, Google, Gitee, Azure AD, ONTOWEB, OpenAI Codex, xAI Grok, Gemini, Qwen — each with brand SVG logo
- **Custom providers**: Add via "+ Add Provider" button, configurable per auth flow type

### Auth Flow Types

| Flow | Description | Required Fields |
|------|-------------|----------------|
| PKCE Loopback | OAuth 2.0 + PKCE | client_id, client_secret, authorize_url, token_url, userinfo_url |
| OIDC Discovery | OpenID Connect auto-discovery | client_id, client_secret, oidc_discovery_url |
| Device Code | Device authorization grant | client_id, client_secret, device_code_url, token_url |
| Trusted Header | Reverse proxy header injection | header_name, map_mode (email/username) |

### Logo Management

- **Built-in**: 9 providers have pre-configured brand SVG logos
- **Custom upload**: SVG or PNG files (Settings → Auth Services → Edit → Logo)
- **Fallback**: Provider name initial letter when no logo is set

### API Endpoints

| Method | Path | Auth |
|--------|------|------|
| `GET` | `/api/oauth/providers` | Member login |
| `POST` | `/api/oauth/providers` | Owner only |
| `PUT` | `/api/oauth/providers/{id}` | Owner only |
| `PUT` | `/api/oauth/providers/{id}/logo` | Owner only |
| `DELETE` | `/api/oauth/providers/{id}` | Owner only |

## Password Reset (Temporary Password)

**Access**: Members list → "Reset PW" button. Requires **admin** or **owner** role.

### Flow

1. Admin clicks "Reset PW" on a member → confirmation dialog
2. Server generates 12-character random temporary password
3. Admin sees dialog with temporary password + "Copy & Close" button
4. Admin shares temporary password with the member
5. Member logs in with member_id + temporary password
6. System detects `password_change_required` → blocking overlay before main UI
7. Member enters current password (temporary) + new password + confirm
8. Password updated, overlay dismissed, normal access resumes

### Technical Details

- `force_password_reset()` clears `password_set_at`, `failed_login_count`, and `locked_until`
- Server-side CSS injection hides `.layout` and shows `#memberPasswordOverlay` before first paint
- `_post_member_password` requires current password verification + rate limiting

## Member Role Management

**Access**: Members list → "Set as Admin" / "Set as Owner" buttons. Only visible to **owner**.

### Roles

| Role | Permissions |
|------|------------|
| **owner** | Full control: member management, team/project deletion, role changes |
| **admin** | Member invite, team management, member activation |
| **member** | Chat, read, team member list |
| **guest** | Read-only access |

### Actions

| Action | Who can perform | Target constraint |
|--------|----------------|-------------------|
| Set as Admin (→admin) | owner | member/guest (non-admin) |
| Set as Owner (→owner) | owner | non-owner |
| Delete member | owner (MEMBER_KICK) | non-self, not last owner |
| Reset password | admin/owner | non-self |

### Constraints

- Self-deletion prevented (403)
- Self-role-change prevented (403)
- Last owner cannot be deleted (403)
- Disabled members cannot be promoted (400)
- `set_member_role` raises `ValueError` on auth failure (eliminates TOCTOU silent no-op)

## Loopback-only sensitive endpoints

When WebUI password auth is **disabled** (default), browser CSRF does not apply to
non-browser clients (`curl`, scripts, MCP bridges). These POST endpoints therefore
require a **loopback client** (`127.0.0.1`, `localhost`, or `::1` as seen in
`handler.client_address[0]`, not `X-Forwarded-For`):

| Endpoint | Non-loopback | Loopback additional rules |
|----------|--------------|---------------------------|
| `POST /api/config` | 403 — `Config changes require localhost access` | Only keys with prefix `members.` (e.g. toggles in Settings) |
| `POST /api/members/bootstrap` | 403 — `Bootstrap requires localhost access` | Creates first owner + optional teams/projects flags |
| `POST /api/members/session` | 403 — member picker disabled (use OAuth / password / invite) | Local dev sign-in when `members.enabled` |

Binding WebUI to `0.0.0.0` or exposing it on a LAN does **not** weaken this gate:
remote TCP clients still see a non-loopback address. Operators who terminate TLS on
a reverse proxy should treat bootstrap and `members.*` config changes as
**localhost-only** operations on the WebUI host.

Implementation: `api/auth.py` (`is_loopback_host`, `is_loopback_client`). Regression:
`tests/test_loopback_sensitive_api.py`.

## Logout Flow

- Uses native `fetch()` for session-clear API calls (avoids `api()` 401 auto-redirect race)
- Two calls parallelized: `DELETE /api/members/session` + `POST /api/auth/logout`
- `/api/auth/logout` added to `PUBLIC_PATHS` to prevent 403 on logout
- Login page reuses embedded context (eliminates duplicate `build_login_context()` server call)

See also [`docs/webui-vs-dashboard.md`](webui-vs-dashboard.md).
