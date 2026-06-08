# Team Edition — joint runbook (intellect-agent + intellect-webui)

Operational checklist for **self-hosted multi-user** Team deployments. Edition overview: [`editions.md`](editions.md).

**Stack:** PostgreSQL · Redis · `members.enabled: true` · Intellect WebUI (optional `INTELLECT_WEBUI_WORKERS>1`).

---

## 1. Prerequisites

| Item | Notes |
|------|--------|
| **intellect-agent** source | `pip install -e ".[team]"` from checkout (PyPI may not ship the package yet) |
| **intellect-webui** | This repo; Team Docker needs `INTELLECT_AGENT_SRC` mount |
| **Secrets** | Model provider keys in `~/.intellect/.env`; `POSTGRES_PASSWORD` for compose |
| **Ports** | WebUI `9119`; Postgres/Redis internal to compose unless you expose them |

Reference config: [intellect-agent `examples/config-team.yaml`](https://gitee.com/ontoweb/intellect-agent/blob/main/examples/config-team.yaml).

---

## 2. Path A — Docker Team compose (new install)

```bash
cd intellect-webui
cp .env.docker.team.example .env
# POSTGRES_PASSWORD, INTELLECT_AGENT_SRC, UID/GID (macOS: id -u / id -g)
docker compose -f docker-compose.team.yml up -d
curl -s http://127.0.0.1:9119/health | jq .
```

**Expect on `/health`:** `"edition": "team"`, `"members_enabled": true`, `"storage_backend": "postgresql"`, `"cache_backend": "redis"`, `"events_backend": "redis"`.

### 2.1 First boot

1. Open http://localhost:9119 — complete **provider onboarding** (API keys).
2. **Members bootstrap** — Settings → Members & OAuth → bootstrap owner account, **or** on the host with the same volume:
   ```bash
   docker compose -f docker-compose.team.yml exec intellect-webui \
     bash -lc 'source /app/venv/bin/activate && intellect members bootstrap'
   ```
   (Requires `intellect` CLI on the container PATH via installed agent; if unavailable, use the WebUI Settings flow.)
3. Sign in at `/login` with the owner member.
4. Optional: enable Teams / Projects in Settings; configure OAuth — [`members-oauth-webui.md`](members-oauth-webui.md).

### 2.2 Smoke test (single worker)

| Step | Action | Pass |
|------|--------|------|
| S1 | `GET /health` → `status: ok`, `edition: team` | ✓ |
| S2 | Owner login → create chat session | ✓ |
| S3 | Send message → streaming + tool card | ✓ |
| S4 | Invite second member (or register + approve) | ✓ |
| S5 | Second member login → session list **does not** show owner private chats | ✓ |
| S6 | Dangerous tool → approval modal works | ✓ |

Session isolation details: [`session-isolation-rollout.md`](session-isolation-rollout.md).

---

## 3. Path B — Host install (upgrade from Community)

```bash
cd intellect-agent
pip install -e ".[team]"
intellect setup --edition team
# Edit storage.postgresql.dsn / INTELLECT_PG_DSN and Redis URLs in config.yaml
intellect db migrate-sqlite-to-pg --dry-run
intellect db migrate-sqlite-to-pg --apply-config
intellect members bootstrap
intellect doctor    # Edition section should show team
cd ../intellect-webui && ./start.sh
```

PostgreSQL troubleshooting: [`troubleshooting.md`](troubleshooting.md#postgresql-storage-migration).

---

## 4. Enable multi-worker HA (`INTELLECT_WEBUI_WORKERS=2`)

**Only after** Path A or B is green with **one** worker.

Requirements (enforced at WebUI startup — `agent/webui_ha.py`):

- `storage.backend: postgresql`
- `cache.backend: redis`
- `events.backend: redis`

### 4.1 Docker

```bash
# .env
INTELLECT_WEBUI_WORKERS=2
docker compose -f docker-compose.team.yml up -d --force-recreate
```

For **multiple containers** behind a reverse proxy, run two WebUI replicas with the same `INTELLECT_HOME`/PG/Redis and **sticky sessions** on the load balancer until documented otherwise.

### 4.2 WORKERS=2 smoke test

| Step | Action | Pass |
|------|--------|------|
| H1 | WebUI starts without `webui_ha` exit | ✓ |
| H2 | `curl /health` → `"webui_workers": 2` | ✓ |
| H3 | Member A logged in → start chat on worker (any) | ✓ |
| H4 | Member B on another browser → sessions stay isolated | ✓ |
| H5 | Trigger approval on session A → modal appears (Redis approval bridge) | ✓ |
| H6 | Kanban panel open → task move visible without full reload (SSE/redis) | ✓ |

If startup fails, read container logs for `WebUI multi-worker startup blocked`.

---

## 5. Rollback

| Scenario | Action |
|----------|--------|
| **PG migration bad** | Restore `state.db.pre-pg-migrate.*` backup; set `storage.backend: sqlite` in config |
| **Team Docker wipe** | `docker compose -f docker-compose.team.yml down -v` (destroys DB volumes) |
| **Back to Community** | `intellect setup --edition community`; use `docker-compose.yml` |

---

## 6. Diagnostics

| Command / URL | Purpose |
|---------------|---------|
| `GET /health` | `edition`, `members_enabled`, backends, `webui_workers` |
| `GET /health?deep=1` | Storage/session store probes |
| `intellect doctor` | Agent-side Edition + storage checks |
| `intellect doctor --storage` | PG connectivity |

---

## 7. Related docs

| Doc | Repo |
|-----|------|
| [`editions.md`](editions.md) | webui |
| [`docker.md`](docker.md) | webui |
| [Agent Editions](https://intellect-agent.ontoweb.cn/docs/user-guide/editions) | agent |
| [Multi-DB design](https://gitee.com/ontoweb/intellect-agent/blob/main/docs/plans/2026-06-02-multi-database-cache-mq-design.md) §16 | agent |
