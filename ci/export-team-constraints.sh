#!/usr/bin/env bash
# P0-2: 把 intellect-team 的 uv.lock 导出为 pip 约束文件（版本级锁定）。
#
# 环境契约与编译脚本一致：TEAM（team 检出根）、OUT（产物目录）。
# uv 不在 PATH 时输出影子模式警告并以 0 退出（不产出约束文件）——
# 编译脚本据此跳过 -c 施加，行为与基底轮换前的历史版本一致。
# 命令旗标口径（详见 docs/ci-dual-arch.md §6）：
#   --extra all   精确对应 pip 安装的 TEAM[all]（勿用 --all-extras，会拖入 termux-all）
#   --locked      lock 与 pyproject 不同步时报错（陈旧锁静默导出比失败更危险）
#   --no-hashes   只锁版本；哈希级供应链校验为方案 D-3 后置项
set -euo pipefail

if ! command -v uv >/dev/null 2>&1; then
    echo "WARNING: P0-2 影子模式：uv 不在 PATH，跳过约束导出（本次构建未施加依赖约束）。" >&2
    exit 0
fi
TEAM="${TEAM:?TEAM required}"
OUT="${OUT:?OUT required}"
[ -f "$TEAM/pyproject.toml" ] || { echo "ERROR: $TEAM 缺 pyproject.toml" >&2; exit 1; }
[ -f "$TEAM/uv.lock" ] || { echo "ERROR: $TEAM 缺 uv.lock（锁不在仓内？）" >&2; exit 1; }
[ -d "$OUT" ] || { echo "ERROR: 输出目录不存在：$OUT" >&2; exit 1; }
# 在 team 目录内执行：避免 uv 向上发现外层（webui）pyproject/workspace 而解析错项目。
out_abs="$(cd "$OUT" && pwd)"
(
    cd "$TEAM"
    uv export --extra all --no-dev --locked --no-hashes -o "$out_abs/team-constraints.txt"
)
[ -s "$OUT/team-constraints.txt" ] || { echo "ERROR: 约束文件为空" >&2; exit 1; }
echo "依赖约束：$(grep -c '==' "$OUT/team-constraints.txt") 条 → $OUT/team-constraints.txt"
