# TC-CI-2 环境契约组（现有行为基线）＋ TC-CI-3 锁校验组

共用前置：沙箱内复制仓库被测文件；`docker`/`uv` 为 PATH 桩；破坏性用例收尾执行。
桩接行为见 `fixtures/ci-dual-arch/run-selftest.sh` 头注。

## TC-CI-201 缺 GIT_TOKEN 拒绝
| # | 操作 | 预期 |
|---|---|---|
| 1 | 环境变量去掉 GIT_TOKEN 跑 ci/build.sh | exit≠0，stderr 含校验提示 |

## TC-CI-202 坏 TARGET_ARCH 拒绝
| # | 操作 | 预期 |
|---|---|---|
| 1 | TARGET_ARCH=armhf | exit≠0（白名单拒绝，且先于任何 docker 调用——STUB_LOG 无 docker 记录） |

## TC-CI-203 IMAGE_REF 不等式拒绝
| # | 操作 | 预期 |
|---|---|---|
| 1 | IMAGE_REF 与 `$IMAGE_REPOSITORY:$IMAGE_VERSION-$TARGET_ARCH` 不一致 | exit≠0 |

## TC-CI-204 坏 TEAM_SOURCE_SHA 格式拒绝
| # | 操作 | 预期 |
|---|---|---|
| 1 | TEAM_SOURCE_SHA=deadbeef（短哈希） | exit≠0，提示"完整提交号" |

## TC-CI-3xx 锁校验（P1-1 落地后生效）

前置：沙箱工作副本 `ci/team-source.lock` 按夹具变体放置；TEAM_SOURCE_SHA=a1…790（40位固定测试值）。

| 用例 | 操作 | 预期 |
|---|---|---|
| TC-CI-301 lock 缺失 | 无 ci/team-source.lock | 放行（走到 docker pull 后被桩截停，exit=0 截停点前无拒绝输出） |
| TC-CI-302 lock 匹配 | lock 内容 TEAM_SOURCE_SHA=<同值> | 放行 |
| TC-CI-303 lock 不匹配 | lock 内容 TEAM_SOURCE_SHA=b2…888 | exit≠0，stderr 含"发布锁"字样 |
| TC-CI-304 lock 格式坏 | lock 内容 `TEAM_SOURCE_SHA=zzz` | exit≠0，提示 lock 格式非法 |
