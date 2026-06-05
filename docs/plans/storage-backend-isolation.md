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
| Session events bridge | `api/session_events.py` | ✅ P4b — `webui.sessions` Redis invalidation |
| Approval / clarify bridge | `api/approval_events.py` | ✅ P4b — `webui.approval.*` / `webui.clarify.*` |
| Kanban events bridge | `api/kanban_events.py` | ✅ P4b — `webui.kanban.{board}` + SSE wake |
| Multi-worker auth | `api/members.py` | ✅ M4 — DB-first `member_sessions` when `INTELLECT_WEBUI_WORKERS>1` |
| HA startup gate | `server.py` + `agent/webui_ha.py` | ✅ T5 — fail-fast without PG + Redis |

**Canonical callers:** `get_session_db(profile)` / `open_session_db(profile)` — never `sqlite3.connect(…/state.db)` in production paths.

**Next (P5):** read-replica routing for sidebar / session list reads — see agent [storage-backend-isolation.md](../../../intellect-agent/docs/plans/storage-backend-isolation.md) §6.2.
