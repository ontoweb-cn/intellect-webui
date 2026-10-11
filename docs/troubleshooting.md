# Troubleshooting

Concrete diagnostic flows for the most common failure modes when running Intellect WebUI. Each entry has the symptom, the diagnostic commands you should run *before* opening an issue, and the fix that has worked for past reporters.

If your symptom isn't listed and the diagnostics don't narrow it down, file a bug at https://gitee.com/ontoweb/intellect-webui/issues — include the **full output** of every command in the relevant section.

---

## "AIAgent not available -- check that intellect-team is on sys.path"

**Symptom.** WebUI starts, shows the chat interface, but every chat request fails immediately with this error in the response or the server log. As of v0.51.6 the error includes a diagnostic block with the running Python interpreter, the relevant `sys.path` entries, and the most-common fix; on older versions the message is bare.

**Why it happens.** The WebUI imports the agent class at chat time via `from run_agent import AIAgent`. That import only succeeds if the running Python's `sys.path` contains either the intellect-team checkout or a pip-installed copy of the agent. Three common failure modes:

1. **Agent installed but not on `sys.path`.** Most common. The agent is checked out somewhere (e.g. `~/Programmes/intellect-team`), the WebUI was launched with a Python that doesn't know about it, and there's no `pip install -e .` linking the two.
2. **Symlink with a typo or wrong target.** A symlink to the agent looks correct on `ls`, but `readlink` resolves to a path that doesn't exist or doesn't contain `agent/__init__.py`.
3. **`INTELLECT_WEBUI_AGENT_DIR` set to the wrong directory.** Override env var beats auto-discovery and points at a directory that has no agent code.

### Step 1 — confirm the agent location

```bash
# If you have ~/intellect-team (the default location):
ls -la ~/intellect-team
readlink ~/intellect-team          # if it's a symlink, where does it resolve?
ls ~/intellect-team/agent/__init__.py 2>&1
```

The third command must succeed (the file must exist). If it fails, your symlink is broken or pointing at a directory that's missing the agent module — fix that first.

### Step 2 — confirm the WebUI is using the right Python

```bash
cd ~/intellect-webui && ./start.sh 2>&1 | grep -iE 'agent|python|intellect_webui_python' | head -20
```

The startup banner prints which Python and agent dir it resolved. If the agent dir is empty or the Python is the wrong one, set the override:

```bash
export INTELLECT_WEBUI_AGENT_DIR=/absolute/path/to/intellect-team
export INTELLECT_WEBUI_PYTHON=/absolute/path/to/agent/venv/bin/python
./start.sh
```

### Step 3 — install the agent in editable mode

This is the most common fix and resolves the original issue #1695:

```bash
cd /path/to/intellect-team          # the directory holding pyproject.toml + the agent/ module
pip install -e .                  # use the same python that runs the WebUI
```

Then restart the WebUI:

```bash
cd ~/intellect-webui
./start.sh
```

### Step 4 — verify by importing manually

If steps 1-3 still don't work, check whether the WebUI's Python can import the agent at all:

```bash
$INTELLECT_WEBUI_PYTHON -c "from run_agent import AIAgent; print('ok')" 2>&1
```

(Replace `$INTELLECT_WEBUI_PYTHON` with the actual Python path from step 2 if the env var isn't set.) If this prints `ok`, the agent IS on `sys.path` for that Python — and the WebUI should work.

If this fails, `import run_agent` itself is broken — check that the agent's pyproject.toml lists `run_agent` as a top-level module or that the agent dir is on PYTHONPATH:

```bash
PYTHONPATH=/path/to/intellect-team $INTELLECT_WEBUI_PYTHON -c "from run_agent import AIAgent; print('ok')"
```

If adding PYTHONPATH fixes it, persist the path either via `pip install -e .` (preferred) or by setting `INTELLECT_WEBUI_AGENT_DIR` to that directory.

### When to file a bug

If after running steps 1-4 the import still fails *and* `pip install -e .` succeeded *and* `PYTHONPATH=... python -c "from run_agent import AIAgent"` succeeds — that's a real WebUI bug. File at https://gitee.com/ontoweb/intellect-webui/issues with:

- The output of every command in steps 1-4
- The full diagnostic block printed by the WebUI's `ImportError` (v0.51.6+)
- Your OS, Python version, and how the agent was installed

---

## "Response interrupted." marker keeps saying "no agent output was recovered"

**Symptom.** After a live response stream stops before a turn completes (manual restart, OOM, crash, browser/SSE disconnect, lost worker bookkeeping, …), the affected chat shows an `**Response interrupted.**` marker. If the run-journal for that turn is already visible on disk, the marker says the partial output was recovered; if not, it preserves the user turn and says no agent output was recovered yet.

**Why.** Sidecar repair re-checks the run-journal after it detects a stale stream and uses the result as a one-shot signal. On WSL2 (9p / DrvFs) and on some network-backed setups, the run-journal `.jsonl` is written by the stopped worker but the WebUI process reads it through a page-cache state that has not yet seen those writes — recovery returns "empty" and the marker would otherwise be baked permanently. The fix introduces a *lazy* retry path: when sidecar repair cannot read visible output but knows the stream id, it stores a `_pending_journal_recovery` flag on the marker and re-attempts recovery from `get_session()` until the journal becomes readable (or the retry budget is exhausted).

**Interruption classes.** The WebUI now keeps the user-facing cases separate instead of implying every stale stream was a restart:

- **Browser/SSE connection interrupted** — the live browser `EventSource` transport dropped. The UI reports `Connection interrupted` and tries status/replay/session restore before showing the final browser-side notice. Chat and gateway SSE errors also POST a small sanitized diagnostic event to `/api/client-events/log` (source, session id, stream id, readyState, visibility, online state, path without query string) so server logs can distinguish browser transport loss from backend worker loss.
- **Lost worker bookkeeping** — the stream id is gone and the worker registry no longer has an active run. Recovery markers carry `interruption_cause: "lost_worker_bookkeeping"` and `/api/chat/stream/status` reports `terminal_state: "lost-worker-bookkeeping"` for non-terminal journals that are no longer active.
- **Stream/run split-brain** — the stream is gone but `ACTIVE_RUNS` still lists the worker. Recovery markers carry `interruption_cause: "stream_run_split_brain"` so the transcript says this is a bookkeeping split-brain rather than a restart.
- **Process crash/restart** — `SERVER_START_TIME` is newer than `pending_started_at`, meaning the WebUI process started after the turn began. Recovery markers carry `interruption_cause: "process_restart"` and explicitly say the process-start evidence points to a crash or restart.

**Diagnostic.**

The on-disk locations below assume the default `~/.intellect/webui` state directory. If you override it via `INTELLECT_WEBUI_STATE_DIR`, substitute that path for `~/.intellect/webui` in every step.

1. Identify the affected session id and stream id from the marker. The marker JSON lives at `~/.intellect/webui/sessions/<sid>.json`; after the fix it shows them on the `_journal_retry_stream_id` key. Pre-fix sessions only carry the legacy wording, with no retry meta.
2. Check whether the run-journal contains real events:
   ```bash
   ls -la ~/.intellect/webui/sessions/_run_journal/<sid>/<stream_id>.jsonl
   head -2 ~/.intellect/webui/sessions/_run_journal/<sid>/<stream_id>.jsonl
   ```
   If the file exists and contains `token` / `tool` events, the lazy-retry path will pick them up the next time the session is opened.

**Fix.** Reload the session in the browser. On the next `get_session()` call the marker is re-evaluated; if the journaled events are visible on disk the marker promotes to *"The partial output above was recovered from the run journal …"* wording and the journaled assistant text + tool cards land above the marker in chronological order. No manual sidecar editing is required.

**Trigger.** Sidebar metadata polling is intentionally not enough to run this self-heal. Requests such as `/api/session?messages=0&resolve_model=0` load the session with `metadata_only=True`, skip the full messages array, and therefore skip the lazy journal retry helper. Click/open the affected conversation so the message panel performs a full `messages=1` load; that full render is what re-checks the journal and can promote the marker.

**Caps.** The lazy retry path gives up after 12 failed attempts or 24h of wall-clock age, at which point the marker is demoted to a neutral *"Partial output may have been lost."* wording so the "reload to retry" prompt doesn't linger forever for genuinely lost journals.

**When to file a bug.** If, after the fix, you see the lazy-retry wording (*"Recovering the partial output from the run journal — reload this session to retry."*) but reloading the session never promotes it to the recovered wording even though the `.jsonl` clearly contains `token` events, capture the marker JSON and the run-journal file and file a bug.

---

## SSE session list flickering / reconnect storm

**Symptom.** The sidebar session list refreshes every ~1 second, the browser devtools Network tab shows a rapid cycle of `session-events` or `gateway/sse/stream` connections being opened and closed, and CPU usage is elevated even when nothing else is happening on the page.

**Why it happens.** The WebUI SSE endpoints (`/api/session-events`, `/api/gateway/sse/stream`) previously emitted `Connection: close` on every response. Browsers (Chrome, Firefox) treat this header as a hard signal that the EventSource lifecycle is over and immediately reconnect, creating a tight loop of connect → snapshot → disconnect that repeats indefinitely (#3103).

**Fix.** This is fixed in the current version — the `Connection: close` header is no longer emitted on long-lived SSE streams, and the reconnect storm no longer occurs. If you are still seeing this behavior:

1. Confirm you are running the latest WebUI version.
2. Check whether a reverse proxy (nginx, Caddy, Traefik) is injecting its own `Connection: close` header on SSE responses. For nginx, ensure `proxy_set_header Connection '';` is set for the SSE location block.
3. If using Cloudflare or another CDN, verify it is not stripping the SSE response headers — some CDN plans do not support long-lived SSE connections.

**When to file a bug.** If you're on the latest version, no reverse proxy is involved, and the flickering persists with `Connection` headers absent from the SSE response, capture a browser HAR file of the SSE connections and file a bug.

---

## /api/media returns 403 for a file inside the Intellect home

**Symptom.** A file that exists on disk under `~/.intellect/` or the WebUI state directory returns HTTP 403 when requested through `/api/media`. The same file works when copied to the active workspace and requested through the workspace path.

**Why it happens.** The `/api/media` endpoint applies a hard-deny guard (#3234) that blocks access to Intellect's own internal state and secret/config files — even when those files sit under an allowlisted root. This prevents an attacker-influenced agent output from exfiltrating credentials, session data, or internal state by emitting `file://` or `MEDIA:` links that the browser would fetch through the authenticated `/api/media` handler.

The denied basenames include:
```
settings.json, state.db, state.db-wal, state.db-shm,
auth.json, auth.lock, config.yaml, config.yml, .env,
.signing_key, .pbkdf2_key, .sessions.json,
google_token.json, google_client_secret.json,
gateway_state.json, channel_directory.json, jobs.json
```

The denied subdirectories (in their entirety) include:
```
sessions, memories, profiles, cron, logs, checkpoints, backups
```

**Fix.** If you legitimately need to serve a file that matches a denied basename or sits in a denied subdirectory, move it into the active workspace and access it through the workspace file browser. The active-workspace carve-out allows files inside a genuine project workspace to bypass the deny list — but only when the workspace is not `$HOME`, not an Intellect root, not a profiles directory, and not an internal state subdirectory.

**When to file a bug.** If `/api/media` returns 403 for a file that is clearly a user workspace file (not in a denied subdirectory, not matching a denied basename) and the active workspace is a normal project directory, capture the full request URL path and the resolved filesystem path and file a bug.

---

## PostgreSQL storage migration

**Symptom.** `intellect db migrate-sqlite-to-pg` fails with `ImportError` / missing `sqlalchemy`, or `pip install 'intellect-team[db-postgresql]'` returns `No matching distribution found`.

**Why.** PostgreSQL support is an optional extra defined in the **intellect-team source tree** (`pyproject.toml` → `[project.optional-dependencies] db-postgresql`). **`intellect-team` is not published to PyPI** in this release train, so pip cannot resolve the package name from the internet.

### Install PG dependencies

From your intellect-team checkout (use the **same Python/venv** that runs `intellect`):

```bash
cd /path/to/intellect-team
uv pip install -e ".[db-postgresql]"
```

If editable install is slow or fails on dependency resolution, install the four packages directly:

```bash
uv pip install \
  'sqlalchemy[asyncio]>=2.0.43,<3' \
  'psycopg2-binary>=2.9.11,<3' \
  'asyncpg>=0.31.0,<0.32' \
  'alembic>=1.16.4,<2'
```

Verify:

```bash
python -c "import sqlalchemy, psycopg2; print('ok')"
```

### Migrate SQLite → PostgreSQL

1. Set DSN in `~/.intellect/config.yaml` under `storage.postgresql.dsn` or in `~/.intellect/.env` as `INTELLECT_PG_DSN`.
2. Dry-run: `intellect db migrate-sqlite-to-pg --dry-run`
3. Apply: `intellect db migrate-sqlite-to-pg --apply-config`
4. Check: `intellect doctor --storage`
5. Restart WebUI; open the sidebar and confirm agent/CLI sessions list and message load.

The apply step keeps a backup at `~/.intellect/state.db.pre-pg-migrate.<timestamp>` and sets `storage.backend: postgresql`. The old `state.db` file may remain on disk until you delete it manually.

### Rollback

1. Restore `storage.backend: sqlite` in `config.yaml`.
2. Replace `state.db` from the `.pre-pg-migrate.*` backup if needed.
3. Restart WebUI and gateway.

### Kanban unified storage (T1)

When `kanban.storage` is `unified`, kanban tables live in the same database as sessions (`state.db` or PostgreSQL). Migrate from legacy `~/.intellect/kanban.db`:

```bash
intellect db migrate-kanban --dry-run
intellect db migrate-kanban --apply-config
```

**Limits (2026-06-05):** default board only; extra boards under `kanban/boards/<slug>/` must stay on `kanban.storage: legacy` until multi-board unified support ships. After `--apply-config`, `kanban.storage: unified` is written to `config.yaml`.

### Profile backup (T6)

```bash
intellect db backup
intellect db backup-inspect ~/.intellect/backups/intellect-backup-<timestamp>.tar.gz
```

Creates a gzip tarball under `~/.intellect/backups/` with `manifest.json`, `config.yaml`, WebUI `webui/sessions/*.json`, and either `state.pg.dump` (when `pg_dump` is available) or `postgresql.note.txt` plus manual dump instructions.

### When to file a bug

If PG deps are installed, `doctor --storage` passes, but WebUI sidebar shows no agent sessions while `intellect` CLI sessions exist in PG — capture `intellect doctor --storage` output, `storage.backend` from config, and WebUI server logs.

---

## Multi-user session isolation (members.enabled)

**Symptom.** After enabling multi-user mode, member A sees member B's chats in the sidebar, or `GET /api/session?session_id=…` returns another user's transcript.

**Why.** Legacy sessions created before isolation may have `member_id: null` in `sessions/*.json` and NULL in the session store. Under `strict` visibility they should be hidden from ordinary members — but un-migrated NULL rows or missing stamps on new writes can still leak or confuse lists.

**Diagnostics**

```bash
intellect members sessions audit-null
intellect doctor
intellect doctor --storage    # includes isolation when members.enabled
cd intellect-webui && pytest tests/test_session_member_scope.py -q
```

**Fix**

1. Assign legacy sessions to the bootstrap owner:  
   `intellect members sessions migrate-ownership --member-id <hex> [--dry-run]`
2. Confirm `members.session_isolation.legacy_null_visibility: strict` in `config.yaml`.
3. Full rollout checklist: [`docs/session-isolation-rollout.md`](session-isolation-rollout.md).

**PostgreSQL:** `audit-null` and `migrate-ownership` use `SessionDB` — no manual `sqlite3 state.db` on PG deployments.

---

## Mic button dimmed / "Voice input needs HTTPS" toast (voice input over plain HTTP)

**Symptom.** The composer mic button is visible but dimmed; tapping it toasts "Voice input needs HTTPS — open this page via HTTPS or localhost" (needs HTTPS before voice input can be used). Or: clicking the mic immediately fails with that same message after a first "speech recognition" attempt.

**Why.** Browsers only expose microphone capture in a **secure context**. Over plain HTTP served to a non-localhost address, `navigator.mediaDevices` (MediaRecorder fallback) and — on iOS Safari — `SpeechRecognition` do not exist at all, and desktop Chrome's SpeechRecognition fails with `network`/`not-allowed`. Self-hosted LAN/Tailscale access over `http://<lan-ip>:9119` is exactly this case, so the WebUI keeps the button visible and explains itself instead of silently hiding it.

**Fix** (pick one)

1. **Open the UI on `localhost`** — `http://localhost:9119` on the same machine is a secure context; dictation works as-is.
2. **Tailscale Serve** (easiest for phones; flags below need Tailscale ≥ 1.40 — the `serve` CLI changed shape several times, check `tailscale serve --help` if it errors): `tailscale serve --bg --https=443 http://localhost:9119`, then open `https://<your-host>.<tailnet>.ts.net`.
3. **Reverse proxy with TLS** — put nginx/Caddy in front and proxy to `127.0.0.1:9119` (the WebUI is a plain HTTP server; TLS terminates at the proxy).

**When to file a bug.** If the button is dimmed while the address bar shows `https://` or `localhost`, or the toast appears in a secure context, the `window.isSecureContext` gating in `static/boot.js` is misfiring — include the URL scheme and browser version.

This document grows over time. If a recurring failure mode isn't covered here yet, add it via PR. The format for each entry: **Symptom → Why → Diagnostic commands → Fix → When to file a bug**.

Related references:

- [`docs/plans/README.md`](plans/README.md) — cross-repo storage milestones (W1–W6, R2/R3).
- [`docs/supervisor.md`](supervisor.md) — process-supervisor setup (launchd, systemd, supervisord, runit/s6) including the bootstrap supervisor-foreground flag.
- [`docs/docker.md`](docker.md) — Docker compose setup, common failure modes, bind-mount migration.
- [`docs/wsl-autostart.md`](wsl-autostart.md) — WSL2 auto-start at login on Windows.
- [`docs/EXTENSIONS.md`](EXTENSIONS.md) — WebUI extension injection, security model, examples.
