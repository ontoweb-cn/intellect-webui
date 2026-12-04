#!/bin/sh
# 源码镜像（dev 模式）断言——POSIX sh。
#
# 用法（ci/build.sh / harness）：
#   IMAGE_ROOT=<上下文或镜像根> EXPECTED_SHA=<webui sha> sh ci/image-checks-source.sh
#
# 与 ci/image-checks.sh（二进制镜像）互斥：源码镜像必须没有 server.bin。
set -e
: "${EXPECTED_SHA:?EXPECTED_SHA required}"
R="${IMAGE_ROOT:-}"

[ -f "${R}/server.py" ] || { echo "ERROR: server.py 缺失" >&2; exit 1; }
[ -f "${R}/docker_init.bash" ] || { echo "ERROR: docker_init.bash 缺失（源码入口）" >&2; exit 1; }
[ -n "$(ls -A "${R}/api/" 2>/dev/null)" ] || { echo "ERROR: api/ 为空" >&2; exit 1; }
[ -f "${R}/api/_version.py" ] || { echo "ERROR: 版本戳 api/_version.py 缺失" >&2; exit 1; }
grep -q "$EXPECTED_SHA" "${R}/api/_version.py" || {
    echo "ERROR: 版本戳与构建提交不一致（EXPECTED_SHA=$EXPECTED_SHA）" >&2; exit 1;
}
[ -n "$(ls -A "${R}/static/" 2>/dev/null)" ] || { echo "ERROR: static/ 为空" >&2; exit 1; }

# team 资源：上下文只带 plugins（同路径 /opt/intellect/plugins）。
# 工具层（tools/、python_tool_server/）自 team 8dab7f70 起已迁出主仓，由
# intellect_team[all] 依赖的 toolkit wheel 装进 /apptoo/venv，不再有源码目录，
# 因此这里不断言 tools（对齐 team 33cd2644 的 F-10；导入断言在 build.sh 做）。
[ "$(ls -A "${R}/opt/intellect/plugins" 2>/dev/null | wc -l)" -gt 0 ] || {
    echo "ERROR: opt/intellect/plugins 为空（team plugins 预置失败？）" >&2; exit 1;
}

# 源码模式不得携带 Nuitka 产物，也不得夹带版本库/本地凭据文件（任意层级）。
[ ! -e "${R}/server.bin" ] || { echo "ERROR: 源码镜像不应包含 server.bin" >&2; exit 1; }
[ ! -e "${R}/.git" ] || { echo "ERROR: 源码上下文不应包含 .git" >&2; exit 1; }
if find "${R:-/}" \( -name '.env' -o -name '.env.*' \) -print -quit 2>/dev/null | grep -q .; then
    echo "ERROR: 源码上下文不应包含 .env/.env.*（任意层级）" >&2
    exit 1
fi

echo "源码镜像断言通过：server.py / api / static / plugins（无 server.bin）"
