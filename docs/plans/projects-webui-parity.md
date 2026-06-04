# Members Projects WebUI parity

Mirrors [teams-webui-parity.md](./teams-webui-parity.md) for **members projects** (spec: profile teams/members/projects), not session sidebar `/api/projects`.

## API

| Route | Purpose |
|-------|---------|
| `GET/POST /api/member-projects` | List (`scope=mine\|all`) / create |
| `GET /api/member-projects/{slug}` | Detail + pending memberships |
| `POST .../join`, `approve`, `reject`, `leave`, `archive` | Membership lifecycle |
| `GET /api/members/me/projects` | Actor memberships + `active_project_id` |
| `POST/DELETE /api/members/active-project` | Cookie `intellect_member_project` |
| Header `X-Intellect-Project` | Optional explicit project context |

## UI

- Rail + sidebar tab `projects` (briefcase icon; management uses `building-2`)
- `#panelProjects` side menu + `#mainProjects` panes (`projects.js`)
- CSS `showing-projects` (same layout rules as teams)

## Agent

- `MembershipStore(TeamDB, ProjectDB)` + webui helpers in `agent/membership.py`
- `agent/members_projects_webui.py` — `seed_project_tree`, `project_row_for_api`

## Config

```yaml
members:
  enabled: true
  projects:
    enabled: true
```
