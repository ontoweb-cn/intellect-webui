# Members Projects WebUI parity

Mirrors [teams-webui-parity.md](./teams-webui-parity.md) for **members projects** (spec: profile teams/members/projects), not session sidebar `/api/projects`.

## Runtime (P0)

- `bind_request_member_context()` resolves `project_id` (cookie/header + agent `resolve_project_id` fallbacks) into `RuntimeContext`.
- Chat worker sets `agent.runtime_context` and `INTELLECT_PROJECT` for SOUL/workspace merge.
- `workspace.js` `api()` sends `X-Intellect-Project` when a project is active.

## API

| Route | Purpose |
|-------|---------|
| `GET/POST /api/member-projects` | List (`scope=mine\|all`) / create |
| `GET /api/member-projects/{slug}` | Detail + pending memberships |
| `POST .../join`, `approve`, `reject`, `leave`, `archive` | Membership lifecycle |
| `POST .../admin` | Promote/demote `project_admin` |
| `POST .../link-team`, `unlink-team` | Optional project↔team links |
| `GET/POST .../soul` | Read/write project `SOUL.md` (manual; no synthesis) |
| `GET /api/members/me/projects` | Actor memberships + `active_project_id` |
| `POST/DELETE /api/members/active-project` | Cookie `intellect_member_project` |
| Header `X-Intellect-Project` | Explicit project context |

## UI

- Rail + sidebar tab `projects` (briefcase icon; management uses `building-2`)
- Account menu project picker + `memberProjectBanner` when selection required
- `#panelProjects` side menu + `#mainProjects` panes (`projects.js`)
- CSS `showing-projects` (same layout rules as teams)

## Agent

- `MembershipStore.set_project_admin()` + webui helpers in `agent/membership.py`
- `agent/members_projects_webui.py` — `seed_project_tree`, `project_row_for_api`
- Gateway: `/join-project <slug>` (alias `join_project`)

## Config

```yaml
members:
  enabled: true
  projects:
    enabled: true
```
