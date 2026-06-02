# Plan: Remove Ontoweb Portal OAuth from intellect-webui and intellect-agent

## Context

The Ontoweb Portal (formerly Nous Portal) has been decommissioned as an active provider (May 2026). Both projects still carry substantial dead code — provider normalization, OAuth registration, model catalogs, featured-set algorithms, portal tags, deprecation guards, and tests. The goal is complete removal of all Ontoweb Portal OAuth functionality from both codebases.

## Summary of Changes

### intellect-webui: ~12 source files + ~11 test files

### intellect-agent: ~12 source files deleted/modified + ~6 test files

---

## Phase 1: intellect-webui Source Files

### 1.1 `api/config.py` — Core provider identity & model catalog (largest change)

**Remove constants and display name (lines 688–691):**
- Delete `_PROVIDER_DISPLAY["ontoweb"] = "Ontoweb Portal"`

**Remove legacy portal aliases (lines 773–780):**
- Delete `"nous": "ontoweb"`, `"nous-research": "ontoweb"`, `"ontoweb-research": "ontoweb"` from `_PROVIDER_ALIASES`
- Delete `_PORTAL_PROVIDER_ID = "ontoweb"`
- Delete `_LEGACY_PORTAL_PROVIDER_SLUGS = frozenset({"nous", "nous-research"})`

**Remove normalization functions (lines 783–817):**
- Delete `normalize_portal_provider_id()`
- Delete `normalize_portal_model_id()`
- Delete `_call_provider_model_ids()`
- Delete `_portal_provider_is_logged_in()`

**Remove static model catalog entry (lines 1073–1078):**
- Delete entire `"ontoweb": [...]` block from `_PROVIDER_MODELS`

**Remove label formatter and featured-set logic (lines 1257–1359+):**
- Delete `_format_ontoweb_label()`
- Delete `_ONTOWEB_FEATURED_THRESHOLD`, `_ONTOWEB_FEATURED_TARGET`, `_ONTOWEB_VENDOR_PRIORITY`
- Delete `_build_ontoweb_featured_set()`

**Remove picker group ontoweb branch (lines ~3537–3616):**
- Delete the entire `elif pid == _PORTAL_PROVIDER_ID:` branch
- This includes live-fetch, featured-set application, fallback to static models

**Remove references to the removed functions in remaining code:**
- Check `_resolve_provider_alias()` for any portal-specific handling (line ~820+)
- Check any remaining ontoweb references throughout the file

### 1.2 `api/providers.py`

**Remove from OAuth providers (line 692):**
- Delete `"ontoweb"` from `_OAUTH_PROVIDERS` frozenset

**Remove provider card construction (lines ~1887–1902):**
- Delete entire `if pid == "ontoweb":` block

**Remove models_total skip (lines ~1926–1930):**
- Change `if pid != "ontoweb":` logic — this guard was only needed for ontoweb; after removal, always recompute `models_total = len(models)`

**Remove models_total comments (lines ~1941–1948):**
- Remove ontoweb-specific comments about models_total rationale

**Check `set_provider_key()` ontoweb error message (lines ~2012–2017):**
- Remove the ontoweb-specific error path (no longer needed without ontoweb in `_OAUTH_PROVIDERS`)

### 1.3 `api/oauth.py` (line 43)

- Remove `"ontoweb"` from `_REJECTED_ONBOARDING_OAUTH_PROVIDERS`

### 1.4 `api/onboarding.py`

- Line 198–201: Update `_UNSUPPORTED_PROVIDER_NOTE` — remove "Ontoweb Portal" mention
- Line 601, 659: Remove `"ontoweb"` from `_known_oauth` sets
- Lines 646–650: Remove `normalize_portal_provider_id` import and call
- Lines 674–675: Remove legacy `"nous"` auth key check for ontoweb
- Line 979: Remove comment reference to "ontoweb oauth"

### 1.5 `api/models.py` (lines 396–406)

- Remove `normalize_portal_model_id` and `normalize_portal_provider_id` import
- Remove the normalization try/except block in `Session.__init__()`

### 1.6 `api/routes.py` (lines 7043–7058)

- Remove the entire `if provider == "ontoweb":` featured-set enforcement block

### 1.7 `static/ui.js`

- Lines 962–972: Update comment removed (references `_build_ontoweb_featured_set`)
- Lines 1021–1034: Remove normalized dedup logic for `@ontoweb:` prefix matching — replace with simpler dedup that doesn't reference ontoweb

### 1.8 `static/panels.js`

- Lines 5468–5473: Remove comment referencing `@ontoweb:` option matching
- Lines 6021–6028: Remove comment about `models_total` for Ontoweb Portal
- Lines 6135–6150: Remove the `hiddenCount`/"+N more" pill logic (only Ontoweb Portal used trimming; other providers don't trim)

### 1.9 `static/oauth.js`

- No direct ontoweb references; no changes needed

---

## Phase 2: intellect-webui Test Files

### 2.1 Delete entirely:

- `tests/test_ontoweb_portal_routing.py`
- `tests/test_ontoweb_legacy_compat.py`
- `tests/test_ontoweb_scheme_a_read_path.py`
- `tests/test_issue895_894_ontoweb_prefix.py`
- `tests/test_issue1538_ontoweb_live_catalog.py`
- `tests/test_issue1567_ontoweb_picker_capacity_and_symmetry.py`

### 2.2 Modify to remove ontoweb references:

- `tests/test_issues_907_908_909_model_dropdown.py` — remove/rewrite ontoweb-specific test cases (lines 115–132)
- `tests/test_issue854_live_model_prefix.py` — remove ontoweb test data (line 45)
- `tests/test_issue1188_fuzzy_match.py` — remove ontoweb test cases (multiple lines)
- `tests/test_issue2177_nvidia_prefix_preservation.py` — remove ontoweb references
- `tests/test_issue1202_oauth_provider_status.py` — remove ontoweb from OAuth provider test data
- `tests/test_issue1362_codex_oauth_onboarding.py` — remove ontoweb reference (line 36)
- `tests/test_provider_management.py` — remove ontoweb test entries (lines 137, 154)
- `tests/test_provider_mismatch.py` — remove ontoweb reference (line 519)
- `tests/test_sprint34.py` — remove ontoweb test cases
- `tests/test_issue470.py` — remove ontoweb references
- `tests/test_update_banner_fixes.py` — remove ontoweb references

---

## Phase 3: intellect-agent Source Files

### 3.1 Delete entirely:

- `intellect_cli/ontoweb_deprecation.py`
- `agent/portal_tags.py`

### 3.2 `utils.py` (lines 364–373)

- Delete `_ONTOWEB_API_HOST_SUFFIXES` tuple
- Delete `base_url_is_ontoweb_api()` function

### 3.3 `run_agent.py`

- Line 964: Remove `if normalized_provider == "ontoweb": return False` block
- Lines 2631–2633: Delete `_try_refresh_ontoweb_client_credentials()` method entirely
- Lines 3437–3439: Remove `base_url_is_ontoweb_api()` import and check in `_supports_reasoning_extra_body()`

### 3.4 `agent/agent_runtime_helpers.py`

- Lines 49–65: Delete `_ONTOWEB_PROVIDER` constant and `_is_ontoweb_provider()` function
- Line 684: Remove `_is_ontoweb_provider(agent.provider)` guard — simplify transport error retry
- Lines 1133–1135: Remove `base_url_is_ontoweb_api()` check in cache policy

### 3.5 `agent/chat_completion_helpers.py`

- Line 62: Remove `base_url_is_ontoweb_api` import
- Lines 313, 942: Remove `_is_ontoweb = base_url_is_ontoweb_api(...)` checks and dependent logic
- Line 964: Remove `from agent.portal_tags import ontoweb_portal_tags as _portal_tags` import and usage

### 3.6 `agent/conversation_loop.py`

- Lines 1914: Remove `_try_refresh_ontoweb_client_credentials()` call in 401 retry logic
- Lines 1929–1935: Remove `ONTOWEB_REMOVED_MESSAGE` import and print

### 3.7 `agent/auxiliary_client.py`

- Lines 405–421: Delete `ontoweb_portal_tags` import, `_nous_extra_body()`, `NOUS_EXTRA_BODY`
- Lines 2727–2731: Remove `if provider == "ontoweb":` guard
- Lines 3419–3421: Remove `get_auxiliary_extra_body()` stub (if only used for nous)
- Lines 3506–3507: Remove nous credential refresh stub

### 3.8 `intellect_cli/auth.py`

- Line 67: Delete `DEFAULT_NOUS_PORTAL_URL`
- Lines 720–730: Remove Nous Portal subscription/credits error messages
- Lines 1417–1419: Remove `raise_ontoweb_removed()` call

### 3.9 `intellect_cli/models.py`

- Lines 650–655: Remove legacy alias `"nous-portal": "ontoweb"` etc.
- Lines 781–783: Delete `get_curated_nous_model_ids()`

### 3.10 `intellect_cli/doctor.py`

- Lines 707–717: Remove ontoweb removal detection block

### 3.11 `intellect_cli/auth_commands.py`

- Lines 76–80: Delete `_reject_removed_ontoweb_auth()` function

### 3.12 `intellect_cli/runtime_provider.py`

- Lines 414–417: Remove `is_ontoweb_provider()` check
- Lines 949–952: Remove `is_ontoweb_provider()` check + `raise_ontoweb_removed()`

### 3.13 `tools/web_tools.py`

- Lines 261–280: Delete `_is_nous_auxiliary_client()` and ontoweb portal tags usage

---

## Phase 4: intellect-agent Test Files

### 4.1 Delete entirely:

- `tests/agent/test_portal_tags.py`
- `tests/intellect_cli/test_ontoweb_not_in_model_picker.py`
- `tests/intellect_cli/test_ontoweb_not_in_oauth_catalog.py`
- `tests/intellect_cli/test_ontoweb_not_in_provider_registry.py`

### 4.2 Modify to remove ontoweb references:

- `tests/test_base_url_hostname.py` — remove `base_url_is_ontoweb_api()` tests (lines 113–123)
- `tests/run_agent/test_run_agent.py` — remove `_try_refresh_ontoweb_client_credentials` mock (line 2978)
- `tests/run_agent/test_fallback_model.py` — remove Nous Portal comments (line 323)
- `tests/run_agent/test_anthropic_prompt_cache_policy.py` — remove Nous Portal Qwen cache tests (lines 260–283)
- `tests/intellect_cli/test_model_catalog.py` — remove ontoweb metadata/display_name (lines 45, 270)
- `tests/intellect_cli/test_proxy.py` — remove ontoweb adapter rejection tests (lines 256, 267, 283)

---

## Verification

1. **intellect-webui**: Run `python -m pytest tests/ -x -q` and verify all tests pass
2. **intellect-agent**: Run `python -m pytest tests/ -x -q --ignore=tests/agent/test_portal_tags.py --ignore=tests/intellect_cli/test_ontoweb_not_in_model_picker.py --ignore=tests/intellect_cli/test_ontoweb_not_in_oauth_catalog.py --ignore=tests/intellect_cli/test_ontoweb_not_in_provider_registry.py` and verify tests pass
3. Manual verification: grep for remaining `ontoweb`, `nous`, `_PORTAL_PROVIDER`, `_ONTOWEB`, `normalize_portal`, `_format_ontoweb`, `_build_ontoweb`, `portal_tags`, `raise_ontoweb_removed` across both projects to confirm no dead references remain
