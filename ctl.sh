#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INTELLECT_HOME="${INTELLECT_HOME:-${HOME}/.intellect}"
PID_FILE="${INTELLECT_WEBUI_PID_FILE:-${INTELLECT_HOME}/webui.pid}"
LOG_FILE="${INTELLECT_WEBUI_LOG_FILE:-${INTELLECT_HOME}/webui.log}"
STATE_FILE="${INTELLECT_WEBUI_CTL_STATE_FILE:-${INTELLECT_HOME}/webui.ctl.env}"
DEFAULT_STATE_DIR="${INTELLECT_WEBUI_STATE_DIR:-${INTELLECT_HOME}/webui}"

usage() {
  cat <<'EOF'
Usage: ./ctl.sh <command> [args]

Commands:
  start [bootstrap args...]   Start Intellect WebUI as a background daemon
  stop                        Stop the daemon started by ctl.sh
  restart [bootstrap args...] Stop, then start again
  status                      Show daemon, host/port, log, and health status
  logs [--lines N] [--follow|--no-follow]
                              Show the daemon log (defaults to tail -n 100 -f)
EOF
}

ensure_home() {
  mkdir -p "${INTELLECT_HOME}" "${DEFAULT_STATE_DIR}"
}

_load_repo_dotenv_preserving_env() {
    _intellect_user_env="${INTELLECT_HOME}/.env"
    if [[ -f "${_intellect_user_env}" ]]; then
      set -a
      source "${_intellect_user_env}"
      set +a
    fi
    _intellect_user_env="${INTELLECT_HOME}/.env"
    if [[ -f "${_intellect_user_env}" ]]; then
      set -a
      source "${_intellect_user_env}"
      set +a
    fi
  local env_file="${REPO_ROOT}/.env"
  [[ -f "${env_file}" ]] || return 0

  local -a preserved=()
  local line key value
  while IFS= read -r line || [[ -n "${line}" ]]; do
    line="${line#${line%%[![:space:]]*}}"
    [[ -z "${line}" || "${line}" == \#* || "${line}" != *=* ]] && continue
    key="${line%%=*}"
    key="${key#export }"
    key="${key//[[:space:]]/}"
    [[ "${key}" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    if [[ -n "${!key+x}" ]]; then
      value="${!key}"
      preserved+=("${key}=${value}")
    fi
  done < "${env_file}"

  set -a
  # shellcheck source=/dev/null
  source "${env_file}"
  set +a

  local assignment
  if [[ ${#preserved[@]} -gt 0 ]]; then
    for assignment in "${preserved[@]}"; do
      export "${assignment}"
    done
  fi
}

_find_python() {
  if [[ -n "${INTELLECT_WEBUI_PYTHON:-}" ]]; then
    printf '%s\n' "${INTELLECT_WEBUI_PYTHON}"
  elif command -v python3 >/dev/null 2>&1; then
    command -v python3
  elif command -v python >/dev/null 2>&1; then
    command -v python
  else
    echo "[ctl] Python 3 is required to run bootstrap.py" >&2
    return 1
  fi
}

_parse_launch_binding() {
  CTL_HOST="${INTELLECT_WEBUI_HOST:-127.0.0.1}"
  CTL_PORT="${INTELLECT_WEBUI_PORT:-9119}"
  local arg next_is_host=0 saw_port=0
  for arg in "$@"; do
    if (( next_is_host )); then
      CTL_HOST="${arg}"
      next_is_host=0
      continue
    fi
    case "${arg}" in
      --host)
        next_is_host=1
        ;;
      --host=*)
        CTL_HOST="${arg#--host=}"
        ;;
      --*)
        ;;
      *)
        if (( ! saw_port )) && [[ "${arg}" =~ ^[0-9]+$ ]]; then
          CTL_PORT="${arg}"
          saw_port=1
        fi
        ;;
    esac
  done
}

_build_bootstrap_args() {
  CTL_BOOTSTRAP_ARGS=()
  local arg next_is_host=0 saw_port=0
  for arg in "$@"; do
    if (( next_is_host )); then
      next_is_host=0
      continue
    fi
    case "${arg}" in
      --host)
        next_is_host=1
        ;;
      --host=*)
        ;;
      --*)
        CTL_BOOTSTRAP_ARGS+=("${arg}")
        ;;
      *)
        if (( ! saw_port )) && [[ "${arg}" =~ ^[0-9]+$ ]]; then
          saw_port=1
        else
          CTL_BOOTSTRAP_ARGS+=("${arg}")
        fi
        ;;
    esac
  done
}

_write_state() {
  local pid="$1" host="$2" port="$3" python_exe="${4:-}"
  local state_dir="${INTELLECT_WEBUI_STATE_DIR:-${DEFAULT_STATE_DIR}}"
  {
    printf 'PID=%q\n' "${pid}"
    printf 'REPO_ROOT=%q\n' "${REPO_ROOT}"
    printf 'PYTHON_EXE=%q\n' "${python_exe}"
    printf 'HOST=%q\n' "${host}"
    printf 'PORT=%q\n' "${port}"
    printf 'LOG_FILE=%q\n' "${LOG_FILE}"
    printf 'STATE_DIR=%q\n' "${state_dir}"
    printf 'STARTED_AT=%q\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  } > "${STATE_FILE}"
}

_load_state_if_present() {
  if [[ -f "${STATE_FILE}" ]]; then
    # shellcheck source=/dev/null
    source "${STATE_FILE}"
  fi
}

_pid_from_file() {
  [[ -f "${PID_FILE}" ]] || return 1
  local pid
  pid="$(tr -d '[:space:]' < "${PID_FILE}")"
  [[ "${pid}" =~ ^[0-9]+$ ]] || return 1
  printf '%s\n' "${pid}"
}

_is_alive() {
  local pid="$1"
  kill -0 "${pid}" >/dev/null 2>&1
}

_proc_args() {
  local pid="$1"
  ps -p "${pid}" -o args= 2>/dev/null || true
}

_is_owned_webui_pid() {
  local pid="$1" args state_repo="" state_python=""
  if [[ -f "${STATE_FILE}" ]]; then
    _load_state_if_present
    state_repo="${REPO_ROOT:-}"
    state_python="${PYTHON_EXE:-}"
    [[ "${state_repo}" == "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" ]] || return 1
  else
    # Fallback: no state file — use the script's own REPO_ROOT to identify
    # the process by its command line.  Matches server.py / bootstrap.py /
    # start.sh launched from this repo directory.
    state_repo="${REPO_ROOT}"
    state_python=""
  fi
  args="$(_proc_args "${pid}")"
  [[ -n "${args}" ]] || return 1
  [[ "${args}" == *"${state_repo}/bootstrap.py"* || "${args}" == *"${state_repo}/server.py"* || "${args}" == *"${state_repo}/start.sh"* || ( -n "${state_python}" && "${args}" == *"${state_python}"* ) ]]
}

# ── Process-tree helpers ────────────────────────────────────────────────
# Recursively collect all descendants (children, grandchildren, ...) of a PID.
_descendants() {
  local ppid="$1"
  local children
  children="$(pgrep -P "${ppid}" 2>/dev/null || true)"
  for child in ${children}; do
    _descendants "${child}"
  done
  printf '%s\n' ${children}
}

# Kill a process tree: deepest descendants first, then the root PID.
# Returns the list of PIDs that were signalled (for caller verification).
_tree_kill() {
  local pid="$1" signal="${2:-TERM}"
  local all_pids
  all_pids="$( { _descendants "${pid}"; printf '%s\n' "${pid}"; } | sort -rn | uniq )"
  for p in ${all_pids}; do
    kill -"${signal}" "${p}" >/dev/null 2>&1 || true
  done
  printf '%s' "${all_pids}"
}

# ── Process identification helpers ─────────────────────────────────────
# Check whether a PID looks like *this* repo's webui server process.
# Only consults the process command line — no state-file side-effects.
_is_webui_process() {
  local pid="$1" args
  args="$(_proc_args "${pid}")"
  [[ -n "${args}" ]] || return 1
  [[ "${args}" == *"${REPO_ROOT}/server.py"* || "${args}" == *"${REPO_ROOT}/bootstrap.py"* ]]
}

# Find webui server PIDs by scanning process command lines.
# Fallback used when the PID file is missing or stale.
_find_webui_pids() {
  pgrep -f "python.*${REPO_ROOT}/server\.py" 2>/dev/null || true
}

_current_pid() {
  local pid
  pid="$(_pid_from_file)" || return 1
  if _is_alive "${pid}" && _is_owned_webui_pid "${pid}"; then
    printf '%s\n' "${pid}"
    return 0
  fi
  return 1
}

_clear_stale_pid() {
  if [[ -f "${PID_FILE}" ]]; then
    rm -f "${PID_FILE}" "${STATE_FILE}"
    echo "[ctl] Removed stale PID file: ${PID_FILE}"
  fi
}

start_cmd() {
  ensure_home
  _load_repo_dotenv_preserving_env
    _intellect_user_env="${INTELLECT_HOME}/.env"
    if [[ -f "${_intellect_user_env}" ]]; then
      set -a
      source "${_intellect_user_env}"
      set +a
    fi
    _intellect_user_env="${INTELLECT_HOME}/.env"
    if [[ -f "${_intellect_user_env}" ]]; then
      set -a
      source "${_intellect_user_env}"
      set +a
    fi
  # Also load user-level Intellect config (~/.intellect/.env).
  # Existing env vars always take precedence over both .env files.
  _intellect_user_env="${INTELLECT_HOME}/.env"
  if [[ -f "${_intellect_user_env}" ]]; then
    set -a
    # shellcheck source=/dev/null
    source "${_intellect_user_env}"
    set +a
  fi
  export INTELLECT_WEBUI_STATE_DIR="${INTELLECT_WEBUI_STATE_DIR:-${DEFAULT_STATE_DIR}}"
  mkdir -p "${INTELLECT_WEBUI_STATE_DIR}"
  _parse_launch_binding "$@"
  _build_bootstrap_args "$@"
  export INTELLECT_WEBUI_HOST="${CTL_HOST}"
  export INTELLECT_WEBUI_PORT="${CTL_PORT}"

  local existing_pid
  if existing_pid="$(_current_pid 2>/dev/null)"; then
    echo "[ctl] Intellect WebUI is already running (PID ${existing_pid})"
    return 0
  fi
  _clear_stale_pid >/dev/null 2>&1 || true

  local python_exe pid
  python_exe="$(_find_python)"
  : >> "${LOG_FILE}"
  (
    cd "${REPO_ROOT}"
    trap '' HUP
    export INTELLECT_WEBUI_PRESERVE_ENV=1
    exec nohup "${python_exe}" "${REPO_ROOT}/bootstrap.py" --no-browser --foreground --host "${CTL_HOST}" "${CTL_PORT}" ${CTL_BOOTSTRAP_ARGS[@]+"${CTL_BOOTSTRAP_ARGS[@]}"}
  ) >> "${LOG_FILE}" 2>&1 &
  pid=$!

  printf '%s\n' "${pid}" > "${PID_FILE}"
  _write_state "${pid}" "${CTL_HOST}" "${CTL_PORT}" "${python_exe}"
  sleep 0.15
  if ! _is_alive "${pid}"; then
    echo "[ctl] Intellect WebUI failed to stay running. Log: ${LOG_FILE}" >&2
    rm -f "${PID_FILE}" "${STATE_FILE}"
    return 1
  fi
  echo "[ctl] Started Intellect WebUI (PID ${pid})"
  echo "[ctl] Bound: ${CTL_HOST}:${CTL_PORT}"
  echo "[ctl] Log: ${LOG_FILE}"
}

stop_cmd() {
  ensure_home

  # ── Collect PIDs to stop ──────────────────────────────────────────────
  local target_pids="" pid stale_pid_file=0

  # Primary: PID file (if the PID is alive and looks like our webui process)
  if pid="$(_pid_from_file 2>/dev/null)"; then
    if _is_alive "${pid}"; then
      if _is_webui_process "${pid}"; then
        target_pids="${pid}"
      else
        # Stale PID file pointing at an unrelated live process: never signal
        # it — remove the PID file and report it as stale.
        echo "[ctl] Removed stale PID file (PID ${pid} is alive but is not this WebUI): ${PID_FILE}" >&2
        rm -f "${PID_FILE}" "${STATE_FILE}"
        stale_pid_file=1
      fi
    fi
  fi

  # Fallback: scan for webui processes (only when the PID file was missing or
  # dead — not when it pointed at an unrelated process, which would otherwise
  # risk stopping some other repo checkout's server).
  if [[ -z "${target_pids}" && "${stale_pid_file}" -eq 0 ]]; then
    target_pids="$(_find_webui_pids)"
  fi

  if [[ -z "${target_pids//[$'\n']/}" ]]; then
    echo "[ctl] Intellect WebUI is stopped"
    rm -f "${PID_FILE}" "${STATE_FILE}"
    return 0
  fi

  # ── Kill: SIGTERM → wait → SIGKILL → verify ────────────────────────
  local all_killed_pids="" p
  echo "[ctl] Stopping Intellect WebUI (PID(s): $(echo ${target_pids} | tr '\n' ' '))"

  # Phase 1: SIGTERM each target and its descendants
  for pid in ${target_pids}; do
    all_killed_pids+="$(_tree_kill "${pid}" TERM)"$'\n'
  done

  # Phase 2: wait up to 5s for all to exit
  local i
  for i in {1..50}; do
    local alive_count=0
    for pid in ${target_pids}; do
      if _is_alive "${pid}"; then
        (( alive_count++ )) || true
      fi
    done
    if (( alive_count == 0 )); then
      rm -f "${PID_FILE}" "${STATE_FILE}"
      echo "[ctl] Stopped"
      return 0
    fi
    sleep 0.1
  done

  # Phase 3: SIGKILL survivors
  echo "[ctl] Some processes did not exit after SIGTERM; sending SIGKILL" >&2
  for pid in ${target_pids}; do
    if _is_alive "${pid}"; then
      _tree_kill "${pid}" KILL >/dev/null
    fi
  done
  sleep 0.5

  # Phase 4: verify — did anything survive SIGKILL?
  local survivors=""
  for pid in ${target_pids}; do
    if _is_alive "${pid}"; then
      survivors+="${pid} "
    fi
  done

  if [[ -n "${survivors}" ]]; then
    echo "[ctl] FATAL: Process(es) survived SIGKILL: ${survivors}" >&2
    echo "[ctl] These processes may be stuck in uninterruptible I/O (D state)." >&2
    echo "[ctl] PID and state files left in place for manual recovery." >&2
    return 1
  fi

  rm -f "${PID_FILE}" "${STATE_FILE}"
  echo "[ctl] Stopped"
}

_health_line() {
  local host="$1" port="$2" url result
  url="http://${host}:${port}/health"
  if command -v curl >/dev/null 2>&1; then
    if result="$(curl -fsS --max-time 2 "${url}" 2>/dev/null)"; then
      if command -v python3 >/dev/null 2>&1; then
        printf '%s' "${result}" | python3 -c 'import json,sys
try:
    data=json.load(sys.stdin)
    sessions=data.get("sessions", data.get("session_count", "?"))
    active=data.get("active_streams", "?")
    status=data.get("status", "ok")
    print(f"ok ({sessions} sessions, {active} active streams)" if status == "ok" else status)
except Exception:
    print("ok")'
      else
        echo "ok"
      fi
    else
      echo "unreachable (${url})"
    fi
  else
    echo "unknown (curl not found; ${url})"
  fi
}

status_cmd() {
  ensure_home
  _load_state_if_present
  local host="${HOST:-${INTELLECT_WEBUI_HOST:-127.0.0.1}}"
  local port="${PORT:-${INTELLECT_WEBUI_PORT:-9119}}"
  local log_path="${LOG_FILE}"
  local pid uptime health

  if pid="$(_current_pid 2>/dev/null)"; then
    uptime="$(ps -p "${pid}" -o etime= 2>/dev/null | sed 's/^ *//' || true)"
    health="$(_health_line "${host}" "${port}")"
    echo "● intellect-webui — running"
    echo "  PID:     ${pid}"
    echo "  Uptime:  ${uptime:-unknown}"
    echo "  Bound:   ${host}:${port}"
    echo "  Log:     ${log_path}"
    echo "  Health:  ${health}"
  else
    [[ -f "${PID_FILE}" ]] && _clear_stale_pid >/dev/null 2>&1 || true
    echo "● intellect-webui — stopped"
    echo "  PID:     -"
    echo "  Bound:   ${host}:${port}"
    echo "  Log:     ${log_path}"
    echo "  Health:  not checked"
  fi
}

logs_cmd() {
  ensure_home
  local lines=100 follow=1
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --lines)
        shift
        lines="${1:-}"
        [[ "${lines}" =~ ^[0-9]+$ ]] || { echo "[ctl] --lines requires a number" >&2; return 2; }
        ;;
      --lines=*)
        lines="${1#--lines=}"
        [[ "${lines}" =~ ^[0-9]+$ ]] || { echo "[ctl] --lines requires a number" >&2; return 2; }
        ;;
      --follow|-f)
        follow=1
        ;;
      --no-follow)
        follow=0
        ;;
      *)
        echo "[ctl] Unknown logs option: $1" >&2
        return 2
        ;;
    esac
    shift
  done
  touch "${LOG_FILE}"
  if (( follow )); then
    tail -n "${lines}" -f "${LOG_FILE}"
  else
    tail -n "${lines}" "${LOG_FILE}"
  fi
}

cmd="${1:-}"
if [[ $# -gt 0 ]]; then
  shift
fi

case "${cmd}" in
  start) start_cmd "$@" ;;
  stop) stop_cmd ;;
  restart)
    stop_cmd || { echo "[ctl] ERROR: Stop failed, refusing to start." >&2; exit 1; }
    # Wait for the TCP port to be released before starting the new process
    _parse_launch_binding "$@"
    for _i in {1..20}; do
      if ! lsof -iTCP:"${CTL_PORT}" -sTCP:LISTEN -t >/dev/null 2>&1; then
        break
      fi
      sleep 0.25
    done
    start_cmd "$@"
    ;;
  status) status_cmd ;;
  logs) logs_cmd "$@" ;;
  -h|--help|help|"") usage ;;
  *) echo "[ctl] Unknown command: ${cmd}" >&2; usage >&2; exit 2 ;;
esac
