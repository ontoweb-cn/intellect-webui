#!/usr/bin/env bash
# WebUI 无源码发布：同一份脚本由公共库分别调度到 ARM64、AMD64 原生 Agent。
# 本脚本只编译和构建本地镜像，认证、推送、架构校验和索引合并由公共库负责。
set -euo pipefail
set +x
# 测试/本地仿真钩子（生产默认不变，见 docs/ci-dual-arch.md）：
#   WEBUI_CI_CACHE_ROOT             缓存根（默认 /home/jenkins/agent/ci-cache/webui）
#   TEAM_REPO_URL                   team 附加仓地址（默认 gitee）
#   WEBUI_CI_ALLOW_ANY_WORKSPACE=1  跳过 workspace PVC 守卫（本地仿真用）
cache_root="${WEBUI_CI_CACHE_ROOT:-/home/jenkins/agent/ci-cache/webui}"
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
case "$TARGET_ARCH" in
    arm64)
        builder_image=hub.wust.edu.cn/intellect/intellect-webui-ci-build-arm64@sha256:2d9a434ef2882f65c70fba22c1d5406f5e391168f46c41f5c38c47b1855157de
        runtime_image=hub.wust.edu.cn/intellect/intellect-webui-runtime-arm64-24@sha256:0e74fa994112d6443a462433f3ec1becd6ce870f74aa57545baac759795d3648
        compile_script=deploy/docker/build_nuitka_arm64.sh
        ;;
    amd64)
        # 此镜像服务允许匿名读取以下两个镜像，使用固定摘要避免 latest 漂移。
        builder_image=hub.wust.edu.cn/intellect/intellect-webui-ci-build-amd64@sha256:5a09afe810ffc3143b3e256616f964e663469b80e253eeebc1c4f2239e9cd323
        runtime_image=hub.wust.edu.cn/intellect/intellect-webui-runtime-amd64-24@sha256:a1f68a28c30c2acce9dca664c2ffbcc1f6c963698980b47e9d68978d281e3627
        compile_script=deploy/docker/build_nuitka_glibc31.sh
        ;;
    *)
        printf '不支持的 TARGET_ARCH。\n' >&2
        exit 1
        ;;
esac

# ── 构建模式（方案 2026-11-18-ci-source-vs-nuitka-build-modes）──────────────
# dev     ：默认。不做 Nuitka，直接产出源码镜像（分钟级，供开发/测试环境）。
# release ：仅由 tag vX.Y.Z 触发；保留原有 Nuitka onefile 流程（发版交付）。
# 模式由 Jenkinsfile 的 environment 注入，脚本不猜测。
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
# arm64 为 agent/workspace，amd64 为 agent-local/workspace，白名单同时接受；
# 能否真正挂载由 docker 侧探测判定，不靠猜。本地/沙箱用 ALLOW_ANY_WORKSPACE 放行。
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
    test -f "$compile_script"
    test -f "Dockerfile.Jenkins-$TARGET_ARCH"
    # P2-3: quartz 缺失前置检查——Nuitka --include-data-dir=quartz=quartz 依赖它，晚失败不如早失败。
    test -d quartz || {
        printf 'quartz/ 目录缺失：编译脚本 --include-data-dir=quartz=quartz 需要它。\n' >&2
        exit 1
    }
else
    test -f "Dockerfile.Jenkins-source" || {
        printf '源码模式缺少 Dockerfile.Jenkins-source。\n' >&2
        exit 1
    }
    test -f "ci/image-checks-source.sh" || {
        printf '源码模式缺少 ci/image-checks-source.sh。\n' >&2
        exit 1
    }
fi

# 缓存仅 release（Nuitka SCons 增量）使用；dev 源码模式不触碰 Agent 缓存。
cache_dir=""
mkdir -p .multi-arch-ci
scratch=$(mktemp -d "$PWD/.multi-arch-ci/webui-build.XXXXXX")
container_name="webui-ci-$TARGET_ARCH-$BUILD_NUMBER-$RANDOM"
cleanup() {
    status=$?
    trap - EXIT
    if [ "$status" -ne 0 ]; then
        # 编译失败或流水线取消时先保留容器状态，区分内部编译错误和外层 DinD 重启。
        # 状态不含环境变量及凭据；诊断命令失败也不能覆盖最初的构建退出码。
        printf 'WebUI 编译失败，退出码=%s；编译容器状态：\n' "$status" >&2
        docker inspect --format 'status={{.State.Status}} oomKilled={{.State.OOMKilled}} exitCode={{.State.ExitCode}} error={{.State.Error}}' \
            "$container_name" >&2 2>/dev/null || true
        # 先停止剩余编译进程，再尽力保存中间产物；下次同架构构建可继续利用 SCons 缓存。
        # 缓存不是发布产物，保存失败仅输出提示，最终仍按原始失败状态退出。
        docker kill "$container_name" >/dev/null 2>&1 || true
        if [ -n "$cache_dir" ]; then
            # 先复制到独立目录，只有完整复制成功才替换正式缓存；中途取消不能污染下次恢复内容。
            cache_snapshot="$cache_dir/.failed-cache-$BUILD_NUMBER-$$"
            if mkdir -p "$cache_snapshot" &&
                docker cp "$container_name:/build/server.build" "$cache_snapshot/" 2>/dev/null &&
                rm -rf -- "$cache_dir/server.build" &&
                mv "$cache_snapshot/server.build" "$cache_dir/server.build"; then
                printf '已保存失败构建的 server.build 缓存。\n' >&2
            else
                printf '本次没有可保存的 server.build 缓存。\n' >&2
            fi
            rm -rf -- "$cache_snapshot" || true
        fi
    fi
    docker rm -f "$container_name" >/dev/null 2>&1 || true
    rm -rf -- "$scratch" || true
    exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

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

# ── dev：源码镜像（无 Nuitka）────────────────────────────────────────────
# 上下文经 tar 组装：排除 Git/凭据/历史产物；team 源码随镜像安装（[all]），
# 供进程内 Python 后端使用（与 team --rust-only 的 dev 交付配套）。
if [ "$BUILD_PROFILE" = "dev" ]; then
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
    # P0-2: 与 release 同源依赖约束——team uv.lock 导出后随上下文交给 pip -c。
    # dev 为尽力而为：宿主 uv 缺失或版本与锁不兼容时只告警，不阻断日常构建
    # （release 仍由编译脚本内的致命校验保证约束必须生效）。
    if ! TEAM="$context/intellect_team" OUT="$context" bash ci/export-team-constraints.sh; then
        printf 'WARNING: dev 依赖约束导出失败（uv 版本与 team 锁不兼容？），本次不施加约束继续构建。\n' >&2
        rm -f "$context/team-constraints.txt"
    fi
    mkdir -p "$context/api"
    printf "__version__ = '%s'\n__team_source_sha__ = '%s'\n" "$webui_sha" "$TEAM_SOURCE_SHA" \
        > "$context/api/_version.py"
    IMAGE_ROOT="$context" EXPECTED_SHA="$webui_sha" sh ci/image-checks-source.sh
    docker build --pull \
        --build-arg "RUNTIME_BASE_IMAGE=$runtime_image" \
        --build-arg "INTELLECT_VERSION=$webui_sha" \
        --build-arg "TEAM_SOURCE_SHA=$TEAM_SOURCE_SHA" \
        --build-arg "PIP_FIND_LINKS=${PIP_FIND_LINKS:-}" \
        --label "org.opencontainers.image.revision=$webui_sha" \
        --label "ai.intellect.team-source-sha=$TEAM_SOURCE_SHA" \
        --label "ai.intellect.build-profile=source" \
        -f "$context/Dockerfile.Jenkins-source" \
        -t "$IMAGE_REF" "$context"
    # F-11：工具层已不在上下文目录里，只在 venv（intellect_team[all] 拉入的 toolkit wheel）。
    # 用镜像内解释器做导入断言，避免「目录断言删掉后工具层真缺」时静默放过
    # （与 team ci/build.sh dev 分支的 venv 导入断言同口径）。
    docker run --rm --entrypoint /apptoo/venv/bin/python "$IMAGE_REF" \
        -c 'import tools, tools.registry, python_tool_server'
    printf '%s\n' "$IMAGE_REPOSITORY" > ci-images.txt
    exit 0
fi

# 编译容器不挂载任何 socket、宿主目录或凭据。现有脚本安装 SYSTEM Python 包，
# 因而沿用镜像默认 root；源码、缓存与产物只通过 tar/docker cp 显式交换。
# 编译容器限 4 CPU/24 GiB，平台需在外层 DinD 配额中为 daemon 和缓存另外留出余量。
# Nuitka 启用低内存模式并固定单个 C 编译任务，避免读取宿主核数后开启过多进程。
cache_dir="$cache_root/$TARGET_ARCH"
mkdir -p "$cache_dir"
docker pull "$builder_image"
test "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$builder_image")" = "linux/$TARGET_ARCH"
# 对齐 team 18f5c4e8：路径白名单只证明命名约定，真正的判据是 Docker 侧能否看到工作区；
# 工作区与 daemon 不同文件系统时 bind mount 会静默空挂，先做一次只读探测。
docker run --rm --mount "type=bind,source=$workspace,target=/probe" "$builder_image" \
    /bin/sh -ec 'test -f /probe/ci/build.sh' || {
    printf 'Docker 侧看不到工作区（bind mount 空挂）：%s\n' "$workspace" >&2
    exit 1
}
# P2-3: runtime 基底预拉 + 架构校验（对称于 builder）——失败前移到编译之前，省 40 分钟。
docker pull "$runtime_image"
runtime_arch="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$runtime_image")"
test "$runtime_arch" = "linux/$TARGET_ARCH" || {
    printf 'runtime 基底架构不符：%s（期望 linux/%s）——摘要回填错误或镜像源串架构。\n' \
        "$runtime_arch" "$TARGET_ARCH" >&2
    exit 1
}
docker run -d --name "$container_name" --cpus=4 --memory=24g --pids-limit=1024 \
    --workdir /build "$builder_image" sleep infinity >/dev/null

# 只复制构建所需的版本库内容，排除 Git、流水线临时目录、口令临时目录、
# 历史生成物与本地杂物（node_modules、日志）。
tar --exclude=.git --exclude=.multi-arch-ci --exclude=.venv --exclude=.env \
    --exclude='.env.*' --exclude=server.build --exclude=server.dist \
    --exclude=server.onefile-build --exclude=server.bin \
    --exclude=node_modules --exclude='*.log' \
    -cf - . | docker exec -i "$container_name" bash -c 'cd /build && tar -xf -'
tar -C "$team_dir" --exclude=.git --exclude=.venv --exclude=.env --exclude='.env.*' \
    -cf - . | docker exec -i "$container_name" bash -c 'mkdir -p /build/team && tar -xf - -C /build/team'

if test -d "$cache_dir/server.build"; then
    docker cp "$cache_dir/server.build" "$container_name:/build/"
fi
docker exec -e NUITKA_JOBS=1 -e NUITKA_LOW_MEMORY=1 -e NUITKA_LTO=no \
    -e SRC=/build -e OUT=/build -e TEAM=/build/team \
    "$container_name" bash "/build/$compile_script"

# docker cp 在本地按 CLI 调用用户创建文件，避免 root 编译产物留在 UID 1000 的 NFS 工作区。
context="$scratch/runtime"
mkdir -p "$context/deploy" "$context/intellect_plugins"
docker cp "$container_name:/build/server.bin" "$context/server.bin"
test -s "$context/server.bin"
docker cp "$container_name:/build/server.build" "$cache_dir/" || {
    printf '警告：编译缓存保存失败，本次仍使用已成功生成的产物。\n' >&2
}
cp -a static "$context/static"
cp deploy/docker_init_binary.bash "$context/deploy/"
cp "Dockerfile.Jenkins-$TARGET_ARCH" "$context/Dockerfile"
if test -d "$team_dir/plugins"; then cp -a "$team_dir/plugins/." "$context/intellect_plugins/"; fi
# F-11：team 仓已无 tools/（迁至 intellect-toolkit），二进制镜像的工具层随
# server.bin 一同打进 Nuitka 产物，不再有单独的 intellect_tools 目录需要拷贝。

# 显式覆盖旧 Dockerfile 的运行基底域名，保留无源码 server.bin/静态资源发布方式。
# P1-1: 双版本戳 + OCI labels——配套审计一条命令（docs/ci-dual-arch.md §5）。
docker build --pull \
    --build-arg "RUNTIME_BASE_IMAGE=$runtime_image" \
    --build-arg "INTELLECT_VERSION=$webui_sha" \
    --build-arg "TEAM_SOURCE_SHA=$TEAM_SOURCE_SHA" \
    --label "ai.intellect.build-profile=binary" \
    --label "ai.intellect.release-tag=$RELEASE_TAG" \
    --label "org.opencontainers.image.revision=$webui_sha" \
    --label "ai.intellect.team-source-sha=$TEAM_SOURCE_SHA" \
    --label "ai.intellect.runtime-base=$runtime_image" \
    -t "$IMAGE_REF" "$context"

# P0-3: 镜像级验收（对齐 team 同链路）——断言在镜像内执行；本地仿真走 IMAGE_ROOT。
docker run --rm --entrypoint /bin/sh -e EXPECTED_SHA="$webui_sha" \
    "$IMAGE_REF" -ec "$(cat ci/image-checks.sh)"

printf '%s\n' "$IMAGE_REPOSITORY" > ci-images.txt
