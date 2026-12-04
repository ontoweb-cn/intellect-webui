#!/usr/bin/env bash
# ci-source-mode 自测 harness — 九步交付复跑口令（纯 bash，无真实 docker/pytest 依赖）。
#
# 用法：bash tests/e2e-tests/fixtures/ci-source-mode/run-selftest.sh
# 口径：
#   * docker/uv 复用 ../ci-dual-arch/stubs（记录调用、伪造产物；断言脚本用真实 /bin/sh）；
#   * 每用例独立 mktemp 沙箱（R3），结束统一清理；
#   * 真实双架构构建与 Jenkins 触发不在本 harness 范围（见 reports 的 R6 注记）。
set -u
FIX="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DUAL="$FIX/../ci-dual-arch"
REPO="$(cd "$FIX/../../../.." && pwd)"
RESULTS="${RESULTS_DIR:-$REPO/tests/e2e-tests/results/ci-source-mode}"
mkdir -p "$RESULTS"
LOG="$RESULTS/execution-$(date +%Y%m%d-%H%M%S).log"
TEST_SHA="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a970"
TEAM_SHA="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a970"
PASS=0; FAIL=0; FAILED_IDS=()
TMP="$(mktemp -d "${TMPDIR:-/tmp}/ci-src-selftest.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

say()  { printf '%s\n' "$*" | tee -a "$LOG"; }
pass() { PASS=$((PASS+1)); say "PASS  $1 — $2"; }
fail() { FAIL=$((FAIL+1)); FAILED_IDS+=("$1"); say "FAIL  $1 — $2"; }
check(){ if [ "$3" = "$4" ]; then pass "$1" "$2"; else fail "$1" "$2（期望=$3 实际=$4）"; fi; }

make_ws() { # 沙箱工作区：复制被测文件 + 造 git 仓（模拟 Jenkins 检出）
  local sb="$1"
  mkdir -p "$sb/ws"
  cp -r "$REPO/ci" "$REPO/deploy" "$REPO/static" "$REPO/quartz" "$sb/ws/"
  cp "$REPO/server.py" "$REPO/docker_init.bash" "$REPO/requirements.txt" "$sb/ws/" 2>/dev/null || true
  cp -r "$REPO/api" "$sb/ws/" 2>/dev/null || true
  cp "$REPO"/Dockerfile.Jenkins-arm64 "$REPO"/Dockerfile.Jenkins-source "$sb/ws/" 2>/dev/null || true
  git -C "$sb/ws" init -q
  git -C "$sb/ws" -c user.email=t@local -c user.name=t add -A
  git -C "$sb/ws" -c user.email=t@local -c user.name=t commit -qm sandbox
}

run_build() { # run_build <sb> [额外env VAR=VAL...]
  local sb="$1"; shift
  (
    cd "$sb/ws" || exit 99
    export PATH="$DUAL/stubs:$PATH"
    export STUB_LOG="$sb/stub.log" STUB_BUILD_DIR="$sb/buildout"
    export TARGET_ARCH=arm64 IMAGE_VERSION=20261118 REGISTRY=hub.wust.edu.cn
    export IMAGE_REPOSITORY=hub.wust.edu.cn/intellect/intellect-webui
    export IMAGE_REF="hub.wust.edu.cn/intellect/intellect-webui:20261118-arm64"
    export GIT_USER=u GIT_TOKEN=t TEAM_SOURCE_SHA="$TEAM_SHA"
    export TEAM_REPO_URL="$TEAM_BARE"
    export WEBUI_CI_CACHE_ROOT="$sb/cache"
    export WEBUI_CI_ALLOW_ANY_WORKSPACE=1
    # F-12：工具层 wheel 由外部供给；沙箱用占位 wheel（docker 为桩，不做真实安装）。
    export TOOLKIT_WHEELHOUSE="$sb/wheelhouse"
    mkdir -p "$TOOLKIT_WHEELHOUSE"
    : > "$TOOLKIT_WHEELHOUSE/intellect_toolkit-0.0.0-py3-none-any.whl"
    export BUILD_NUMBER=1
    env "$@" bash ci/build.sh
  ) > "$sb/out.log" 2>&1
  echo $? > "$sb/exit"
}
stub_has(){ [ -f "$1/stub.log" ] && grep -q -- "$2" "$1/stub.log"; }
ex_ok(){ [ "$(cat "$1/exit")" = 0 ]; }

# ── 夹具：team 裸仓 ────────────────────────────────────────────
if ! bash "$DUAL/team-fixture.sh" "$TMP" >> "$LOG" 2>&1; then
  say "FATAL team 沙箱夹具创建失败，中止"; exit 1
fi
TEAM_BARE="$TMP/team-origin.git"; TEAM_CLONE="$TMP/team-clone"
TEAM_SHA="$(git -C "$TEAM_CLONE" rev-parse HEAD)"

# ── G1 静态门禁 ────────────────────────────────────────────────
say "== G1 静态门禁 =="
ok=1
for f in ci/build.sh ci/image-checks.sh ci/image-checks-source.sh; do
  [ -f "$REPO/$f" ] || { ok=0; continue; }
  bash -n "$REPO/$f" 2>>"$LOG" || ok=0
done
check TC-SRC-101 "bash -n 零错误" 1 "$ok"
[ -f "$REPO/Dockerfile.Jenkins-source" ] && grep -q 'docker_init.bash' "$REPO/Dockerfile.Jenkins-source" && p=1 || p=0
check TC-SRC-102 "源码 Dockerfile 存在且用源码入口" 1 "$p"
leak=0
grep -rn 'set -x' "$REPO/ci" 2>/dev/null | grep -v 'set +x' >/dev/null && leak=1
check TC-SRC-103 "凭据不落盘（无 set -x）" 0 "$leak"

# ── G2 模式判定 ────────────────────────────────────────────────
say "== G2 模式判定 =="
sb="$TMP/m-201"; make_ws "$sb"; run_build "$sb"
check TC-SRC-201 "默认模式放行" 1 "$(ex_ok "$sb" && echo 1 || echo 0)"
check TC-SRC-201a "默认即 dev（无 ci-build 拉取）" 0 "$(stub_has "$sb" 'pull .*ci-build' && echo 1 || echo 0)"

sb="$TMP/m-203"; make_ws "$sb"; run_build "$sb" BUILD_PROFILE=staging
[ "$(cat "$sb/exit")" != 0 ] && grep -q 'BUILD_PROFILE' "$sb/out.log" && p=1 || p=0
check TC-SRC-203 "非法模式拒绝且提示" 1 "$p"

sb="$TMP/m-204"; make_ws "$sb"; run_build "$sb" BUILD_PROFILE=release
[ "$(cat "$sb/exit")" != 0 ] && grep -q 'RELEASE_TAG' "$sb/out.log" && p=1 || p=0
check TC-SRC-204 "release 缺 tag 拒绝" 1 "$p"

sb="$TMP/m-205"; make_ws "$sb"; run_build "$sb" BUILD_PROFILE=release RELEASE_TAG=0.7.2
check TC-SRC-205 "tag 格式坏拒绝" 1 "$([ "$(cat "$sb/exit")" != 0 ] && echo 1 || echo 0)"

sb="$TMP/m-206"; make_ws "$sb"; run_build "$sb" BUILD_PROFILE=release RELEASE_TAG=v9.9.9
[ "$(cat "$sb/exit")" != 0 ] && grep -q '未指向' "$sb/out.log" && p=1 || p=0
check TC-SRC-206 "tag 不指向 HEAD 拒绝" 1 "$p"

# ── G3 dev 源码路径 ────────────────────────────────────────────
say "== G3 dev 源码路径 =="
sb="$TMP/d-301"; make_ws "$sb"; run_build "$sb" BUILD_PROFILE=dev
check TC-SRC-301 "不拉编译器镜像" 0 "$(stub_has "$sb" 'pull .*ci-build' && echo 1 || echo 0)"
check TC-SRC-302 "不执行 Nuitka" 0 "$(stub_has "$sb" 'build_nuitka' && echo 1 || echo 0)"
check TC-SRC-303 "使用源码 Dockerfile" 1 "$(stub_has "$sb" 'build .*Dockerfile.Jenkins-source' && echo 1 || echo 0)"
check TC-SRC-304 "ci-images.txt 内容=仓库名" 1 "$([ "$(cat "$sb/ws/ci-images.txt" 2>/dev/null)" = "hub.wust.edu.cn/intellect/intellect-webui" ] && echo 1 || echo 0)"
check TC-SRC-305 "源码模式 label" 1 "$(stub_has "$sb" 'ai.intellect.build-profile=source' && echo 1 || echo 0)"

# ── G4 release 回归 ────────────────────────────────────────────
say "== G4 release 回归 =="
sb="$TMP/r-401"; make_ws "$sb"
git -C "$sb/ws" tag v1.2.3
run_build "$sb" BUILD_PROFILE=release RELEASE_TAG=v1.2.3
check TC-SRC-401 "release 正常放行" 1 "$(ex_ok "$sb" && echo 1 || echo 0)"
check TC-SRC-401a "release 拉编译器镜像" 1 "$(stub_has "$sb" 'pull .*ci-build' && echo 1 || echo 0)"
check TC-SRC-401b "release 执行 Nuitka" 1 "$(stub_has "$sb" 'build_nuitka' && echo 1 || echo 0)"
check TC-SRC-401c "release 不使用源码 Dockerfile" 0 "$(stub_has "$sb" 'Dockerfile.Jenkins-source' && echo 1 || echo 0)"
check TC-SRC-402 "release 保留缓存语义" 1 "$(stub_has "$sb" 'server.build' && echo 1 || echo 0)"
check TC-SRC-403 "二进制模式 label" 1 "$(stub_has "$sb" 'ai.intellect.build-profile=binary' && echo 1 || echo 0)"

# ── G5 镜像断言 ────────────────────────────────────────────────
say "== G5 源码镜像断言 =="
run_img(){ # <id> <tree> <期望退出码0=通过>
  local id="$1" tree="$2" want="$3" sb="$TMP/img-$1"
  cp -r "$FIX/image-root-$tree" "$sb"
  if IMAGE_ROOT="$sb" EXPECTED_SHA="$TEST_SHA" sh "$REPO/ci/image-checks-source.sh" >> "$LOG" 2>&1; then got=0; else got=1; fi
  check "$id" "image-checks-source $tree" "$want" "$got"
}
if [ -f "$REPO/ci/image-checks-source.sh" ]; then
  run_img TC-SRC-501 good 0
  run_img TC-SRC-502 no-api 1
  run_img TC-SRC-503 no-static 1
  run_img TC-SRC-504 has-bin 1
  # F-11：tools/ 已迁出 team 主仓，good 夹具已不含 tools 目录，上面 TC-SRC-501 即覆盖
  # 「无 tools 仍通过」；plugins 仍是硬要求，空则必须失败。
  run_img TC-SRC-505 no-plugins 1
else
  fail TC-SRC-501 "ci/image-checks-source.sh 不存在"
fi

# ── G6 任务入口 ────────────────────────────────────────────────
say "== G6 任务入口 =="
grep -q "BUILD_PROFILE=dev" "$REPO/Jenkinsfile" && p=1 || p=0
check TC-SRC-601 "main 任务显式 dev" 1 "$p"
grep -q '回滚' "$REPO/docs/ci-build-modes-manual.md" 2>/dev/null && p=1 || p=0
check TC-SRC-602 "手册含回滚口径" 1 "$p"

# ── 汇总 ───────────────────────────────────────────────────────
say "== 汇总 =="
say "PASS=$PASS FAIL=$FAIL"
[ "$FAIL" -gt 0 ] && say "失败用例: ${FAILED_IDS[*]}"
[ "$FAIL" -eq 0 ] && say "全部通过 ✓"
exit 0
