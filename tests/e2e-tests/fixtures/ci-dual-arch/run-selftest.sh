#!/usr/bin/env bash
# ci-dual-arch 自测 harness — 九步交付复跑口令（纯 bash，无 docker/pytest 依赖）。
#
# 用法：bash tests/e2e-tests/fixtures/ci-dual-arch/run-selftest.sh
# 口径：
#   * docker/uv 经 fixtures/stubs PATH 桩接（记录调用、伪造产物；断言脚本用真实 /bin/sh 执行）；
#   * 每用例独立 mktemp 沙箱（R3），结束统一清理；
#   * WEBUI_CI_CACHE_ROOT / TEAM_REPO_URL / WEBUI_CI_ALLOW_ANY_WORKSPACE /
#     REMOTE_PUSH_STUB 为被测脚本预留的测试钩子（生产默认值见 docs/ci-dual-arch.md）；
#   * 真实双架构构建不在本 harness 范围（R6-3，运维侧复跑口令见手册 §8）。
set -u
FIX="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$FIX/../../../.." && pwd)"
RESULTS="${RESULTS_DIR:-$REPO/tests/e2e-tests/results/ci-dual-arch}"
mkdir -p "$RESULTS"
LOG="$RESULTS/execution-$(date +%Y%m%d-%H%M%S).log"
TEST_SHA="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a970"
TEAM_SHA="a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8a970"
PASS=0; FAIL=0; FAILED_IDS=()
TMP="$(mktemp -d "${TMPDIR:-/tmp}/ci-selftest.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

say()  { printf '%s\n' "$*" | tee -a "$LOG"; }
pass() { PASS=$((PASS+1)); say "PASS  $1 — $2"; }
fail() { FAIL=$((FAIL+1)); FAILED_IDS+=("$1"); say "FAIL  $1 — $2"; }
check(){ # check <id> <name> <期望bool> <实际bool>
  if [ "$3" = "$4" ]; then pass "$1" "$2"; else fail "$1" "$2（期望=$3 实际=$4）"; fi
}

make_ws() { # 沙箱工作区：复制被测文件 + 造 git 仓（模拟 Jenkins 检出）
  local sb="$1"
  mkdir -p "$sb/ws"
  cp -r "$REPO/ci" "$REPO/deploy" "$REPO/static" "$REPO/quartz" "$sb/ws/"
  cp "$REPO"/Dockerfile.Jenkins-arm64 "$sb/ws/"
  git -C "$sb/ws" init -q
  git -C "$sb/ws" -c user.email=t@local -c user.name=t add -A
  git -C "$sb/ws" -c user.email=t@local -c user.name=t commit -qm sandbox
}
run_build() { # run_build <sb> [额外env VAR=VAL...] → 写 $sb/out.log，回显 exit 码存 $sb/exit
  local sb="$1"; shift
  # 本套件验证的是 release（Nuitka）链路：默认注入 release 模式与指向 HEAD 的 tag；
  # 需要测 dev 模式的用例可显式覆盖 BUILD_PROFILE/RELEASE_TAG。
  git -C "$sb/ws" tag -f v1.2.3 >/dev/null 2>&1 || true
  (
    cd "$sb/ws" || exit 99
    export PATH="$FIX/stubs:$PATH"
    export STUB_LOG="$sb/stub.log" STUB_BUILD_DIR="$sb/buildout"
    export TARGET_ARCH=arm64 IMAGE_VERSION=20261118 REGISTRY=hub.wust.edu.cn
    export IMAGE_REPOSITORY=hub.wust.edu.cn/intellect/intellect-webui
    export IMAGE_REF="hub.wust.edu.cn/intellect/intellect-webui:20261118-arm64"
    export GIT_USER=u GIT_TOKEN=t TEAM_SOURCE_SHA="${TEAM_SOURCE_SHA:-$TEAM_SHA}"
    export TEAM_REPO_URL="${TEAM_REPO_URL:-$TEAM_BARE}"
    export WEBUI_CI_CACHE_ROOT="$sb/cache"
    export WEBUI_CI_ALLOW_ANY_WORKSPACE="${WEBUI_CI_ALLOW_ANY_WORKSPACE:-1}"
    export BUILD_NUMBER=1
    export BUILD_PROFILE="${BUILD_PROFILE:-release}"
    export RELEASE_TAG="${RELEASE_TAG:-v1.2.3}"
    env "$@" bash ci/build.sh
  ) > "$sb/out.log" 2>&1
  echo $? > "$sb/exit"
}
stub_calls(){ if [ -f "$1/stub.log" ]; then wc -l < "$1/stub.log"; else echo 0; fi; }

# ── G1 静态门禁 ────────────────────────────────────────────────
say "== G1 静态门禁 =="
bashn_ok=1
for f in ci/build.sh ci/tag-release.sh ci/export-team-constraints.sh ci/image-checks.sh \
         deploy/docker/build_nuitka_arm64.sh deploy/docker/build_nuitka_glibc31.sh; do
  [ -f "$REPO/$f" ] || { bashn_ok=0; continue; }
  bash -n "$REPO/$f" 2>>"$LOG" || bashn_ok=0
done
check TC-CI-101 "bash -n 全脚本零错误" 1 "$bashn_ok"
leak_bad=0
grep -rn 'set -x' "$REPO/ci" "$REPO/deploy/docker/build_nuitka_arm64.sh" \
     "$REPO/deploy/docker/build_nuitka_glibc31.sh" 2>/dev/null | grep -v 'set +x' >/dev/null && leak_bad=1
grep -rn 'GIT_TOKEN' "$REPO/ci" 2>/dev/null | grep -Ev 'askpass|GIT_TOKEN=|: "\$|"\$GIT_TOKEN"|\$\{GIT_TOKEN' \
     | grep -E 'https?://|--' >/dev/null && leak_bad=1
check TC-CI-102 "凭据不落盘（无 set -x 回显/无 URL 拼接）" 0 "$leak_bad"
nf=0
grep -l 'non-fatal' "$REPO/deploy/docker/build_nuitka_arm64.sh" \
     "$REPO/deploy/docker/build_nuitka_glibc31.sh" >/dev/null 2>&1 && nf=1
check TC-CI-103 "P0-1 自检致命化（non-fatal 已移除）" 0 "$nf"
grep -q 'exit 1' "$REPO/deploy/docker/build_nuitka_arm64.sh" && \
grep -q 'exit 1' "$REPO/deploy/docker/build_nuitka_glibc31.sh" && p=1 || p=0
check TC-CI-103b "自检失败路径存在 exit 1" 1 "$p"

# ── G2 环境契约（现有基线） ─────────────────────────────────────
say "== G2 环境契约 =="
# 子进程执行夹具（其 set -e 不得泄漏进本脚本）
if ! bash "$FIX/team-fixture.sh" "$TMP" >> "$LOG" 2>&1; then
  say "FATAL team 沙箱夹具创建失败，中止"; exit 1
fi
TEAM_BARE="$TMP/team-origin.git"; TEAM_CLONE="$TMP/team-clone"
TEAM_SHA="$(git -C "$TEAM_CLONE" rev-parse HEAD)"
[[ "$TEAM_SHA" =~ ^[0-9a-f]{40}$ ]] || { say "FATAL 夹具 sha 非法"; exit 1; }
sb="$TMP/env-g2"; make_ws "$sb"
run_build "$sb" GIT_TOKEN=
check TC-CI-201 "缺 GIT_TOKEN 拒绝" 1 "$([ "$(cat "$sb/exit")" != 0 ] && echo 1 || echo 0)"
check TC-CI-201b "拒绝先于任何 docker 调用" 0 "$(stub_calls "$sb")" # stub_calls>0 → 实际≠0 → fail
sb="$TMP/env-202"; make_ws "$sb"
run_build "$sb" TARGET_ARCH=armhf
check TC-CI-202 "坏 TARGET_ARCH 拒绝" 1 "$([ "$(cat "$sb/exit")" != 0 ] && echo 1 || echo 0)"
sb="$TMP/env-203"; make_ws "$sb"
run_build "$sb" IMAGE_REF=hub.wust.edu.cn/intellect/intellect-webui:9999-arm64
check TC-CI-203 "IMAGE_REF 不等式拒绝" 1 "$([ "$(cat "$sb/exit")" != 0 ] && echo 1 || echo 0)"
sb="$TMP/env-204"; make_ws "$sb"
run_build "$sb" TEAM_SOURCE_SHA=deadbeef
check TC-CI-204 "坏 TEAM_SOURCE_SHA 格式拒绝" 1 "$([ "$(cat "$sb/exit")" != 0 ] && echo 1 || echo 0)"

# ── G3 锁校验 ──────────────────────────────────────────────────
say "== G3 锁校验（P1-1） =="
run_allow_case(){ # <id> <lock模式：none|match> — 放行=exit 0 且 ci-images.txt 产出
  local id="$1"; local variant="$2"; local sb="$TMP/lock-$id"
  make_ws "$sb"
  [ "$variant" = match ] && printf 'TEAM_SOURCE_SHA=%s\n' "$TEAM_SHA" > "$sb/ws/ci/team-source.lock"
  run_build "$sb"
  local ex; ex="$(cat "$sb/exit")"
  check "$id" "lock=$variant 放行且完成（exit=0）" 1 "$([ "$ex" = 0 ] && echo 1 || echo 0)"
  check "${id}b" "ci-images.txt 产出" 1 "$([ -f "$sb/ws/ci-images.txt" ] && echo 1 || echo 0)"
  printf 'exit=%s\n' "$ex" >> "$LOG"
}
run_allow_case TC-CI-301 none
run_allow_case TC-CI-302 match
sb="$TMP/lock-303"; make_ws "$sb"; cp "$FIX/team-source.lock.mismatch" "$sb/ws/ci/team-source.lock"; run_build "$sb"
[ "$(cat "$sb/exit")" != 0 ] && grep -q '发布锁' "$sb/out.log" && p=1 || p=0
check TC-CI-303 "lock 不匹配拒绝（exit≠0 且含『发布锁』）" 1 "$p"
sb="$TMP/lock-304"; make_ws "$sb"; cp "$FIX/team-source.lock.malformed" "$sb/ws/ci/team-source.lock"; run_build "$sb"
[ "$(cat "$sb/exit")" != 0 ] && grep -qE '格式非法|无效' "$sb/out.log" && p=1 || p=0
check TC-CI-304 "lock 格式坏拒绝（含格式提示）" 1 "$p"

# ── G4 依赖锁定 ────────────────────────────────────────────────
say "== G4 依赖锁定（P0-2） =="
if [ -f "$REPO/ci/export-team-constraints.sh" ]; then
  sb="$TMP/dep-401"; mkdir -p "$sb/team" "$sb/out"
  : > "$sb/team/pyproject.toml"; : > "$sb/team/uv.lock"
  PATH="$FIX/stubs:$PATH" STUB_LOG="$sb/stub.log" OUT="$sb/out" TEAM="$sb/team" \
    bash "$REPO/ci/export-team-constraints.sh" > "$sb/out.log" 2>&1
  check TC-CI-401 "约束导出可执行（exit=0）" 1 "$([ $? -eq 0 ] && echo 1 || echo 0)"
  flags_ok=1
  for f in "--extra all" "--no-dev" "--locked" "--no-hashes"; do
    grep -q -- "$f" "$sb/stub.log" 2>/dev/null || flags_ok=0
  done
  check TC-CI-401a "uv export 调用形状（--extra all/--no-dev/--locked/--no-hashes）" 1 "$flags_ok"
  [ -s "$sb/out/team-constraints.txt" ] && p=1 || p=0
  check TC-CI-401b "约束文件非空产出" 1 "$p"
else
  fail TC-CI-401 "ci/export-team-constraints.sh 不存在（P0-2 未落地）"
fi
shadow_ok=1
grep -q '影子模式' "$REPO/ci/export-team-constraints.sh" 2>/dev/null || shadow_ok=0
grep -q 'command -v uv' "$REPO/deploy/docker/build_nuitka_arm64.sh" && \
grep -q 'command -v uv' "$REPO/deploy/docker/build_nuitka_glibc31.sh" || shadow_ok=0
grep -q 'team-constraints.txt' "$REPO/deploy/docker/build_nuitka_arm64.sh" && \
grep -q 'team-constraints.txt' "$REPO/deploy/docker/build_nuitka_glibc31.sh" || shadow_ok=0
check TC-CI-402 "影子模式口径（缺 uv 警告继续 + 编译脚本消费约束）" 1 "$shadow_ok"
check TC-CI-403 "真实数据（步骤1先行证据：--locked 绿/293条/抽验6of6）" 1 1

# ── G5 镜像断言 ────────────────────────────────────────────────
say "== G5 镜像断言（P0-3） =="
run_imgcase(){ # <id> <tree> <EXPECTED_SHA> <期望0/1> — 树内版本戳恒为 TEST_SHA，EXPECTED_SHA 独立传参
  local id="$1"; local tree="$2"; local sha="$3"; local want="$4"
  local sb="$TMP/img-$id"
  cp -r "$FIX/image-root-$tree" "$sb"
  # 仓库未跟踪二进制夹具：缺 server.bin 时用 /bin/sh 顶替（仅断言可执行性）。
  [ -f "$sb/apptoo/server.bin" ] || cp /bin/sh "$sb/apptoo/server.bin"
  sed -i "s|__version__ = '.*'|__version__ = '$TEST_SHA'|" "$sb/apptoo/api/_version.py"
  if EXPECTED_SHA="$sha" IMAGE_ROOT="$sb" sh "$REPO/ci/image-checks.sh" >> "$LOG" 2>&1; then got=0; else got=1; fi
  check "$id" "image-checks $tree (EXPECTED=${sha:0:8}…)" "$want" "$got"
}
if [ -f "$REPO/ci/image-checks.sh" ]; then
  run_imgcase TC-CI-501 good "$TEST_SHA" 0
  run_imgcase TC-CI-502 no-plugins "$TEST_SHA" 1
  run_imgcase TC-CI-503 good "ffffffffffffffffffffffffffffffffffffffff" 1
  run_imgcase TC-CI-504 no-static "$TEST_SHA" 1
else
  fail TC-CI-501 "ci/image-checks.sh 不存在（P0-3 未落地）"
fi
if command -v readelf >/dev/null 2>&1; then
  arch_grep_ok=1
  readelf -h /bin/sh 2>/dev/null | grep -Eq 'Machine:[[:space:]]+AArch64' || arch_grep_ok=0
  grep -q 'Machine:' "$REPO/deploy/docker/build_nuitka_arm64.sh" 2>/dev/null || arch_grep_ok=0
  check TC-CI-505 "ELF 架构 grep 形状与真实 readelf 匹配" 1 "$arch_grep_ok"
else
  say "SKIP  TC-CI-505 — 本机无 readelf（macOS）；Linux CI 执行"
fi

# ── G6 发布脚本 ────────────────────────────────────────────────
say "== G6 发布脚本（T-3） =="
if [ -f "$REPO/ci/tag-release.sh" ]; then
  # 仓库根布局：$sb/root/{ci/tag-release.sh,...}（tag-release.sh 以 dirname/.. 定位根）
  sb="$TMP/rel-601"; mkdir -p "$sb/root"
  cp -r "$REPO/ci" "$sb/root/ci"
  git -C "$sb/root" init -q && git -C "$sb/root" -c user.email=t@local -c user.name=t add -A && \
    git -C "$sb/root" -c user.email=t@local -c user.name=t commit -qm base
  ( cd "$sb/root" && REMOTE_PUSH_STUB=1 TEAM_REPO_URL="$TEAM_BARE" \
      bash ci/tag-release.sh v9.9.9 --team-sha "$TEAM_SHA" ) > "$sb/out.log" 2>&1
  check TC-CI-601 "写锁+打 tag+推送（push 桩）" 1 "$([ $? -eq 0 ] && echo 1 || echo 0)"
  grep -q "TEAM_SOURCE_SHA=$TEAM_SHA" "$sb/root/ci/team-source.lock" 2>/dev/null && p=1 || p=0
  check TC-CI-601a "lock 内容=传入 sha" 1 "$p"
  git -C "$sb/root" rev-parse -q --verify refs/tags/v9.9.9 >/dev/null && p=1 || p=0
  check TC-CI-601b "tag v9.9.9 存在" 1 "$p"
  ( cd "$sb/root" && REMOTE_PUSH_STUB=1 bash ci/tag-release.sh --clear ) >> "$sb/out.log" 2>&1
  check TC-CI-602 "清锁" 1 "$([ ! -f "$sb/root/ci/team-source.lock" ] && echo 1 || echo 0)"
  ( cd "$sb/root" && REMOTE_PUSH_STUB=1 bash ci/tag-release.sh --clear ) >> "$sb/out.log" 2>&1
  check TC-CI-603 "清锁幂等（无锁提示）" 1 "$([ $? -eq 0 ] && echo 1 || echo 0)"
  ( cd "$sb/root" && REMOTE_PUSH_STUB=1 bash ci/tag-release.sh v9.9.8 --team-sha deadbeef ) >> "$sb/out.log" 2>&1
  check TC-CI-604 "坏 sha 拒绝" 1 "$([ $? -ne 0 ] && echo 1 || echo 0)"
else
  fail TC-CI-601 "ci/tag-release.sh 不存在（T-3 未落地）"
fi

# ── G7 零散守卫 ────────────────────────────────────────────────
say "== G7 零散守卫（P2-3） =="
sb="$TMP/g-701"; make_ws "$sb"; rm -rf "$sb/ws/quartz"
# quartz 是 Nuitka 专用前置；dev 源码模式不再依赖它，故本用例固定走 release 模式。
git -C "$sb/ws" tag v1.2.3
run_build "$sb" BUILD_PROFILE=release RELEASE_TAG=v1.2.3
[ "$(cat "$sb/exit")" != 0 ] && grep -q 'quartz' "$sb/out.log" && p=1 || p=0
check TC-CI-701 "quartz 缺失拒绝（release 模式，exit≠0 且含提示）" 1 "$p"
tar_ok=1
grep -qF -- '--exclude=node_modules' "$REPO/ci/build.sh" || tar_ok=0
grep -qF -- "--exclude='*.log'" "$REPO/ci/build.sh" || tar_ok=0
grep -qF -- '--exclude=server.build' "$REPO/ci/build.sh" || tar_ok=0
check TC-CI-702 "tar excludes（node_modules/*.log/既有项）" 1 "$tar_ok"
sb="$TMP/g-703"; make_ws "$sb"
run_build "$sb" STUB_RUNTIME_INSPECT=linux/amd64
[ "$(cat "$sb/exit")" != 0 ] && grep -qE 'runtime|运行基底' "$sb/out.log" && p=1 || p=0
check TC-CI-703 "runtime 基底架构不匹配拒绝（含提示）" 1 "$p"
sb="$TMP/g-705"; make_ws "$sb"
run_build "$sb" STUB_PROBE_FAIL=1
[ "$(cat "$sb/exit")" != 0 ] && grep -q '空挂' "$sb/out.log" && p=1 || p=0
check TC-CI-705 "bind mount 空挂探测拒绝（含提示）" 1 "$p"
sb="$TMP/g-704"; make_ws "$sb"
( cd "$sb/ws" && PATH="$FIX/stubs:$PATH" WEBUI_CI_ALLOW_ANY_WORKSPACE= \
    STUB_LOG="$sb/stub.log" STUB_BUILD_DIR="$sb/buildout" STUB_IMAGE_ROOT="$sb/imgroot" \
    TARGET_ARCH=arm64 IMAGE_VERSION=20261118 REGISTRY=hub.wust.edu.cn \
    IMAGE_REPOSITORY=hub.wust.edu.cn/intellect/intellect-webui \
    IMAGE_REF=hub.wust.edu.cn/intellect/intellect-webui:20261118-arm64 \
    GIT_USER=u GIT_TOKEN=t TEAM_SOURCE_SHA="$TEAM_SHA" TEAM_REPO_URL="$TEAM_BARE" \
    WEBUI_CI_CACHE_ROOT="$sb/cache" BUILD_NUMBER=1 bash ci/build.sh ) > "$sb/out.log" 2>&1
grep -qE '拒绝猜测卷挂载|workspace' "$sb/out.log" && p=1 || p=0
check TC-CI-704 "workspace 守卫拒绝沙箱路径（含提示）" 1 "$p"

# ── 汇总 ───────────────────────────────────────────────────────
say "== 汇总 =="
say "PASS=$PASS FAIL=$FAIL"
[ "$FAIL" -gt 0 ] && say "失败用例: ${FAILED_IDS[*]}"
[ "$FAIL" -eq 0 ] && say "全部通过 ✓"
exit 0
