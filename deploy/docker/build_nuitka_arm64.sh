#!/usr/bin/env bash
# ============================================================================
# build_nuitka_arm64.sh — 在 Jenkins ARM64 agent 的编译镜像内编译 webui server.bin
# ============================================================================
# 运行于 Dockerfile.ci-build-arm64 容器内（GLIBC 2.36，arm64）。
#
# 与 amd64 的 build_nuitka_glibc31.sh 对齐：把 intellect-team[all]（agent 栈）
# 一并编译进 server.bin（--bundle-agent），使 webui 进程内对
# agent/intellect_cli/tools 的 import 可用（/api/skills、/api/plugins 等）。
#
# 2026-08-16: ARM64 由 SLIM 改为 BUNDLE 的依据：
#   在 aarch64 上，agent 栈编译后 ~230MB .text 超出 BL 指令 ±128MB 跳转范围，
#   默认 GNU bfd ld 不为内部调用插 long-branch veneer，报
#   "relocation truncated to fit: R_AARCH64_CALL26"。但 mold 链接器（2.4.1）
#   会自动为超范围内部 BL 插入 veneer（adrp+add+br），已实测验证
#   （R_AARCH64_CALL26 超 400MB 的调用，mold 链接成功，bfd 失败）。
#   因此 ARM64 编译镜像已装 mold 并设置 LDFLAGS="-B/usr/local/libexec/mold"，
#   --bundle-agent 在 ARM64 上得以成立。
#
# 需要 intellect-team 源码：由调用方将 intellect-team 检出挂载到 $TEAM
# （默认 /team），脚本据此安装 intellect-team[all] 并打包 agent 代码。
# ============================================================================
set -euo pipefail

SRC="${SRC:-/src}"
TEAM="${TEAM:-/team}"
OUT="${OUT:-/src}"
PIP_INDEX="${PIP_INDEX:-https://mirrors.aliyun.com/pypi/simple/}"
NUITKA_VERSION="${NUITKA_VERSION:-2.8.10}"
HINDSIGHT_CLIENT_VERSION="${HINDSIGHT_CLIENT_VERSION:-0.6.1}"
NUITKA_JOBS="${NUITKA_JOBS:-$(nproc 2>/dev/null || echo 2)}"
NUITKA_LTO="${NUITKA_LTO:-no}"
# Nuitka 的低内存模式会隐含单个 C 编译任务，优先保证完整 agent bundle 能在配额内编译。
# 如需在其他更大构建环境恢复原策略，可显式设置 NUITKA_LOW_MEMORY=0。
NUITKA_LOW_MEMORY="${NUITKA_LOW_MEMORY:-1}"
nuitka_memory_options=()
if [ "$NUITKA_LOW_MEMORY" = "1" ]; then
    NUITKA_JOBS=1
    nuitka_memory_options+=(--low-memory)
elif [ "$NUITKA_LOW_MEMORY" != "0" ]; then
    echo "ERROR: NUITKA_LOW_MEMORY must be 0 or 1" >&2
    exit 1
fi

cd "$SRC"
export PATH="/usr/local/bin:/usr/bin:/bin"
export PYTHONPATH="$SRC"
# mold 并行链接 + aarch64 long-branch veneer（/usr/local/libexec/mold 由 install_mold.sh 装好）
export LDFLAGS="${LDFLAGS:-} -B/usr/local/libexec/mold"
# bookworm 系统 Python 是 PEP-668 externally managed；允许 pip 安装。
export PIP_BREAK_SYSTEM_PACKAGES=1

echo "== Python: $(python3 --version 2>&1) ($(command -v python3))"
echo "== gcc:    $(gcc --version 2>/dev/null | head -1)"
echo "== glibc:  $(ldd --version | head -1)"
echo "== mold:   $(mold --version 2>/dev/null || echo 'not found')"
echo "== arch:   $(uname -m)"
echo "== team:   $TEAM (exists: $([ -f "$TEAM/pyproject.toml" ] && echo yes || echo no))"

echo "== Installing webui deps + build tools into SYSTEM python (GLIBC 2.36) ..."
pip3 install --no-cache-dir --index-url "$PIP_INDEX" \
    -r "$SRC/requirements.txt" \
    "nuitka==${NUITKA_VERSION}" cython ordered-set pyyaml cryptography \
    "hindsight-client==${HINDSIGHT_CLIENT_VERSION}"

if [ -f "$TEAM/pyproject.toml" ]; then
    echo "== Installing intellect-team[all] (bundled agent stack) ..."
    pip3 install --no-cache-dir --index-url "$PIP_INDEX" \
        "$TEAM[all]"
else
    echo "ERROR: intellect-team not found at $TEAM — required for --bundle-agent" >&2
    exit 1
fi

# 编译前 sanity：agent/intellect_cli 应可导入（bundle 模式）。
python3 -c "import agent; import yaml; import intellect_cli; import api; import gateway" || \
    { echo "WARNING: import sanity check failed (non-fatal, continuing)"; }

# Compile onefile server.bin with agent bundle (mold resolves aarch64 BL range).
rm -f "$OUT/server.bin"
python3 -m nuitka \
    "${nuitka_memory_options[@]}" \
    --onefile \
    --include-data-dir=static=static \
    --include-data-dir=quartz=quartz \
    --include-package-data=agent \
    --include-package=tools \
    "--jobs=${NUITKA_JOBS}" \
    "--lto=${NUITKA_LTO}" \
    --python-flag=-OO \
    --noinclude-setuptools-mode=nofollow \
    --enable-plugin=anti-bloat \
    --assume-yes-for-downloads \
    server.py

if [ ! -f "$OUT/server.bin" ]; then
    echo "ERROR: server.bin not produced in $OUT" >&2
    exit 1
fi
chmod +x "$OUT/server.bin"
echo ""
echo "=== WebUI server.bin ready (ARM64 bundle, GLIBC-2.36, mold+LTO=${NUITKA_LTO}): $(du -h "$OUT/server.bin" | cut -f1) ==="
