# Complete SessionDB Archive Follow-ups

## Context

The current working tree already implements the SessionDB hot/cold archive foundation: old ended sessions can be moved from hot `state.db` to cold `archive.db`, compression-continuation chains are preserved, and `intellect sessions archive` supports run/dry-run/list/show/search. The remaining request is to finish the operator-facing surface: safe restore CLI, better archive browsing UX, opt-in automatic archiving, and formal docs.

The intended outcome is a complete but conservative archive workflow: users can archive, browse/search archived records, restore with confirmation, and optionally run archive maintenance at startup before destructive prune.

## Recommended implementation

### 1. Restore CLI

Modify `intellect_cli/main.py` in the existing inline `sessions archive` parser and `cmd_sessions(args)` branch.

Add:

```bash
intellect sessions archive restore <session_id> [--yes] [--archive-db NAME]
```

Behavior:

- Look up the archived session first with `db.get_archived_session(session_id, archive_db_name=...)`.
- If missing, print `Archived session '<id>' not found.` and do not call restore.
- Because restore mutates hot `state.db`, require `_confirm_prompt(...)` unless `--yes/-y` is provided.
- On cancel, print `Cancelled.`.
- Call existing `db.restore_archived_session(session_id, archive_db_name=...)`.
- Print success/failure clearly.

Also update `SessionDB.restore_archived_session()` in `intellect_state.py` so a successful hot restore removes the restored chain from `archive.db` after the hot write succeeds. This prevents restored sessions from continuing to appear in archive list/search. If archive cleanup fails after hot restore, log a warning but keep the hot restore successful.

### 2. Archive browsing UX

Modify `intellect_cli/main.py`.

Add:

```bash
intellect sessions archive browse [--limit 500] [--offset 0] [--archive-db NAME]
```

Implementation:

- Reuse the existing `_session_browse_picker(...)` used by `intellect sessions browse`.
- Convert archived rows from `db.list_archived_sessions(...)` into picker-compatible rows:
  - `id`: `session_id`
  - `title`: archived title or source fallback
  - `preview`: archive summary such as archived time and message count
  - `source`: existing source or `archive`
  - `last_active`: `archived_at` fallback to `ended_at`/`started_at`
- After selection, display the archived session details using the same formatting as `archive show`.
- Do not auto-restore from browse. Print a hint: `Restore with: intellect sessions archive restore <session_id>`.

Extract minimal local formatting helpers near the sessions command block to avoid duplicating output:

- `_print_archived_session(session, message_limit=20)`
- `_print_archived_list(archived)`
- `_print_archived_matches(matches)` if it reduces duplication

Small UX additions:

- Add `archive show --limit N` and `archive show --full` for message preview length.
- Add hints after `archive list` and `archive search` showing the next useful command.

### 3. Automatic archiving

Keep automatic archiving opt-in and separate from destructive prune.

Modify `intellect_cli/config.py` under `DEFAULT_CONFIG["sessions"]` to add:

```yaml
sessions:
  auto_archive: false
  archive_after_days: 180
  archive_batch_size: 100
  archive_db: archive.db
```

Do not change existing `auto_prune`, `retention_days`, `vacuum_after_prune`, or `min_interval_hours` defaults.

Modify `intellect_state.py` near `maybe_auto_prune_and_vacuum()` to add:

```python
def maybe_auto_archive(
    self,
    archive_after_days: int = DEFAULT_ARCHIVE_AFTER_DAYS,
    batch_size: int = DEFAULT_ARCHIVE_BATCH_SIZE,
    min_interval_hours: int = 24,
    archive_db_name: Optional[str] = None,
) -> Dict[str, Any]:
    ...
```

Behavior:

- Use `state_meta` key `last_auto_archive`, separate from `last_auto_prune`.
- Skip if last archive ran within `min_interval_hours`.
- Call `archive_old_sessions(..., dry_run=False, ...)` when due.
- Never raise; return an `error` field and log on failure.
- Record last-run timestamp even when zero sessions are archived.
- Do not run VACUUM here; keep VACUUM tied to prune settings.

Wire it into startup maintenance:

- `cli.py:_run_state_db_auto_maintenance(session_db)`
- `gateway/run.py` session DB maintenance block

Order:

1. existing one-time session cleanup/finalization
2. `maybe_auto_archive()` if `sessions.auto_archive` is true
3. existing `maybe_auto_prune_and_vacuum()` if `sessions.auto_prune` is true

This means users who opt into both get a recoverable archive pass before any destructive prune pass.

### 4. Tests

Update `tests/intellect_cli/test_sessions_delete.py` using the existing FakeDB/`sys.argv` monkeypatch style.

Add tests for:

- `archive restore` cancels without confirmation and does not call restore.
- `archive restore --yes` calls `restore_archived_session(...)` and prints success.
- `archive restore` reports missing archived session and does not call restore.
- `archive browse` maps archived rows into `_session_browse_picker`, then shows selected session details and restore hint.
- `archive show --limit` limits printed messages.

Update `tests/test_intellect_state.py`.

Add/extend tests for:

- `restore_archived_session()` removes restored sessions/messages from `archive.db` after successful hot restore.
- `search_archived_messages()` no longer returns a restored session.
- `maybe_auto_archive()` archives old ended sessions and records `last_auto_archive`.
- `maybe_auto_archive()` skips within `min_interval_hours`.
- `maybe_auto_archive()` does not touch active sessions.
- corrupt `last_auto_archive` is treated as no prior run, mirroring auto-prune behavior.

Add startup-maintenance tests if an existing test module already covers `cli._run_state_db_auto_maintenance`; otherwise keep the behavior covered by focused unit tests and the direct call path.

### 5. Formal docs

Update user-facing docs:

- `website/docs/user-guide/sessions.md`
  - Add an “Archive Old Sessions” section near existing prune/session management content.
  - Document run/dry-run/list/browse/show/search/restore commands.
  - Explain hot `state.db`, cold `archive.db`, and hot `archive_log`.
  - State that archive is recoverable and prune/delete are destructive.
  - Document automatic archive config.

- `website/docs/reference/cli-commands.md`
  - Expand `intellect sessions` reference with archive subcommands and options.

- `website/docs/developer-guide/session-storage.md`
  - Update architecture diagram to include `archive_log` and sibling `archive.db`.
  - Update current schema version from 11 to 12 if the current code has `SCHEMA_VERSION = 12`.
  - Add archive API and safety/transaction semantics.
  - Add `maybe_auto_archive()` to maintenance docs.

Update progress tracking:

- `docs/plans/2026-05-24-sessiondb-archive-progress.md`
  - Move restore CLI, browse UX, automatic archive, and formal docs from follow-up to implemented after code/docs are complete.
  - Refresh validation commands/results.

## Verification

Run targeted tests:

```bash
scripts/run_tests.sh tests/intellect_cli/test_sessions_delete.py -q
scripts/run_tests.sh tests/test_intellect_state.py::TestSessionArchiving tests/test_intellect_state.py::TestAutoMaintenance -q
```

Run a broader relevant slice:

```bash
scripts/run_tests.sh tests/test_intellect_state.py tests/intellect_cli/test_sessions_delete.py -q
```

For manual smoke, use a temporary profile/home only:

```bash
INTELLECT_HOME=/tmp/intellect-archive-smoke intellect sessions archive --dry-run --older-than-days 180
INTELLECT_HOME=/tmp/intellect-archive-smoke intellect sessions archive list
INTELLECT_HOME=/tmp/intellect-archive-smoke intellect sessions archive search test
```

Avoid manual restore against the real user profile during validation unless explicitly requested.
