# Intellect WebUI — Docker setup guide

This is the comprehensive Docker reference. For a 5-minute quickstart, see the [README Docker section](../README.md#docker).

## TL;DR — pick one

| Setup | When to use | File |
|---|---|---|
| **Single-container** (recommended) | **Community Edition** — personal / SQLite chat. WebUI runs the agent in-process. | `docker-compose.yml` |
| **Team stack** | **Team Edition** — PostgreSQL + Redis + multi-user members. | `docker-compose.team.yml` |
| **Two-container** | You want isolation between gateway (CLI/Telegram/cron) and chat UI. | `docker-compose.two-container.yml` |
| **All-in-one image** (community fork — third-party, not maintained by us) | Podman 3.4 / multi-arch / supervisord-style preference. | [sunnysktsang/intellect-suite](https://github.com/sunnysktsang/intellect-suite) — see [#1399](https://gitee.com/ontoweb/intellect-webui/issues/1399) for the original discussion |

For the agent monitoring dashboard (`intellect dashboard`, port 9009), run it on the host or inside the agent container — see [`docs/webui-vs-dashboard.md`](webui-vs-dashboard.md).

If something stops working, **start with the single-container setup** — it's the simplest path and fixes most permission/UID/path-mismatch issues by construction.

For **Community vs Team** product Editions (config, members, compose choice), see [`editions.md`](editions.md).

## Memory plugins (Graphiti + Hindsight)

| Plugin | Compose support | How it works |
|---|---|---|
| **Graphiti** | `docker-compose.yml`, `docker-compose.two-container.yml` | A **FalkorDB** sidecar (`falkordb:6379`, host `127.0.0.1:6380`) ships with both stacks. Set `memory.provider: graphiti` in `config.yaml`; compose already sets `GRAPHITI_FALKORDB_HOST` / `GRAPHITI_FALKORDB_PORT`. Data persists in the `falkordb-data` named volume. |
| **Hindsight** | All WebUI images (any compose file) | `docker_init.bash` installs `hindsight-client>=0.4.22` on every startup, outside the `.deps_installed` fast-restart guard. No extra compose service required. |

**Members / OAuth:** both stacks listen on port **9119** by default. Register your IdP callback as `http://127.0.0.1:9119/api/members/oauth/callback` (or match whatever host/port you publish). See [`docs/members-oauth-webui.md`](members-oauth-webui.md).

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

## 5-minute quickstart (single container)

```bash
git clone https://gitee.com/ontoweb/intellect-webui
cd intellect-webui
cp .env.docker.example .env
# Edit .env if needed (most users can skip this on Linux)
docker compose up -d
open http://localhost:9119
```

That's it. Your existing `~/.intellect` directory is mounted, your `~/workspace` is browsable, and the WebUI auto-detects your UID/GID from the mounted volume.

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
docker compose down && docker compose up -d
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

> ⚠️ **Multi-container warning**: `INTELLECT_HOME_MODE` has DIFFERENT semantics in the agent image vs. the WebUI:
> - **WebUI**: credential FILE mode threshold (`0640` allows group bits on `.env`)
> - **Agent**: `INTELLECT_HOME` *directory* mode (default `0700`)
>
> `0640` on a directory has no owner-execute bit, so the agent can't traverse its own home → bricked. For multi-container setups, use `INTELLECT_HOME_MODE=0750` (group-traversable) or `0701` (x-only). The compose files have per-service comments that match each side's semantics.

### 3. "Workspace appears empty even though my files are there"

**Symptom**: WebUI loads but `/workspace` shows no files.

**Cause**: Same as #1 — UID mismatch on the bind mount.

**Fix**: Same as #1 — match host UID/GID via `.env`.

### 4. "Two-container setup: WebUI can't find agent source" (#858)

**Symptom**: WebUI logs at startup:
```
!! WARNING: intellect-agent source not found.
!!   Looked in: /home/intellectwebui/.intellect/intellect-agent
!!              /opt/intellect
```

**Cause**: The agent's source (`/opt/intellect` inside the agent container) needs to be exposed to the WebUI container via a shared volume. The two-container compose file does this via `intellect-agent-src` named volume, but if you're using bind mounts incorrectly the path won't resolve.

**Fix**: Use the named volumes that ship with `docker-compose.two-container.yml` — don't replace them with bind mounts unless you know what you're doing. The agent container writes its source to `/opt/intellect`, and the WebUI mounts that volume at `/home/intellectwebui/.intellect/intellect-agent`.

If you must use a bind mount: pick a host path, then mount it to `/opt/intellect` in the agent container AND `/home/intellectwebui/.intellect/intellect-agent` in the WebUI container.

### 5. "Tools (git, node, etc.) missing in two-container setup" (#681)

**Symptom**: You ask the agent to run `git status` in chat and it errors with `command not found`.

**Cause**: This is **architectural, not a bug**. In the two-container setup, agent processes started by the WebUI run **inside the WebUI container**, not the agent container. The WebUI image doesn't include git/node by design (it's a UI image, not a tool host).

**Workarounds**:
- **Single-container setup** (`docker-compose.yml`) — everything in one container, no boundary
- **Custom WebUI image** — extend the `Dockerfile` to install the tools you need
- **Combined image** ([sunnysktsang/intellect-suite](https://github.com/sunnysktsang/intellect-suite)) — community fork that ships agent+webui+dashboard in one container

### 6. "config.yaml not loaded"

**Symptom**: You have a `config.yaml` in your host `~/.intellect/`, but the WebUI shows "no model configured" or doesn't pick up your custom providers.

**Cause**: Either the file isn't readable (UID/GID issue, see #1) or it's not in the expected path inside the container.

**Fix**:
- Verify: `docker exec intellect-webui ls -la /home/intellectwebui/.intellect/config.yaml`
- If it doesn't exist: your host bind mount is pointing at the wrong directory.
- If it exists but is unreadable: see #1 for the UID/GID fix.

### 7. "On Podman: can't share .intellect between containers"

**Symptom**: Two-container setup works on Docker but fails on Podman with permission errors no matter what UID/GID you set.

**Cause**: Podman 3.4 (Ubuntu 22.04 default) has limited support for `userns_mode: keep-id` across multiple containers — files written by one container appear with a different UID in the other.

**Fix**: Either upgrade to Podman 4+ (which fixes this), or use the [single-container setup](#5-minute-quickstart-single-container), or use the [community all-in-one image](https://github.com/sunnysktsang/intellect-suite).

## Multi-container architecture

The two-container setup uses **named Docker volumes** (not bind mounts) by default for a reason: named volumes solve the UID/GID problem by construction. Docker creates the volume's root directory with the correct ownership, all containers reading/writing to it see the same files, no host-side permission setup required.

```
      ┌──────────────┐
      │   falkordb   │  Graphiti memory (host 6380 → container 6379)
      └──────┬───────┘
             │ in-network
             ↓
                 ┌─────────────────────────────────┐
                 │      intellect-home (volume)       │
                 │  (config, sessions, state, ...)  │
                 └─────────────────────────────────┘
                          ↑              ↑
                          │ rw           │ rw
                          │              │
      ┌──────────────┐    │              │    ┌──────────────┐
      │ intellect-agent │────┘              └────│ intellect-webui │
      │  (port 8642) │                        │  (port 9119) │
      └──────────────┘                        └──────────────┘
              │                                       ↑
              │ rw                                    │ ro
              ↓                                       │
      ┌─────────────────────────┐                     │
      │ intellect-agent-src (vol)  │─────────────────────┘
      │ (agent's Python source) │
      └─────────────────────────┘
```

The WebUI container doesn't ship with the agent's Python deps — at startup `docker_init.bash` stages the read-only agent source into a writable temp dir, then runs `uv pip install` against that copy (setuptools would otherwise hit `EROFS` on the `:ro` mount). The WebUI mount is read-only; the agent container is the only writer.

Two-container WebUI pulls `ghcr.io/ontoweb/intellect-webui:latest` by default. Override with `WEBUI_IMAGE` in `.env` after a local `docker build`.

## Upgrading the agent container

The `intellect-agent-src` named volume is initialised from the agent image's `/opt/intellect` on first `up`. Docker reuses the volume verbatim on every subsequent `up` — **even after `docker pull` of a newer agent image**. The cached volume content masks the new image's source tree, so a fresh `docker pull` of `ontoweb/intellect-agent:latest` does not by itself give you the new agent code, dependencies, or entrypoint.

This is the root cause of [#1416](https://gitee.com/ontoweb/intellect-webui/issues/1416): the symptom looked like a missing entrypoint, but the entrypoint was actually present in the new image and hidden behind the stale named volume.

To upgrade the agent image cleanly, drop the source volume before recreating:

```bash
docker compose -f docker-compose.two-container.yml down
docker volume rm <project>_intellect-agent-src
docker compose -f docker-compose.two-container.yml pull
docker compose -f docker-compose.two-container.yml up -d
```

Replace `<project>` with your Compose project name (the parent directory by default; check with `docker volume ls`). The `intellect-home` volume (config, sessions, state) is left untouched — only `intellect-agent-src` (the agent's installed Python source) is recreated.

> The single-container setup (`docker-compose.yml`) does not use `intellect-agent-src` and is not affected by this upgrade pattern — pulling a newer WebUI image and `docker compose up -d --force-recreate` is sufficient.

## What the multi-container setup isolates (and what it doesn't)

The two-container setup gives you **process, network, and resource isolation** between the gateway and the chat UI:

- Each service has its own PID namespace and lifecycle — the agent process can crash without taking down the chat UI and vice versa.
- The gateway API (port 8642) is bound by the agent service only; the WebUI cannot bind it. Other containers reach the gateway via the `intellect-net` Docker network.
- Restart policies, log streams, and container health checks are scoped per service.

What multi-container does **not** isolate:

- **Filesystem boundary.** Both services share `intellect-home` (config, sessions, state), and the WebUI mounts the agent's installed source from `intellect-agent-src`. The WebUI mount is read-only (since v0.51.84), but the agent service still has write access, and both services share the home volume.
- **UID/GID boundary.** Both services default to `${UID:-1000}` so files written by one are readable by the other. If you align them to different UIDs you'll get permission errors on the shared volume.
- **Trust boundary on the agent source.** The WebUI installs Python dependencies from the shared `intellect-agent-src` volume at startup. The read-only mount means a compromised WebUI cannot rewrite the agent source, but it does run code from that volume.

If you need **filesystem isolation** between the chat UI and the agent (e.g. you don't trust the WebUI to read agent state), the multi-container setup is not enough — run the agent on a separate host and connect the WebUI to it via the gateway HTTP API. If you don't need any boundary, the single-container setup is simpler.

## Bind-mount migration (advanced)

If you really need to bind-mount an existing host `~/.intellect` (e.g. you're keeping config in dotfiles, sharing with a non-Docker `intellect` install, etc.):

```yaml
volumes:
  intellect-home:
    driver: local
    driver_opts:
      type: none
      o: bind
      device: /home/youruser/.intellect
  intellect-agent-src:
    driver: local
    driver_opts:
      type: none
      o: bind
      device: /opt/intellect-agent-source
```

**Critical requirements**:

1. The host directory MUST be readable by your container UID. Run `id -u` on the host and ensure `~/.intellect` is owned by that UID (or readable via group bits).
2. ALL containers sharing the volume must run as the SAME UID/GID. Set `UID=$(id -u)` and `GID=$(id -g)` in `.env`.
3. If your host `.env` is mode 0640, set `INTELLECT_SKIP_CHMOD=1` or `INTELLECT_HOME_MODE=0640` so the startup hook doesn't try to enforce 0600.

## Reference

- [`docker-compose.yml`](../docker-compose.yml) — single container (recommended)
- [`docker-compose.two-container.yml`](../docker-compose.two-container.yml) — agent + webui
- [`.env.docker.example`](../.env.docker.example) — environment variable template
- [`Dockerfile`](../Dockerfile) — single-container build
- [`docker_init.bash`](../docker_init.bash) — container entrypoint script

## Related issues

- #1416 — agent-image upgrade requires removing `intellect-agent-src` named volume (see [Upgrading the agent container](#upgrading-the-agent-container))
- #1389 — `INTELLECT_HOME_MODE` override (fixed in v0.50.254 — agent honors `INTELLECT_SKIP_CHMOD` and `INTELLECT_HOME_MODE`)
- #1399 — UID alignment in compose files (fixed in v0.50.260 via PR #1428 + this guide)
- #858 — two-container `/opt/intellect` path confusion
- #681 — tools running in WebUI container, not agent container (architectural)
- #668 — auto-detect UID/GID from mounted volume
- #569 — UID/GID detection priority order

If you hit a new failure mode not covered here, please [open an issue](https://gitee.com/ontoweb/intellect-webui/issues/new) with:

1. Which compose file you used
2. The error from `docker logs intellect-webui`
3. `docker exec intellect-webui id` output
4. `docker exec intellect-webui ls -la /home/intellectwebui/.intellect` output
