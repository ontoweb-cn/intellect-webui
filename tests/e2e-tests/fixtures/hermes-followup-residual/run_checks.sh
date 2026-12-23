#!/usr/bin/env bash
# Hermes 后续残留收口（2–4）回归口令：单进程串行执行。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../../.." && pwd)"
cd "$REPO_ROOT"
PARENT_DIR="$(cd "$REPO_ROOT/.." && pwd)"
TEAM_DIR="${INTELLECT_TEAM_DIR:-$PARENT_DIR/intellect-team}"
TOOLKIT_DIR="${INTELLECT_TOOLKIT_DIR:-$PARENT_DIR/intellect-toolkit}"
PY="${PYTHON:-$TEAM_DIR/.venv/bin/python}"
export INTELLECT_WEBUI_PYTHON="${INTELLECT_WEBUI_PYTHON:-$PY}"
export INTELLECT_AGENT_ROOT="${INTELLECT_AGENT_ROOT:-$TEAM_DIR}"
export INTELLECT_TEAM_DIR="$TEAM_DIR"
export INTELLECT_TOOLKIT_DIR="$TOOLKIT_DIR"
export RUST_AGENT_BINARY="${RUST_AGENT_BINARY:-$TEAM_DIR/target/debug/intellect-agent-rust}"

echo "== [1] legacy backend config tests"
"$PY" -m pytest -q -s tests/test_agent_backend_config.py

echo "== [2] user profile legacy tests"
"$PY" -m pytest -q tests/test_user_profile.py

echo "== [3] members config leak combo"
"$PY" -m pytest -q \
  tests/test_members_webui.py::test_oauth_canonical_redirect_localhost_host_header \
  tests/test_user_profile.py

echo "== [4] rust bridge local mock provider test"
"$PY" -m pytest -q tests/rust_tests/test_rust_agent_mock_provider.py

echo "== [5] rust backend local mock browser smoke"
R6B_PYTHON="$PY" "$PY" tests/e2e-tests/fixtures/r6-backlog-local/r6b_rust_mock_smoke.py

echo "== [6] hermes batch A"
PYTHON="$PY" bash tests/e2e-tests/fixtures/hermes-batch-a/run-batch-a.sh

echo "== [7] hermes batches B-E"
PYTHON="$PY" bash tests/e2e-tests/fixtures/hermes-batches-b-e/run-batches-b-e.sh
