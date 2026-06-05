# Storage backend isolation — WebUI stub

> **Canonical:** [`intellect-agent/docs/plans/storage-backend-isolation.md`](../../../intellect-agent/docs/plans/storage-backend-isolation.md)

## WebUI-specific follow-ups

| Area | File | Status |
|------|------|--------|
| Session recovery | `api/session_recovery.py` | ✅ Phase 2 — `storage_bridge` |
| Deep health | `api/routes.py` | ✅ Phase 2 — PG session store probe |
| Onboarding OAuth | `api/onboarding.py` | ✅ Phase 2 — `state_storage_available()` |
| Bootstrap UI | `static/panels.js` | ✅ Phase 4 — PG default, fresh-PG init, dual-write banner |
| Storage status | `api/storage_api.py` | ✅ Phase 4 — `dual_write_risk` in `/api/storage/status` |
| Bridge | `api/storage_bridge.py` | ✅ Phase 2 — `resolve_state_db_path` returns `None` on PG |
| Agent sessions | `api/agent_sessions.py` | 📋 Phase 5 — deprecate raw `sqlite3.connect` helpers |

Phase 1 (agent `MembershipDB` + config gates) ✅ — fixes split-brain for members/OAuth API routes.

Phase 2 ✅ — recovery, health, onboarding, `init-pg-schema`, migrate retires `state.db`.

Phase 4 ✅ — `/api/storage/status` exposes `dual_write_risk`; bootstrap dialog shows split-brain warning and fresh-PG vs migrate CTA labels.
