# Intellect WebUI Editions (Community & Team)

[简体中文摘要](#简体中文摘要) · Full cross-repo architecture:
[intellect-agent `webui-editions-community-vs-team.md`](https://gitee.com/ontoweb/intellect-agent/blob/main/docs/plans/webui-editions-community-vs-team.md)

Intellect WebUI ships as **one MIT repository**. **Community** and **Team** are product Editions — same codebase, different **agent config**, **deployment topology**, and **UI surfaces**. Edition truth comes from the shared `config.yaml` under `INTELLECT_HOME` (same file the agent reads).

| | **WebUI Community** | **WebUI Team** |
|---|---------------------|----------------|
| **Pairs with** | [Agent Community](https://intellect-agent.ontoweb.cn/docs/user-guide/editions) | [Agent Team](https://intellect-agent.ontoweb.cn/docs/user-guide/editions) |
| **Primary users** | Personal / homelab; CLI/TUI is the main UI | Self-hosted teams; WebUI is the main UI |
| **Storage** | SQLite (default) | PostgreSQL |
| **Members / login** | Off (`members.enabled: false`) | On (`members.enabled: true`) |
| **Cache / events** | In-process (`memory`) | Redis |
| **Workers** | `INTELLECT_WEBUI_WORKERS=1` only | `1` for small teams; `>1` requires PG + Redis ([HA gate](https://gitee.com/ontoweb/intellect-agent/blob/main/agent/webui_ha.py)) |
| **Docker** | [`docker-compose.yml`](../docker-compose.yml) | [`docker-compose.team.yml`](../docker-compose.team.yml) |
| **Members / Teams UI** | Hidden | Login, OAuth, invites, teams/projects |

---

## Community Edition

**Use when:** you want a browser chat surface on top of a **single-user** Intellect install — same machine, SQLite, no shared member database.

**Typical stack**

```yaml
# ~/.intellect/config.yaml (agent Community)
storage:
  backend: sqlite
cache:
  backend: memory
events:
  backend: memory
members:
  enabled: false
```

**Start WebUI**

```bash
./start.sh
# or
docker compose up -d    # docker-compose.yml
```

**What you get:** full chat, sessions, workspaces, skills, cron, memory, kanban rail, profiles, optional `INTELLECT_WEBUI_PASSWORD` for a simple gate.

**What is off:** `/login` member flows, Members/Teams/Projects panels, per-member session isolation, multi-worker HA.

**Alternatives:** [Open WebUI](https://intellect-agent.ontoweb.cn/docs/user-guide/messaging/open-webui) and other OpenAI-compatible frontends via the agent API server — good for generic chat, but **no** first-class members/teams UI.

---

## Team Edition

**Use when:** multiple people share one deployment — login, RBAC, teams/projects, production PostgreSQL, Redis-backed cache/events, optional multi-worker HA.

**Typical stack**

```yaml
# Reference: intellect-agent examples/config-team.yaml
storage:
  backend: postgresql
cache:
  backend: redis
events:
  backend: redis
members:
  enabled: true
  teams:
    enabled: true
  projects:
    enabled: true
  oauth:
    enabled: true
```

**Agent setup (host or container)**

```bash
pip install "intellect-agent[team]"   # from agent source checkout
intellect setup --edition team
intellect db migrate-sqlite-to-pg --apply-config   # if upgrading from SQLite
intellect members bootstrap
```

**Docker (recommended for new Team installs)**

```bash
cp .env.docker.team.example .env
# Set UID/GID, POSTGRES_PASSWORD, INTELLECT_AGENT_SRC (path to intellect-agent checkout)
docker compose -f docker-compose.team.yml up -d
open http://localhost:9119
```

Then complete **first-run onboarding** in the browser (provider keys) and **Members bootstrap** (Settings → Members & OAuth, or `intellect members bootstrap` on the host with the same `INTELLECT_HOME`).

**Multi-worker HA:** set `INTELLECT_WEBUI_WORKERS=2` (or higher) in `.env` **only after** PostgreSQL and Redis are healthy and `config.yaml` uses `storage.backend: postgresql` plus `cache`/`events` → `redis`. WebUI refuses to start otherwise. For multiple replicas behind a load balancer, use sticky sessions or one worker per container until your ingress policy is documented.

**Operations:** step-by-step bootstrap and WORKERS=2 smoke tests — [`team-edition-runbook.md`](team-edition-runbook.md).

**OAuth callbacks:** register `http://<your-host>:9119/api/members/oauth/callback` (or your TLS URL). See [`members-oauth-webui.md`](members-oauth-webui.md).

---

## Health endpoint

`GET /health` includes Edition metadata for load balancers and runbooks:

```json
{
  "status": "ok",
  "edition": "team",
  "members_enabled": true,
  "storage_backend": "postgresql",
  "cache_backend": "redis",
  "events_backend": "redis",
  "webui_workers": 1
}
```

## Edition detection

WebUI infers Edition from the **agent config** at `INTELLECT_HOME/config.yaml`:

1. Explicit `edition: community` or `edition: team` (metadata; agent CLI may set this via `intellect setup --edition`).
2. Otherwise: `members.enabled` + `storage.backend` + cache/events backends (same heuristics as `intellect doctor` Edition section in agent).

**Misconfigured (`mixed`) example:** PostgreSQL with `members.enabled: false` — agent ADR-0001 blocks this short term. Fix with `intellect setup --edition team` or switch back to SQLite.

---

## Compose file picker

| File | Edition | Services |
|------|---------|----------|
| [`docker-compose.yml`](../docker-compose.yml) | **Community** | WebUI (in-process agent) + optional FalkorDB |
| [`docker-compose.team.yml`](../docker-compose.team.yml) | **Team** | WebUI + PostgreSQL + Redis |
| [`docker-compose.two-container.yml`](../docker-compose.two-container.yml) | Advanced | Separate agent gateway + WebUI (not Edition-specific) |

Details: [`docker.md`](docker.md).

---

## Related products

| Product | Role |
|---------|------|
| **Intellect CLI / TUI** | Community primary UI |
| **Intellect WebUI** (this repo) | Team primary UI; Community optional |
| **Agent dashboard** (`intellect dashboard`, :9009) | Install control plane — not the main chat client |
| **SaaS control plane** (future, optional) | Tenants/billing above Team; not in this repo |

See [`webui-vs-dashboard.md`](webui-vs-dashboard.md).

---

## 简体中文摘要

- **一个 WebUI 仓库、两个 Edition**，不 fork；与 [intellect-agent Editions](https://intellect-agent.ontoweb.cn/docs/user-guide/editions) 命名对齐。
- **Community**：SQLite、无 members，适合个人；`docker compose up`（默认 compose）。
- **Team**：PostgreSQL + Redis + members，适合自托管多用户；`docker compose -f docker-compose.team.yml up`。
- Edition 以 **`INTELLECT_HOME/config.yaml`** 为准；`intellect setup --edition team` 与 `intellect doctor` 可检查 agent 侧配置。
- 完整架构与路线图见 intellect-agent 仓库 [`docs/plans/webui-editions-community-vs-team.md`](https://gitee.com/ontoweb/intellect-agent/blob/main/docs/plans/webui-editions-community-vs-team.md)。
