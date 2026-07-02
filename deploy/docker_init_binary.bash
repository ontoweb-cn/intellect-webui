#!/bin/bash
# Lightweight entrypoint for Nuitka binary mode.
#
# This is a stripped-down version of docker_init.bash that:
#   1. Handles UID/GID alignment (root → intellectwebui)
#   2. Seeds /app from /apptoo
#   3. Sets up state/workspace directories
#   4. Execs server.bin directly (no Python venv, no pip install)
#
# The full docker_init.bash is NOT used in binary mode because it
# expects python3 + uv + venv + pip, none of which are needed when
# the server is a self-contained Nuitka onefile binary.

set -e

error_exit() {
  echo "!! ERROR: $*" >&2
  exit 1
}

echo "== Intellect WebUI — binary mode entrypoint"

# ── UID/GID alignment (root phase) ───────────────────────────────────────────
# When running as root, remap the intellectwebui user to match the host UID/GID
# so bind-mounted volumes are accessible. Then re-exec as intellectwebui.
if [ "$(id -u)" -eq 0 ]; then
  WANTED_UID="${WANTED_UID:-1024}"
  WANTED_GID="${WANTED_GID:-1024}"

  # Auto-detect from mounted volumes — probe each directory and break
  # only when a non-root UID is found (root-owned dirs are skipped).
  for _probe_dir in "/home/intellectwebui/.intellect" "${INTELLECT_HOME:-}" "/opt/data" "/workspace"; do
    if [ -d "$_probe_dir" ]; then
      _detected_uid=$(stat -c '%u' "$_probe_dir" 2>/dev/null || echo "")
      _detected_gid=$(stat -c '%g' "$_probe_dir" 2>/dev/null || echo "")
      _found_uid=0
      if [ -n "$_detected_uid" ] && [ "$_detected_uid" != "0" ]; then
        echo "-- Auto-detected UID: $_detected_uid (from $_probe_dir)"
        WANTED_UID="$_detected_uid"
        _found_uid=1
      fi
      if [ -n "$_detected_gid" ] && [ "$_detected_gid" != "0" ]; then
        echo "-- Auto-detected GID: $_detected_gid (from $_probe_dir)"
        WANTED_GID="$_detected_gid"
      fi
      # Only stop probing when we found a meaningful (non-root) owner
      if [ "$_found_uid" -eq 1 ]; then
        break
      fi
    fi
  done

  echo "-- Aligning intellectwebui UID=$WANTED_UID GID=$WANTED_GID"
  groupmod -o -g "$WANTED_GID" intellectwebui 2>/dev/null || true
  usermod  -o -u "$WANTED_UID" intellectwebui 2>/dev/null || true

  # Ensure key directories are owned by the runtime user
  for d in /home/intellectwebui /app /workspace "${INTELLECT_WEBUI_STATE_DIR:-${INTELLECT_HOME:-/home/intellectwebui/.intellect}/webui}"; do
    if [ -d "$d" ]; then
      chown -R intellectwebui:intellectwebui "$d" 2>/dev/null || true
    fi
  done

  # Re-exec as intellectwebui
  echo "-- Re-execing as intellectwebui (UID=$WANTED_UID)"
  exec su -s /bin/bash -c "exec \"$0\" \"$@\"" intellectwebui
fi

# ── intellectwebui phase ─────────────────────────────────────────────────────
echo "== Running as intellectwebui (UID=$(id -u), GID=$(id -g))"

# Seed /app from /apptoo if needed
if [ ! -f /app/server.bin ] && [ -d /apptoo ]; then
  echo "-- Seeding /app from /apptoo"
  cp -a /apptoo/. /app/ || error_exit "Failed to seed /app from /apptoo"
fi

# Ensure state directory exists
INTELLECT_WEBUI_STATE_DIR="${INTELLECT_WEBUI_STATE_DIR:-${INTELLECT_HOME:-/home/intellectwebui/.intellect}/webui}"
if [ ! -d "$INTELLECT_WEBUI_STATE_DIR" ]; then
  mkdir -p "$INTELLECT_WEBUI_STATE_DIR" || error_exit "Failed to create state dir: $INTELLECT_WEBUI_STATE_DIR"
fi

# Ensure workspace directory exists
INTELLECT_WEBUI_DEFAULT_WORKSPACE="${INTELLECT_WEBUI_DEFAULT_WORKSPACE:-/workspace}"
if [ ! -d "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" ]; then
  mkdir -p "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" || error_exit "Failed to create workspace: $INTELLECT_WEBUI_DEFAULT_WORKSPACE"
fi

# Run the Nuitka binary
echo "== Starting Intellect WebUI (binary mode)"
cd /app
exec ./server.bin
