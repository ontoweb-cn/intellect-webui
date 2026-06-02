# P8b Implementation Plan: Git Workspace Support

## Context

P6a–P8a delivered schema, CRUD, CLI, resolution, env, and SOUL management. P8b adds git workspace support: cloning repos into `projects/<slug>/workspace/` and the `projects clone` and `projects workspace` CLI commands.

Dashboard (P9) is skipped — it has been removed from the project.

## Steps

### Step 1: Add `agent/project_workspace.py` — NEW

`clone_project_repo(slug, repo_url, config)` — runs `git clone` into `<project_dir>/workspace/`. Reads `GIT_USERNAME`/`GIT_TOKEN` from project `.env` for auth.

`get_project_workspace(slug, config)` → `str | None` — returns workspace path if it exists.

### Step 2: Register `clone` and `workspace` subcommands

Add to `_proj_subparsers`:
- `clone <slug>` — git clone/pull
- `workspace <slug>` — print workspace path

### Step 3: Extend handler

Add cases in `_cmd_members_projects` for `clone` and `workspace`.

### Step 4: Add `repo_url` tracking to projects

The `projects` table already has a `repo_url` column. Update `create_project` in `agent/projects.py` to optionally set it, and add `set_project_repo_url()` to update it.

### Step 5: Tests

Unit tests for clone workspace resolution, CLI tests for workspace command, error cases.

## Verification
1. `intellect members projects clone my-proj` → clones repo into workspace
2. `intellect members projects workspace my-proj` → prints path
3. Missing project → clear error
4. No repo_url set → informative message
