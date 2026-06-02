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

See also [`docs/webui-vs-dashboard.md`](webui-vs-dashboard.md).
