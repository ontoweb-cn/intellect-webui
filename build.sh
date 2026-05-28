#!/usr/bin/env bash
# Build a standalone native binary for Intellect Web UI via Nuitka.
#
# Usage:
#   ./build.sh                   # standalone build → server.dist/
#   ./build.sh --onefile         # single-file build → server.bin
#   ./build.sh --clean           # remove all build artifacts
#   ./build.sh --onefile --clean # clean then onefile build
#
# Prerequisites: Python 3.11+, pip install nuitka pyyaml cryptography
set -euo pipefail

MODE="standalone"
CLEAN_FIRST=0

for arg in "$@"; do
  case "$arg" in
    --onefile)    MODE="onefile" ;;
    --standalone) MODE="standalone" ;;
    --clean)      CLEAN_FIRST=1 ;;
    *)            echo "Unknown flag: $arg"; exit 1 ;;
  esac
done

# ── Platform detection ─────────────────────────────────────────────────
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

STATIC_DIR="${INTELLECT_WEBUI_STATIC_DIR:-webui}"
OUTPUT_DIR="${INTELLECT_WEBUI_OUTPUT:-.}"
TARGET="${PLATFORM}-${ARCH}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "=== Intellect WebUI binary build ==="
echo "  platform : $TARGET"
echo "  mode     : $MODE"
echo "  python   : $(python3 --version 2>&1 || echo 'NOT FOUND')"
echo ""

# ── Prerequisite checks ─────────────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
  echo "ERROR: python3 not found"
  exit 1
fi

if ! python3 -c "import nuitka" 2>/dev/null; then
  echo "ERROR: nuitka not installed. Run: pip3 install nuitka"
  exit 1
fi

echo "[ok] Nuitka $(python3 -m nuitka --version 2>&1 | head -1)"

for pkg in yaml cryptography; do
  if ! python3 -c "import $pkg" 2>/dev/null; then
    echo "ERROR: $pkg not installed. Run: pip3 install -r requirements.txt"
    exit 1
  fi
done
echo "[ok] project dependencies present"
echo ""

# ── Clean ───────────────────────────────────────────────────────────────
if [ "$CLEAN_FIRST" -eq 1 ]; then
  echo "[clean] removing previous build artifacts..."
  rm -rf "$SCRIPT_DIR/server.build" "$SCRIPT_DIR/server.dist" "$SCRIPT_DIR/server.onefile-build" "$SCRIPT_DIR/server.bin"
fi

# ── Build ────────────────────────────────────────────────────────────────
MODE_FLAG="--standalone"
OUTPUT_NAME="intellect-webui-${TARGET}"
if [ "$MODE" = "onefile" ]; then
  MODE_FLAG="--onefile"
fi

cd "$SCRIPT_DIR"

python3 -m nuitka \
  $MODE_FLAG \
  --include-data-dir=static=${STATIC_DIR} \
  --assume-yes-for-downloads \
  server.py

# ── Rename output ────────────────────────────────────────────────────────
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
