# First-Run Login Bypass — Improvement Plan

This document is the implementation roadmap derived from the code review of
[`firstrun-login-bypass-analysis.md`](firstrun-login-bypass-analysis.md),
[`onboarding-agent-checklist.md`](onboarding-agent-checklist.md), and
[`onboarding.md`](onboarding.md).  It covers documentation fixes already applied,
code changes still needed, and the prioritized implementation order.

## Table of contents

1. [Documentation fixes applied](#documentation-fixes-applied)
2. [Code changes required](#code-changes-required)
3. [Implementation roadmap](#implementation-roadmap)
4. [Verification checklist](#verification-checklist)
5. [Alternative: lighter-touch approach](#alternative-lighter-touch-approach)

---

## Documentation fixes applied

All documentation-only issues found in the review have been fixed:

| File | Fix | Severity |
|---|---|---|
| `firstrun-login-bypass-analysis.md` | Solution A placement corrected — code must go **before** `PUBLIC_PATHS` check (line 804), not after line 856. Added explicit placement warning. | 🔴 Critical |
| `firstrun-login-bypass-analysis.md` | Root Cause #1 rewritten — now documents all three bypass mechanisms: `PUBLIC_PATHS` membership, OAuth prefix match, and register/login guard. | 🔴 Critical |
| `firstrun-login-bypass-analysis.md` | Second bypass layer (`auth.py:812-813`) documented in the member auth API discussion. | 🟡 High |
| `firstrun-login-bypass-analysis.md` | Solution B now acknowledges the existing `_firstRunOnboarding` guard in `refreshUserProfileChrome()` and explains why it's insufficient. | 🟡 High |
| `firstrun-login-bypass-analysis.md` | Solution D rewritten — OAuth endpoint corrected to `/api/members/oauth/callback`, prefix-match gating added to implementation sketch. | 🟡 High |
| `firstrun-login-bypass-analysis.md` | New section: "Interaction with `INTELLECT_WEBUI_SKIP_ONBOARDING`" — documents the deadlock scenario and adds env-var escape hatch to Solutions A/D. | 🟡 High |
| `firstrun-login-bypass-analysis.md` | Impact table updated — OAuth scenario now references the prefix match and callback endpoint explicitly. | 🟢 Medium |
| `onboarding-agent-checklist.md` | `system.setup_state` value table added — documents all six possible values with meanings and pass/fail interpretation. | 🟢 Medium |
| `onboarding-agent-checklist.md` | Cross-reference to `firstrun-login-bypass-analysis.md` added in the `SKIP_ONBOARDING` pass criterion. | 🟢 Medium |
| `onboarding.md` | `SKIP_ONBOARDING` security caveat added with link to the analysis doc. | 🟢 Medium |
| `onboarding.md` | New "Bootstrap vs. daemon mode" section documenting `ctl.sh` and its log path. | 🟢 Medium |

---

## Code changes required

The following code changes to `api/auth.py` and `static/boot.js` are needed to
actually fix the vulnerability.  The documentation now correctly describes these
changes.

### P0: Server-side gate (Solution A)

**File:** `api/auth.py`, `check_auth()` function

Insert **before line 804** (the `PUBLIC_PATHS` check):

```python
# During the first-run window, /login and /register are meaningless —
# no provisioned owner exists yet.  Redirect to / so the onboarding
# wizard can guide the user through setup.
if parsed.path in ('/login', '/register'):
    _skip_env = os.environ.get("INTELLECT_WEBUI_SKIP_ONBOARDING", "").strip()
    _skip_requested = _skip_env in {"1", "true", "yes"}
    if _first_run_onboarding_open() and not _skip_requested:
        handler.send_response(302)
        handler.send_header('Location', '/')
        handler.end_headers()
        return False
```

**Rationale:** Must be before `PUBLIC_PATHS` check (line 804) otherwise
`/login` and `/register` return `True` before the gate is reached.  The
`SKIP_ONBOARDING` escape hatch prevents deadlock when the operator sets
the env var but has no provisioned owner yet.

**Performance note:** The path check (`parsed.path in ('/login', '/register')`)
is a cheap tuple lookup that gates the more expensive
`_first_run_onboarding_open()` call (which checks config and the owner cache).
On the hot path — every other request — this adds only a 2-element tuple
membership test before falling through to `PUBLIC_PATHS` unchanged.

### P0: Frontend boot ordering (Solution B)

**File:** `static/boot.js`, lines 1737–1741

Change:
```javascript
const _onboardingReady=loadOnboardingWizard();
if(typeof initMemberAuth==='function') await initMemberAuth();
await Promise.all([renderSessionList(),_onboardingReady]);
```

To:
```javascript
const _onboardingReady=loadOnboardingWizard();
await _onboardingReady;  // wait for onboarding status before member auth
if(typeof initMemberAuth==='function') await initMemberAuth();
await renderSessionList();
```

**Rationale:** Ensures `ONBOARDING.active` is set before `initMemberAuth()` →
`refreshMemberChrome()` → `refreshUserProfileChrome()` can fire any redirect.
The existing `_firstRunOnboarding` guard in `refreshUserProfileChrome()` is
still valuable but depends on a network call; this fix eliminates the race at
the source.

### P1: Login context flag (Solution C)

**File:** `api/auth.py`, `build_login_context()` (line 711)

Add `"onboarding_required"` to the return dict (the function returns a dict
literal at line 756 — there is no intermediate `ctx` variable):

```python
return {
    "mode": mode,
    "webui_auth_enabled": webui_auth,
    "webui_logged_in": webui_logged_in,
    "member_logged_in": bool(actor),
    "actor_member_id": actor,
    "show_local_dev_form": show_local,
    "login_complete": ready,
    "agent_available": agent_ok,
    "members": members_block,
    "onboarding_required": _first_run_onboarding_open(),
}
```

This also propagates to the register page context — `build_register_context()`
(auth.py:773) calls `build_login_context()` internally, so the flag is
automatically included in the register context.

**File:** `static/login.js`, `applyContext()` function

Add at the top of `applyContext()`:
```javascript
if (ctx && ctx.onboarding_required) {
    window.location.replace('/');
    return;
}
```

**File:** `static/register.js`, `applyContext()` function (line 188)

Add the same guard at the top of the register page's `applyContext()`:
```javascript
function applyContext(ctx) {
    hideErr();
    // If onboarding hasn't been completed, redirect to / so the wizard appears.
    if (ctx && ctx.onboarding_required) {
        window.location.replace('/');
        return;
    }
    window.__REGISTER_CONTEXT__ = ctx;
    // … rest of applyContext
}
```

Both `/login` and `/register` get the same self-redirect treatment, closing the
gap for users who bookmark or directly navigate to either page during first-run.

### P2: Block member auth APIs (Solution D — optional, discuss)

**File:** `api/auth.py`, `check_auth()`

Three changes needed (see Solution D in the analysis for the complete sketch):

1. **Gate the OAuth prefix match** (line 808): replace unconditional
   `return True` with a check for `_first_run_onboarding_open()`.

2. **Add blocked API paths** inside the `_first_run_onboarding_open()` block
   (or the new early block before PUBLIC_PATHS): 403 responses for
   `/api/members/login`, `/api/members/register`, etc.

3. **Gate the register/login guard** (line 812): same treatment as the
   OAuth prefix match.

**⚠️ This is the most aggressive option** — it breaks pre-configured OAuth
during the first-run window.  Discuss before implementing.

---

## Implementation roadmap

### Phase 1: Critical fixes (target: same day)

1. Implement **Solution A** (server-side gate) in `api/auth.py`
2. Implement **Solution B** (frontend boot ordering) in `static/boot.js`
3. Run the existing relevant tests:
   - `tests/test_onboarding_first_run_auth.py` — first-run auth behaviour
   - `tests/test_onboarding_e2e.py` — end-to-end onboarding flow
   - `tests/test_onboarding_mvp.py` — MVP onboarding paths
   - `tests/test_auth_sessions.py` — session auth
   - `tests/test_1038_pwa_auth_redirect.py` — PWA auth redirects
   - `tests/test_members_webui.py` — member auth integration
   - Any sprint tests covering `check_auth()` or boot.js
   - Run the full `tests/` suite as a regression sanity check
4. Manual smoke test:
   ```bash
   # Fresh multi-user deploy with no owner
   # Verify: visiting /login redirects to /
   # Verify: onboarding wizard appears at /
   # Verify: after onboarding, /login works normally
   ```

### Phase 2: Defense-in-depth (target: same week)

5. Implement **Solution C** (login context flag) in `api/auth.py`,
   `static/login.js`, and `static/register.js`
6. Verify both `/login` and `/register` redirect to `/` when bookmarked
   or directly navigated to during first-run

### Phase 3: Discuss and decide (target: next sprint)

7. Review **Solution D** with the team — assess whether blocking member
   auth APIs during first-run is appropriate for the threat model
8. If approved, implement Solution D with all three bypass mechanisms gated
9. Update any integration tests that exercise member auth during first-run

---

## Rollback procedure

If a Phase 1 or Phase 2 change causes a regression, revert in reverse order:

### Emergency kill switch (no redeploy)

Set the env var to disable the server-side gate without a code change:

```bash
export INTELLECT_WEBUI_SKIP_ONBOARDING=1
```

This causes `_first_run_onboarding_open()` to be skipped in Solution A's gate
(the guard checks `_skip_requested` before blocking).  The frontend boot
ordering change (Solution B) is timing-only and can't be toggled at runtime,
but the server-side kill switch restores `/login` accessibility immediately.

### Full revert (git)

```bash
# Revert Phase 2 first (lower risk), then Phase 1:
git revert <phase-2-commit>   # Solution C
git revert <phase-1-commit>   # Solutions A + B
```

### Partial revert (code-level)

If only Solution A is problematic (e.g. `_first_run_onboarding_open()` has an
unexpected cache-staleness issue), comment out the new gate block in
`check_auth()` — the rest of the code is unchanged.  Solution B (frontend
ordering) can remain in place independently; it only changes timing, not
authorization.

### Verification after rollback

After reverting, run the same tests listed in Phase 1 step 3 to confirm the
system is back to baseline behaviour.

---

## Verification checklist

After implementing Phase 1 (A + B), verify each scenario:

- [ ] **Legitimate admin, first boot:** Opens WebUI at `/`.  Wizard appears.
  No redirect to `/login`.  Can complete onboarding and create owner.
- [ ] **Logged-in user after onboarding:** Can visit `/login` without redirect.
  Login page works normally.
- [ ] **Bookmarked `/login` during first-run:** Redirects to `/` (requires
  Solution C — Phase 2).
- [ ] **`SKIP_ONBOARDING=1`, no owner:** `/login` still accessible (escape
  hatch honoured).  Wizard hidden.
- [ ] **Legacy single-user mode:** No change in behavior — `check_auth()`
  returns `True` at `is_auth_enabled()` check.  Public paths unchanged.

After implementing Phase 3 (Solution D), additionally verify:

- [ ] **OAuth pre-configured, no owner:** `/login` redirects to `/`.  Wizard
  appears.  OAuth endpoints (`/api/members/oauth/*`) return 403 until owner
  is provisioned.

---

## Alternative: lighter-touch approach

If the full Solutions A–D feel too aggressive, a minimal fix that addresses
only the dead-end UX for legitimate admins is:

1. **Boot ordering only** (Solution B, frontend): await `_onboardingReady`
   before `initMemberAuth()`.  This prevents the redirect race for the
   legitimate admin case and does not touch the server.

2. **Login-page self-redirect** (Solution C, complementary): if someone
   reaches `/login` during first-run, the context flag sends them back to `/`.

These two changes together prevent the user from being stuck on a dead-end
login page without blocking any API paths.  The server-side gate (Solution A)
remains recommended for defense-in-depth.

---

*Generated from the code review of the three onboarding documentation files.
Last updated: 2026-07-04.*
