#!/usr/bin/env bash
# ============================================================================
# build_nuitka_glibc31.sh — compile the WebUI server.bin INSIDE the GLIBC-2.36
# builder container using the container's SYSTEM Python 3.12 + gcc 12 (both
# GLIBC 2.36), producing a binary that runs on the node:22-bookworm-slim
# runtime (GLIBC 2.36, fully matched).
#
# Runs INSIDE the container (see build.sh). The webui repo is bind-mounted at
# /src (rw) and the intellect-team repo at /team (rw).
#
# Why install into SYSTEM python (not a venv / not uv)?
#   * uv pulls its standalone Python 3.13 + newer toolchain, which emit
#     GLIBC_2.38 code — defeating the purpose.
#   * The container's system Python 3.12 + gcc 12 are both GLIBC 2.36, so the
#     produced server.bin links against GLIBC 2.36, matching the
#     node:22-bookworm-slim runtime exactly.
#
# 2026-08-15: 编译容器从 python:3.12-slim-bullseye (GCC 10 / GLIBC 2.31) 升级到
# python:3.12-slim-bookworm (GCC 12.2 / GLIBC 2.36) + mold 2.4.1。原因：
#   1. mold 2.4.1 与 GCC 10 的 LTO plugin 不兼容，与 GCC 12+ 兼容（已验证）。
#   2. WebUI 运行镜像为 node:22-bookworm-slim (GLIBC 2.36)，编译 GLIBC 与运行
#      GLIBC 完全一致，无需再向下兼容旧 GLIBC。
#
# This mirrors the host-side `./build.sh --onefile --bundle-agent` invocation
# (see build.sh) so the produced binary is functionally identical, just built
# with a portable GLIBC floor.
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

cd "$SRC"
export PATH="/usr/local/bin:/usr/bin:/bin"
export PYTHONPATH="$SRC"
# mold 并行链接（需 /usr/local/libexec/mold 已由 install_mold.sh 装好）
export LDFLAGS="${LDFLAGS:-} -B/usr/local/libexec/mold"
# bookworm 系统 Python 是 PEP-668 externally managed；允许 pip 安装。
export PIP_BREAK_SYSTEM_PACKAGES=1

echo "== Python: $(python3 --version 2>&1) ($(command -v python3))"
echo "== gcc:    $(gcc --version 2>/dev/null | head -1)"
echo "== glibc:  $(ldd --version | head -1)"
echo "== mold:   $(mold --version 2>/dev/null || echo 'not found')"
echo "== team:   $TEAM (exists: $([ -f "$TEAM/pyproject.toml" ] && echo yes || echo no))"

echo "== Installing webui deps + build tools into SYSTEM python (GLIBC 2.36) ..."
pip3 install --no-cache-dir --index-url "$PIP_INDEX" \
    -r "$SRC/requirements.txt" \
    "nuitka==${NUITKA_VERSION}" cython ordered-set pyyaml cryptography \
    "hindsight-client==${HINDSIGHT_CLIENT_VERSION}"

echo "== Installing intellect-team[all] (bundled agent stack) ..."
pip3 install --no-cache-dir --index-url "$PIP_INDEX" \
    "$TEAM[all]"

# Sanity import check before the long compile (must find agent/intellect_cli).
python3 -c "import agent; import yaml; import intellect_cli; import api; import gateway" || \
    { echo "WARNING: import sanity check failed (non-fatal, continuing)"; }

# Compile onefile server.bin with agent bundle (rm stale host-built binary first).
rm -f "$OUT/server.bin"
python3 -m nuitka \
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
echo "=== WebUI server.bin ready (GLIBC-2.36 compatible, mold+LTO=${NUITKA_LTO}): $(du -h "$OUT/server.bin" | cut -f1) ==="
