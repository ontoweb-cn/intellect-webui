#!/usr/bin/env bash
# team 沙箱仓夹具 — 建 bare origin + 工作克隆，产出一个 40 位测试提交。
# 用法：source team-fixture.sh <沙箱根>；产物：TEAM_BARE / TEAM_CLONE / TEAM_FIXTURE_SHA
set -euo pipefail
root="${1:?usage: source team-fixture.sh <sandbox-root>}"
export GIT_AUTHOR_NAME=fixture GIT_AUTHOR_EMAIL=fixture@local
export GIT_COMMITTER_NAME=fixture GIT_COMMITTER_EMAIL=fixture@local
TEAM_BARE="$root/team-origin.git"
TEAM_CLONE="$root/team-clone"
git init -q --bare "$TEAM_BARE"
git init -q "$TEAM_CLONE"
printf 'fixture team repo\n' > "$TEAM_CLONE/README.md"
mkdir -p "$TEAM_CLONE/plugins/p1" "$TEAM_CLONE/tools"
printf 'plugin-yaml\n' > "$TEAM_CLONE/plugins/p1/plugin.yaml"
printf '# tool\n' > "$TEAM_CLONE/tools/tool.py"
# P0-2 约束导出前置：脚本要求 pyproject.toml + uv.lock 存在（uv 由桩接）。
printf '[project]\nname = "intellect-team"\nversion = "0.0.0"\n' > "$TEAM_CLONE/pyproject.toml"
printf 'version = 1\n' > "$TEAM_CLONE/uv.lock"
git -C "$TEAM_CLONE" add -A
git -C "$TEAM_CLONE" commit -qm "fixture seed"
git -C "$TEAM_CLONE" remote add origin "$TEAM_BARE"
git -C "$TEAM_CLONE" push -q origin HEAD
TEAM_FIXTURE_SHA="$(git -C "$TEAM_CLONE" rev-parse HEAD)"
export TEAM_BARE TEAM_CLONE TEAM_FIXTURE_SHA
