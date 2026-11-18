#!/usr/bin/env bash
# T-3: WebUI 发版一条命令——写 team 提交瞬态锁 → 打同号 tag → push。
# 锁生命周期（写入→强制→核验后删除）见 docs/ci-dual-arch.md §5；发布顺序对应
# intellect-team 发布手册 §1 ②b（webui 仓先打同号 tag）。
#
# 用法：
#   ci/tag-release.sh vX.Y.Z [--team-sha <40位>]   # 发版：取 team main HEAD（或显式 sha）
#   ci/tag-release.sh --clear                      # 发版构建核验双戳后清除锁（不可省略）
# 测试钩子：REMOTE_PUSH_STUB=1 不真正 push（打印等价命令）；TEAM_REPO_URL 同 ci/build.sh；
#           PUSH_REMOTE / GIT_NAME / GIT_EMAIL 覆盖默认（origin / release / release@local）。
set -euo pipefail
set +x
cd "$(dirname "${BASH_SOURCE[0]}")/.."
LOCK="ci/team-source.lock"
TEAM_REPO_URL="${TEAM_REPO_URL:-https://gitee.com/wustbd/intellect-team.git}"
PUSH_REMOTE="${PUSH_REMOTE:-origin}"

do_push() {
    if [ "${REMOTE_PUSH_STUB:-0}" = "1" ]; then
        printf '[push-stub] git push %s\n' "$*" >&2
    else
        git push "$@"
    fi
}
git_commit() {
    git -c user.name="${GIT_NAME:-release}" -c user.email="${GIT_EMAIL:-release@local}" commit "$@"
}

if [ "${1:-}" = "--clear" ]; then
    if [ -f "$LOCK" ]; then
        git rm -q "$LOCK"
        git_commit -qm "ci: 清除已消费的发布锁（发版构建双戳核验通过）"
        do_push "$PUSH_REMOTE" main
        echo "发布锁已删除并推送。"
    else
        echo "无未消费的发布锁（$LOCK 不存在），无需清除。"
    fi
    exit 0
fi

tag="${1:-}"
[ -n "$tag" ] || { printf '用法：%s vX.Y.Z [--team-sha <40位>] | %s --clear\n' "$0" "$0" >&2; exit 1; }
team_sha=""
if [ "${2:-}" = "--team-sha" ]; then team_sha="${3:-}"; fi
if [ -z "$team_sha" ]; then
    team_sha="$(git ls-remote "$TEAM_REPO_URL" refs/heads/main | awk '{print $1}')"
fi
[[ "$team_sha" =~ ^[0-9a-f]{40}$ ]] || {
    printf 'team sha 必须是 40 位完整提交号（got: %s）\n' "$team_sha" >&2
    exit 1
}
[ ! -f "$LOCK" ] || {
    printf '已存在未消费的发布锁 %s——先核验/清除再发版（%s --clear）。\n' "$LOCK" "$0" >&2
    exit 1
}

printf 'TEAM_SOURCE_SHA=%s\n' "$team_sha" > "$LOCK"
git add "$LOCK"
git_commit -qm "ci: 发版 $tag 锁定 team main@$team_sha"
git tag "$tag"
do_push "$PUSH_REMOTE" main
do_push "$PUSH_REMOTE" "$tag"
echo "发版 $tag 就绪：lock@$team_sha 已提交，tag 已推送。"
echo "发版构建完成后核验镜像双戳（docs/ci-dual-arch.md §5），随后执行 $0 --clear。"
