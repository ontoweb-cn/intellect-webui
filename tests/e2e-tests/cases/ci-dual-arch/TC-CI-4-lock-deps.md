# TC-CI-4 依赖锁定组（P0-2）＋ TC-CI-5 镜像断言组（P0-3）

## TC-CI-4xx 依赖锁定

被测单元：`ci/export-team-constraints.sh`（由两个编译脚本在 pip 安装前调用；
`SRC/TEAM/OUT` env 契约与编译脚本一致）。

| 用例 | 操作 | 预期 |
|---|---|---|
| TC-CI-401 uv 桩在 PATH | TEAM=<含 uv.lock 的目录>、uv 桩记录参数 | exit=0；桩收到 `--extra all`、`--no-dev`、`--locked`、`--no-hashes`、`--project <TEAM>`、输出路径 `$OUT/team-constraints.txt`；编译脚本两个的每条 `pip3 install` 均含 `-c "$OUT/team-constraints.txt"`（grep 断言） |
| TC-CI-402 uv 缺失 | PATH 无 uv 跑 ci/build.sh 全链（桩截停前） | 不中断；stderr 含"影子模式"字样；编译脚本内 pip install 行不含 `-c`（影子分支不施加）——实现口径：约束施加在编译脚本内做 `command -v uv` 判断，缺 uv → 警告 + 跳过 -c |
| TC-CI-403 真实数据（已先行通过） | uv 0.12.22 对 team 仓真跑 export | `--locked` 绿；293 条约束；`[all]` extra 抽验 6/6（含 win32 marker）|

## TC-CI-5xx 镜像断言

被测单元：`ci/image-checks.sh`（POSIX sh；`${IMAGE_ROOT:-}` 前缀，容器内不设=根路径；
ci/build.sh 以 `docker run -e EXPECTED_SHA=… -ec "$(cat ci/image-checks.sh)"` 调用）。

夹具树：`fixtures/ci-dual-arch/image-root-{good,no-plugins,bad-sha,no-static}/`。

| 用例 | 操作 | 预期 |
|---|---|---|
| TC-CI-501 good 树 | EXPECTED_SHA=<树内 sha> IMAGE_ROOT=<good> sh ci/image-checks.sh | exit=0 |
| TC-CI-502 缺 plugins | IMAGE_ROOT=<no-plugins> | exit≠0，报 plugins 为空 |
| TC-CI-503 sha 不符 | EXPECTED_SHA=<其他值> IMAGE_ROOT=<good> | exit≠0，报版本戳不一致 |
| TC-CI-504 静态资源空 | IMAGE_ROOT=<no-static> | exit≠0 |
| TC-CI-505 ELF grep 形状 | 真实 readelf -h /bin/sh 输出上验证编译脚本使用的 grep 形状 | aarch64 机器上命中 AArch64；形状串与编译脚本一致 |
