# First-Run Onboarding → Login Bypass: Vulnerability Analysis & Proposed Fixes

## Summary

When a fresh multi-user deployment starts (members enabled, storage configured, but no
provisioned owner exists), the first-run window opens.  During this window the
onboarding wizard should guide the user through database setup, provider
configuration, and owner creation.  However, `/login` (and `/register`) are
unconditionally whitelisted in `PUBLIC_PATHS`, allowing a user to reach the
login page **before completing onboarding**.  Combined with a frontend boot race
condition, the user can be forcefully redirected to `/login` **before the
onboarding overlay even renders**.

## Root Causes

### 1. Server-side: `/login` and member auth paths are unconditionally public

**File:** `api/auth.py`, lines 49–62 (`PUBLIC_PATHS`), 804 (`check_auth()` `PUBLIC_PATHS` check), 808–810 (OAuth prefix match), 812–813 (member register/login guard)

```
check_auth():
  is_auth_enabled() → True
  path in PUBLIC_PATHS? → YES for /login, /register, /api/members/* → return True   ← NEVER REACHES first-run checks
  path.startswith('/api/members/oauth/')? → YES → return True                         ← SEPARATE prefix-match bypass
  path.startswith('/api/members/register') or == '/api/members/login'? → YES → return True  ← THIRD bypass layer
  …
  _first_run_onboarding_open() checks  ← too late for all paths above
```

`/login` and `/register` are checked **before** the first-run window guard, so
they're always accessible — even when no provisioned owner exists and the
onboarding wizard has not been completed.

The same applies to all member-auth API paths.  Three independent mechanisms
return `True` before the `_first_run_onboarding_open()` guard at line 850:

1. **`PUBLIC_PATHS` membership** (line 804): catches `/api/members/login`,
   `/api/members/register`, `/api/members/register/local`,
   `/api/members/register/check`, `/api/members/register/pending`, and
   `/api/members/oauth/providers`.

2. **OAuth prefix match** (lines 808–810): catches ALL `/api/members/oauth/*`
   paths including `/api/members/oauth/callback` (the real OAuth callback
   endpoint at `api/members.py:314`) — not just `providers`.

3. **Register/login guard** (lines 812–813): catches any `/api/members/register*`
   prefix not already in `PUBLIC_PATHS`, plus `/api/members/login` (redundant
   with PUBLIC_PATHS but serves as a catch-all).

All three must be addressed for a complete server-side fix.

### 2. Client-side boot race

**File:** `static/boot.js`, lines 1737–1741

```javascript
const _onboardingReady = loadOnboardingWizard();          // fire (not awaited)
if (typeof initMemberAuth === 'function') await initMemberAuth();  // AWAITED first
await Promise.all([renderSessionList(), _onboardingReady]);        // _onboardingReady awaited LATER
```

`initMemberAuth()` → `refreshMemberChrome()` → `redirectToMemberLogin()` can
fire and redirect the browser to `/login` **before** `loadOnboardingWizard()`
has resolved and shown the onboarding overlay.

## Impact

| Scenario | Impact |
|---|---|
| **Legitimate admin on first boot** | Gets redirected to `/login` instead of seeing the onboarding wizard. No credentials exist yet — stuck on a dead-end login page. No way to create the first owner. |
| **OAuth is pre-configured** | An attacker who reaches `/login` could initiate OAuth via `/api/members/oauth/*` (allowed by the prefix match at auth.py:808), obtain a member session via the OAuth callback (`/api/members/oauth/callback`), and become a de-facto user without going through the owner-creation step of onboarding. |
| **Local registration enabled** | A remote user could register a non-owner account via `/register` or `/api/members/register`, polluting the membership before the owner is created. |

## Proposed Solutions

Three layers of defense are recommended:

---

### Solution A (PRIMARY — server-side gate)

**Block `/login` and `/register` during the first-run window.**

In `check_auth()` (`api/auth.py`), when `_first_run_onboarding_open()` is True,
redirect requests to `/login` and `/register` back to `/`.

#### ⚠️ Placement is critical

`/login` and `/register` are in `PUBLIC_PATHS` (line 50).  The check at
line 804 returns `True` for any path in `PUBLIC_PATHS` **before** the
first-run window guard at line 850 is ever reached.  Placing the fix after
the `PUBLIC_PATHS` check or inside the existing `_first_run_onboarding_open()`
block is **dead code** — `/login` and `/register` already returned at line 804.

The guard must be inserted **before line 804** so it runs ahead of the
`PUBLIC_PATHS` membership test.

#### Rationale
During the first-run window, **no provisioned owner exists** — there is nothing
to log in TO. The only meaningful action is completing the onboarding wizard.
The server is the authoritative enforcement point; this fix cannot be bypassed
by client-side manipulation.

#### Implementation sketch

Insert the first-run redirect block **before** the `PUBLIC_PATHS` check
(before line 804):

```python
# During the first-run window, /login and /register are meaningless —
# no provisioned owner exists yet.  Redirect to / so the onboarding
# wizard can guide the user through setup.
if _first_run_onboarding_open():
    if parsed.path in ('/login', '/register'):
        handler.send_response(302)
        handler.send_header('Location', '/')
        handler.end_headers()
        return False

# Then: existing PUBLIC_PATHS check (line 804, unchanged)
if parsed.path in PUBLIC_PATHS or parsed.path.startswith('/static/') ...:
    return True
```

This ensures the redirect fires **before** `PUBLIC_PATHS` membership returns
`True` for `/login` and `/register`.

**Alternative (lower risk, more surgical):** Move `/login` and `/register` out
of `PUBLIC_PATHS` and into a new frozenset `_FIRST_RUN_GATED_PATHS`.  Check
`_FIRST_RUN_GATED_PATHS` before `PUBLIC_PATHS`, allowing them normally but
blocking when `_first_run_onboarding_open()` is True.  This keeps the
`PUBLIC_PATHS` set unambiguous.

#### What about member auth APIs?

The member auth API paths (`/api/members/login`, `/api/members/register`,
`/api/members/register/local`, etc.) are also in `PUBLIC_PATHS` and accessible
during the first-run window.  They also have a **second independent bypass** at
lines 812–813:

```python
if parsed.path.startswith('/api/members/register') or parsed.path == '/api/members/login':
    return True
```

This guard runs before the `_first_run_onboarding_open()` block (line 850) and
allows any `/api/members/register*` path — including paths not explicitly listed
in `PUBLIC_PATHS`.  Any server-side fix must address **both** bypass layers.

Opinions differ on whether these API paths should be blocked:

- **Block them** (stricter): No auth at all until onboarding completes.
- **Leave them** (permissive): The APIs fail gracefully because no members
  exist yet (the DB is empty except for a password-less bootstrap owner that
  isn't counted as provisioned).  The risk of a successful login/register is
  low if OAuth is not configured and local registration requires approval.

**Recommendation:** Block the interactive HTML pages (`/login`, `/register`)
as the primary fix.  The API endpoints get a follow-up discussion below.

---

### Solution B (FRONTEND — fix boot race)

**Ensure the onboarding wizard resolves before `initMemberAuth()` can redirect.**

#### Existing partial guard

The client already has a guard in `refreshUserProfileChrome()`
(`static/user-profile.js`, lines 292–307) that checks
`status.owner_provisioned === false` and suppresses the
`redirectToMemberLogin()` call during the first-run window:

```javascript
const _firstRunOnboarding = status && status.enabled
    && status.owner_provisioned === false
    && !status.actor_member_id;

if (!_firstRunOnboarding
    && status && status.enabled && !status.actor_member_id && !_webuiAuthenticated) {
    redirectToMemberLogin();
}
```

This guard is **fragile** — it depends on `fetchMembersStatus()` (which calls
`GET /api/members/status`) returning a complete, correct response before any
other code path triggers a redirect.  If `fetchMembersStatus()` returns `null`,
a partial object, or errors, the guard silently fails open.  It also does not
protect against the boot ordering issue in `boot.js` where `initMemberAuth()`
is awaited **before** `_onboardingReady`.

#### Fix: await onboarding before auth

In `static/boot.js`, await `_onboardingReady` before calling `initMemberAuth()`:

```javascript
const _onboardingReady = loadOnboardingWizard();
await _onboardingReady;  // ← wait for onboarding status before auth check
if (typeof initMemberAuth === 'function') await initMemberAuth();
await Promise.all([renderSessionList()]);
```

#### Fix: harden the redirect guard (belt-and-suspenders)

As a second layer, add a local-state guard inside `redirectToMemberLogin()` so
that even a late-triggered redirect is suppressed while the onboarding wizard
is active:

```javascript
function redirectToMemberLogin(message) {
    if (_isLoginPagePath()) return;
    // Don't redirect to login during active onboarding — the wizard needs to finish first.
    if (typeof ONBOARDING !== 'undefined' && ONBOARDING && ONBOARDING.active) return;
    window.location.replace(memberLoginRedirectUrl(message || ''));
}
```

This is a local-state guard (reads `ONBOARDING.active` set by the wizard
render in `static/onboarding.js` line 30) and does not depend on a network
call.  It complements the existing `owner_provisioned` check in
`refreshUserProfileChrome()`.

#### Rationale
Even with Solution A in place, the boot race can cause a flash of the login
redirect before the server responds with the onboarding overlay.  Fixing the
client-side ordering ensures the wizard renders first, and the
`ONBOARDING.active` guard prevents any later re-triggered redirects without a
network dependency.

---

### Solution C (COMPLEMENTARY — login-page self-redirect)

**Add `onboarding_required: true` to the login context.**

In `build_login_context()` (`api/auth.py`), add a flag when the first-run
window is open:

```python
ctx["onboarding_required"] = _first_run_onboarding_open()
```

In `login.js` → `applyContext()`, check this flag at the top:

```javascript
function applyContext(ctx) {
    hideErr();
    window.__LOGIN_CONTEXT__ = ctx;
    if (!ctx) { showErr(connFailed); return; }
    // If onboarding hasn't been completed, redirect to / so the wizard appears.
    if (ctx.onboarding_required) {
        window.location.replace('/');
        return;
    }
    // … rest of applyContext
}
```

#### Rationale
Defense-in-depth.  If someone bookmarks `/login` and returns after a server
restart that re-opens the first-run window, the login page self-corrects.

---

### Solution D (OPTIONAL — block member-auth APIs during first-run)

For maximum paranoia, block member auth API paths during the first-run window.

#### Scope and bypass layers to address

These paths are accessible during the first-run window through **three**
independent mechanisms that all must be addressed:

| Mechanism | Location | Paths affected |
|---|---|---|
| `PUBLIC_PATHS` membership | `auth.py:804` | `/api/members/login`, `/api/members/register`, `/api/members/register/local`, `/api/members/register/check`, `/api/members/register/pending` |
| Prefix match | `auth.py:808` | All `/api/members/oauth/*` paths (including `/api/members/oauth/callback` — the real OAuth callback endpoint at `api/members.py:314`) |
| Startswith exact guard | `auth.py:812-813` | Any `/api/members/register*` path not already in `PUBLIC_PATHS` + `/api/members/login` (redundant with PUBLIC_PATHS) |

Simply listing paths to block inside the `_first_run_onboarding_open()` block
won't work — the prefix match at line 808 returns `True` before that block is
reached for any `/api/members/oauth/*` path.  The prefix match itself must be
gated during the first-run window.

#### Implementation sketch

```python
# Add these paths:
_FIRST_RUN_BLOCKED_API_PATHS = frozenset({
    '/api/members/login',
    '/api/members/register',
    '/api/members/register/local',
    '/api/members/register/check',
    '/api/members/register/pending',
})

# Gate the OAuth prefix match (auth.py:808) — replace the unconditional:
#   if parsed.path.startswith('/api/members/oauth/'):
#       return True
# with:
if parsed.path.startswith('/api/members/oauth/'):
    if not _first_run_onboarding_open():
        return True
    body = b'{"error":"Complete onboarding before signing in"}'
    handler.send_response(403)
    handler.send_header('Content-Type', 'application/json')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
    return False

# Inside check_auth(), in the _first_run_onboarding_open() block (or the
# earlier block before PUBLIC_PATHS — see Solution A placement note):
if _first_run_onboarding_open():
    if parsed.path in _FIRST_RUN_BLOCKED_API_PATHS:
        body = b'{"error":"Complete onboarding before signing in"}'
        handler.send_response(403)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return False
```

**Caveat:** This is the most aggressive option and may interfere with
legitimate setups where OAuth is pre-configured at deploy time (the admin
intends OAuth to be the primary auth method from day one).  It should be
discussed separately.

---

## Recommendation

| Layer | Solution | Effort | Risk | Priority |
|---|---|---|---|---|
| Server-side redirect | A — block /login and /register during first-run window | Small | Low | **P0** |
| Frontend boot race | B — await _onboardingReady before initMemberAuth | Small | Low | **P0** |
| Login context flag | C — onboarding_required → self-redirect | Small | Low | P1 |
| Block member APIs | D — block member auth APIs during first-run | Small | Medium (breaks pre-configured OAuth) | P2 (discuss) |

**Minimal recommended fix:** A + B together close the vulnerability from both
server and client sides with very low risk of regression.

**Full defense-in-depth:** A + B + C.  Solution D should be discussed based on
the threat model — for internet-facing deployments where the server operator
may forget to configure auth before exposing the port, D provides an extra
safety net.

---

## Interaction with `INTELLECT_WEBUI_SKIP_ONBOARDING`

`INTELLECT_WEBUI_SKIP_ONBOARDING=1` (documented in
[`onboarding.md`](onboarding.md) and
[`onboarding-agent-checklist.md`](onboarding-agent-checklist.md)) lets hosting
providers ship a pre-configured instance without the wizard.  It affects
`get_onboarding_status()` (which returns `completed: true` unconditionally when
the env var is set — `api/onboarding.py:1808`) but does **not** affect
`_first_run_onboarding_open()`.

When `SKIP_ONBOARDING=1` is set but no provisioned owner exists (the operator
intended to skip onboarding but forgot to create an owner through other means),
`_first_run_onboarding_open()` returns `True` while `get_onboarding_status()`
returns `completed: true`.  This creates a deadlock with the proposed fixes:

- **Solution A** would block `/login` and `/register`, but the wizard is hidden
  (`completed: true`).  No owner exists to log in.  The user is stuck.
- **Solution D** would block member auth APIs, making it impossible to create a
  member through any path.

**Mitigation:** Solutions A and D should check `INTELLECT_WEBUI_SKIP_ONBOARDING`
as an additional escape hatch.  When the env var is set, the gate should not
fire even if `_first_run_onboarding_open()` returns True:

```python
_skip_env = os.environ.get("INTELLECT_WEBUI_SKIP_ONBOARDING", "").strip()
_skip_requested = _skip_env in {"1", "true", "yes"}

if _first_run_onboarding_open() and not _skip_requested:
    if parsed.path in ('/login', '/register'):
        ...
```

This ensures the operator's intent (skip onboarding) is honoured in both the
wizard visibility AND the security gate.
