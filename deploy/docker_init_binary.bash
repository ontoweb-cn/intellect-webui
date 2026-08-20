#!/bin/bash
# Lightweight entrypoint for Nuitka binary mode.
#
# This is a stripped-down version of docker_init.bash that:
#   1. Handles UID/GID alignment (root → intellect)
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
# When running as root, remap the intellect user to match the host UID/GID
# so bind-mounted volumes are accessible. Then re-exec as intellect.
if [ "$(id -u)" -eq 0 ]; then
  WANTED_UID="${WANTED_UID:-1000}"
  WANTED_GID="${WANTED_GID:-1000}"

  # Auto-detect from mounted volumes — probe each directory and break
  # only when a non-root UID is found (root-owned dirs are skipped).
  for _probe_dir in "/home/intellect/.intellect" "${INTELLECT_HOME:-}" "/opt/data" "/workspace"; do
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

  echo "-- Aligning intellect UID=$WANTED_UID GID=$WANTED_GID"
  groupmod -o -g "$WANTED_GID" intellect 2>/dev/null || true
  usermod  -o -u "$WANTED_UID" intellect 2>/dev/null || true

  # Ensure key directories are owned by the runtime user
  for d in /home/intellect /app /workspace "${QUARTZ_HOME:-}" "${INTELLECT_WEBUI_STATE_DIR:-${INTELLECT_HOME:-/home/intellect/.intellect}/webui}"; do
    if [ -d "$d" ]; then
      chown -R intellect:intellect "$d" 2>/dev/null || true
    fi
  done

  # Re-exec as intellect
  echo "-- Re-execing as intellect (UID=$WANTED_UID)"
  exec su -s /bin/bash -c "exec \"$0\" \"$@\"" intellect
fi

# ── intellect phase ─────────────────────────────────────────────────────
echo "== Running as intellect (UID=$(id -u), GID=$(id -g))"

# Seed /app from /apptoo if needed
if [ ! -f /app/server.bin ] && [ -d /apptoo ]; then
  echo "-- Seeding /app from /apptoo"
  cp -a /apptoo/. /app/ || error_exit "Failed to seed /app from /apptoo"
fi

# Ensure state directory exists
INTELLECT_WEBUI_STATE_DIR="${INTELLECT_WEBUI_STATE_DIR:-${INTELLECT_HOME:-/home/intellect/.intellect}/webui}"
if [ ! -d "$INTELLECT_WEBUI_STATE_DIR" ]; then
  mkdir -p "$INTELLECT_WEBUI_STATE_DIR" || error_exit "Failed to create state dir: $INTELLECT_WEBUI_STATE_DIR"
fi

# Ensure workspace directory exists
INTELLECT_WEBUI_DEFAULT_WORKSPACE="${INTELLECT_WEBUI_DEFAULT_WORKSPACE:-/workspace}"
if [ ! -d "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" ]; then
  mkdir -p "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" || error_exit "Failed to create workspace: $INTELLECT_WEBUI_DEFAULT_WORKSPACE"
fi

# Normalise the runtime environment after the privilege drop.
# - su without '-' preserves HOME (root's HOME=/root) by default; force the
#   intellect user's real home so Path.home()/workspace resolution works and
#   nothing tries to write under /root (which UID 1000 cannot access).
# - Force a UTF-8 locale so text-mode subprocess pipes (e.g. the Rust agent
#   bridge) decode non-ASCII (Chinese/emoji) output correctly. C.UTF-8 exists
#   on every glibc and does not need locale-gen, so it is reliable even when
#   the inherited en_US.utf8 locale is not generated in the image.
export HOME=/home/intellect
export LANG=C.UTF-8
export LC_ALL=C.UTF-8
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

# Run the Nuitka binary
echo "== Starting Intellect WebUI (binary mode)"
cd /app
exec ./server.bin
