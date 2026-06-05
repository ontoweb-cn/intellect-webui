# Storage backend isolation — WebUI stub

> **Canonical:** [`intellect-agent/docs/plans/storage-backend-isolation.md`](../../../intellect-agent/docs/plans/storage-backend-isolation.md)

## WebUI-specific follow-ups (Phase 2+)

| Area | File | Issue |
|------|------|-------|
| Session recovery | `api/session_recovery.py` | Raw `sqlite3` on `state.db` |
| Deep health | `api/routes.py` | SQLite `PRAGMA` only |
| Onboarding OAuth | `api/onboarding.py` | Probes only if `state.db` exists |
| Bootstrap UI | `static/panels.js` | PG default; migrate requires existing SQLite |
| Storage status | `api/storage_api.py` | Fresh PG init path missing |
| Bridge label | `api/storage_bridge.py` | `resolve_state_db_path` misleading on PG |

Phase 1 (agent `MembershipDB` + config gates) ✅ — fixes split-brain for `api/members.py`, `api/oauth.py`, and `api/oauth_providers.py`.

Phase 2 ✅ — `session_recovery` / deep health / onboarding via `storage_bridge`; `/api/storage/init-pg-schema` for fresh PG bootstrap; migrate retires `state.db` after cutover.
