#!/usr/bin/env bash
# Build a standalone native binary for Intellect Web UI via Nuitka.
#
# Usage:
#   ./build.sh                         # standalone build → server.dist/
#   ./build.sh --onefile               # single-file build → server.bin
#   ./build.sh --onefile --bundle-agent  # release build with intellect-agent[all]
#   ./build.sh --clean                 # remove all build artifacts
#
# Environment:
#   INTELLECT_AGENT_REPO   Path to intellect-agent checkout (default: ../intellect-agent)
#   INTELLECT_WEBUI_OUTPUT Output directory for onefile builds
#   HINDSIGHT_CLIENT_VERSION  Pin for hindsight-client (default: 0.6.1)
set -euo pipefail

MODE="standalone"
CLEAN_FIRST=0
BUNDLE_AGENT=0
HINDSIGHT_CLIENT_VERSION="${HINDSIGHT_CLIENT_VERSION:-0.6.1}"

for arg in "$@"; do
  case "$arg" in
    --onefile)       MODE="onefile" ;;
    --standalone)    MODE="standalone" ;;
    --clean)         CLEAN_FIRST=1 ;;
    --bundle-agent)  BUNDLE_AGENT=1 ;;
    *)               echo "Unknown flag: $arg"; exit 1 ;;
  esac
done

OS=$(uname -s)
ARCH=$(uname -m)

case "$OS" in
  Darwin)  PLATFORM="darwin" ;;
  Linux)   PLATFORM="linux" ;;
  *)       echo "ERROR: unsupported OS: $OS"; exit 1 ;;
esac

case "$ARCH" in
  arm64|aarch64) ARCH="arm64" ;;
  x86_64)        ARCH="amd64" ;;
  *)             echo "ERROR: unsupported arch: $ARCH"; exit 1 ;;
esac

STATIC_DIR="${INTELLECT_WEBUI_STATIC_DIR:-static}"
OUTPUT_DIR="${INTELLECT_WEBUI_OUTPUT:-.}"
TARGET="${PLATFORM}-${ARCH}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
AGENT_REPO="${INTELLECT_AGENT_REPO:-${SCRIPT_DIR}/../intellect-agent}"
BUILD_VENV="${INTELLECT_WEBUI_BUILD_VENV:-${TMPDIR:-/tmp}/intellect-webui-build-venv}"

echo "=== Intellect WebUI binary build ==="
echo "  platform     : $TARGET"
echo "  mode         : $MODE"
echo "  bundle-agent : $BUNDLE_AGENT"
echo ""

if [ "$CLEAN_FIRST" -eq 1 ]; then
  echo "[clean] removing previous build artifacts..."
  rm -rf "$SCRIPT_DIR/server.build" "$SCRIPT_DIR/server.onefile-build" "$SCRIPT_DIR/server.bin" "$SCRIPT_DIR/server.dist"
  rm -rf "$BUILD_VENV"
fi

MODE_FLAG="--standalone"
OUTPUT_NAME="intellect-webui-${TARGET}"
if [ "$MODE" = "onefile" ]; then
  MODE_FLAG="--onefile"
fi

cd "$SCRIPT_DIR"

if [ "$BUNDLE_AGENT" -eq 1 ]; then
  if ! command -v uv >/dev/null 2>&1; then
    echo "ERROR: uv required for --bundle-agent (install: https://docs.astral.sh/uv/)" >&2
    exit 1
  fi
  if [ ! -f "${AGENT_REPO}/pyproject.toml" ]; then
    echo "ERROR: intellect-agent not found at ${AGENT_REPO}" >&2
    exit 1
  fi
  uv venv "$BUILD_VENV"
  uv pip install --python "$BUILD_VENV/bin/python" --no-cache \
    -r requirements.txt \
    'nuitka==2.8.10' cython ordered-set pyyaml cryptography
  uv pip install --python "$BUILD_VENV/bin/python" --no-cache \
    "${AGENT_REPO}[all]" \
    "hindsight-client==${HINDSIGHT_CLIENT_VERSION}"
  "$BUILD_VENV/bin/python" -c "import agent; import yaml; import intellect_cli"
  PYTHON="$BUILD_VENV/bin/python"
else
  if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: python3 not found" >&2
    exit 1
  fi
  if ! python3 -c "import nuitka" 2>/dev/null; then
    echo "ERROR: nuitka not installed. Run: pip3 install nuitka" >&2
    exit 1
  fi
  for pkg in yaml cryptography; do
    if ! python3 -c "import $pkg" 2>/dev/null; then
      echo "ERROR: $pkg not installed. Run: pip3 install -r requirements.txt" >&2
      exit 1
    fi
  done
  PYTHON=python3
fi

NUITKA_EXTRA=()
if [ "$BUNDLE_AGENT" -eq 1 ]; then
  NUITKA_EXTRA+=(--include-package-data=agent)
fi

"$PYTHON" -m nuitka \
  $MODE_FLAG \
  --include-data-dir=static="${STATIC_DIR}" \
  --assume-yes-for-downloads \
  "${NUITKA_EXTRA[@]}" \
  server.py

mkdir -p "$OUTPUT_DIR"
if [ "$MODE" = "standalone" ]; then
  if [ -f "$SCRIPT_DIR/server.dist/server.bin" ]; then
    echo ""
    echo "=== Build complete ==="
    echo "  binary : server.dist/server.bin"
    echo "  dist   : server.dist/"
    echo "  target : $TARGET"
  else
    echo "ERROR: build failed — server.dist/server.bin not found"
    exit 1
  fi
else
  if [ -f "$SCRIPT_DIR/server.bin" ]; then
    cp "$SCRIPT_DIR/server.bin" "$OUTPUT_DIR/$OUTPUT_NAME"
    chmod +x "$OUTPUT_DIR/$OUTPUT_NAME"
    echo ""
    echo "=== Build complete ==="
    echo "  binary : $OUTPUT_DIR/$OUTPUT_NAME ($(du -h "$OUTPUT_DIR/$OUTPUT_NAME" | cut -f1))"
    echo "  target : $TARGET"
  else
    echo "ERROR: build failed — server.bin not found"
    exit 1
  fi
fi
