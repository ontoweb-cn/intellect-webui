#!/usr/bin/env bash
# WebUI 源码镜像构建：同一份脚本由公共库分别调度到 ARM64、AMD64 原生 Agent。
# 本脚本只构建本地镜像，认证、推送、架构校验和索引合并由公共库负责。
# 开发与生产同构：不做原生编译，镜像内是「Python 源码后端 + 静态前端」。
set -euo pipefail
set +x
# 测试/本地仿真钩子（生产默认不变，见 docs/ci-dual-arch.md）：
#   TEAM_REPO_URL                   team 附加仓地址（默认 gitee）
#   WEBUI_CI_ALLOW_ANY_WORKSPACE=1  跳过 workspace 路径守卫（本地仿真用）
team_repo_url="${TEAM_REPO_URL:-https://gitee.com/wustbd/intellect-team.git}"

# 平台必须提供主镜像地址与统一解析的 Team 提交，禁止两个架构各自追踪移动的 main。
test -n "$REGISTRY"
test -n "$IMAGE_REPOSITORY"
test -n "$IMAGE_REF"
test -n "$IMAGE_VERSION"
test -n "$GIT_USER"
test -n "$GIT_TOKEN"
[[ "$TEAM_SOURCE_SHA" =~ ^[0-9a-fA-F]{40}$ ]] || {
    printf 'TEAM_SOURCE_SHA 必须是平台统一解析的完整提交号。\n' >&2
    exit 1
}

# P1-1: team 提交瞬态锁——发布窗口（打 tag → 发版构建完成）内强制一致，缺失即跳过
# （日常 main 构建不受影响）。锁的生命周期见 docs/ci-dual-arch.md §5。
lock_file="ci/team-source.lock"
if [ -f "$lock_file" ]; then
    locked_sha="$(sed -n 's/^TEAM_SOURCE_SHA=//p' "$lock_file" | head -n1)"
    [ ${#locked_sha} -eq 40 ] || {
        printf '发布锁格式非法：%s 中 TEAM_SOURCE_SHA 必须是 40 位提交号。\n' "$lock_file" >&2
        exit 1
    }
    [ "$locked_sha" = "$TEAM_SOURCE_SHA" ] || {
        printf '存在未消费的发布锁 %s：team main 已前进（锁=%s 解析=%s）。\n' \
            "$lock_file" "$locked_sha" "$TEAM_SOURCE_SHA" >&2
        printf '若发版已完成请删除该锁；否则请等待发布窗口结束或重新锁定。\n' >&2
        exit 1
    }
    printf '发布锁校验通过：TEAM_SOURCE_SHA 与 %s 一致。\n' "$lock_file"
fi
# 只保留运行基底（源码镜像 FROM 它）。2026-12-04 起 dev/release 都不做原生编译，
# Nuitka 编译镜像与产物链路已移除；镜像内是「Python 源码后端 + 静态前端」。
case "$TARGET_ARCH" in
    arm64)
        runtime_image=hub.wust.edu.cn/intellect/intellect-webui-runtime-arm64-24@sha256:0e74fa994112d6443a462433f3ec1becd6ce870f74aa57545baac759795d3648
        ;;
    amd64)
        runtime_image=hub.wust.edu.cn/intellect/intellect-webui-runtime-amd64-24@sha256:a1f68a28c30c2acce9dca664c2ffbcc1f6c963698980b47e9d68978d281e3627
        ;;
    *)
        printf '不支持的 TARGET_ARCH。\n' >&2
        exit 1
        ;;
esac

# ── 构建模式 ───────────────────────────────────────────────────────────────
# dev / release 同构：都产出源码镜像（Python 后端源码 + 静态前端，镜像内直接运行），
# 差别只在版本号来源与发布节奏——release 由 tag vX.Y.Z 触发并校验 tag 指向。
# 2026-12-04 需求：开发与生产都不走原生编译（Nuitka），统一原生后端 + 前端部署。
BUILD_PROFILE="${BUILD_PROFILE:-dev}"
RELEASE_TAG="${RELEASE_TAG:-}"
case "$BUILD_PROFILE" in
    dev|release) ;;
    *)
        printf 'BUILD_PROFILE 非法：%s（仅支持 dev|release）。\n' "$BUILD_PROFILE" >&2
        exit 1
        ;;
esac
if [ "$BUILD_PROFILE" = "release" ]; then
    [ -n "$RELEASE_TAG" ] || {
        printf 'release 模式缺少 RELEASE_TAG（期望 vX.Y.Z）。\n' >&2
        exit 1
    }
    [[ "$RELEASE_TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || {
        printf 'RELEASE_TAG 格式非法：%s（期望 vX.Y.Z）。\n' "$RELEASE_TAG" >&2
        exit 1
    }
fi

# P2-3: workspace 守卫（对齐 team 18f5c4e8）——两个 agent 的 remoteFS 命名不同：
# arm64 为 agent/workspace，amd64 为 agent-local/workspace，白名单同时接受。
# 源码镜像的 docker build 用目录上下文（由 CLI 打包上传），不依赖 daemon 看到该路径。
workspace="$(pwd -P)"
if [ "${WEBUI_CI_ALLOW_ANY_WORKSPACE:-0}" != "1" ]; then
    case "$workspace" in
        /home/jenkins/agent/workspace/*|/home/jenkins/agent-local/workspace/*) ;;
        *) printf '工作区不在与独立 Docker 共享的 Agent PVC 中（%s），拒绝猜测卷挂载。\n' "$workspace" >&2; exit 1 ;;
    esac
fi

test "$IMAGE_REF" = "$IMAGE_REPOSITORY:$IMAGE_VERSION-$TARGET_ARCH"
webui_sha=$(git rev-parse HEAD)
[[ "$webui_sha" =~ ^[0-9a-f]{40}$ ]]
test -d static
if [ "$BUILD_PROFILE" = "release" ]; then
    # tag 必须指向本次检出提交，防止用 tag 名构建错提交。
    if ! git tag --points-at HEAD 2>/dev/null | grep -qx "$RELEASE_TAG"; then
        printf 'RELEASE_TAG %s 未指向当前提交 %s。\n' "$RELEASE_TAG" "$webui_sha" >&2
        exit 1
    fi
fi
test -f "Dockerfile.Jenkins-source" || {
    printf '缺少 Dockerfile.Jenkins-source（dev/release 共用源码镜像）。\n' >&2
    exit 1
}
test -f "ci/image-checks-source.sh" || {
    printf '缺少 ci/image-checks-source.sh。\n' >&2
    exit 1
}

mkdir -p .multi-arch-ci
scratch=$(mktemp -d "$PWD/.multi-arch-ci/webui-build.XXXXXX")
cleanup() {
    rm -rf -- "$scratch" || true
}
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
trap cleanup EXIT

# Git 口令仅经临时 askpass 的环境读取，不放入 URL、命令参数、文件或 Docker 上下文。
askpass="$scratch/git-askpass.sh"
cat > "$askpass" <<'ASKPASS'
#!/bin/sh
case "$1" in
    *sername*) printf '%s\n' "$GIT_USER" ;;
    *) printf '%s\n' "$GIT_TOKEN" ;;
esac
ASKPASS
chmod 700 "$askpass"
export GIT_ASKPASS="$askpass" GIT_TERMINAL_PROMPT=0 GIT_TRACE=0 GIT_CURL_VERBOSE=0
team_dir="$scratch/team"
git init -q "$team_dir"
git -C "$team_dir" remote add origin "$team_repo_url"
git -c credential.helper= -C "$team_dir" fetch --quiet --depth 1 origin "$TEAM_SOURCE_SHA"
git -C "$team_dir" checkout --quiet --detach FETCH_HEAD
test "$(git -C "$team_dir" rev-parse HEAD)" = "$TEAM_SOURCE_SHA"
rm -f -- "$askpass"
unset GIT_ASKPASS
printf 'WebUI 提交：%s；Team 提交：%s；架构：%s\n' "$webui_sha" "$TEAM_SOURCE_SHA" "$TARGET_ARCH"

# ── 源码镜像（dev 与 release 共用）─────────────────────────────────────────
# 上下文经 tar 组装：排除 Git/凭据/历史产物；team 源码随镜像安装（[all]），
# 供进程内 Python 后端使用（与 team --rust-only 的 dev 交付配套）。
context="$scratch/source"
# F-11：tools/ 已随 team 8dab7f70 迁出主仓（改由 toolkit wheel 进 venv），
# 上下文只组装 plugins；tools 的缺席由构建后的 venv 导入断言兜底。
mkdir -p "$context/deploy" "$context/opt/intellect/plugins" "$context/intellect_team"
tar --exclude=.git --exclude=.multi-arch-ci --exclude=.venv --exclude=.env \
    --exclude='.env.*' --exclude=server.bin --exclude=server.build --exclude=server.dist \
    --exclude=server.onefile-build --exclude=node_modules --exclude='*.log' \
    -cf - . | tar -C "$context" -xf -
if [ -d "$team_dir/plugins" ]; then cp -a "$team_dir/plugins/." "$context/opt/intellect/plugins/"; fi
# F-13（方案 A）：工具层 wheel 可走远端静态索引（PIP_FIND_LINKS 指向运维挂出的
# wheel 目录），此时构建机不需要 uv；未配置时回退本地 wheelhouse（F-12）。
mkdir -p "$context/wheels"
if [ -n "${PIP_FIND_LINKS:-}" ]; then
    printf '工具层 wheel 走远端静态索引：%s\n' "$PIP_FIND_LINKS"
elif [ -n "${TOOLKIT_WHEELHOUSE:-}" ]; then
    cp "$TOOLKIT_WHEELHOUSE"/intellect_toolkit-*.whl "$context/wheels/"
elif [ -f "$team_dir/scripts/fetch_toolkit_wheel.sh" ] && [ -f "$team_dir/ci/toolkit-wheel.lock" ]; then
    bash "$team_dir/scripts/fetch_toolkit_wheel.sh" \
        --lock "$team_dir/ci/toolkit-wheel.lock" --verify-sha256 "$context/wheels"
else
    printf '缺少工具层 wheel：未设置 PIP_FIND_LINKS/TOOLKIT_WHEELHOUSE，team 提交内也没有 scripts/fetch_toolkit_wheel.sh + ci/toolkit-wheel.lock。\n' >&2
    exit 1
fi
if [ -z "${PIP_FIND_LINKS:-}" ]; then
    ls "$context/wheels"/intellect_toolkit-*.whl >/dev/null
fi
tar -C "$team_dir" --exclude=.git --exclude=.venv --exclude=.env --exclude='.env.*' \
    -cf - . | tar -C "$context/intellect_team" -xf -
# P0-2: team uv.lock 导出后随上下文交给 pip -c，保持与 team 同源依赖约束。
# 依赖约束导出失败只告警（uv 版本差异），不阻断构建。
if ! TEAM="$context/intellect_team" OUT="$context" bash ci/export-team-constraints.sh; then
    printf 'WARNING: 依赖约束导出失败（uv 版本与 team 锁不兼容？），本次不施加约束继续构建。\n' >&2
    rm -f "$context/team-constraints.txt"
fi
mkdir -p "$context/api"
printf "__version__ = '%s'\n__team_source_sha__ = '%s'\n" "$webui_sha" "$TEAM_SOURCE_SHA" \
    > "$context/api/_version.py"
IMAGE_ROOT="$context" EXPECTED_SHA="$webui_sha" sh ci/image-checks-source.sh
# release 额外打 release-tag 标签，便于审计「这个镜像由哪个 tag 产出」。
release_labels=()
if [ "$BUILD_PROFILE" = "release" ]; then
    release_labels+=(--label "ai.intellect.release-tag=$RELEASE_TAG")
fi
# --load：构建机若把默认 builder 切成了 docker-container 驱动（无输出即只写缓存），
# 后续 docker run 会因本地无镜像转而拉 Docker Hub 并超时；显式 --load 让镜像必落本地。
# ── 基底镜像（pydeps 依赖闭包 + Quartz 固定内容）── 入 hub，构建期零外网 ──
HUB_WHEELS_BASE="${REGISTRY:-hub.wust.edu.cn}/intellect"
pydeps_tag="$(printf '%s' "$TEAM_SOURCE_SHA" | cut -c1-12)"
WEBUI_PYDEPS_BASE="$HUB_WHEELS_BASE/intellect-webui-pydeps-${TARGET_ARCH}:${pydeps_tag}"
if docker manifest inspect "$WEBUI_PYDEPS_BASE" >/dev/null 2>&1; then
    printf '%s\n' "pydeps 基底缓存命中: $WEBUI_PYDEPS_BASE"
else
    printf '%s\n' "==> 构建并推送 pydeps 基底: $WEBUI_PYDEPS_BASE"
    docker build --pull --load -f "$context/Dockerfile.webui-pydeps" \
        --build-arg "RUNTIME_BASE_IMAGE=$runtime_image" \
        --tag "$WEBUI_PYDEPS_BASE" "$context"
    docker push "$WEBUI_PYDEPS_BASE"
fi

# KB_FORCE_CLASSIC_BUILDER=1（arm64 发版节点缺 docker-init，#21 实测同
# kb-app build-rag-go #80 族）：DOCKER_BUILDKIT=0 走经典 builder——
# docker28 的 docker build=buildx 别名会引导 container driver（需 docker-init，
# build-arm64-4 实测缺失）。经典 builder 不经 BuildKit，直接写本地镜像库。
if [ "${KB_FORCE_CLASSIC_BUILDER:-0}" = "1" ]; then
  DOCKER_BUILDKIT=0 docker build --pull -t "$IMAGE_REF" \
    --build-arg "RUNTIME_BASE_IMAGE=$runtime_image" \
    --build-arg "WEBUI_PYDEPS_BASE=$WEBUI_PYDEPS_BASE" \
    --build-arg "INTELLECT_VERSION=$webui_sha" \
    --build-arg "TEAM_SOURCE_SHA=$TEAM_SOURCE_SHA" \
    --build-arg "PIP_FIND_LINKS=${PIP_FIND_LINKS:-}" \
    "${release_labels[@]}" \
    --label "org.opencontainers.image.revision=$webui_sha" \
    --label "ai.intellect.team-source-sha=$TEAM_SOURCE_SHA" \
    --label "ai.intellect.build-profile=source" \
    -f "$context/Dockerfile.Jenkins-source" \
    -t "$IMAGE_REF" "$context"
else
  docker buildx build --pull --load \
    --build-arg "RUNTIME_BASE_IMAGE=$runtime_image" \
    --build-arg "WEBUI_PYDEPS_BASE=$WEBUI_PYDEPS_BASE" \
    --build-arg "INTELLECT_VERSION=$webui_sha" \
    --build-arg "TEAM_SOURCE_SHA=$TEAM_SOURCE_SHA" \
    --build-arg "PIP_FIND_LINKS=${PIP_FIND_LINKS:-}" \
    "${release_labels[@]}" \
    --label "org.opencontainers.image.revision=$webui_sha" \
    --label "ai.intellect.team-source-sha=$TEAM_SOURCE_SHA" \
    --label "ai.intellect.build-profile=source" \
    -f "$context/Dockerfile.Jenkins-source" \
    -t "$IMAGE_REF" "$context"
fi
# F-11：工具层已不在上下文目录里，只在 venv（intellect_team[all] 拉入的 toolkit wheel）。
# 用镜像内解释器做导入断言，避免「目录断言删掉后工具层真缺」时静默放过
# （与 team ci/build.sh dev 分支的 venv 导入断言同口径）。
docker run --rm --entrypoint /apptoo/venv/bin/python "$IMAGE_REF" \
    -c 'import tools, tools.registry, python_tool_server'
printf '%s\n' "$IMAGE_REPOSITORY" > ci-images.txt

