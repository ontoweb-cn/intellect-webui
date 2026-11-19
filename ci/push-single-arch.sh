#!/usr/bin/env bash
# 临时单架构推送（amd64 节点 git clone 故障期间的过渡方案）。
# ci-images.txt 写的是 IMAGE_REPOSITORY（不含 registry），这里补全 registry 后
# 同时推 <repo>:<ver>-<arch> 与统一标签 <repo>:<ver>（单架构别名）。
set -euo pipefail
set +x

: "${IMAGE_VERSION:?缺少 IMAGE_VERSION}"
: "${TARGET_ARCH:?缺少 TARGET_ARCH}"
: "${REGISTRY:?缺少 REGISTRY}"
: "${HARBOR_USER:?缺少 HARBOR_USER}"
: "${HARBOR_PASSWORD:?缺少 HARBOR_PASSWORD}"

[[ -f ci-images.txt ]] || { printf 'ci-images.txt 不存在：ci/build.sh 未成功产出镜像？\n' >&2; exit 1; }

printf '%s' "$HARBOR_PASSWORD" | docker login "$REGISTRY" --username "$HARBOR_USER" --password-stdin
trap 'docker logout "$REGISTRY" >/dev/null 2>&1 || true' EXIT

while IFS= read -r repo; do
  [[ -n "$repo" ]] || continue
  local_ref="${repo}:${IMAGE_VERSION}-${TARGET_ARCH}"
  remote_repo="$repo"
  case "$remote_repo" in
    "$REGISTRY"/*) ;;
    *) remote_repo="$REGISTRY/$repo" ;;
  esac
  remote_arch="${remote_repo}:${IMAGE_VERSION}-${TARGET_ARCH}"
  remote_unified="${remote_repo}:${IMAGE_VERSION}"
  docker tag "$local_ref" "$remote_arch"
  docker tag "$local_ref" "$remote_unified"
  docker push "$remote_arch"
  docker push "$remote_unified"
  printf '  %s\n' "$remote_unified"
done < ci-images.txt
