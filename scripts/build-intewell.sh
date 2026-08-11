#!/usr/bin/env bash
# Build Intellect WebUI Docker image for INTEWELL clusters (GLIBC 2.34).
#
# This script uses multi-stage Docker build (Dockerfile.intewell) to produce
# a Nuitka-compiled server.bin that is compatible with INTEWELL's GLIBC 2.34.
#
# The build stage uses python:3.11-slim-bullseye (GLIBC 2.31) so the resulting
# binary requires only GLIBC ≥ 2.31 symbols — compatible with INTEWELL.
#
# Usage:
#   ./scripts/build-intewell.sh                          # build image locally
#   ./scripts/build-intewell.sh --push                   # build + push to INTEWELL registry
#   ./scripts/build-intewell.sh --save                   # build + save as tar.gz for air-gapped transfer
#   ./scripts/build-intewell.sh --tag v1.2.3 --push      # custom tag
#   ./scripts/build-intewell.sh --bundle-agent           # accepted; agent NOT embedded on arm64 (slim binary)
#
# Prerequisites:
#   - Docker with QEMU binfmt for arm64 (if building on amd64)
#   - Base images available for arm64:
#       docker pull --platform linux/arm64 python:3.11-slim-bullseye
#       docker pull --platform linux/arm64 debian:bookworm-slim
#   - (--bundle-agent is accepted but the agent is NOT embedded on arm64 —
#     this image is arm64-only; the compiled binary is slim)
#
# Environment:
#   INTELLECT_WEBUI_VERSION    Version override (default: git describe)
#   DOCKER_REGISTRY            INTEWELL registry (default: 127.0.0.1:30050/intellect/ontoweb)
#   IMAGE_NAME                 Image name (default: intellect-webui)
#   TAG                        Image tag (default: intewell)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

# ── Configuration ────────────────────────────────────────────────────────────
INTEWELL_REGISTRY="${DOCKER_REGISTRY:-127.0.0.1:30050/intellect/ontoweb}"
IMAGE_NAME="${IMAGE_NAME:-intellect-webui}"
TAG="${TAG:-intewell}"
VERSION="${INTELLECT_WEBUI_VERSION:-$(cd "$PROJECT_ROOT" && git describe --tags --always 2>/dev/null || echo 'dev')}"

DO_PUSH=0
DO_SAVE=0
BUNDLE_AGENT=0

# ── Parse arguments ──────────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag)          TAG="$2"; shift 2 ;;
    --push)         DO_PUSH=1; shift ;;
    --save)         DO_SAVE=1; shift ;;
    --bundle-agent) BUNDLE_AGENT=1; shift ;;
    --version)      VERSION="$2"; shift 2 ;;
    --registry)     INTEWELL_REGISTRY="$2"; shift 2 ;;
    --help|-h)
      echo "Usage: $0 [--tag TAG] [--push] [--save] [--bundle-agent] [--version VER]"
      echo ""
      echo "Options:"
      echo "  --tag TAG         Image tag (default: intewell)"
      echo "  --push            Push to INTEWELL registry after build"
      echo "  --save            Save image as tar.gz for air-gapped transfer"
      echo "  --bundle-agent    Accepted for CLI compat; the agent is NOT embedded on arm64 (slim binary only)."
      echo "                    For full agent use the pure-pip images: Dockerfile.intranet / Dockerfile."
      echo "  --version VER     Version string (default: git describe)"
      echo "  --registry REG    INTEWELL registry (default: 127.0.0.1:30050/intellect/ontoweb)"
      echo ""
      echo "Prerequisites:"
      echo "  # Pull base images for arm64 (one-time, requires internet):"
      echo "  docker pull --platform linux/arm64 python:3.11-slim-bullseye"
      echo "  docker pull --platform linux/arm64 debian:bookworm-slim"
      exit 0
      ;;
    *) echo "ERROR: Unknown option: $1"; exit 1 ;;
  esac
done

FULL_IMAGE="${INTEWELL_REGISTRY}/${IMAGE_NAME}:${TAG}"
PLATFORM="${DOCKER_PLATFORM:-linux/arm64}"

echo "============================================"
echo "  Intellect WebUI — INTEWELL Build"
echo "============================================"
echo "  Registry : ${INTEWELL_REGISTRY}"
echo "  Image    : ${IMAGE_NAME}"
echo "  Tag      : ${TAG}"
echo "  Version  : ${VERSION}"
echo "  Platform : ${PLATFORM}"
echo "  Full     : ${FULL_IMAGE}"
echo "  Bundle   : $([ "$BUNDLE_AGENT" -eq 1 ] && echo 'YES (ignored on arm64 — slim binary)' || echo 'NO')"
echo "============================================"
echo ""

# ── Step 1: Verify base images ──────────────────────────────────────────────
echo "[check] Verifying base images are available for ${PLATFORM}..."

check_image() {
  local img="$1"
  if ! docker image inspect "$img" >/dev/null 2>&1; then
    echo "ERROR: Base image '$img' not found for ${PLATFORM}." >&2
    echo "       Pull it first (requires internet):" >&2
    echo "         docker pull --platform ${PLATFORM} $img" >&2
    exit 1
  fi
  local arch
  arch=$(docker inspect "$img" --format '{{.Architecture}}' 2>/dev/null)
  if [ "$arch" != "arm64" ]; then
    echo "ERROR: Base image '$img' is $arch, but need arm64 for INTEWELL." >&2
    echo "       Re-pull with: docker pull --platform ${PLATFORM} $img" >&2
    exit 1
  fi
  echo "  ✓ $img ($arch)"
}

check_image "python:3.11-slim-bullseye"
check_image "debian:bookworm-slim"

# ── Step 2: Prepare agent source dir ───────────────────────────────────────
# This image is arm64/aarch64 ONLY, so the agent stack is never embedded in
# the compiled binary (aarch64 BL ±128MB branch range — see Dockerfile.intewell).
# .build-agent-src/ is still created (with .gitkeep) so the Dockerfile's
# COPY .build-agent-src never fails.
mkdir -p "${PROJECT_ROOT}/.build-agent-src"
touch "${PROJECT_ROOT}/.build-agent-src/.gitkeep"

if [ "$BUNDLE_AGENT" -eq 1 ]; then
  echo ""
  echo "WARNING: --bundle-agent is NOT supported on arm64/aarch64 (this image is arm64-only)."
  echo "         The Nuitka binary stays SLIM (webui core only, no agent)."
  echo "         Bundling intellect-team[all] compiles to ~230MB of .text, beyond the"
  echo "         aarch64 BL instruction's ±128MB branch range, and the link fails with"
  echo "         'relocation truncated to fit: R_AARCH64_CALL26'."
  echo "         The agent is NOT staged and NOT embedded."
  echo "         For full agent features on arm64 use the pure-pip images:"
  echo "         Dockerfile.intranet / Dockerfile."
  echo ""
  BUNDLE_BUILD_ARG="--build-arg BUNDLE_AGENT=true"   # lets Dockerfile.intewell emit its own warning
else
  BUNDLE_BUILD_ARG="--build-arg BUNDLE_AGENT=false"
fi

# Optional PyPI mirror override (defaults to USTC inside Dockerfile.intewell).
PIP_INDEX_URL_ARG=""
if [ -n "${PIP_INDEX_URL:-}" ]; then
  PIP_INDEX_URL_ARG="--build-arg PIP_INDEX_URL=${PIP_INDEX_URL}"
fi

# ── Step 3: Build Docker image ──────────────────────────────────────────────
echo ""
echo "[build] Building Docker image with multi-stage build..."
echo "  This compiles server.bin inside python:3.11-slim-bullseye (GLIBC 2.31)"
echo "  to ensure compatibility with INTEWELL's GLIBC 2.34."
echo ""

cd "$PROJECT_ROOT"

docker build \
  -f deploy/Dockerfile.intewell \
  --platform "${PLATFORM}" \
  --build-arg INTELLECT_VERSION="${VERSION}" \
  ${BUNDLE_BUILD_ARG} \
  ${PIP_INDEX_URL_ARG} \
  -t "${FULL_IMAGE}" \
  .

IMAGE_SIZE=$(docker images --format "{{.Size}}" "${FULL_IMAGE}" | head -1)
echo ""
echo "[build] Image built: ${FULL_IMAGE} (${IMAGE_SIZE})"

# ── Step 4: Verify binary GLIBC requirements ────────────────────────────────
echo ""
echo "[verify] Checking server.bin GLIBC symbol requirements..."
# Use grep -a (not strings): the slim runtime image has no binutils installed.
REQUIRED_GLIBC=$(docker run --rm --entrypoint sh "${FULL_IMAGE}" \
  -c 'grep -aoE "GLIBC_2\.[0-9]+" /apptoo/server.bin 2>/dev/null | sort -Vu | tail -1' 2>/dev/null || echo "unknown")
echo "  Maximum GLIBC symbol required: ${REQUIRED_GLIBC}"
if [ "${REQUIRED_GLIBC}" != "unknown" ]; then
  MAX_VER=$(echo "${REQUIRED_GLIBC}" | cut -d_ -f2)
  # Check compatibility: need 2.34 or lower
  if awk "BEGIN {exit !($MAX_VER <= 2.34)}"; then
    echo "  ✓ Compatible with INTEWELL GLIBC 2.34"
  else
    echo "  ⚠ WARNING: Binary requires GLIBC >= ${MAX_VER}, but INTEWELL has GLIBC 2.34"
    echo "    The runtime image provides GLIBC 2.36, so this SHOULD work in K8S."
    echo "    However, if the K8S pod uses host libc, it may fail."
  fi
fi

# ── Step 5: Push (if requested) ─────────────────────────────────────────────
if [ "$DO_PUSH" -eq 1 ]; then
  echo ""
  echo "[push] Pushing to INTEWELL registry: ${FULL_IMAGE}"
  docker push "${FULL_IMAGE}"
  echo "[push] Done."
fi

# ── Step 6: Save (if requested) ─────────────────────────────────────────────
if [ "$DO_SAVE" -eq 1 ]; then
  SAVE_FILE="${PROJECT_ROOT}/dist/webui-${TAG}-arm64.tar.gz"
  mkdir -p "${PROJECT_ROOT}/dist"
  echo ""
  echo "[save] Exporting image for air-gapped transfer..."
  docker save "${FULL_IMAGE}" | gzip > "${SAVE_FILE}"
  SAVE_SIZE=$(du -h "$SAVE_FILE" | cut -f1)
  echo "[save] Saved: ${SAVE_FILE} (${SAVE_SIZE})"
  echo ""
  echo "  Transfer to INTEWELL:"
  echo "    scp ${SAVE_FILE} root@192.168.118.45:/tmp/"
  echo ""
  echo "  Import on INTEWELL (all nodes):"
  echo "    gunzip -c /tmp/webui-${TAG}-arm64.tar.gz | \\"
  echo "      ctr -a /run/detscheduler/containerd/containerd.sock -n k8s.io images import -"
fi

# ── Done ─────────────────────────────────────────────────────────────────────
echo ""
echo "============================================"
echo "  Build complete!"
echo "============================================"
echo "  Image: ${FULL_IMAGE}"
echo ""
echo "  Next steps:"
echo "    # Deploy to INTEWELL via Helm:"
echo "    helm upgrade intellect ./deploy/helm/intellect \\"
echo "      --namespace intellect \\"
echo "      -f deploy/helm/intellect/values-intelwell.yaml \\"
echo "      --set webui.image.tag=${TAG}"
echo ""
echo "    # Or patch existing deployment:"
echo "    kubectl set image deploy/intellect-webui \\"
echo "      webui=${FULL_IMAGE} -n intellect"
echo "============================================"
