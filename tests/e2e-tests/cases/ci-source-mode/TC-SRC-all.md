# 用例：ci-source-mode（构建模式 dev/release）

- 截图目录：无 UI，证据为执行日志 `tests/e2e-tests/results/ci-source-mode/execution-*.log`
- 前置依赖：bash、git、`tests/e2e-tests/fixtures/ci-dual-arch/{stubs,team-fixture.sh}`
- 隔离声明：R3 每例独立沙箱；R5 数据仅存在于 `mktemp` 目录，结束清理；不触达真实 registry
- 原生弹窗：不适用（无 UI）
- 现状口径：真实双架构构建与 Jenkins 触发不在本 harness 范围，见 R6 注记

## G1 静态门禁

| 编号 | 目的 | 步骤 | 预期 |
|---|---|---|---|
| TC-SRC-101 | 脚本语法零错误 | `bash -n ci/build.sh ci/image-checks*.sh` | 退出 0 |
| TC-SRC-102 | 源码 Dockerfile 存在 | 检查 `Dockerfile.Jenkins-source` | 文件存在且含 `docker_init.bash` |
| TC-SRC-103 | 凭据不落盘 | 扫描 `ci/` 无 `set -x`、无 URL 拼接 token | 零命中 |

## G2 模式判定

| 编号 | 目的 | 前置 | 操作 | 预期 |
|---|---|---|---|---|
| TC-SRC-201 | 默认即 dev | 不设 `BUILD_PROFILE` | 运行 `ci/build.sh` | 走源码路径（详见 G3 断言） |
| TC-SRC-202 | 显式 dev | `BUILD_PROFILE=dev` | 同上 | 同上 |
| TC-SRC-203 | 非法模式拒绝 | `BUILD_PROFILE=staging` | 同上 | 退出非 0，输出含 `BUILD_PROFILE` |
| TC-SRC-204 | release 缺 tag 拒绝 | `BUILD_PROFILE=release` 无 `RELEASE_TAG` | 同上 | 退出非 0，输出含 `RELEASE_TAG` |
| TC-SRC-205 | tag 格式坏拒绝 | `RELEASE_TAG=0.7.2`（无 v） | 同上 | 退出非 0 |
| TC-SRC-206 | tag 不指向 HEAD 拒绝 | `RELEASE_TAG=v9.9.9` 未打 tag | 同上 | 退出非 0，输出含 `未指向` |

## G3 dev 源码路径

| 编号 | 目的 | 断言 |
|---|---|---|
| TC-SRC-301 | 不拉编译器镜像 | `stub.log` 无 `pull *ci-build*` |
| TC-SRC-302 | 不执行 Nuitka | `stub.log` 无 `build_nuitka` |
| TC-SRC-303 | 使用源码 Dockerfile | `stub.log` 含 `build` 且含 `Dockerfile.Jenkins-source` |
| TC-SRC-304 | 产出上报清单 | 工作区存在 `ci-images.txt` 且内容为仓库名 |
| TC-SRC-305 | 版本/模式 label | `stub.log` 的 build 行含 `ai.intellect.build-profile=source` |

## G4 release 回归

| 编号 | 目的 | 断言 |
|---|---|---|
| TC-SRC-401 | 正常 release 走 Nuitka | `stub.log` 含 `pull *ci-build*`、含 `build_nuitka` |
| TC-SRC-402 | release 保留缓存语义 | `stub.log` 含 `cp *server.build*` |
| TC-SRC-401c | release 不使用源码 Dockerfile | `stub.log` 不含 `Dockerfile.Jenkins-source` |
| TC-SRC-403 | release 模式 label | build 行含 `ai.intellect.build-profile=binary` |

## G5 镜像断言

| 编号 | 目的 | 数据 | 预期 |
|---|---|---|---|
| TC-SRC-501 | 源码树合格 | `fixtures/ci-source-mode/image-root-good` | 退出 0 |
| TC-SRC-502 | 缺 api | 删除 `api/` | 退出非 0 |
| TC-SRC-503 | 缺 static | 清空 `static/` | 退出非 0 |
| TC-SRC-504 | 误含 server.bin | 放入 `server.bin` | 退出非 0（源码模式不得含二进制） |

## G6 任务入口

| 编号 | 目的 | 断言 |
|---|---|---|
| TC-SRC-601 | main 任务显式 dev | `Jenkinsfile` 含 `BUILD_PROFILE` 且值为 `dev` |
| TC-SRC-602 | 回滚口径可读 | `docs/ci-build-modes-manual.md` 含回滚说明 |

> 回归修订日期：2026-11-19（首版）
