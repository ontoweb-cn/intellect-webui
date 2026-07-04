#!/usr/bin/env bash
# Package a Nuitka-built binary into a distributable archive.
#
# Usage:
#   ./package.sh                         # package existing server.bin
#   ./package.sh --build                 # build (onefile) then package
#   ./package.sh --build --bundle-agent   # build with agent then package
#   ./package.sh --build --no-clean      # incremental build then package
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
NO_CLEAN=0

for arg in "$@"; do
  case "$arg" in
    --build)          DO_BUILD=1 ;;
    --bundle-agent)   DO_BUILD=1; BUNDLE_AGENT=1 ;;
    --no-clean)       NO_CLEAN=1 ;;
    --help|-h)
      echo "Usage: ./package.sh [--build] [--bundle-agent] [--no-clean]"
      echo ""
      echo "  --build           Run ./build.sh --onefile before packaging"
      echo "  --bundle-agent    Pass --bundle-agent to ./build.sh (implies --build)"
      echo "  --no-clean        Skip --clean when invoking build.sh (allow incremental build)"
      exit 0
      ;;
    *) echo "Unknown flag: $arg"; exit 1 ;;
  esac
done

# ---- platform detection ------------------------------------------------
# Keep in sync with build.sh lines 36-49 — any new architecture must be
# added to both files. (TODO: factor into scripts/lib/platform.sh)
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

# ---- paths --------------------------------------------------------------
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# ---- version -----------------------------------------------------------
# Mirrors build.sh version detection: env var → git describe → VERSION file
if [ -n "${INTELLECT_WEBUI_VERSION:-}" ]; then
  VERSION="$INTELLECT_WEBUI_VERSION"
elif command -v git >/dev/null 2>&1; then
  VERSION="$(git -C "$SCRIPT_DIR" describe --tags --always --dirty 2>/dev/null || echo "unknown")"
elif [ -f "$SCRIPT_DIR/VERSION" ]; then
  VERSION="$(head -n1 "$SCRIPT_DIR/VERSION" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
  [ -z "$VERSION" ] && VERSION="unknown"
else
  VERSION="unknown"
fi
# Sanitize: replace / with - for safe output filenames (build.sh line 70)
VERSION="${VERSION//\//-}"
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
  BUILD_ARGS=(--onefile)
  [ "$NO_CLEAN" -eq 0 ] && BUILD_ARGS+=(--clean)
  echo "[build] running ./build.sh ${BUILD_ARGS[*]} ${BUILD_EXTRA[*]}..."
  "$SCRIPT_DIR/build.sh" "${BUILD_ARGS[@]}" "${BUILD_EXTRA[@]}"
fi

# ---- verify binary -----------------------------------------------------
if [ ! -f "$BINARY_SRC" ]; then
  echo "ERROR: server.bin not found at $BINARY_SRC" >&2
  echo "Run './build.sh --onefile' first, or use './package.sh --build'." >&2
  exit 1
fi

if [ ! -s "$BINARY_SRC" ]; then
  echo "ERROR: server.bin exists but is empty (zero bytes) at $BINARY_SRC" >&2
  echo "The previous build may have been interrupted. Run './build.sh --onefile' to rebuild." >&2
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
# NOTE: start.sh and ctl.sh are shipped for reference — they document the
# full runtime environment, configuration, and daemon-management workflow.
# They launch via `python bootstrap.py` and require a source checkout; when
# using the compiled package, run `./intellect-webui` directly instead.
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
GPG_SIGNED=0
if [ -n "$GPG_KEY" ]; then
  if command -v gpg >/dev/null 2>&1; then
    if gpg --list-keys "$GPG_KEY" >/dev/null 2>&1; then
      gpg --detach-sign --local-user "$GPG_KEY" "$ARCHIVE"
      GPG_SIGNED=1
      echo "[sign] ${ARCHIVE}.sig (key: $GPG_KEY)"
    else
      echo "[sign] WARNING: GPG key '$GPG_KEY' not found in keyring — skipping"
    fi
  else
    echo "[sign] WARNING: gpg not found — skipping"
  fi
fi

echo ""
echo "=== Package complete ==="
echo "  archive  : ${ARCHIVE} (${ARCHIVE_SIZE})"
echo "  checksum : ${ARCHIVE}.sha256"
[ "$GPG_SIGNED" -eq 1 ] && echo "  signature: ${ARCHIVE}.sig"
echo "  contents :"
tar -tzf "$ARCHIVE" | sed 's/^/    /'
