#!/bin/bash

set -e

error_exit() {
  echo -n "!! ERROR: "
  echo $*
  echo "!! Exiting script (ID: $$)"
  exit 1
}

ok_exit() {
  echo $*
  echo "++ Exiting script (ID: $$)"
  exit 0
}

## Environment variables loaded when passing environment variables from user to user
# Ignore list: variables to ignore when loading environment variables from user to user
export ENV_IGNORELIST="HOME PWD USER SHLVL TERM OLDPWD SHELL _ SUDO_COMMAND HOSTNAME LOGNAME MAIL SUDO_GID SUDO_UID SUDO_USER CHECK_NV_CUDNN_VERSION VIRTUAL_ENV VIRTUAL_ENV_PROMPT ENV_IGNORELIST ENV_OBFUSCATE_PART"
# Obfuscate part: part of the key to obfuscate when loading environment variables from user to user, ex: HF_TOKEN, ...
export ENV_OBFUSCATE_PART="TOKEN API KEY"

# Check for ENV_IGNORELIST and ENV_OBFUSCATE_PART
if [ -z "${ENV_IGNORELIST+x}" ]; then error_exit "ENV_IGNORELIST not set"; fi
if [ -z "${ENV_OBFUSCATE_PART+x}" ]; then error_exit "ENV_OBFUSCATE_PART not set"; fi

# whoami fails under set -e if the UID has no /etc/passwd entry (k8s runAsUser).
whoami=$(whoami 2>/dev/null || echo "uid-$(id -u)")
script_dir=$(dirname $0)
script_name=$(basename $0)
echo ""; echo ""
echo "======================================"
echo "=================== Starting script (ID: $$)"
echo "== Running ${script_name} in ${script_dir} as ${whoami}"
script_fullname=$0
echo "  - script_fullname: ${script_fullname}"
ignore_value="VALUE_TO_IGNORE"

# Keep init scratch files private to the container user that owns them.
umask 0077

write_privtmpfile() {
  tmpfile=$1
  if [ -z "${tmpfile}" ]; then error_exit "write_privtmpfile: missing argument"; fi
  if [ -f "$tmpfile" ]; then rm -f "$tmpfile"; fi
  printf '%s' "$2" > "$tmpfile"
  chmod 600 "$tmpfile"
}

itdir=/tmp/intellect_init
if [ ! -d "$itdir" ]; then mkdir -p "$itdir"; fi
chmod 700 "$itdir" || error_exit "Failed to secure $itdir"
if [ ! -d "$itdir" ]; then error_exit "Failed to create $itdir"; fi

# Set user and group id
# logic: if not set and file exists, use file value, else use default. Create file for persistence when the container is re-run
# reasoning: needed when using docker compose as the file will exist in the stopped container, and changing the value from environment variables or configuration file must be propagated from the root init phase to the intellect runtime phase
it=$itdir/intellect_user_uid
if [ -z "${WANTED_UID+x}" ]; then
  if [ -f $it ]; then WANTED_UID=$(cat $it); fi
fi
# Auto-detect from mounted volumes if still unset (#569).
# On macOS, host UIDs start at 501. Using the wrong UID means the container
# user cannot read the bind-mounted files, making the workspace appear empty.
if [ -z "${WANTED_UID+x}" ] || [ "${WANTED_UID}" = "1000" ]; then
  # Priority 1: intellect-home shared volume
  for _probe_dir in "/home/intellect/.intellect" "$INTELLECT_HOME" "/opt/data"; do
    if [ -d "$_probe_dir" ]; then
      _detected_uid=$(stat -c '%u' "$_probe_dir" 2>/dev/null || echo "")
      if [ -n "$_detected_uid" ] && [ "$_detected_uid" != "0" ]; then
        echo "-- Auto-detected UID: $_detected_uid (from $_probe_dir)"
        WANTED_UID=$_detected_uid
        break
      fi
    fi
  done
fi
if [ -z "${WANTED_UID+x}" ] || [ "${WANTED_UID}" = "1000" ]; then
  # Priority 2: /workspace bind-mount
  if [ -d "/workspace" ]; then
    _detected_uid=$(stat -c '%u' "/workspace" 2>/dev/null || echo "")
    if [ -n "$_detected_uid" ] && [ "$_detected_uid" != "0" ]; then
      echo "-- Auto-detected workspace UID: $_detected_uid (from /workspace)"
      WANTED_UID=$_detected_uid
    fi
  fi
fi
WANTED_UID=${WANTED_UID:-1000}
write_privtmpfile $it "$WANTED_UID"
echo "-- WANTED_UID: \"${WANTED_UID}\""

it=$itdir/intellect_user_gid
if [ -z "${WANTED_GID+x}" ]; then
  if [ -f $it ]; then WANTED_GID=$(cat $it); fi
fi
# Auto-detect GID from mounted volumes to match (#569)
if [ -z "${WANTED_GID+x}" ] || [ "${WANTED_GID}" = "1000" ]; then
  # Priority 1: intellect-home shared volume
  for _probe_dir in "/home/intellect/.intellect" "$INTELLECT_HOME" "/opt/data"; do
    if [ -d "$_probe_dir" ]; then
      _detected_gid=$(stat -c '%g' "$_probe_dir" 2>/dev/null || echo "")
      if [ -n "$_detected_gid" ] && [ "$_detected_gid" != "0" ]; then
        echo "-- Auto-detected GID: $_detected_gid (from $_probe_dir)"
        WANTED_GID=$_detected_gid
        break
      fi
    fi
  done
fi
if [ -z "${WANTED_GID+x}" ] || [ "${WANTED_GID}" = "1000" ]; then
  # Priority 2: /workspace bind-mount
  if [ -d "/workspace" ]; then
    _detected_gid=$(stat -c '%g' "/workspace" 2>/dev/null || echo "")
    if [ -n "$_detected_gid" ] && [ "$_detected_gid" != "0" ]; then
      echo "-- Auto-detected workspace GID: $_detected_gid (from /workspace)"
      WANTED_GID=$_detected_gid
    fi
  fi
fi
WANTED_GID=${WANTED_GID:-1000}
write_privtmpfile $it "$WANTED_GID"
echo "-- WANTED_GID: \"${WANTED_GID}\""

echo "== Most Environment variables set"

# Check user id and group id
new_gid=`id -g`
new_uid=`id -u`
echo "== user ($whoami)"
echo "  uid: $new_uid / WANTED_UID: $WANTED_UID"
echo "  gid: $new_gid / WANTED_GID: $WANTED_GID"

save_env() {
  tosave=$1
  echo "-- Saving environment variables to $tosave"
  env | sort > "$tosave"
}

load_env() {
  tocheck=$1
  overwrite_if_different=$2
  ignore_list="${ENV_IGNORELIST}"
  obfuscate_part="${ENV_OBFUSCATE_PART}"
  if [ -f "$tocheck" ]; then
    echo "-- Loading environment variables from $tocheck (overwrite existing: $overwrite_if_different) (ignorelist: $ignore_list) (obfuscate: $obfuscate_part)"
    while IFS='=' read -r key value; do
      doit=false
      # checking if the key is in the ignorelist
      for i in $ignore_list; do
        if [[ "A$key" ==  "A$i" ]]; then doit=ignore; break; fi
      done
      if [[ "A$doit" == "Aignore" ]]; then continue; fi
      rvalue=$value
      # checking if part of the key is in the obfuscate list
      doobs=false
      for i in $obfuscate_part; do
        if [[ "A$key" == *"$i"* ]]; then doobs=obfuscate; break; fi
      done
      if [[ "A$doobs" == "Aobfuscate" ]]; then rvalue="**OBFUSCATED**"; fi

      if [ -z "${!key}" ]; then
        echo "  ++ Setting environment variable $key [$rvalue]"
        doit=true
      elif [ "A$overwrite_if_different" == "Atrue" ]; then
        cvalue="${!key}"
        if [[ "A${doobs}" == "Aobfuscate" ]]; then cvalue="**OBFUSCATED**"; fi
        if [[ "A${!key}" != "A${value}" ]]; then
          echo "  @@ Overwriting environment variable $key [$cvalue] -> [$rvalue]"
          doit=true
        else
          echo "  == Environment variable $key [$rvalue] already set and value is unchanged"
        fi
      fi
      if [[ "A$doit" == "Atrue" ]]; then
        export "$key=$value"
      fi
    done < "$tocheck"
  fi
}

chown_home_intellect() {
  chown -R "${WANTED_UID}:${WANTED_GID}" /home/intellect
}

# The production image does not ship sudo. The entrypoint starts as root only
# long enough to align the intellect UID/GID with mounted volumes, prepare
# root-owned paths, and then drop privileges for the server process.
if [ "A${whoami}" == "Aroot" ]; then
  echo "-- Running as root for one-time container init; will switch to intellect"

  # We are altering the UID/GID of the intellect user to the desired ones and restarting as that user
  # using usermod for the already created intellect user, knowing it is not already in use
  # per usermod manual: "You must make certain that the named user is not executing any processes when this command is being executed"
  # Guard for read-only root filesystem (podman with read_only=true, issue #1470).
  _readonly_root=false
  if ! sh -c 'test -w /etc/group && test -w /etc/passwd' 2>/dev/null; then
    _readonly_root=true
    echo "  !! Detected read-only root filesystem — /etc/group or /etc/passwd is not writable"
  fi
  if [ "A${_readonly_root}" == "Atrue" ]; then
    _current_intellect_gid=$(id -g intellect 2>/dev/null || echo "")
    _current_intellect_uid=$(id -u intellect 2>/dev/null || echo "")
    if [ "A${_current_intellect_gid}" == "A${WANTED_GID}" ] && [ "A${_current_intellect_uid}" == "A${WANTED_UID}" ]; then
      echo "  -- Skipping groupmod/usermod — intellect already has UID ${WANTED_UID} GID ${WANTED_GID} and root fs is read-only"
    else
      error_exit "Cannot modify /etc/group or /etc/passwd (read-only root fs). Set UID=${_current_intellect_uid} and GID=${_current_intellect_gid} to match, or run without read_only=true. See issue #1470."
    fi
  else
    groupmod -o -g "${WANTED_GID}" intellect || error_exit "Failed to set GID of intellect user"
    usermod -o -u "${WANTED_UID}" intellect || error_exit "Failed to set UID of intellect user"
  fi

  chown_home_intellect || error_exit "Failed to set owner of /home/intellect"

  echo ""; echo "-- Preparing /app for the intellect runtime user"
  mkdir -p /app || error_exit "Failed to create /app directory"
  chown intellect:intellect /app || error_exit "Failed to set owner of /app to intellect user"
  rsync -av --chown=intellect:intellect /apptoo/ /app/ || error_exit "Failed to sync /apptoo to /app with correct ownership"

  if [ -z "${INTELLECT_WEBUI_DEFAULT_WORKSPACE+x}" ]; then export INTELLECT_WEBUI_DEFAULT_WORKSPACE="/workspace"; fi
  if [ ! -d "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" ]; then
    mkdir -p "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" || error_exit "Failed to create default workspace at $INTELLECT_WEBUI_DEFAULT_WORKSPACE"
  fi
  if [ ! -d "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" ]; then error_exit "INTELLECT_WEBUI_DEFAULT_WORKSPACE directory does not exist at $INTELLECT_WEBUI_DEFAULT_WORKSPACE"; fi
  chown intellect:intellect "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" 2>/dev/null || echo "!! WARNING: Could not chown $INTELLECT_WEBUI_DEFAULT_WORKSPACE (continuing)"

  export UV_CACHE_DIR=${UV_CACHE_DIR:-/uv_cache}
  mkdir -p "${UV_CACHE_DIR}" || error_exit "Failed to create ${UV_CACHE_DIR} directory"
  chown intellect:intellect "${UV_CACHE_DIR}" || error_exit "Failed to set owner of ${UV_CACHE_DIR} to intellect user"

  chown -R "${WANTED_UID}:${WANTED_GID}" "$itdir" || error_exit "Failed to set owner of $itdir"
  # Issue #2010 — Railway / user-namespaced runtimes: in-container UID 0 may map
  # to a host UID outside the writable subuid range, so /tmp writes fail despite
  # id -u == 0. Probe writability and fall back through $itdir → /app.
  ENV_FILE="/tmp/intellect_root_env.txt"
  if ! ( : > "$ENV_FILE" ) 2>/dev/null; then
    ENV_FILE="${itdir:-/tmp/intellect_init}/intellect_root_env.txt"
    mkdir -p "$(dirname "$ENV_FILE")" 2>/dev/null
    if ! ( : > "$ENV_FILE" ) 2>/dev/null; then
      ENV_FILE="/app/.intellect_root_env"
    fi
    echo "  !! /tmp not writable by root — falling back to $ENV_FILE (user-namespaced runtime?)"
  fi
  save_env "$ENV_FILE"
  chown "${WANTED_UID}:${WANTED_GID}" "$ENV_FILE" || error_exit "Failed to set owner of $ENV_FILE"
  chmod 600 "$ENV_FILE" || error_exit "Failed to secure $ENV_FILE"
  export _HW_ROOT_ENV_PATH="$ENV_FILE"

  # restart the script as intellect set with the correct UID/GID this time
  echo "-- Restarting as intellect user with UID ${WANTED_UID} GID ${WANTED_GID}"
  exec su -s /bin/bash -c "exec \"${script_fullname}\"" intellect || error_exit "subscript failed"
fi

# If we are here, the script is started as an unprivileged runtime user.
# Because the whoami value for the intellect user can be any existing user, we cannot check against it;
# instead we check if the UID/GID are the expected ones.
if [ "$WANTED_GID" != "$new_gid" ]; then error_exit "intellect MUST be running as UID ${WANTED_UID} GID ${WANTED_GID}, current UID ${new_uid} GID ${new_gid}"; fi
if [ "$WANTED_UID" != "$new_uid" ]; then error_exit "intellect MUST be running as UID ${WANTED_UID} GID ${WANTED_GID}, current UID ${new_uid} GID ${new_gid}"; fi

########## 'intellect' specific section below

# We are therefore running as intellect
echo ""; echo "== Running as intellect"

# Load environment variables one by one if they do not exist from the root init phase
tmp_root_env="${_HW_ROOT_ENV_PATH:-/tmp/intellect_root_env.txt}"
if [ -f $tmp_root_env ]; then
  echo "-- Loading not already set environment variables from $tmp_root_env"
  load_env $tmp_root_env true
fi

##
if [ ! -f /app/server.py ] && [ -d /apptoo ]; then
  echo ""; echo "-- Seeding /app from /apptoo (rootless startup)"
  cp -a /apptoo/. /app/ || error_exit "Failed to seed /app from /apptoo (is /app writable by the runtime user?)"
fi

echo ""; echo "-- Verifying /app is writable by the intellect runtime user"
if [ ! -d /app ]; then error_exit "/app directory does not exist"; fi
it=/app/.testfile; touch $it || error_exit "Failed to verify /app directory"
rm -f $it || error_exit "Failed to delete test file in /app"

######## Environment variables (consume AFTER the load_env)

echo ""; echo "== Checking required environment variables for intellect-webui"

echo ""; echo "-- INTELLECT_WEBUI_STATE_DIR: Where to store sessions, workspaces, and other state (default: ~/.intellect/webui)"
if [ -z "${INTELLECT_WEBUI_STATE_DIR+x}" ]; then error_exit "INTELLECT_WEBUI_STATE_DIR not set"; fi; 
echo "-- INTELLECT_WEBUI_STATE_DIR: $INTELLECT_WEBUI_STATE_DIR"
if [ ! -d "$INTELLECT_WEBUI_STATE_DIR" ]; then mkdir -p $INTELLECT_WEBUI_STATE_DIR || error_exit "Failed to create state directory at $INTELLECT_WEBUI_STATE_DIR"; fi
if [ ! -d "$INTELLECT_WEBUI_STATE_DIR" ]; then error_exit "INTELLECT_WEBUI_STATE_DIR directory does not exist at $INTELLECT_WEBUI_STATE_DIR"; fi
it="$INTELLECT_WEBUI_STATE_DIR/.testfile"; touch $it || error_exit "Failed to verify state directory at $INTELLECT_WEBUI_STATE_DIR"
rm -f $it || error_exit "Failed to delete test file in $INTELLECT_WEBUI_STATE_DIR"

echo ""; echo "-- INTELLECT_WEBUI_DEFAULT_WORKSPACE: Default workspace directory shown on first launch"
if [ -z "${INTELLECT_WEBUI_DEFAULT_WORKSPACE+x}" ]; then echo "INTELLECT_WEBUI_DEFAULT_WORKSPACE not set, setting to /workspace"; export INTELLECT_WEBUI_DEFAULT_WORKSPACE="/workspace"; fi;
echo "-- INTELLECT_WEBUI_DEFAULT_WORKSPACE: $INTELLECT_WEBUI_DEFAULT_WORKSPACE"
# The root init phase creates/chowns missing bind-mount directories before
# dropping privileges. After that, the runtime user only verifies access.
if [ ! -d "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" ]; then
  mkdir -p "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" || error_exit "Failed to create default workspace at $INTELLECT_WEBUI_DEFAULT_WORKSPACE"
fi
if [ ! -d "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" ]; then error_exit "INTELLECT_WEBUI_DEFAULT_WORKSPACE directory does not exist at $INTELLECT_WEBUI_DEFAULT_WORKSPACE"; fi
# Only write-test if the workspace is writable. Read-only bind-mounts (:ro)
# are valid — the workspace is used for browsing, not writing by the server.
if [ -w "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" ]; then
  it="$INTELLECT_WEBUI_DEFAULT_WORKSPACE/.testfile"; touch $it && rm -f $it || echo "!! WARNING: Could not write to $INTELLECT_WEBUI_DEFAULT_WORKSPACE (continuing)"
else
  echo "-- INTELLECT_WEBUI_DEFAULT_WORKSPACE is read-only — skipping write check (read-only workspace is supported)"
fi

echo ""; echo "==================="
echo ""; echo "== Activating pre-installed virtual environment for intellect-webui"

# uv is pre-installed system-wide during docker build (in /usr/local/bin).
# The venv is pre-built at /apptoo/venv/ during docker build and seeded into
# /app/ by the K8S init container (seed-app) or by the root-phase rsync
# (non-K8S docker run).  No internet/PyPI access is needed at runtime —
# all deps (WebUI + intellect-team[all] + hindsight-client) are pre-installed.
#
# Fix relocated paths: the venv was built at /apptoo/venv/ but the runtime
# path is /app/venv/.  Hardcoded paths in activate scripts and entry-point
# shebangs must be updated to the runtime location.
_fix_venv_paths() {
  local _src="/apptoo/venv"
  local _dst="/app/venv"
  if [ -f "${_dst}/bin/activate" ] && grep -q "${_src}" "${_dst}/bin/activate" 2>/dev/null; then
    echo "-- Fixing venv paths: ${_src} → ${_dst}"
    sed -i "s|${_src}|${_dst}|g" "${_dst}/bin/activate" 2>/dev/null || true
    for _script in "${_dst}/bin"/*; do
      [ -f "$_script" ] || continue
      if head -1 "$_script" 2>/dev/null | grep -q "${_src}"; then
        sed -i "1s|${_src}|${_dst}|" "$_script" 2>/dev/null || true
      fi
    done
    echo "-- Venv paths fixed"
  fi
}
_fix_venv_paths

export VIRTUAL_ENV=/app/venv
test -d /app/venv || error_exit "Virtual environment not found at /app/venv"
test -f /app/venv/bin/activate || error_exit "venv activate script not found"

echo "";echo "== Activating intellect webui's virtual environment"
source /app/venv/bin/activate || error_exit "Failed to activate intellect virtual environment"
test -x /app/venv/bin/python3 || error_exit "python3 not found in venv"

if [ -f /app/venv/.deps_installed ]; then
  echo ""; echo "== Dependencies pre-installed — skipping runtime install (fast restart)"
else
  echo ""; echo "[!!] ERROR: .deps_installed marker not found — runtime dependency installation is disabled in production containers." >&2
  echo "     Rebuild the image (build stage) to regenerate /app/venv; do not install packages at runtime." >&2
  if [ "${INTELLECT_WEBUI_ALLOW_RUNTIME_INSTALL:-0}" != "1" ]; then
    error_exit "Incomplete virtualenv: missing .deps_installed (set INTELLECT_WEBUI_ALLOW_RUNTIME_INSTALL=1 only for dev images)"
  fi
fi
# Keep runtime state/secrets private to the service user when writable.
umask 077 2>/dev/null || true

echo ""; echo "== Running intellect-webui"
cd /app; python server.py || error_exit "intellect-webui failed or exited with an error"

# we should never be here because the server should be running indefinitely, but if we are, we exit safely
ok_exit "Clean exit"
