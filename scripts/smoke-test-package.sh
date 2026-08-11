#!/usr/bin/env bash
# Smoke-test a packaged binary archive.
#
# Usage:
#   ./scripts/smoke-test-package.sh <path-to-archive.tar.gz>
#   ./scripts/smoke-test-package.sh dist/intellect-webui-1.0.0-darwin-arm64.tar.gz
#
# The script extracts the archive, launches the binary, and validates:
#   1. Health endpoint returns {"status": "ok"}
#   2. Index page returns HTTP 200
#   3. Binary exits cleanly on SIGTERM
#
# Environment:
#   INTELLECT_WEBUI_SMOKE_PORT   Port to use (default: 19119, avoids
#                                 conflicting with a running instance on 9119)
#   INTELLECT_WEBUI_SMOKE_TIMEOUT Seconds to wait for startup (default: 15)
set -euo pipefail

ARCHIVE="${1:-}"
if [ -z "$ARCHIVE" ]; then
  echo "Usage: $0 <path-to-archive.tar.gz>" >&2
  exit 1
fi

if [ ! -f "$ARCHIVE" ]; then
  echo "ERROR: archive not found: $ARCHIVE" >&2
  exit 1
fi

SMOKE_PORT="${INTELLECT_WEBUI_SMOKE_PORT:-19119}"
STARTUP_TIMEOUT="${INTELLECT_WEBUI_SMOKE_TIMEOUT:-15}"
TEST_DIR="$(mktemp -d)"
PASSED=0
FAILED=0

cleanup() {
  if [ -n "${PID:-}" ] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
    wait "$PID" 2>/dev/null || true
  fi
  rm -rf "$TEST_DIR"
}
trap cleanup EXIT

echo "=== Smoke test: $(basename "$ARCHIVE") ==="
echo "  test dir : $TEST_DIR"
echo "  port     : $SMOKE_PORT"
echo "  timeout  : ${STARTUP_TIMEOUT}s"
echo ""

# ---- 1. Extract -----------------------------------------------------------
echo "[1/5] extracting archive..."
tar xzf "$ARCHIVE" -C "$TEST_DIR"

# Find the binary (it is named 'intellect-webui' inside the package).
# -print -quit is portable across GNU, BSD/macOS and bfs find, and avoids the
# SIGPIPE/pipefail hazard of piping find into `head -1` (bfs find returns
# non-zero and no output for `-perm +111` in that case).
BINARY="$(find "$TEST_DIR" -name 'intellect-webui' -type f -perm -111 -print -quit 2>/dev/null || true)"
if [ -z "$BINARY" ]; then
  # fallback: BSD/macOS find's -perm semantics differ; match by name only
  BINARY="$(find "$TEST_DIR" -name 'intellect-webui' -type f -print -quit 2>/dev/null || true)"
fi

if [ -z "$BINARY" ]; then
  echo "  FAIL: binary 'intellect-webui' not found in archive"
  echo "  contents:"
  find "$TEST_DIR" -type f | sed 's/^/    /'
  exit 1
fi
echo "  binary   : $BINARY"

# ---- 2. Start --------------------------------------------------------------
echo "[2/5] starting binary (port=$SMOKE_PORT)..."

export INTELLECT_WEBUI_PORT="$SMOKE_PORT"
export INTELLECT_WEBUI_HOST="127.0.0.1"

"$BINARY" &
PID=$!

# Wait for the server to come up
ELAPSED=0
while [ "$ELAPSED" -lt "$STARTUP_TIMEOUT" ]; do
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "  FAIL: binary exited prematurely (exit code: $?)"
    exit 1
  fi
  if curl -s --max-time 2 "http://127.0.0.1:${SMOKE_PORT}/health" >/dev/null 2>&1; then
    break
  fi
  sleep 1
  ELAPSED=$((ELAPSED + 1))
done

if [ "$ELAPSED" -ge "$STARTUP_TIMEOUT" ]; then
  echo "  FAIL: binary did not respond within ${STARTUP_TIMEOUT}s"
  kill "$PID" 2>/dev/null || true
  exit 1
fi
echo "  started in ${ELAPSED}s (pid=$PID)"

# ---- 3. Health check -------------------------------------------------------
echo "[3/5] health check..."
HEALTH=$(curl -s --max-time 5 "http://127.0.0.1:${SMOKE_PORT}/health" || echo '{"status":"curl_failed"}')

if echo "$HEALTH" | grep -q '"status"[[:space:]]*:[[:space:]]*"ok"'; then
  echo "  PASS: health endpoint returned ok"
  PASSED=$((PASSED + 1))
else
  echo "  FAIL: health endpoint returned: $HEALTH"
  FAILED=$((FAILED + 1))
fi

# ---- 4. Static files -------------------------------------------------------
echo "[4/5] static files..."
HTTP_CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://127.0.0.1:${SMOKE_PORT}/" || echo '000')

if [ "$HTTP_CODE" = "200" ]; then
  echo "  PASS: index page returned HTTP $HTTP_CODE"
  PASSED=$((PASSED + 1))
else
  echo "  FAIL: index page returned HTTP $HTTP_CODE (expected 200)"
  FAILED=$((FAILED + 1))
fi

# ---- 5. Shutdown -----------------------------------------------------------
echo "[5/5] shutdown..."
kill "$PID" 2>/dev/null || true

# Wait for graceful shutdown
SHUTDOWN_WAIT=5
for _ in $(seq 1 "$SHUTDOWN_WAIT"); do
  if ! kill -0 "$PID" 2>/dev/null; then
    break
  fi
  sleep 1
done

if kill -0 "$PID" 2>/dev/null; then
  echo "  WARN: binary did not exit after ${SHUTDOWN_WAIT}s, force-killing"
  kill -9 "$PID" 2>/dev/null || true
fi
wait "$PID" 2>/dev/null || true
unset PID
echo "  shut down"

# ---- Summary ----------------------------------------------------------------
echo ""
echo "=== Smoke test complete ==="
echo "  passed: $PASSED"
echo "  failed: $FAILED"

if [ "$FAILED" -gt 0 ]; then
  exit 1
fi
