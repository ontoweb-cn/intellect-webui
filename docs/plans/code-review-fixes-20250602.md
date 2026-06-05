# Code Review Fixes — 2025-06-02

## Round 1: Member actions, password reset, logout, OAuth imports

Review scope: member actions (set-admin, set-owner), password reset (temp password), logout fix, OAuth import fix.

### Critical

#### 1. ✅ `resolve_trusted_header_member` missing `db` parameter
- **File**: `api/members.py:358`
- **Fix**: Pass `db=store` instead of omitting the database argument

#### 2. ✅ 7 OAuth functions missing from agent
- **File**: `api/members.py` lines 193, 272, 1377, 1378, 1418, 1420, 1943
- **Affected functions**: `callback_base_url`, `build_oauth_authorize_url`, `sanitize_return_to`, `fetch_oauth_user_claims`, `oauth_error_redirect_path`, `assert_can_unlink_oauth_identity`, `_oauth_platform`
- **Fix (Phase W1)**: Rewrote all 6 member OAuth handlers to use actual agent API (`build_authorization_url`, `create_oauth_state`, `generate_pkce_pair`, `extract_claims`, `verify_and_consume_oauth_state`, `resolve_oauth_member`). Added local helpers: `_oauth_error_redirect_path`, `_sanitize_return_to`, `_oauth_platform`.
- **Fix (Phase W2-W3)**: Created `api/oauth_providers.py` with OAuthEngine-backed CRUD API. Updated `_oauth_status_fields` and `/api/members/oauth/providers` to use OAuthEngine with fallback.

### Medium

#### 3. ✅ `force_password_reset` does not clear lockout state
- **File**: `agent/membership.py:563`
- **Fix**: Also set `failed_login_count = 0, locked_until = NULL`

#### 4. ✅ `set_member_role` silent no-op TOCTOU
- **File**: `api/members.py:957,981`
- **Fix**: `set_member_role` now raises `ValueError` on auth failure

#### 5. ✅ Broad `except Exception` in OAuth handlers
- **File**: `api/members.py` lines 361, 1410, 1482, 1938, 1962
- **Fix**: Added `logger.exception()` before returning error to client

#### 6. ✅ `_member_set_admin`/`_member_set_owner` don't check `enabled` status
- **File**: `api/members.py:951,975`
- **Fix**: Added `enabled != 1` check → 400 "Cannot change role of a disabled member"

### Low

#### 7. ✅ Trusted-header upstream IP check loopback-only
- **File**: `api/members.py:345`
- **Fix**: Extended to include Docker bridge IPs (`172.17.x.x`)

#### 8. ✅ Dead catch after `Promise.allSettled`
- **File**: `static/member-auth.js:167`
- **Fix**: Removed dead try/catch block

#### 9. 📝 `can_grant_admin`/`can_grant_owner` both map to same permission
- **Assessment**: Intentional design. Two keys provide semantic clarity for future changes.

---

## Round 2: OAuth Unified Platform Code Review

Review scope: `api/oauth_providers.py` (new), OAuth handler rewrites in `api/members.py`, routes in `api/routes.py`.

### Critical

#### 10. ✅ `link_member_id` dropped from OAuth callback
- **File**: `api/members.py:1558`
- **Fix**: Callback now checks `link_member_id` in payload; if set, calls `store.bind_identity()` directly instead of `resolve_oauth_member`. Also handles `OAuthMemberNotLinkedError` with identity binding fallback.

#### 11. ✅ `_delete_identity` missing unlinking guard
- **File**: `api/members.py:2094`
- **Fix**: Added guard: if only 1 identity remains and member has no password → 403 "Cannot unlink your only identity without a password set"

### High

#### 12. ✅ Store leak in `_get_engine()`
- **File**: `api/oauth_providers.py:27`
- **Fix**: Renamed to `_get_engine_with_store()` returning `(engine, store)` tuple; caller responsible for `store.close()` in finally block.

#### 13. ✅ `registration_token` passed into OAuth authorize state
- **File**: `api/members.py` `_handle_oauth_authorize`
- **Fix**: Query `registration_token` → `validate_hex_member_id` → `create_oauth_state(..., registration_member_id=…)`; callback redeems via payload. Tests: agent `test_state_with_registration_member_id`, WebUI `test_oauth_authorize_passes_registration_token`.

### Medium

#### 14. ✅ POST/PUT field name mismatch (`client_secret` vs `client_secret_encrypted`)
- **File**: `api/oauth_providers.py:149`
- **Fix**: PUT now accepts `client_secret` as alias for `client_secret_encrypted`

#### 15. ✅ Provider dict conversion duplicated 3 times
- **File**: `api/members.py:270`, `api/oauth_providers.py:42`
- **Fix**: Extracted `_provider_to_member_dict()` in members.py, `_provider_to_public_dict()` in oauth_providers.py

#### 16. ⚠️ OAuth flow handlers not migrated to OAuthEngine
- **File**: `api/members.py:1456,1500`
- **Status**: Deferred. Provider listing uses OAuthEngine but login flow still uses `members_oauth`. DB-registered custom providers visible in list but won't work for login until flow handlers migrate.

### Low

#### 17. ✅ Host header sanitization
- **File**: `api/members.py:312`
- **Fix**: Added `.split(",")[0].strip()` sanitization matching `_WebUIRequest` constructor

#### 18. ✅ `__import__("time")` anti-pattern
- **File**: `api/oauth_providers.py`
- **Fix**: Replaced with module-level `import time`

#### 19. 📝 `_store()` duplicated across modules
- **File**: `api/oauth_providers.py:17`, `api/members.py:186`
- **Status**: Noted for future refactoring. Low risk as both definitions are identical.

---

## Pending Items

### 20. ⚠️ CSP font-src blocks KaTeX fonts from cdn.jsdelivr.net
- **File**: `server.py` (CSP header)
- **Impact**: KaTeX math formulas use fallback fonts instead of dedicated math fonts. Visual degradation only, no functional impact.
- **Fix**: Add `https://cdn.jsdelivr.net` to `font-src` CSP directive.
- **Status**: Pending.
