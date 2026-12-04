#!/usr/bin/env bash
# Check a compiled Intellect WebUI image for embedded-Agent source leaks.
#
# LEGACY（2026-12-04）：Nuitka 编译链路已从发布流水线移除，本脚本不再由 CI
# 消费，仅作历史参考。现役镜像泄漏检查见 ci/image-checks-source.sh。
#
# Usage:
#   docker/compiled/check_image_leaks.sh intellect-webui:compiled
#
# The WebUI image intentionally contains WebUI Python sources.  This check
# focuses on the embedded compiled Agent runtime under /opt/intellect plus
# generic secret/build metadata leaks.

set -euo pipefail

IMAGE="${1:-intellect-webui:compiled}"

docker run -i --rm --entrypoint /bin/sh -e CHECK_IMAGE="$IMAGE" "$IMAGE" -s <<'SH'
set -eu

AGENT_ROOT=/opt/intellect
WEBUI_ROOT=/apptoo
TMP=/tmp/intellect-webui-leak-check
rm -rf "$TMP"
mkdir -p "$TMP"
fail=0

count_file() {
  if [ -s "$1" ]; then
    wc -l < "$1" | tr -d ' '
  else
    echo 0
  fi
}

check_empty() {
  label="$1"
  file="$2"
  count="$(count_file "$file")"
  printf '%-42s %s\n' "$label:" "$count"
  if [ "$count" != "0" ]; then
    echo "  first matches:"
    sed -n '1,40p' "$file" | sed 's/^/    /'
    fail=1
  fi
}

summary_count() {
  label="$1"
  cmd="$2"
  count="$(eval "$cmd" | wc -l | tr -d ' ')"
  printf '%-42s %s\n' "$label:" "$count"
}

if [ ! -d "$AGENT_ROOT" ]; then
  echo "missing $AGENT_ROOT" >&2
  exit 2
fi

find "$AGENT_ROOT" -path "$AGENT_ROOT/.venv" -prune -o -type f -name '*.c' -print \
  > "$TMP/agent-forbidden-c.txt"
find "$AGENT_ROOT" -path "$AGENT_ROOT/.venv" -prune -o -type f \( -name '*.pyx' -o -name '*.pxd' \) -print \
  > "$TMP/agent-forbidden-cython-sources.txt"
find "$AGENT_ROOT" -path "$AGENT_ROOT/.venv" -prune -o \( -name '.git' -o -path '*/.git/*' \) -print \
  > "$TMP/agent-forbidden-git.txt"
find /opt /app /apptoo -xdev \( -name '.env' -o -name '.envrc' \) -print 2>/dev/null \
  > "$TMP/forbidden-env.txt" || true
find "$AGENT_ROOT/docker/compiled" -print 2>/dev/null \
  > "$TMP/agent-forbidden-build-assets.txt" || true
find "$AGENT_ROOT" -path "$AGENT_ROOT/.venv" -prune -o -type f -name 'run_agent.py' -print \
  > "$TMP/agent-forbidden-run-agent-source.txt"

find "$AGENT_ROOT" -path "$AGENT_ROOT/.venv" -prune -o -type f -name '*.py' -print \
  | sed "s#^$AGENT_ROOT/##" \
  | grep -Ev '^(intellect_cli/(auth|doctor)\.py|tools/[^/]+\.py|plugins/|skills/|optional-skills/|ui-tui/node_modules/|node_modules/)' \
  > "$TMP/agent-forbidden-core-py.txt" || true
find "$AGENT_ROOT" -path "$AGENT_ROOT/.venv" -prune -o -type d \( -name 'docs' -o -name 'doc' \) -print \
  | sed "s#^$AGENT_ROOT/##" \
  | grep -Ev '^(skills/|optional-skills/|ui-tui/node_modules/|node_modules/)' \
  > "$TMP/agent-forbidden-core-doc-dirs.txt" || true

echo "== compiled WebUI image leak check =="
echo "image: ${CHECK_IMAGE:-unknown}"
echo
check_empty "Agent forbidden .c files" "$TMP/agent-forbidden-c.txt"
check_empty "Agent forbidden .pyx/.pxd files" "$TMP/agent-forbidden-cython-sources.txt"
check_empty "Agent forbidden .git paths" "$TMP/agent-forbidden-git.txt"
check_empty "image forbidden .env/.envrc files" "$TMP/forbidden-env.txt"
check_empty "Agent forbidden docker/compiled assets" "$TMP/agent-forbidden-build-assets.txt"
check_empty "Agent forbidden run_agent.py" "$TMP/agent-forbidden-run-agent-source.txt"
check_empty "Agent forbidden core Python .py" "$TMP/agent-forbidden-core-py.txt"
check_empty "Agent forbidden core docs dirs" "$TMP/agent-forbidden-core-doc-dirs.txt"

echo
echo "== informational residual counts =="
summary_count "Agent compiled extensions (.so)" "find '$AGENT_ROOT' -path '$AGENT_ROOT/.venv' -prune -o -type f -name '*.so' -print"
summary_count "Agent allowed residual Python .py" "find '$AGENT_ROOT' -path '$AGENT_ROOT/.venv' -prune -o -type f -name '*.py' -print"
summary_count "Agent run_agent*.so files" "find '$AGENT_ROOT' -path '$AGENT_ROOT/.venv' -prune -o -type f -name 'run_agent*.so' -print"
if [ -d "$WEBUI_ROOT" ]; then
  summary_count "WebUI application Python .py" "find '$WEBUI_ROOT' -type f -name '*.py' -print"
fi

if [ "$fail" -ne 0 ]; then
  echo
  echo "FAIL: compiled WebUI image leak check found forbidden files." >&2
  exit 1
fi

echo
echo "PASS: no forbidden embedded-Agent source/env/git leaks found."
SH
