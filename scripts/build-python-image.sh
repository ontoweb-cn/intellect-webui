#!/usr/bin/env bash
# Intellect WebUI Python backend 多架构镜像构建脚本。
#
# 该脚本和二进制镜像构建脚本分开，确保 Python backend 可以和线上 Remote
# backend 使用不同的镜像名、Deployment、Service、PVC 及 Base Path 并行运行。
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
AGENT_REPO="${INTELLECT_AGENT_REPO:-${PROJECT_ROOT}/../intellect-team}"
REGISTRY="${DOCKER_REGISTRY:-crpi-okdl7kgk1p2exqcm.cn-hangzhou.personal.cr.aliyuncs.com/ontoweb}"
IMAGE_NAME="${IMAGE_NAME:-intellect-webui-python}"
TAG="${TAG:-dev-zjh-python}"
PLATFORMS="${PLATFORMS:-linux/amd64,linux/arm64}"
NODE_BASE_IMAGE="${NODE_BASE_IMAGE:-docker.m.daocloud.io/library/node:22-bookworm-slim}"
PYTHON_BASE_IMAGE="${PYTHON_BASE_IMAGE:-docker.m.daocloud.io/library/python:3.12-slim}"
QUARTZ_GIT_REF="${QUARTZ_GIT_REF:-d25a6eabf96751ffca56f8a8139272def7a65041}"
QUARTZ_ARCHIVE_URL="${QUARTZ_ARCHIVE_URL:-https://codeload.github.com/jackyzha0/quartz/tar.gz/${QUARTZ_GIT_REF}}"
NPM_CONFIG_REGISTRY="${NPM_CONFIG_REGISTRY:-https://registry.npmmirror.com}"
# 默认使用国内可访问的 HTTPS Debian 镜像；调用方仍可通过环境变量切换到
# 集群或企业内部镜像，普通仓库与 security 仓库分开配置以避免路径误替换。
DEBIAN_MIRROR="${DEBIAN_MIRROR:-https://mirrors.aliyun.com/debian}"
DEBIAN_SECURITY_MIRROR="${DEBIAN_SECURITY_MIRROR:-https://mirrors.aliyun.com/debian-security}"
FULL_IMAGE="${REGISTRY}/${IMAGE_NAME}:${TAG}"
AGENT_STAGE="${PROJECT_ROOT}/.build-agent-src"

if [[ ! -f "${AGENT_REPO}/pyproject.toml" ]]; then
  echo "ERROR: intellect-team checkout not found: ${AGENT_REPO}" >&2
  exit 1
fi

if ! command -v rsync >/dev/null 2>&1; then
  echo "ERROR: rsync is required to stage the Team source" >&2
  exit 1
fi

echo "[python-image] staging intellect-team source: ${AGENT_REPO}"
# 只同步构建所需源码，排除 Git、Rust target、虚拟环境和缓存，避免把本地
# 临时状态带进镜像并导致跨架构构建结果不可复现。
rm -rf "${AGENT_STAGE}"
mkdir -p "${AGENT_STAGE}"
rsync -a --delete \
  --exclude='.git' \
  --exclude='.venv' \
  --exclude='target' \
  --exclude='dist' \
  --exclude='node_modules' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='.env' \
  --exclude='.env.*' \
  --exclude='*.rdb' \
  --exclude='logs' \
  "${AGENT_REPO}/" "${AGENT_STAGE}/"

echo "[python-image] building and pushing ${FULL_IMAGE} (${PLATFORMS})"
docker buildx build \
  --platform "${PLATFORMS}" \
  --file "${PROJECT_ROOT}/Dockerfile" \
  --build-context "intellect_team=${AGENT_STAGE}" \
  --build-arg "NODE_BASE_IMAGE=${NODE_BASE_IMAGE}" \
  --build-arg "PYTHON_BASE_IMAGE=${PYTHON_BASE_IMAGE}" \
  --build-arg "QUARTZ_GIT_REF=${QUARTZ_GIT_REF}" \
  --build-arg "QUARTZ_ARCHIVE_URL=${QUARTZ_ARCHIVE_URL}" \
  --build-arg "NPM_CONFIG_REGISTRY=${NPM_CONFIG_REGISTRY}" \
  --build-arg "DEBIAN_MIRROR=${DEBIAN_MIRROR}" \
  --build-arg "DEBIAN_SECURITY_MIRROR=${DEBIAN_SECURITY_MIRROR}" \
  --build-arg "INTELLECT_VERSION=${TAG}" \
  --tag "${FULL_IMAGE}" \
  --push \
  --provenance=false \
  --sbom=false \
  "${PROJECT_ROOT}"

echo "[python-image] pushed: ${FULL_IMAGE}"
