#!/usr/bin/env bash
# Intellect WebUI — Build, containerize, and push.
#
# This script:
#   1. Verifies the platform is Linux (required for K8S deployment)
#   2. Compiles server.bin with the Team Python packages required by Wiki,
#      members, projects, and other full-function WebUI APIs (unless --skip-build)
#      — on arm64/aarch64 the binary is SLIM (webui core only, no agent).
#   3. Builds a Docker image from the pre-compiled binary
#   4. Pushes to the configured registry (if --push)
#
# Usage:
#   ./scripts/build-image.sh                          # build + image, no push
#   ./scripts/build-image.sh --push                   # build + image + push
#   ./scripts/build-image.sh --tag v1.0.0 --push      # custom tag + push
#   ./scripts/build-image.sh --skip-build --push      # image only (server.bin must exist)
#   ./scripts/build-image.sh --skip-build --skip-image --push  # push only
#
# Environment:
#   DOCKER_REGISTRY   Registry prefix (default: crpi-okdl7kgk1p2exqcm.cn-hangzhou.personal.cr.aliyuncs.com/ontoweb)
#   IMAGE_NAME        Image name (default: intellect-webui)
#   TAG               Image tag (default: latest)
#   INTELLECT_AGENT_REPO Path to intellect-team checkout (default: ../intellect-team)
#   QUARTZ_GIT_URL    Quartz source repository used during image build
#   QUARTZ_GIT_REF    Pinned Quartz commit used during image build
#   NPM_CONFIG_REGISTRY Optional npm registry used during image build
set -euo pipefail

# ── Defaults ─────────────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
AGENT_REPO="${INTELLECT_AGENT_REPO:-${PROJECT_ROOT}/../intellect-team}"

DOCKER_REGISTRY="${DOCKER_REGISTRY:-crpi-okdl7kgk1p2exqcm.cn-hangzhou.personal.cr.aliyuncs.com/ontoweb}"
IMAGE_NAME="${IMAGE_NAME:-intellect-webui}"
TAG="${TAG:-latest}"
VERSION="${INTELLECT_WEBUI_VERSION:-$(cd "$PROJECT_ROOT" && git describe --tags --always 2>/dev/null || echo 'dev')}"
QUARTZ_GIT_URL="${QUARTZ_GIT_URL:-https://github.com/jackyzha0/quartz.git}"
QUARTZ_GIT_REF="${QUARTZ_GIT_REF:-d25a6eabf96751ffca56f8a8139272def7a65041}"
NPM_CONFIG_REGISTRY="${NPM_CONFIG_REGISTRY:-}"

DO_BUILD=1
DO_IMAGE=1
DO_PUSH=0

# ── Parse arguments ──────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag)         TAG="$2"; shift 2 ;;
    --push)        DO_PUSH=1; shift ;;
    --skip-build)  DO_BUILD=0; shift ;;
    --skip-image)  DO_IMAGE=0; shift ;;
    --version)     VERSION="$2"; shift 2 ;;
    --registry)    DOCKER_REGISTRY="$2"; shift 2 ;;
    --help|-h)
      echo "Usage: $0 [--tag TAG] [--push] [--skip-build] [--skip-image] [--version VER] [--registry REG]"
      echo ""
      echo "Options:"
      echo "  --tag TAG        Docker image tag (default: latest)"
      echo "  --push           Push image to registry after building"
      echo "  --skip-build     Skip Nuitka compilation (server.bin must exist)"
      echo "  --skip-image     Skip Docker build (use existing image)"
      echo "  --version VER    Version string for image label (default: git describe)"
      echo "  --registry REG   Docker registry prefix"
      exit 0
      ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

FULL_IMAGE="${DOCKER_REGISTRY}/${IMAGE_NAME}:${TAG}"

echo "============================================"
echo "  Intellect WebUI — Build & Push"
echo "============================================"
echo "  Registry : ${DOCKER_REGISTRY}"
echo "  Image    : ${IMAGE_NAME}"
echo "  Tag      : ${TAG}"
echo "  Version  : ${VERSION}"
echo "  Full     : ${FULL_IMAGE}"
echo "============================================"
echo ""

# ── Step 1: Platform check ──────────────────────────────────────────────────
OS=$(uname -s)
ARCH=$(uname -m)

if [ "$OS" != "Linux" ]; then
  echo "ERROR: This script must run on Linux (current: $OS)." >&2
  echo "       The Nuitka binary must be compiled on the target platform." >&2
  echo "       Use a Linux build machine or a Linux Docker container." >&2
  exit 1
fi

case "$ARCH" in
  x86_64)  PLATFORM="linux-amd64" ;;
  aarch64) PLATFORM="linux-arm64" ;;
  *)       echo "ERROR: unsupported architecture: $ARCH"; exit 1 ;;
esac
echo "[platform] $PLATFORM"

if [ "$PLATFORM" = "linux-arm64" ]; then
  echo "[notice] arm64: --bundle-agent is supported via the mold linker (2026-08-16+)."
  echo "         mold auto-inserts long-branch veneers to work around the aarch64"
  echo "         BL ±128MB branch range, so agent can be compiled into server.bin."
  echo "         Requires a build image with mold installed (Dockerfile.ci-build-arm64)."
fi

if [ "$DO_IMAGE" -eq 1 ]; then
  if [ ! -d "$AGENT_REPO/plugins" ]; then
    echo "ERROR: intellect-team plugins not found at $AGENT_REPO/plugins" >&2
    echo "       Set INTELLECT_AGENT_REPO to the intellect-team checkout." >&2
    exit 1
  fi
  if [ ! -d "$AGENT_REPO/tools" ]; then
    echo "ERROR: intellect-team tools not found at $AGENT_REPO/tools" >&2
    echo "       Set INTELLECT_AGENT_REPO to the intellect-team checkout." >&2
    exit 1
  fi
  AGENT_REPO="$(cd "$AGENT_REPO" && pwd)"
  echo "[plugins] $AGENT_REPO/plugins"
  echo "[tools] $AGENT_REPO/tools"

  # Stage plugins/tools into clean temp dirs so junk (.git, __pycache__,
  # *.pyc) is excluded. Docker's .dockerignore only applies from the main
  # context root (the agent repo's lives one level above these subdirs), and
  # buildx does not support tar:// named contexts, so we materialize clean
  # copies and hand buildx plain directory paths.
  _plugins_ctx="$(mktemp -d)"
  _tools_ctx="$(mktemp -d)"
  tar --exclude='.git' --exclude='__pycache__' --exclude='*.pyc' --exclude='*.pyo' \
      -C "$AGENT_REPO/plugins" -cf - . | tar -C "$_plugins_ctx" -xf -
  tar --exclude='.git' --exclude='__pycache__' --exclude='*.pyc' --exclude='*.pyo' \
      -C "$AGENT_REPO/tools" -cf - . | tar -C "$_tools_ctx" -xf -
fi

# ── Step 2: Compile ─────────────────────────────────────────────────────────
if [ "$DO_BUILD" -eq 1 ]; then
  echo ""
  if [ "$PLATFORM" = "linux-arm64" ]; then
    echo "[build] Compiling server.bin (arm64, agent bundled via mold) via Nuitka..."
  else
    echo "[build] Compiling full-function server.bin via Nuitka..."
  fi
  cd "$PROJECT_ROOT"
  ./build.sh --onefile --clean --bundle-agent
  echo "[build] Done. Binary: $(du -h server.bin | cut -f1)"
else
  echo ""
  echo "[build] Skipped (--skip-build)"
  if [ ! -f "$PROJECT_ROOT/server.bin" ]; then
    echo "ERROR: server.bin not found at $PROJECT_ROOT/server.bin" >&2
    echo "       Run without --skip-build, or run ./build.sh --onefile first." >&2
    exit 1
  fi
  echo "[build] Using existing server.bin: $(du -h "$PROJECT_ROOT/server.bin" | cut -f1)"
fi

# ── Step 3: Docker build ────────────────────────────────────────────────────
if [ "$DO_IMAGE" -eq 1 ]; then
  echo ""
  echo "[image] Building Docker image: ${FULL_IMAGE}"
  cd "$PROJECT_ROOT"
  docker build \
    -f deploy/Dockerfile.binary \
    --build-context intellect_plugins="${_plugins_ctx}" \
    --build-context intellect_tools="${_tools_ctx}" \
    --build-arg QUARTZ_GIT_URL="${QUARTZ_GIT_URL}" \
    --build-arg QUARTZ_GIT_REF="${QUARTZ_GIT_REF}" \
    --build-arg NPM_CONFIG_REGISTRY="${NPM_CONFIG_REGISTRY}" \
    --build-arg INTELLECT_VERSION="${VERSION}" \
    -t "${FULL_IMAGE}" \
    .

  rm -rf "${_plugins_ctx}" "${_tools_ctx}"

  echo "[image] Built: ${FULL_IMAGE}"
  docker images --format "table {{.Repository}}:{{.Tag}}\t{{.Size}}\t{{.CreatedAt}}" \
    | grep "${IMAGE_NAME}" | head -5
else
  echo ""
  echo "[image] Skipped (--skip-image)"
fi

# ── Step 4: Push ────────────────────────────────────────────────────────────
if [ "$DO_PUSH" -eq 1 ]; then
  echo ""
  echo "[push] Pushing ${FULL_IMAGE}..."
  docker push "${FULL_IMAGE}"
  echo "[push] Done."
else
  echo ""
  echo "[push] Skipped (use --push to push to registry)"
fi

echo ""
echo "============================================"
echo "  Build complete!"
echo "============================================"
echo "  Image: ${FULL_IMAGE}"
echo ""
echo "  Next steps:"
echo "    # Deploy to K8S (shared directory mode):"
echo "    ./scripts/deploy-k8s.sh --mode shared --tag ${TAG}"
echo ""
echo "    # Deploy to K8S (SSE mode):"
echo "    ./scripts/deploy-k8s.sh --mode sse --tag ${TAG}"
echo "============================================"
