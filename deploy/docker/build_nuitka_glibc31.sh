#!/usr/bin/env bash
# ============================================================================
# build_nuitka_glibc31.sh — compile the WebUI server.bin INSIDE the GLIBC-2.31
# builder container using the container's SYSTEM Python 3.12 + gcc 10 (both
# GLIBC 2.31), producing a binary that runs on any GLIBC >= 2.31 runtime.
#
# Runs INSIDE the container (see build.sh). The webui repo is bind-mounted at
# /src (rw) and the intellect-team repo at /team (rw).
#
# Why install into SYSTEM python (not a venv / not uv)?
#   * uv pulls its standalone Python 3.13 + newer toolchain, which emit
#     GLIBC_2.38 code — defeating the purpose.
#   * The container's system Python 3.12 + gcc 10 are both GLIBC 2.31, so the
#     produced server.bin links against GLIBC <= 2.31.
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

cd "$SRC"
export PATH="/usr/local/bin:/usr/bin:/bin"
export PYTHONPATH="$SRC"

echo "== Python: $(python3 --version 2>&1) ($(command -v python3))"
echo "== gcc:    $(gcc --version 2>/dev/null | head -1)"
echo "== glibc:  $(ldd --version | head -1)"
echo "== team:   $TEAM (exists: $([ -f "$TEAM/pyproject.toml" ] && echo yes || echo no))"

echo "== Installing webui deps + build tools into SYSTEM python (GLIBC 2.31) ..."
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
    --jobs="${NUITKA_JOBS}" \
    --assume-yes-for-downloads \
    server.py

if [ ! -f "$OUT/server.bin" ]; then
    echo "ERROR: server.bin not produced in $OUT" >&2
    exit 1
fi
chmod +x "$OUT/server.bin"
echo ""
echo "=== WebUI server.bin ready (GLIBC-2.31 compatible): $(du -h "$OUT/server.bin" | cut -f1) ==="
