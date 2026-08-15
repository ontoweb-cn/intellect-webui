#!/usr/bin/env bash
# ============================================================================
# build_nuitka_arm64.sh — 在 Jenkins ARM64 agent 的编译镜像内编译 webui server.bin
# ============================================================================
# 运行于 Dockerfile.nuitka-builder-arm64 容器内（GLIBC 2.36，arm64）。
#
# 与 amd64 的 build_nuitka_glibc31.sh 的关键差异：
#   * ARM64 上 Nuitka --bundle-agent 不支持（aarch64 BL ±128MB 限制，agent 栈
#     编译后 ~230MB .text 报 R_AARCH64_CALL26），因此这里只编译 SLIM server.bin
#     （webui 核心，不含 agent）。
#   * 不安装 intellect-team[all]（不把 agent 栈打进二进制）。webui 运行时通过
#     stdio 调用共享目录 /opt/data/intellect-agent/bin/intellect-agent 二进制
#     （team 编译产物）实现完整 agent 功能 —— 双容器无源码架构。
#   * server.py 内对 agent/intellect_cli 的 import 均为函数内延迟 import，
#     Nuitka 编译时不强制解析，运行时 graceful 降级。
# ============================================================================
set -euo pipefail

SRC="${SRC:-/src}"
OUT="${OUT:-/src}"
PIP_INDEX="${PIP_INDEX:-https://mirrors.aliyun.com/pypi/simple/}"
NUITKA_VERSION="${NUITKA_VERSION:-2.8.10}"
HINDSIGHT_CLIENT_VERSION="${HINDSIGHT_CLIENT_VERSION:-0.6.1}"
NUITKA_JOBS="${NUITKA_JOBS:-$(nproc 2>/dev/null || echo 2)}"
NUITKA_LTO="${NUITKA_LTO:-no}"

cd "$SRC"
export PATH="/usr/local/bin:/usr/bin:/bin"
export PYTHONPATH="$SRC"
# mold 并行链接（/usr/local/libexec/mold 由 install_mold.sh 装好，aarch64 自适应）
export LDFLAGS="${LDFLAGS:-} -B/usr/local/libexec/mold"
# bookworm 系统 Python 是 PEP-668 externally managed；允许 pip 安装。
export PIP_BREAK_SYSTEM_PACKAGES=1

echo "== Python: $(python3 --version 2>&1) ($(command -v python3))"
echo "== gcc:    $(gcc --version 2>/dev/null | head -1)"
echo "== glibc:  $(ldd --version | head -1)"
echo "== mold:   $(mold --version 2>/dev/null || echo 'not found')"
echo "== arch:   $(uname -m)"

echo "== Installing webui deps + build tools into SYSTEM python (GLIBC 2.36) ..."
pip3 install --no-cache-dir --index-url "$PIP_INDEX" \
    -r "$SRC/requirements.txt" \
    "nuitka==${NUITKA_VERSION}" cython ordered-set pyyaml cryptography \
    "hindsight-client==${HINDSIGHT_CLIENT_VERSION}"

# 编译前 sanity：webui 自身模块应可导入；agent/intellect_cli 不强制（slim）。
python3 -c "import api; import yaml" || \
    { echo "WARNING: import sanity check failed (non-fatal, continuing)"; }

# Compile onefile slim server.bin（不带 agent bundle）
rm -f "$OUT/server.bin"
python3 -m nuitka \
    --onefile \
    --include-data-dir=static=static \
    --include-data-dir=quartz=quartz \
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
echo "=== WebUI slim server.bin ready (ARM64, GLIBC-2.36, mold+LTO=${NUITKA_LTO}): $(du -h "$OUT/server.bin" | cut -f1) ==="
