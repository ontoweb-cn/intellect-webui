#!/usr/bin/env bash
# Package a Nuitka-built binary into a distributable archive.
#
# Usage:
#   ./package.sh                         # package existing server.bin
#   ./package.sh --build                 # build (onefile) then package
#   ./package.sh --build --bundle-agent   # build with agent then package
#
# Environment:
#   INTELLECT_WEBUI_VERSION   Version string (default: git describe --tags --always)
#   INTELLECT_WEBUI_OUTPUT    Output directory (default: dist/)
#   INTELLECT_WEBUI_GPG_KEY   GPG key ID for detached signatures (optional)
#
# Prerequisites:
#   - server.bin must exist from a prior `./build.sh --onefile` run,
#     unless --build is passed.
set -euo pipefail

DO_BUILD=0
BUNDLE_AGENT=0

for arg in "$@"; do
  case "$arg" in
    --build)          DO_BUILD=1 ;;
    --bundle-agent)   BUNDLE_AGENT=1 ;;
    --help|-h)
      echo "Usage: ./package.sh [--build] [--bundle-agent]"
      echo ""
      echo "  --build           Run ./build.sh --onefile before packaging"
      echo "  --bundle-agent    Pass --bundle-agent to ./build.sh (implies --build)"
      exit 0
      ;;
    *) echo "Unknown flag: $arg"; exit 1 ;;
  esac
done

# ---- platform detection ------------------------------------------------
OS=$(uname -s)
ARCH=$(uname -m)

case "$OS" in
  Darwin) PLATFORM="darwin" ;;
  Linux)  PLATFORM="linux" ;;
  *)      echo "ERROR: unsupported OS: $OS" >&2; exit 1 ;;
esac

case "$ARCH" in
  arm64|aarch64)  ARCH="arm64" ;;
  x86_64)         ARCH="amd64" ;;
  *)              echo "ERROR: unsupported arch: $ARCH" >&2; exit 1 ;;
esac

TARGET="${PLATFORM}-${ARCH}"

# ---- version -----------------------------------------------------------
VERSION="${INTELLECT_WEBUI_VERSION:-$(git describe --tags --always 2>/dev/null || echo 'dev')}"

# ---- paths --------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
OUTPUT_DIR="${INTELLECT_WEBUI_OUTPUT:-${SCRIPT_DIR}/dist}"
BINARY_SRC="${SCRIPT_DIR}/server.bin"
PKG_NAME="intellect-webui-${VERSION}-${TARGET}"
STAGING="$(mktemp -d)"
GPG_KEY="${INTELLECT_WEBUI_GPG_KEY:-}"

trap 'rm -rf "$STAGING"' EXIT

echo "=== Intellect WebUI package ==="
echo "  version      : $VERSION"
echo "  platform     : $TARGET"
echo "  output       : $OUTPUT_DIR"
echo ""

# ---- build (if requested) ----------------------------------------------
if [ "$DO_BUILD" -eq 1 ]; then
  BUILD_EXTRA=()
  [ "$BUNDLE_AGENT" -eq 1 ] && BUILD_EXTRA+=(--bundle-agent)
  echo "[build] running ./build.sh --onefile ${BUILD_EXTRA[*]}..."
  "$SCRIPT_DIR/build.sh" --onefile --clean "${BUILD_EXTRA[@]}"
fi

# ---- verify binary -----------------------------------------------------
if [ ! -f "$BINARY_SRC" ]; then
  echo "ERROR: server.bin not found at $BINARY_SRC" >&2
  echo "Run './build.sh --onefile' first, or use './package.sh --build'." >&2
  exit 1
fi

BINARY_SIZE=$(du -h "$BINARY_SRC" | cut -f1)
echo "[verify] binary found: $BINARY_SRC ($BINARY_SIZE)"

# ---- stage -------------------------------------------------------------
STAGING_PKG="${STAGING}/${PKG_NAME}"
mkdir -p "$STAGING_PKG"

# binary
cp "$BINARY_SRC" "${STAGING_PKG}/intellect-webui"
chmod +x "${STAGING_PKG}/intellect-webui"
echo "[stage] intellect-webui"

# auxiliary files (only those that help end-users run the binary)
for f in .env.example README.md start.sh ctl.sh; do
  if [ -f "${SCRIPT_DIR}/${f}" ]; then
    cp "${SCRIPT_DIR}/${f}" "${STAGING_PKG}/"
    echo "[stage] ${f}"
  fi
done

if [ -f "${SCRIPT_DIR}/LICENSE" ]; then
  cp "${SCRIPT_DIR}/LICENSE" "${STAGING_PKG}/"
  echo "[stage] LICENSE"
fi

# start.ps1 — ship for cross-reference even on Unix (users may extract on
# one machine and copy the binary to another)
if [ -f "${SCRIPT_DIR}/start.ps1" ]; then
  cp "${SCRIPT_DIR}/start.ps1" "${STAGING_PKG}/"
  echo "[stage] start.ps1"
fi

# ---- archive -----------------------------------------------------------
mkdir -p "$OUTPUT_DIR"
ARCHIVE="${OUTPUT_DIR}/${PKG_NAME}.tar.gz"

tar -czf "$ARCHIVE" -C "$STAGING" "$PKG_NAME"
ARCHIVE_SIZE=$(du -h "$ARCHIVE" | cut -f1)
echo "[archive] ${ARCHIVE} (${ARCHIVE_SIZE})"

# ---- checksum ----------------------------------------------------------
if command -v shasum >/dev/null 2>&1; then
  (cd "$OUTPUT_DIR" && shasum -a 256 "${PKG_NAME}.tar.gz" > "${PKG_NAME}.tar.gz.sha256")
  echo "[checksum] ${OUTPUT_DIR}/${PKG_NAME}.tar.gz.sha256"
elif command -v sha256sum >/dev/null 2>&1; then
  (cd "$OUTPUT_DIR" && sha256sum "${PKG_NAME}.tar.gz" > "${PKG_NAME}.tar.gz.sha256")
  echo "[checksum] ${OUTPUT_DIR}/${PKG_NAME}.tar.gz.sha256"
else
  echo "[checksum] WARNING: neither shasum nor sha256sum found — skipping"
fi

# ---- GPG signature (optional) -----------------------------------------
if [ -n "$GPG_KEY" ]; then
  if command -v gpg >/dev/null 2>&1; then
    gpg --detach-sign --local-user "$GPG_KEY" "$ARCHIVE"
    echo "[sign] ${ARCHIVE}.sig (key: $GPG_KEY)"
  else
    echo "[sign] WARNING: gpg not found — skipping"
  fi
fi

echo ""
echo "=== Package complete ==="
echo "  archive  : ${ARCHIVE} (${ARCHIVE_SIZE})"
echo "  checksum : ${ARCHIVE}.sha256"
[ -n "$GPG_KEY" ] && echo "  signature: ${ARCHIVE}.sig"
echo "  contents :"
tar -tzf "$ARCHIVE" | sed 's/^/    /'
