# TC-CI-6 发布脚本组（T-3）＋ TC-CI-7 零散守卫组（P2-3）

## TC-CI-6xx ci/tag-release.sh

前置：沙箱 git 仓（harness 建 bare origin + clone，预置无 lock 状态）；git stub 不需要——脚本用真实 git；
`--team-sha` 显式传参避免真实 gitee 访问。

| 用例 | 操作 | 预期 |
|---|---|---|
| TC-CI-601 写锁+打 tag+推送 | `ci/tag-release.sh v9.9.9 --team-sha <40位>`（push 桩：`REMOTE_PUSH_STUB=1` 时以 echo 代替 git push） | exit=0；`ci/team-source.lock` 内容为传入 sha；tag v9.9.9 存在且指向当前 HEAD；推送被记录 |
| TC-CI-602 清锁 | 前置 lock 存在 → `ci/tag-release.sh --clear` | lock 文件删除且变更提交推送（或按实现为待推送工作区变更，口径见脚本头注） |
| TC-CI-603 清锁幂等 | 无 lock → `--clear` | exit=0，提示"无未消费的发布锁" |
| TC-CI-604 坏 sha 拒绝 | `--team-sha deadbeef` | exit≠0，提示 40 位格式 |

## TC-CI-7xx 零散守卫（P2-3）

| 用例 | 操作 | 预期 |
|---|---|---|
| TC-CI-701 quartz 缺失拒绝 | 沙箱副本删 quartz/ → 跑 ci/build.sh | exit≠0，报 quartz 目录缺失（先于 docker 调用） |
| TC-CI-702 tar excludes 断言 | grep ci/build.sh tar 段 | 含 `--exclude=node_modules` 与 `--exclude='*.log'`（及既有排除项不回退） |
| TC-CI-703 runtime 预拉校验 | 桩：docker pull runtime 后 inspect 返回 linux/$TARGET_ARCH 匹配/不匹配两变体 | 匹配放行；不匹配 exit≠0 且报 runtime 基底架构 |
| TC-CI-704 workspace 守卫 | `CI_WORKSPACE_GUARD=1` 口径：工作目录不在 /home/jenkins/agent/workspace/* 下（沙箱路径） | exit≠0，拒绝猜测卷挂载（本地全量跑通依赖此守卫可经 env 显式放行，见 harness 头注） |

> 回归修订日期：2026-11-18 初版用例 TC-CI-704 原为"放行"口径；为使沙箱可测改为守卫可开关，
> 生产环境默认开启——与 team 仓同链路口径一致。
