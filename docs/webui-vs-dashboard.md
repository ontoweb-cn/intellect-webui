# Intellect WebUI vs Agent Dashboard

[简体中文](webui-vs-dashboard.zh-CN.md)

This document compares **Intellect WebUI** (this repository, default `http://127.0.0.1:9119`)
with the **Intellect Agent web dashboard** shipped in
[intellect-agent](https://github.com/nousresearch/intellect-agent) under `web/`
(`intellect dashboard`, default `http://127.0.0.1:9009`).

They are complementary products, not replacements. WebUI is the primary **chat + workspace**
client; the agent dashboard is the **installation control plane** (full `config.yaml` / `.env`,
gateway overview, plugin tabs, optional embedded TUI). Open the agent dashboard directly at
`http://127.0.0.1:9009` when you need it — WebUI does not embed or link to it.

For agent-side dashboard behavior, see the upstream guide:
[Web Dashboard](https://intellect-agent.nousresearch.com/docs/user-guide/features/web-dashboard).

**Legend**

| Symbol | Meaning |
|--------|---------|
| **Primary** | Main / preferred entry for that product |
| **Secondary** | Available but weaker or read-only |
| **—** | No equivalent UI in that product |

---

## Quick navigation map

| Capability | WebUI panel / area | Agent dashboard route |
|------------|-------------------|------------------------|
| Chat | **Chat** (primary) | `/chat` (optional PTY TUI) |
| Scheduled jobs | **Tasks** | `/cron` |
| Kanban | **Kanban** (built-in rail) | `/kanban` (plugin tab) |
| Skills | **Skills** | `/skills` |
| Memory files | **Memory** | — |
| Workspace registry | **Spaces** | — |
| Agent profiles | **Profiles** | `/profiles` |
| In-session todos | **Todos** | — |
| Usage (WebUI sessions) | **Insights** | — |
| Usage (agent sessions) | — | `/analytics` |
| Logs | **Logs** | `/logs` |
| WebUI preferences | **Settings** | — |
| Full config / keys | partial (Settings, onboarding) | `/config`, `/env` |
| Session library / FTS | sidebar (chat-oriented) | `/sessions` |
| Models hub | composer + Settings | `/models` |
| Plugins | Settings → Plugins (read-only) | `/plugins` + plugin tabs |
| Members / teams | **Members** panel + `/api/members/*` (embedded agent stack); forced account-password modal after OAuth/dev session | `/members` |
| Docs browser | — | `/docs` |
| Achievements (plugin) | — | `/achievements` |

---

## WebUI-only

Features that exist in WebUI and have **no** equivalent page in the agent dashboard.

| Domain | Description | Entry points |
|--------|-------------|--------------|
| **Native web chat** | Three-panel SSE chat: streaming, tool cards, approval/clarify modals, edit/retry/branch/compress, etc. Equivalent to CLI UX, **not** the dashboard PTY TUI. | `panelChat`, `/api/chat/*` |
| **Session sidebar** | List, search, projects, tags, duplicate/delete/clear, import/export, per-session profile/workspace. | `sessions.js`, `/api/sessions*` |
| **Workspaces (Spaces)** | Register/switch workspaces; right-panel file tree, preview, create/rename/delete, git badge. | `workspaces` panel, `workspace.js`, `/api/workspaces*`, `/api/file*` |
| **Memory editor** | Edit `MEMORY.md` and `USER.md` in the browser. | `memory` panel, `/api/memory*` |
| **Insights** | Usage stats from the WebUI session index (not the dashboard analytics API). | `insights` panel, `GET /api/insights` |
| **Todos (current task)** | Parses the agent's in-session todo list from tool messages for the **open** session. | `todos` panel, `loadTodos()` (no dedicated REST) |
| **Kanban (first-class)** | Dedicated rail panel + SSE live updates; shares DB with the agent kanban plugin. | `kanban` panel, `/api/kanban/*` |
| **First-run onboarding** | Wizard for providers, OAuth, and readiness. | `onboarding.js`, `/api/onboarding/*` |
| **Intellect Control Center** | Sidebar footer modal: appearance, preferences, session import/export, WebUI password. | `boot.js`, Settings |
| **Composer** | Model/profile/workspace, context ring, attachments, voice input, slash commands. | `ui.js`, `commands.js` |
| **In-chat approval / clarify** | SSE-driven prompts without leaving the chat surface. | `/api/approval/*`, `/api/clarify/*` |
| **Workspace terminal** | Embedded terminal for the active workspace (not full-screen TUI chat). | `/api/terminal/*` |
| **WebUI-specific settings** | Skins, TTS, notifications, API redaction, update banner, etc. | `settings.json`, Settings tabs |
| **Plugins (read-only)** | Lists installed plugins and registered hooks; does not install or configure plugins. | Settings → Plugins, `GET /api/plugins` |

---

## Shared (both products, different UX)

Both surfaces touch the same agent state under `~/.intellect` (and profile homes), but the UI and
API layers differ.

| Domain | WebUI | Agent dashboard | Shared backend |
|--------|-------|-----------------|----------------|
| **Conversation** | **Primary**: HTML + SSE | **Secondary**: optional PTY + xterm (`--tui` or `INTELLECT_DASHBOARD_TUI=1`) | Same agent runtime |
| **Sessions** | **Primary**: chat-centric sidebar | **Primary**: library browse, FTS search, expand history, resume into TUI | Same session store |
| **Cron** | **Primary**: Tasks panel | **Primary**: `/cron` | Same cron jobs |
| **Skills** | Browse, search, **edit/save/delete** skill files | Browse, search, **enable/disable**, toolset status | `~/.intellect/skills/` |
| **Logs** | Logs panel | `/logs` | Same log files |
| **Profiles** | Profiles panel (incl. gateway dot on rows) | `/profiles` | Same profile mechanism |
| **Models / providers** | Composer + Settings → Providers + onboarding | `/models` + `/env` (API keys) | `config.yaml`, `.env`, `auth.json` |
| **Kanban** | **Primary**: built-in panel + writes + SSE | **Secondary**: `plugins/kanban` tab | `kanban.db`, per-board DBs |
| **Gateway status** | Settings → System card | Status home + sidebar strip | Same gateway process |
| **Plugins** | Read-only hook list | **Primary**: management UI + plugin nav tabs | Plugin manifests |

### Shared feature nuances

| Aspect | WebUI | Agent dashboard |
|--------|-------|-----------------|
| Skills | Content **editing** (Markdown files) | Runtime **toggles** and toolsets |
| Analytics | **Insights** (WebUI session index) | **Analytics** (agent session/token/cost charts) |
| Configuration | Providers, onboarding, partial model settings | **Full** `config.yaml` form (150+ fields, JSON import/export) |
| Secrets | Onboarding + provider cards | **Full** `.env` editor by category |

---

## Agent dashboard-only

Features available from `intellect dashboard` (or the dashboard container in multi-service
Compose) that WebUI does not replicate.

| Domain | Description | Route / notes |
|--------|-------------|---------------|
| **Installation overview** | Version, gateway, messaging platforms, active session count, recent session previews. | Status on `/sessions` landing |
| **Full config editor** | All `config.yaml` fields by category; reset, export, import JSON. | `/config` |
| **API keys / `.env`** | LLM, tools, and messaging credentials by category. | `/env` (nav label: Keys) |
| **Analytics** | Multi-day tokens, cost, per-model breakdown, charts. | `/analytics` |
| **Models page** | Central model and provider configuration. | `/models` |
| **Plugin management** | Install, enable, configure plugins (not read-only). | `/plugins` |
| **Members / teams** | Multi-member configuration. | `/members` |
| **Documentation** | In-app docs browser. | `/docs` |
| **PTY chat (TUI)** | WebSocket `/api/pty`, spawns `intellect --tui`; resume from Sessions ▶. | `/chat` (requires `[web,pty]` extras) |
| **Achievements plugin** | `intellect-achievements` Steam-style achievements UI. | `/achievements` |
| **Kanban plugin tab** | Same kanban data as WebUI; UI lives inside the dashboard plugin shell. | `/kanban` |
| **System actions** | Gateway restart and related actions via dashboard chrome. | Sidebar / page actions |

---

## When to use which

```mermaid
flowchart LR
  subgraph webui [WebUI :9119]
    A[Daily chat and coding]
    B[Workspace files / Memory / Kanban]
    C[Insights / Todos]
  end
  subgraph dash [Dashboard :9009]
    D[Install health and gateway]
    E[config.yaml and .env]
    F[Analytics / Members / Plugins]
    G[Optional TUI chat]
  end
  A --> webui
  B --> webui
  C --> webui
  D --> dash
  E --> dash
  F --> dash
  G --> dash
```

- **Use WebUI** for day-to-day agent work: chat, workspace files, memory, kanban, cron, skill
  editing, and WebUI-specific insights.
- **Use the agent dashboard** for setup and operations: full configuration, secrets, analytics,
  members, plugin lifecycle, and optional terminal-style chat.
- **Kanban, cron, skills, profiles**: both can manage them; WebUI fits “work in the conversation,”
  the dashboard fits “inspect or configure the whole install.”

---

## Maintenance

Update this file when:

- WebUI adds or removes a nav panel or major API surface.
- intellect-agent changes dashboard routes, plugin tabs, or default ports.
- Shared backends diverge (e.g. kanban contract changes).

Agent dashboard source of truth for built-in routes: `web/src/App.tsx` in the intellect-agent
repository. WebUI panels: `static/index.html`, `static/panels.js`, and `api/routes.py`.
