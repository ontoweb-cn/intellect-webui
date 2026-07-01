# Intellect WebUI — Docker setup guide

This is the comprehensive Docker reference. For a 5-minute quickstart, see the [README Docker section](../README.md#docker).

## TL;DR

| Setup | When to use | File |
|---|---|---|
| **Team stack** | **Team Edition** — PostgreSQL + Redis + multi-user members. | `docker-compose.team.yml` |

For **Community vs Team** product Editions (config, members, compose choice), see [`editions.md`](editions.md).

## Memory plugins (Hindsight)

| Plugin | How it works |
|---|---|
| **Hindsight** | Add `hindsight-client>=0.4.22` to your `requirements.txt` or install it into the container's venv manually. No extra compose service required. |

**Members / OAuth:** the stack listens on port **9119** by default. Register your IdP callback as `http://127.0.0.1:9119/api/members/oauth/callback` (or match whatever host/port you publish). See [`docs/members-oauth-webui.md`](members-oauth-webui.md).

## Production image security model

The production Docker image is hardened for the normal single-tenant container threat model:
Intellect WebUI assumes one operator controls the container, mounted Intellect home, and workspace.
The image does **not** install `sudo`, does not add runtime users to a sudo group, and does not
grant `NOPASSWD` escalation. If an agent/tool process gains a shell as `intellectwebui`, it should
not be able to become root with a passwordless sudo command.

The entrypoint still starts as `root` for a narrow init phase because Docker bind mounts often need
UID/GID alignment and ownership preparation before the app can read `~/.intellect`, `/workspace`,
`/app`, and `/uv_cache`. After that setup, `docker_init.bash` re-execs itself as the unprivileged
`intellectwebui` user and starts the server there. Init scratch files under `/tmp/intellectwebui_init`
are owner-only (`0700` directory, `0600` files), not world-writable.

For multi-tenant or hostile-container environments, rebuild with your own runtime user, mount policy,
and supervisor assumptions. Development images that need package-manager convenience should add
those tools in a dev-only Dockerfile instead of reintroducing passwordless sudo to production.

## Team Edition quickstart (`docker-compose.team.yml`)

Use this for **new Team installs** with PostgreSQL, Redis, and `members.enabled: true`. You need a local [intellect-agent](https://gitee.com/ontoweb/intellect-agent) checkout for the mount (`INTELLECT_AGENT_SRC`).

```bash
git clone https://gitee.com/ontoweb/intellect-webui
cd intellect-webui
cp .env.docker.team.example .env
# Edit: POSTGRES_PASSWORD, INTELLECT_AGENT_SRC, UID/GID on macOS
docker compose -f docker-compose.team.yml up -d
open http://localhost:9119
```

1. Complete **provider onboarding** in the browser (API keys).
2. Run **Members bootstrap** (Settings → Members & OAuth).
3. Optional HA: set `INTELLECT_WEBUI_WORKERS=2` in `.env` after PG/Redis are healthy.

Reference config mounted into the container: [`deploy/config-team.docker.yaml`](../deploy/config-team.docker.yaml). Edition overview: [`editions.md`](editions.md). Full ops checklist: [`team-edition-runbook.md`](team-edition-runbook.md).

## What goes wrong (and how to fix it)

### 1. "Permission denied" at startup

**Symptom**: Container starts but immediately crashes, logs show:
```
PermissionError: [Errno 13] Permission denied: '/home/intellectwebui/.intellect/...'
```

**Cause**: The container's user (UID 1000 by default) can't read your bind-mounted directory because your host files are owned by a different UID.

**Fix**: Set `UID` and `GID` in `.env` to match your host:
```bash
echo "UID=$(id -u)" >> .env
echo "GID=$(id -g)" >> .env
docker compose -f docker-compose.team.yml down && docker compose -f docker-compose.team.yml up -d
```

On macOS, host UIDs start at 501. On Linux, the first interactive user is usually UID 1000.

> **macOS Docker Desktop**: if UID mapping still misbehaves after the env fix, try toggling **Settings → General → File sharing implementation** between VirtioFS and gRPC-FUSE. Different implementations preserve UIDs across the host/container boundary differently.

### 2. ".env file mode 0640 → permission denied" (#1389)

**Symptom**: You set `INTELLECT_HOME_MODE=0640` (or some other group-readable mode) on your host `.env` file, container starts, then errors out:
```
[security] fixed permissions on .env (0o640 -> 0600)
failed to load .env: open .env: permission denied
```

**Cause**: WebUI's `fix_credential_permissions()` startup hook enforces 0600 by default. This is the right thing for a clean install but conflicts with operator-set modes.

**Fix**: Set one of these env vars in your `.env`:
- `INTELLECT_SKIP_CHMOD=1` — bypass the fixer entirely
- `INTELLECT_HOME_MODE=0640` — allow group bits, only strip world-readable

Both are documented in `api/startup.py::fix_credential_permissions()`.

### 3. "Workspace appears empty even though my files are there"

**Symptom**: WebUI loads but `/workspace` shows no files.

**Cause**: Same as #1 — UID mismatch on the bind mount.

**Fix**: Same as #1 — match host UID/GID via `.env`.

### 4. "config.yaml not loaded"

**Symptom**: You have a `config.yaml` in your host `~/.intellect/`, but the WebUI shows "no model configured" or doesn't pick up your custom providers.

**Cause**: Either the file isn't readable (UID/GID issue, see #1) or it's not in the expected path inside the container.

**Fix**:
- Verify: `docker exec intellect-webui ls -la /home/intellectwebui/.intellect/config.yaml`
- If it doesn't exist: your host bind mount is pointing at the wrong directory.
- If it exists but is unreadable: see #1 for the UID/GID fix.

## Reference

- [`docker-compose.team.yml`](../docker-compose.team.yml) — Team Edition stack
- [`.env.docker.team.example`](../.env.docker.team.example) — Team Edition environment variable template
- [`Dockerfile`](../Dockerfile) — build
- [`docker_init.bash`](../docker_init.bash) — container entrypoint script

## Related issues

- #1389 — `INTELLECT_HOME_MODE` override (fixed in v0.50.254 — agent honors `INTELLECT_SKIP_CHMOD` and `INTELLECT_HOME_MODE`)
- #1399 — UID alignment in compose files (fixed in v0.50.260 via PR #1428 + this guide)
- #569 — UID/GID detection priority order

If you hit a new failure mode not covered here, please [open an issue](https://gitee.com/ontoweb/intellect-webui/issues/new) with:

1. Which compose file you used
2. The error from `docker logs intellect-webui`
3. `docker exec intellect-webui id` output
4. `docker exec intellect-webui ls -la /home/intellectwebui/.intellect` output
