#!/usr/bin/env bash
# Hermes 批次 B–E 回归口令（单进程串行；禁止与其他 pytest 进程并发，见 R6-04）
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../../.." && pwd)"
cd "$REPO_ROOT"
PARENT_DIR="$(cd "$REPO_ROOT/.." && pwd)"
TOOLKIT_DIR="${INTELLECT_TOOLKIT_DIR:-$PARENT_DIR/intellect-toolkit}"
TEAM_DIR="${INTELLECT_TEAM_DIR:-$PARENT_DIR/intellect-team}"
export PYTHONPATH="$TOOLKIT_DIR:$TEAM_DIR${PYTHONPATH:+:$PYTHONPATH}"

if [ -z "${PYTHON:-}" ]; then
  if [ -x .venv/bin/python ] && .venv/bin/python -c "import pytest, yaml" >/dev/null 2>&1; then
    PYTHON=".venv/bin/python"
  elif python3 -c "import pytest, yaml" >/dev/null 2>&1; then
    PYTHON="python3"
  else
    echo "未找到可用 pytest 解释器；请通过 PYTHON=/path/to/python 指定。" >&2
    exit 127
  fi
fi

if [ -z "${INTELLECT_WEBUI_PYTHON:-}" ]; then
  if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
    export INTELLECT_WEBUI_PYTHON="$REPO_ROOT/.venv/bin/python"
  elif [ -x "$TEAM_DIR/.venv/bin/python" ]; then
    export INTELLECT_WEBUI_PYTHON="$TEAM_DIR/.venv/bin/python"
  fi
fi

"$PYTHON" -m pytest -q --tb=short \
  tests/test_hermes_batch_b_e_review_fixes.py \
  tests/test_hermes_batch_b_chat_idempotency.py \
  tests/test_hermes_batch_b_search_jump.py \
  tests/test_hermes_batch_b_ops1_shutdown.py \
  tests/test_hermes_batch_c_sec2_csp.py \
  tests/test_hermes_batch_c_sec3_passkeys.py \
  tests/test_hermes_batch_c_perf1_journal.py \
  tests/test_hermes_batch_c_perf2_sidebar.py \
  tests/test_hermes_batch_d_insights.py \
  tests/test_hermes_batch_d_quota1.py \
  tests/test_hermes_batch_d_proj1.py \
  tests/test_hermes_batch_d_mem1.py \
  tests/test_hermes_batch_d_mod1.py \
  tests/test_hermes_batch_d_ux.py \
  tests/test_hermes_batch_e_kanban_ops2_dock1.py \
  tests/test_run_journal.py \
  tests/test_inflight_send_start_race.py \
  tests/test_issue1897_profile_switch_agent_cache.py \
  tests/test_issue2965_streaming_sessiondb_profile_home.py \
  tests/test_issue1909_csp_report_only.py \
  tests/test_issue2901_csp_connect_extra.py \
  tests/test_issue1112_csp_google_fonts.py \
  tests/test_pwa_manifest_csp.py \
  tests/test_live_models_ttl_cache.py \
  tests/test_insights.py \
  "$@"
