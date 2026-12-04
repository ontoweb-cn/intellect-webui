#!/bin/sh
# P0-3 镜像级验收断言（POSIX sh，无 bash 依赖——镜像内只有 busybox/dash 级 sh 也适用）。
#
# ci/build.sh 调用方式：
#   docker run --rm --entrypoint /bin/sh -e EXPECTED_SHA=<webui sha> <镜像> -ec "$(cat ci/image-checks.sh)"
# 本地仿真：IMAGE_ROOT=<伪根目录>（容器内不设 = 根路径 /）。
set -e
: "${EXPECTED_SHA:?EXPECTED_SHA required}"
R="${IMAGE_ROOT:-}"

[ -x "${R}/apptoo/server.bin" ] || { echo "ERROR: server.bin 缺失或不可执行" >&2; exit 1; }
[ -f "${R}/apptoo/api/_version.py" ] || { echo "ERROR: 版本戳 _version.py 缺失" >&2; exit 1; }
grep -q "$EXPECTED_SHA" "${R}/apptoo/api/_version.py" || {
    echo "ERROR: 版本戳与构建提交不一致（EXPECTED_SHA=$EXPECTED_SHA）" >&2; exit 1;
}
[ -n "$(ls -A "${R}/apptoo/static/" 2>/dev/null)" ] || { echo "ERROR: static/ 为空" >&2; exit 1; }
# team 资源只剩 plugins 走目录预置：工具层（tools/、python_tool_server/）自
# team 8dab7f70 起已迁出主仓，由 toolkit wheel 装进镜像 venv，不再有同名目录
# （对齐 team 33cd2644 的 F-10）。这里只断言 plugins，工具层由构建脚本做导入断言。
[ "$(ls -A "${R}/opt/intellect/plugins" 2>/dev/null | wc -l)" -gt 0 ] || {
    echo "ERROR: intellect_plugins 为空（team plugins 预置失败？）" >&2; exit 1;
}
echo "镜像断言通过：server.bin / 版本戳 / static / plugins"
