# OAuth System Port: intellect-agent → intellect-webui

## Context

The intellect-webui project is the Dashboard for intellect-agent (Hermes Agent). intellect-agent v0.14.0 added significant OAuth features including:

- **xAI Grok (SuperGrok) PKCE OAuth** — browser-redirect + local-callback flow
- **Anthropic Claude API PKCE OAuth** — browser-redirect + paste-code flow
- **MiniMax device_code OAuth** — device-code flow with PKCE extension
- **OAuth provider management endpoints** — list/start/submit/poll/disconnect APIs
- **React OAuth UI components** — OAuthLoginModal + OAuthProvidersCard

The current webui OAuth implementation is limited to:
- Codex device_code + Anthropic credential-linking (onboarding wizard only)
- 3 endpoints under `/api/onboarding/oauth/*`
- 2 providers (openai-codex, anthropic), with 5 more OAuth providers rejected from onboarding

This plan ports the full OAuth system from intellect-agent to the webui.

## Architecture Decision

**New parallel API surface** — Add `/api/providers/oauth/*` endpoints alongside existing `/api/onboarding/oauth/*`. The onboarding endpoints remain untouched for backward compatibility. The new endpoints serve a standalone OAuth provider management panel and support PKCE + device_code flows.

**Vanilla JS frontend** — No React. Rebuild OAuthLoginModal + OAuthProvidersCard as vanilla JS in a new `static/oauth.js` file.

## Files to Modify

| File | Scope |
|------|-------|
| `api/oauth.py` | +~600 lines — provider catalog, PKCE flow, device_code flows, session management, disconnect |
| `api/routes.py` | +~50 lines — register GET/POST/DELETE routes for `/api/providers/oauth/*` |
| `api/providers.py` | ~10 lines — extend `_OAUTH_PROVIDERS`, update `get_providers()` |
| `static/oauth.js` | **new** ~400 lines — OAuth panel, login modal, PKCE/device_code UI, disconnect |
| `static/panels.js` | +~15 lines — integrate OAuth panel into providers tab |
| `static/i18n.js` | +~25 lines — 25 new i18n keys |
| `static/style.css` | +~60 lines — OAuth panel + modal CSS |
| `static/index.html` | +1 line — `<script src="/static/oauth.js">` |

## Implementation Phases

### Phase 1: Provider Catalog + List/Disconnect Endpoints

**`api/oauth.py`**:
1. Add `_OAUTH_PROVIDER_CATALOG` tuple with 6 providers (after line 55, near `ANTHROPIC_CREDENTIAL_POLL_SECONDS`):
   - `anthropic` (pkce), `claude-code` (external), `openai-codex` (device_code), `qwen-oauth` (external), `minimax-oauth` (device_code), `xai-oauth` (external)
2. Add `_resolve_oauth_provider_status(provider_id)` — checks credential sources per provider:
   - anthropic: `.anthropic_oauth.json` → claude_code creds → auth.json marker
   - claude-code: `read_claude_code_credentials()`
   - openai-codex: auth.json credential_pool entries
   - qwen-oauth: `intellect_cli.auth.get_qwen_auth_status()`
   - minimax-oauth: `intellect_cli.auth.get_minimax_oauth_auth_status()`
   - xai-oauth: auth.json credential_pool or `get_auth_status("xai-oauth")`
3. Add `_truncate_token(value, visible=6)` — safe token preview helper
4. Add `list_oauth_providers()` → `{"providers": [...]}`
5. Add `disconnect_oauth_provider(provider_id)` — clears stored creds per provider
6. Add `_remove_credential_pool_entries(provider_id, source_filter)` helper

**`api/routes.py`**:
7. Register `GET /api/providers/oauth` → calls `list_oauth_providers()`
8. Register `DELETE /api/providers/oauth/{id}` → calls `disconnect_oauth_provider()`

**`api/providers.py`**:
9. Extend `_OAUTH_PROVIDERS` to include `anthropic`, `claude-code`, `minimax-oauth`, `xai-oauth`

### Phase 2: PKCE Flow (Anthropic)

**`api/oauth.py`**:
1. Add `_oauth_sessions: dict` and `_oauth_sessions_lock` (parallel to existing `_OAUTH_FLOWS`)
2. Add `_OAUTH_SESSION_TTL_SECONDS = 900`, `_gc_oauth_sessions()`, `_new_oauth_session()`
3. Add `_generate_pkce_pair()` — S256 code_verifier + challenge
4. Add Anthropic OAuth constants (lazy-loaded from `agent.anthropic_adapter`)
5. Add `_start_anthropic_pkce()` → builds `claude.ai/oauth/authorize` URL
6. Add `_submit_anthropic_pkce(session_id, code)` → exchanges code for tokens at `console.anthropic.com`
7. Add `_save_anthropic_oauth_creds()` → writes to `.anthropic_oauth.json` AND `credential_pool["anthropic"]`
8. Add `_start_oauth_login(provider_id)` dispatcher (pkce vs device_code vs external)

**`api/routes.py`**:
9. Register `POST /api/providers/oauth/{id}/start` → calls `_start_oauth_login()`
10. Register `POST /api/providers/oauth/{id}/submit` → for PKCE code submission
11. Register `GET /api/providers/oauth/{id}/poll/{session_id}` → for device_code polling
12. Register `DELETE /api/providers/oauth/sessions/{id}` → cancel flow

### Phase 3: New Providers (MiniMax, xAI)

**`api/oauth.py`**:
1. Add MiniMax constants (client_id, base URLs, scope)
2. Add `_start_device_code_flow(provider_id)` → dispatches to Codex (reuse existing worker) or MiniMax
3. Add `_start_minimax_device_flow()` → contacts MiniMax device-auth endpoint
4. Add `_run_minimax_poller(session_id)` → background thread polls token endpoint
5. xAI: keep as `flow: "external"` for v1 (local callback server pattern doesn't work for remote WebUI). Status resolution via credential_pool or CLI auth

### Phase 4: Frontend

**New `static/oauth.js`**:
1. `fetchOAuthProviders()` → GET `/api/providers/oauth`
2. `renderOAuthProvidersPanel(container)` → renders provider cards with status badges
3. `_buildOAuthProviderCard(p)` → per-provider card with login/disconnect/docs buttons
4. `startOAuthLogin(providerId, flow)` → dispatches PKCE or device_code modal
5. `_renderPKCELoginModal()` → auth URL + code paste input + submit
6. `_renderDeviceCodeLoginModal()` → user_code display + copy + poll status
7. `_submitPKCECode()` → POST submit endpoint
8. `_pollDeviceCodeSession()` → GET poll endpoint with setTimeout loop
9. `cancelOAuthSession()` → DELETE session endpoint
10. `disconnectOAuthProvider()` → DELETE provider endpoint
11. `closeOAuthModal()`, `refreshOAuthProvidersPanel()`

**`static/panels.js`**:
12. Integrate `renderOAuthProvidersPanel()` into providers tab after existing provider list

**`static/i18n.js`**:
13. Add ~25 new keys (oauth_status_connected, oauth_login, oauth_disconnect, oauth_pkce_step1/2, oauth_device_step1/2, etc.)

**`static/style.css`**:
14. Add ~60 lines for `.oauth-provider-card`, `.oauth-modal-overlay`, `.oauth-modal`, `.oauth-device-code`, etc.

**`static/index.html`**:
15. Add `<script src="/static/oauth.js">`

### Phase 5: Verification

1. Run existing OAuth tests: `pytest tests/test_issue1362_codex_oauth_onboarding.py tests/test_issue1202_oauth_provider_status.py -x`
2. Start server: `python server.py`
3. Test `GET /api/providers/oauth` — should return 6 providers with status
4. Test `POST /api/providers/oauth/anthropic/start` — should return auth_url
5. Test `DELETE /api/providers/oauth/anthropic` — should disconnect
6. Test frontend: open Settings → Providers, verify OAuth panel renders
7. Test PKCE login modal: click "Login" for Anthropic, verify modal appears with auth_url
8. Test that existing onboarding OAuth still works (Codex device_code + Anthropic credential-linking)

## Security Notes

- All tokens are truncated (`_truncate_token()`) before sending to frontend — never expose full tokens
- PKCE verifier stored only server-side in `_oauth_sessions` dict
- Atomic credential writes via existing `_write_auth_json()` (temp file + chmod 0600 + rename)
- Sessions expire after 15 min (`_OAUTH_SESSION_TTL_SECONDS`)
- Cancel-race protection: workers re-check status under lock before persisting

## Out of Scope (v1)

- xAI Grok in-browser PKCE flow (local callback server) — listed as `flow: "external"` with CLI fallback
- Qwen in-browser OAuth — listed as `flow: "external"` (managed by Qwen CLI)
- Token refresh — delegated to agent runtime credential pool
- Copilot/copilot-acp in-browser flows — CLI-managed only
