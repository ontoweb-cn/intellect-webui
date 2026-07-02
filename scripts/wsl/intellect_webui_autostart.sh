#!/usr/bin/env bash
set -euo pipefail

# WSL-friendly autostart launcher for Intellect WebUI.
#
# Safe defaults:
# - derives the repo from this script location, override with INTELLECT_WEBUI_REPO
# - uses a lock + pid file to avoid duplicate starts
# - treats a healthy /health endpoint as "already running"
# - writes logs under ~/.intellect/webui/logs unless INTELLECT_WEBUI_LOG_DIR is set

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_REPO="$(cd "${SCRIPT_DIR}/../.." && pwd)"
INTELLECT_WEBUI_REPO="${INTELLECT_WEBUI_REPO:-${DEFAULT_REPO}}"
INTELLECT_WEBUI_LOG_DIR="${INTELLECT_WEBUI_LOG_DIR:-${INTELLECT_HOME:-${HOME}/.intellect}/webui/logs}"
INTELLECT_WEBUI_HOST="${INTELLECT_WEBUI_HOST:-127.0.0.1}"
INTELLECT_WEBUI_PORT="${INTELLECT_WEBUI_PORT:-9119}"
INTELLECT_WEBUI_HEALTH_HOST="${INTELLECT_WEBUI_HEALTH_HOST:-127.0.0.1}"
INTELLECT_WEBUI_HEALTH_URL="${INTELLECT_WEBUI_HEALTH_URL:-http://${INTELLECT_WEBUI_HEALTH_HOST}:${INTELLECT_WEBUI_PORT}/health}"
INTELLECT_WEBUI_PID_FILE="${INTELLECT_WEBUI_PID_FILE:-${INTELLECT_WEBUI_LOG_DIR}/intellect-webui.pid}"
INTELLECT_WEBUI_LOCK_FILE="${INTELLECT_WEBUI_LOCK_FILE:-/tmp/intellect-webui-autostart.lock}"
AUTOSTART_LOG="${INTELLECT_WEBUI_LOG_DIR}/webui_autostart.log"
WEBUI_LOG="${INTELLECT_WEBUI_LOG_DIR}/intellect_webui.log"

# Make the WSL launcher knobs visible to start.sh/bootstrap.py.
export INTELLECT_WEBUI_HOST INTELLECT_WEBUI_PORT

mkdir -p "${INTELLECT_WEBUI_LOG_DIR}"
chmod 700 "${INTELLECT_WEBUI_LOG_DIR}" 2>/dev/null || true

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S %z')" "$*" | tee -a "${AUTOSTART_LOG}"
}

webui_healthy() {
  command -v curl >/dev/null 2>&1 \
    && curl -fsS --max-time 3 "${INTELLECT_WEBUI_HEALTH_URL}" >/dev/null 2>&1
}

pid_is_alive() {
  [[ -s "${INTELLECT_WEBUI_PID_FILE}" ]] || return 1
  local pid
  pid="$(cat "${INTELLECT_WEBUI_PID_FILE}" 2>/dev/null || true)"
  [[ "${pid}" =~ ^[0-9]+$ ]] || return 1
  kill -0 "${pid}" >/dev/null 2>&1
}

validate_repo() {
  if [[ ! -d "${INTELLECT_WEBUI_REPO}" ]]; then
    log "Intellect WebUI repo not found: ${INTELLECT_WEBUI_REPO}"
    exit 1
  fi
  if [[ ! -f "${INTELLECT_WEBUI_REPO}/start.sh" ]]; then
    log "start.sh not found under INTELLECT_WEBUI_REPO=${INTELLECT_WEBUI_REPO}"
    exit 1
  fi
}

maybe_require_agent_process() {
  # Intellect WebUI usually launches the agent in-process, so this check is opt-in.
  # Set INTELLECT_WEBUI_REQUIRE_AGENT_PROCESS=1 only if your setup depends on a
  # separately running Intellect gateway/agent before WebUI starts.
  if [[ "${INTELLECT_WEBUI_REQUIRE_AGENT_PROCESS:-0}" != "1" ]]; then
    return 0
  fi
  if ! pgrep -f "intellect" >/dev/null 2>&1; then
    log "INTELLECT_WEBUI_REQUIRE_AGENT_PROCESS=1 but no Intellect process is running; skipping start"
    exit 1
  fi
}

acquire_lock() {
  exec 9>"${INTELLECT_WEBUI_LOCK_FILE}"
  if command -v flock >/dev/null 2>&1; then
    if ! flock -n 9; then
      log "Autostart already running; lock held at ${INTELLECT_WEBUI_LOCK_FILE}"
      exit 0
    fi
  else
    log "flock not found; continuing without lock-based duplicate protection"
  fi
}

start_webui() {
  validate_repo
  maybe_require_agent_process

  if webui_healthy; then
    log "Intellect WebUI already running at ${INTELLECT_WEBUI_HEALTH_URL}"
    exit 0
  fi

  if pid_is_alive; then
    log "Intellect WebUI already running with pid $(cat "${INTELLECT_WEBUI_PID_FILE}")"
    exit 0
  fi

  rm -f "${INTELLECT_WEBUI_PID_FILE}"
  log "Starting Intellect WebUI from ${INTELLECT_WEBUI_REPO} on ${INTELLECT_WEBUI_HOST}:${INTELLECT_WEBUI_PORT}"

  (
    cd "${INTELLECT_WEBUI_REPO}"
    nohup bash "${INTELLECT_WEBUI_REPO}/start.sh" --foreground >>"${WEBUI_LOG}" 2>&1 &
    printf '%s\n' "$!" >"${INTELLECT_WEBUI_PID_FILE}"
  )

  sleep "${INTELLECT_WEBUI_STARTUP_GRACE_SECONDS:-2}"
  if webui_healthy; then
    log "Intellect WebUI started and passed health check"
    exit 0
  fi

  if pid_is_alive; then
    log "Intellect WebUI process started with pid $(cat "${INTELLECT_WEBUI_PID_FILE}"); health check not ready yet"
    exit 0
  fi

  log "Intellect WebUI failed to stay running; see ${WEBUI_LOG}"
  exit 1
}

acquire_lock
start_webui
