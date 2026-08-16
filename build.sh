#!/usr/bin/env bash
# Build a standalone native binary for Intellect Web UI via Nuitka.
#
# Usage:
#   ./build.sh                         # standalone build → server.dist/
#   ./build.sh --onefile               # single-file build → server.bin
#   ./build.sh --onefile --bundle-agent  # release build with intellect-team[all] (amd64 + arm64; arm64 uses mold linker)
#   ./build.sh --clean                 # remove all build artifacts
#   ./build.sh --host                  # force host build (skip the GLIBC-2.36 docker container)
#
# GLIBC compatibility: on Linux amd64 with docker available, --onefile --bundle-agent
# compiles server.bin inside the intellect-webui-nuitka-builder:glibc36 container
# (python:3.12-slim-bookworm, GLIBC 2.36) so the binary matches the
# runtime. Set INTELLECT_BUILD_DOCKER=0 (or pass --host) to build on the host instead.
#
# Environment:
#   INTELLECT_WEBUI_VERSION  Version override (default: auto-detect from git/VERSION file)
#   INTELLECT_AGENT_REPO      Path to intellect-team checkout (default: ../intellect-team)
#   INTELLECT_WEBUI_OUTPUT    Output directory for onefile builds
#   INTELLECT_WEBUI_STATIC_DIR Static assets directory (default: static)
#   INTELLECT_WEBUI_QUARTZ_DIR Quartz build assets directory (default: quartz)
#   INTELLECT_WEBUI_BUILD_VENV Build virtualenv path (default: /tmp/intellect-webui-build-venv)
#   HINDSIGHT_CLIENT_VERSION  Pin for hindsight-client (default: 0.6.1)
#   NUITKA_VERSION            Pin for nuitka compiler (default: 2.8.10)
set -euo pipefail

MODE="standalone"
CLEAN_FIRST=0
BUNDLE_AGENT=0
FORCE_HOST=0
HINDSIGHT_CLIENT_VERSION="${HINDSIGHT_CLIENT_VERSION:-0.6.1}"
NUITKA_VERSION="${NUITKA_VERSION:-2.8.10}"
NUITKA_JOBS="${NUITKA_JOBS:-$(nproc 2>/dev/null || echo 2)}"
NUITKA_LTO="${NUITKA_LTO:-no}"

for arg in "$@"; do
  case "$arg" in
    --onefile)       MODE="onefile" ;;
    --standalone)    MODE="standalone" ;;
    --clean)         CLEAN_FIRST=1 ;;
    --bundle-agent)  BUNDLE_AGENT=1 ;;
    --host)          FORCE_HOST=1 ;;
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
  arm64|aarch64) NORM_ARCH="arm64" ;;
  x86_64)        NORM_ARCH="amd64" ;;
  *)             echo "ERROR: unsupported arch: $ARCH"; exit 1 ;;
esac

# ── arm64/aarch64 --bundle-agent: REQUIRES mold ───────────────────────────
# Bundling the agent stack (sqlalchemy/openai/intellect_cli/agent) yields
# ~230MB of .text. On aarch64 the BL instruction can only reach ±128MB and
# GNU bfd ld inserts NO long-branch veneers for internal calls, so with the
# default linker the final link fails with
# "relocation truncated to fit: R_AARCH64_CALL26".
#
# 2026-08-16: verified that the mold linker (2.4.1) DOES automatically insert
# long-branch veneers (adrp+add+br) for out-of-range internal BL calls on
# aarch64 (see deploy/docker/install_mold.sh), so --bundle-agent now works on
# arm64 PROVIDED mold is used for the final link.
#
# In the CI container builds (Dockerfile.ci-build-arm64 / Dockerfile.nuitka-builder)
# mold is installed and LDFLAGS="-B/usr/local/libexec/mold" is set, so the arm64
# bundle link succeeds. On a bare host build the user must have mold installed;
# we warn (but do NOT silently downgrade to slim) so the user can install mold.
if [ "$BUNDLE_AGENT" -eq 1 ] && [ "$NORM_ARCH" = "arm64" ] \
     && ! command -v mold >/dev/null 2>&1 \
     && [ ! -x /usr/local/libexec/mold/ld ]; then
  echo "WARNING: --bundle-agent on arm64 requires the mold linker." >&2
  echo "         Without mold, GNU bfd ld will fail with" >&2
  echo "         'relocation truncated to fit: R_AARCH64_CALL26'." >&2
  echo "         Install mold (see deploy/docker/install_mold.sh) or the CI" >&2
  echo "         container will provide it automatically." >&2
  echo "         Continuing with the bundle anyway (link may fail)." >&2
fi

STATIC_DIR="${INTELLECT_WEBUI_STATIC_DIR:-static}"
QUARTZ_DIR="${INTELLECT_WEBUI_QUARTZ_DIR:-quartz}"
OUTPUT_DIR="${INTELLECT_WEBUI_OUTPUT:-.}"
TARGET="${PLATFORM}-${NORM_ARCH}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
AGENT_REPO="${INTELLECT_AGENT_REPO:-${SCRIPT_DIR}/../intellect-team}"
BUILD_VENV="${INTELLECT_WEBUI_BUILD_VENV:-${TMPDIR:-/tmp}/intellect-webui-build-venv}"

# Detect version: INTELLECT_WEBUI_VERSION → git describe → VERSION file → "unknown"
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
# Sanitize: replace / with - for safe output filenames
VERSION="${VERSION//\//-}"

echo "=== Intellect WebUI binary build ==="
echo "  version      : $VERSION"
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
if [ "$MODE" = "onefile" ]; then
  MODE_FLAG="--onefile"
  OUTPUT_NAME="intellect-webui-${VERSION}-${TARGET}"
fi

cd "$SCRIPT_DIR"

if [ ! -f "$SCRIPT_DIR/server.py" ]; then
  echo "ERROR: server.py not found in $SCRIPT_DIR" >&2
  exit 1
fi

if [ ! -f "$SCRIPT_DIR/$QUARTZ_DIR/build.sh" ]; then
  echo "ERROR: Quartz build assets not found in $SCRIPT_DIR/$QUARTZ_DIR" >&2
  exit 1
fi

# ── GLIBC-compat container build (Linux amd64 + docker, --onefile --bundle-agent) ──
# Mirrors intellect-team's build_binary.sh: when docker is available we compile
# server.bin inside the GLIBC-2.36 builder container (python:3.12-slim-bookworm,
# system Python 3.12 + gcc 12), so the produced binary matches the runtime (GLIBC 2.36)
# runtime. Otherwise we fall back to the host build.
#
# Overrides:
#   --host                  force host build even when docker is available
#   INTELLECT_BUILD_DOCKER=0  force host build
#   INTELLECT_BUILD_DOCKER=1  force container build (requires docker)
BUILDER_IMAGE="intellect-webui-nuitka-builder:glibc36"
BUILDER_DOCKERFILE="${SCRIPT_DIR}/deploy/docker/Dockerfile.nuitka-builder"
BUILDER_COMPILE="${SCRIPT_DIR}/deploy/docker/build_nuitka_glibc31.sh"

_have_docker() { command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; }
_detect_host_glibc() {
    ldd --version 2>/dev/null | head -1 | sed -n 's/.*GLIBC \([0-9]*\.[0-9]*\).*/\1/p'
}

USE_CONTAINER=false
if [ "${INTELLECT_BUILD_DOCKER:-}" = "1" ]; then
    USE_CONTAINER=true
elif [ "$FORCE_HOST" -eq 1 ] || [ "${INTELLECT_BUILD_DOCKER:-1}" = "0" ]; then
    USE_CONTAINER=false
elif [ "$PLATFORM" = "linux" ] \
     && [ "$MODE" = "onefile" ] && [ "$BUNDLE_AGENT" -eq 1 ] && _have_docker; then
    # Both amd64 and arm64 can now use the GLIBC-2.36 builder container.
    # On arm64 the container provides the mold linker (see Dockerfile.ci-build-arm64 /
    # install_mold.sh) which resolves the aarch64 ±128MB BL range for --bundle-agent.
    USE_CONTAINER=true
fi

if $USE_CONTAINER; then
    echo "=============================================="
    echo " GLIBC-2.36 container build"
    echo "  image:  ${BUILDER_IMAGE}"
    echo "  host GLIBC: $(_detect_host_glibc || echo unknown)"
    echo "=============================================="

    if [ ! -f "$BUILDER_DOCKERFILE" ]; then
        echo "ERROR: builder Dockerfile not found: $BUILDER_DOCKERFILE" >&2
        exit 1
    fi
    if [ ! -f "$BUILDER_COMPILE" ]; then
        echo "ERROR: builder compile script not found: $BUILDER_COMPILE" >&2
        exit 1
    fi
    if [ ! -f "${AGENT_REPO}/pyproject.toml" ]; then
        echo "ERROR: intellect-team not found at ${AGENT_REPO}" >&2
        exit 1
    fi

    docker build -f "$BUILDER_DOCKERFILE" -t "$BUILDER_IMAGE" .

    mkdir -p "$OUTPUT_DIR"
    docker run --rm \
        -v "${SCRIPT_DIR}:/src:rw" \
        -v "${AGENT_REPO}:/team:rw" \
        -v "${OUTPUT_DIR}:/out:rw" \
        -e NUITKA_VERSION="${NUITKA_VERSION}" \
        -e HINDSIGHT_CLIENT_VERSION="${HINDSIGHT_CLIENT_VERSION}" \
        -e NUITKA_JOBS="${NUITKA_JOBS}" \
        -e NUITKA_LTO="${NUITKA_LTO}" \
        -e PIP_INDEX="${PIP_INDEX:-https://mirrors.aliyun.com/pypi/simple/}" \
        -e SRC=/src \
        -e TEAM=/team \
        -e OUT=/out \
        -w /src \
        --entrypoint /bin/bash \
        "$BUILDER_IMAGE" \
        /src/deploy/docker/build_nuitka_glibc31.sh

    if [ ! -f "${OUTPUT_DIR}/server.bin" ]; then
        echo "ERROR: container build failed — server.bin not produced in ${OUTPUT_DIR}" >&2
        exit 1
    fi
    echo ""
    echo "=== Build complete ==="
    echo "  version : $VERSION"
    echo "  binary  : ${OUTPUT_DIR}/server.bin (GLIBC-2.36 compatible)"
    echo "  target  : $TARGET"
    exit 0
fi

if [ "$BUNDLE_AGENT" -eq 1 ]; then
  if ! command -v uv >/dev/null 2>&1; then
    echo "ERROR: uv required for --bundle-agent (install: https://docs.astral.sh/uv/)" >&2
    exit 1
  fi
  if [ ! -f "${AGENT_REPO}/pyproject.toml" ]; then
    echo "ERROR: intellect-team not found at ${AGENT_REPO}" >&2
    exit 1
  fi
  uv venv "$BUILD_VENV"
  uv pip install --python "$BUILD_VENV/bin/python" --no-cache \
    -r requirements.txt \
    "nuitka==${NUITKA_VERSION}" cython ordered-set pyyaml cryptography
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
  if ! python3 -c "import yaml, cryptography" 2>/dev/null; then
    echo "ERROR: required packages not installed. Run: pip3 install -r requirements.txt" >&2
    exit 1
  fi
  PYTHON=python3
fi

NUITKA_EXTRA=()
if [ "$BUNDLE_AGENT" -eq 1 ]; then
  NUITKA_EXTRA+=(--include-package-data=agent)
  NUITKA_EXTRA+=(--include-package=tools)
fi

# Use mold as the linker when it is installed on the host (LTO/bfd link 10x+).
if command -v mold >/dev/null 2>&1 && [ -d /usr/local/libexec/mold ]; then
  export LDFLAGS="${LDFLAGS:-} -B/usr/local/libexec/mold"
fi

"$PYTHON" -m nuitka \
  $MODE_FLAG \
  --include-data-dir=static="${STATIC_DIR}" \
  --include-data-dir=quartz="${QUARTZ_DIR}" \
  "--jobs=${NUITKA_JOBS}" \
  "--lto=${NUITKA_LTO}" \
  --python-flag=-OO \
  --noinclude-setuptools-mode=nofollow \
  --enable-plugin=anti-bloat \
  --assume-yes-for-downloads \
  "${NUITKA_EXTRA[@]}" \
  server.py

mkdir -p "$OUTPUT_DIR"
if [ "$MODE" = "standalone" ]; then
  if [ -f "$SCRIPT_DIR/server.dist/server.bin" ]; then
    echo ""
    echo "=== Build complete ==="
    echo "  version : $VERSION"
    echo "  binary  : server.dist/server.bin"
    echo "  dist    : server.dist/"
    echo "  target  : $TARGET"
    if [ "$NORM_ARCH" = "arm64" ] && [ "$BUNDLE_AGENT" -eq 0 ]; then
      echo "  note    : slim build (arm64) — no agent bundled; full agent via stdio bridge to team container"
    elif [ "$NORM_ARCH" = "arm64" ] && [ "$BUNDLE_AGENT" -eq 1 ]; then
      echo "  note    : bundle build (arm64) — agent compiled in via mold linker"
    fi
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
    echo "  version : $VERSION"
    echo "  binary  : $OUTPUT_DIR/$OUTPUT_NAME ($(du -h "$OUTPUT_DIR/$OUTPUT_NAME" | cut -f1))"
    echo "  target  : $TARGET"
    if [ "$NORM_ARCH" = "arm64" ] && [ "$BUNDLE_AGENT" -eq 0 ]; then
      echo "  note    : slim build (arm64) — no agent bundled; full agent via stdio bridge to team container"
    elif [ "$NORM_ARCH" = "arm64" ] && [ "$BUNDLE_AGENT" -eq 1 ]; then
      echo "  note    : bundle build (arm64) — agent compiled in via mold linker"
    fi
  else
    echo "ERROR: build failed — server.bin not found"
    exit 1
  fi
fi

