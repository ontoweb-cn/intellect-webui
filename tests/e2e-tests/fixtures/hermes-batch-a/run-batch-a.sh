#!/usr/bin/env bash
# Hermes 批次 A（ISO-1 / ISO-2 / SEC-1 / SEC-4）回归口令
# 用法：bash tests/e2e-tests/fixtures/hermes-batch-a/run-batch-a.sh [pytest 额外参数]
# R6-04 串行约束：本套件在单个 pytest 进程内串行执行（会话夹具共享派生端口）；
# 禁止与其他 pytest 进程并发运行本套件，否则测试服务器端口冲突导致连接拒绝。
set -u
cd "$(dirname "$0")/../../../.."
TS="$(date +%Y%m%d-%H%M%S)"
LOG_DIR="tests/e2e-tests/results/hermes-batch-a"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/execution-$TS.log"
FILES=(
  tests/test_hermes_batch_a_iso1_profile_scope.py
  tests/test_hermes_batch_a_iso2_boundary.py
  tests/test_hermes_batch_a_sec1_archive_limits.py
  tests/test_hermes_batch_a_sec4_file_read.py
)
# 测试进程：优先 .venv（若已装 pytest），否则系统 python3（conftest 仍用 VENV_PYTHON 起服务）
PY_BIN="${PYTHON:-}"
if [ -z "$PY_BIN" ]; then
  if .venv/bin/python -c "import pytest" >/dev/null 2>&1; then
    PY_BIN=".venv/bin/python"
  else
    PY_BIN="python3"
  fi
fi
"$PY_BIN" -m pytest -q --tb=short "${FILES[@]}" "$@" 2>&1 | tee "$LOG"
echo "LOG=$LOG"
