# Plan: Master-Detail Panel Architecture + i18n Fixes

## Context

The intellect-studio UI currently renders non-chat/non-settings panels (tasks, kanban, skills, memory, workspaces, profiles, members, teams, todos, insights, logs) as single-pane full-width components. The intellect-webui uses a **3-column master-detail pattern**: panel sidebar (filters/list) in column 2 + detail view in column 3. Several panels already have internal CSS grid splits but embed both panes in a single React component — this makes them incompatible with the shell-level sidebar column.

Additionally, the i18n locale files have severe key parity issues: de/ja miss 118 keys, zh-CN misses 27, and the 7 untested locales (es, fr, it, ko, pt, ru, zh-Hant) miss ~233 keys each.

## Target Architecture

```
┌──────────┬──────────────────────┬─────────────────────────────┬──────────────┐
│ RailNav  │ Sidebar (chat only)  │ MainPanel (detail/content)  │ RightPanel   │
│ (always) │ OR                   │                             │ (chat only)  │
│          │ PanelSidebar         │                             │              │
│          │ (non-chat,non-sett)  │                             │              │
└──────────┴──────────────────────┴─────────────────────────────┴──────────────┘
```

For chat: RailNav | Sidebar (sessions) | MainPanel (chat) | RightPanel (workspace)
For settings: RailNav | (nothing) | MainPanel (settings full-width) | (nothing)
For all others: RailNav | PanelSidebar (panel-specific) | MainPanel (panel-specific main) | (nothing)

## Files to Modify

| File | Action |
|------|--------|
| `src/features/shell/AppShell.tsx` | Add `<PanelSidebar />` between Sidebar and main |
| `src/features/shell/PanelSidebar.tsx` | **NEW** - Shell-level sidebar that renders panel-specific sidebar content |
| `src/features/shell/MainPanel.tsx` | Switch each panel to render its `.Main` export |
| `src/stores/shellStore.ts` | Add `panelSidebarOpen` for mobile drawer control |
| `src/features/panels/TasksPanel.tsx` | Split into `TasksSidebar` + `TasksMain` exports |
| `src/features/kanban/KanbanPanel.tsx` | Split into `KanbanSidebar` + `KanbanMain` exports |
| `src/features/panels/SkillsPanel.tsx` | Split into `SkillsSidebar` + `SkillsMain` exports |
| `src/features/panels/MemoryPanel.tsx` | Split into `MemorySidebar` + `MemoryMain` exports |
| `src/features/panels/WorkspacesPanel.tsx` | Split into `WorkspacesSidebar` + `WorkspacesMain` exports |
| `src/features/panels/ProfilesPanel.tsx` | Split into `ProfilesSidebar` + `ProfilesMain` exports |
| `src/features/panels/MembersPanel.tsx` | Split into `MembersSidebar` + `MembersMain` exports |
| `src/features/panels/TeamsPanel.tsx` | Split into `TeamsSidebar` + `TeamsMain` exports |
| `src/features/panels/TodosPanel.tsx` | Split into `TodosSidebar` + `TodosMain` exports |
| `src/features/panels/InsightsPanel.tsx` | Split into `InsightsSidebar` + `InsightsMain` exports |
| `src/features/panels/LogsPanel.tsx` | Split into `LogsSidebar` + `LogsMain` exports |
| `src/features/panels/ops-panel.css` | Remove grid/padding from shared panel CSS |
| `src/features/panels/tasks.css` | Remove grid/padding, keep component styles |
| `src/features/kanban/kanban.css` | Remove top-level flex layout, keep internal styles |
| `src/i18n/locales/*.json` (11 files) | Fix key parity — fill all locales to match en.json |

## Implementation Steps

### Step 1: Foundation — PanelSidebar shell component + shellStore update

Create `src/features/shell/PanelSidebar.tsx`:
- Reuse the exact same pattern as `Sidebar.tsx` (resizable panel, mobile backdrop+drawer, collapsed state)
- Use `useResizablePanel` with key `'intellect-panel-sidebar-w'`
- Switch on `activePanel` to render each panel's Sidebar component
- Return `null` for `'chat'` and `'settings'`
- Respect `sidebarCollapsed` from shellStore

Add `panelSidebarOpen: boolean` + `setPanelSidebarOpen` to shellStore.

Add `<PanelSidebar />` in AppShell.tsx between `<Sidebar />` and `<main>`.

**At this point PanelSidebar returns null for all panels — zero visual change. We build incrementally from here.**

### Step 2: Panels with existing internal splits → refactor first

Each panel follows this exact pattern:
1. Export a `PanelNameSidebar` component (list/filter pane)
2. Export a `PanelNameMain` component (detail/content pane)
3. Remove internal CSS grid layout (shell provides the split)
4. Keep all internal state management unchanged (no zustand stores needed — components share state via their parent panel's internal hooks, which we keep in each sub-component using shared custom hooks or prop drilling via PanelSidebar's render switch)

**Key insight to avoid over-engineering**: Since the sidebar and main portions never render independently (they always render together for a given panel), we can share state through a simple React context or by keeping a shared hook in a barrel file. Each panel gets a `usePanelNameState()` hook that both Sidebar and Main import. No zustand stores needed — this keeps migration simple.

Refactor order (simple → complex):
1. **MemoryPanel** — simplest (2 sidebar items)
2. **LogsPanel** — toolbar becomes sidebar filters
3. **InsightsPanel** — period selector becomes sidebar
4. **TodosPanel** — flat list becomes sidebar items
5. **SkillsPanel** — already has `.skills-body` grid
6. **ProfilesPanel** — already has `.ops-body` grid
7. **WorkspacesPanel** — already has `.ops-body` grid
8. **MembersPanel** — section nav becomes sidebar
9. **TeamsPanel** — team list becomes sidebar
10. **TasksPanel** — already has `.tasks-body` grid
11. **KanbanPanel** — already has `.kanban-sidebar` + `.kanban-main` split (most complex)

### Step 3: CSS cleanup

After all panels are split:
- Remove `.ops-body`, `.tasks-body`, `.skills-body` grid definitions
- Remove `.ops-panel`, `.tasks-panel`, `.skills-panel` padding
- Remove `.kanban-pane` top-level flex
- Keep all component-level styles (cards, forms, lists, badges, etc.)

### Step 4: i18n key parity fix

Strategy:
1. Run a script to extract all keys from en.json (935 keys)
2. For each non-en locale, compute missing keys
3. Generate missing key entries with English fallback text + `// TODO: translate` comment
4. Update the locale test to validate all 11 languages

This ensures no runtime missing-key errors while allowing incremental human translation.

### Step 5: Update MainPanel.tsx

Switch from `<TasksPanel />` to `<TasksPanel.Main />` etc.

## Verification

1. `cd frontend && node_modules/.bin/tsc --noEmit` — zero errors
2. `cd frontend && npx vitest run` — same 4 pre-existing failures, no new failures
3. `cd frontend && npx vitest run src/i18n/locales.test.ts` — locale parity test passes for ALL 11 languages
4. Start dev server, click through each rail tab:
   - Panel sidebar appears with correct content for each panel
   - Sidebar is resizable via drag handle
   - Sidebar collapses when clicking active rail tab again
   - On mobile, sidebar opens as drawer with backdrop
   - Detail/main area shows correct content for each panel
   - Chat panel still shows session sidebar + workspace panel (unchanged)
   - Settings panel shows full-width (no sidebar) (unchanged)
