# Storage backend isolation — WebUI stub

> **Canonical:** [`intellect-agent/docs/plans/storage-backend-isolation.md`](../../../intellect-agent/docs/plans/storage-backend-isolation.md)

## WebUI storage bridge status

| Area | File | Status |
|------|------|--------|
| Session recovery | `api/session_recovery.py` | ✅ bridge + `SessionDB` for explicit test paths |
| Deep health | `api/routes.py` | ✅ `open_session_db()` for all backends |
| Onboarding OAuth | `api/onboarding.py` | ✅ `state_storage_available()` |
| Bootstrap UI | `static/panels.js` | ✅ Phase 4 — PG default, dual-write banner |
| Storage status | `api/storage_api.py` | ✅ `dual_write_risk` in `/api/storage/status` |
| Bridge | `api/storage_bridge.py` | ✅ canonical `get_session_db` / `open_session_db` |
| Agent sessions | `api/agent_sessions.py` | ✅ Phase 5 — `*_for_profile()` canonical; `db_path` APIs deprecated |
| Goals | `api/goals.py` | ✅ Phase 5 — scoped `SessionDB()` per profile |
| Gateway watcher | `api/gateway_watcher.py` | ✅ `read_importable_agent_session_rows_for_profile` only |

**Canonical callers:** `get_session_db(profile)` / `open_session_db(profile)` — never `sqlite3.connect(…/state.db)` in production paths.
