# 交付报告：ci-source-mode（main 源码 / tag Nuitka）Phase 1

- 日期：2026-11-19
- 方案：`docs/plans/2026-11-18-ci-source-vs-nuitka-build-modes.md`
- 手册：`docs/ci-build-modes-manual.md`
- Spec：`tests/e2e-tests/spec/ci-source-mode-spec.md`
- 基线日志：`tests/e2e-tests/results/ci-source-mode/execution-20261119-002842.log`
- 最终日志：`tests/e2e-tests/results/ci-source-mode/execution-20261119-003049.log`

## 1. 结论摘要

| 缺陷 | 修复 | 验收证据 |
|---|---|---|
| F-SRC-1 无源码 Dockerfile/断言 | 新增 `Dockerfile.Jenkins-source`、`ci/image-checks-source.sh` | TC-SRC-101/102/501-504 PASS |
| F-SRC-2 默认仍跑 Nuitka | `BUILD_PROFILE` 默认 `dev`，dev 分支跳过 builder/Nuitka/缓存 | TC-SRC-201a/301/302 PASS |
| F-SRC-3 无模式校验 | 非法值、缺 tag、坏 tag、tag 未指向 HEAD 均拒绝 | TC-SRC-203/204/205/206 PASS |
| F-SRC-4 不产源码镜像/无 label | dev 组装上下文并 `docker build`，label `build-profile=source` | TC-SRC-303/305 PASS + 本地镜像实测 |
| F-SRC-5 release 无模式 label | release 构建追加 `build-profile=binary`、`release-tag` | TC-SRC-403 PASS |
| F-SRC-6 无源码断言脚本 | `ci/image-checks-source.sh`（含“不得含 server.bin”） | TC-SRC-501-504 PASS |
| F-SRC-7 Jenkinsfile 未声明模式 | `withEnv(['BUILD_PROFILE=dev'])` | TC-SRC-601 PASS |

真实构建验证（本地 arm64 Docker 29.8.2）：

- `BUILD_PROFILE=dev` 构建成功，镜像 `intellect-webui:20261119-test-arm64`，2.92 GB；
- 镜像内容：`/apptoo/server.py` 存在、`/apptoo/server.bin` 不存在、`/apptoo/venv/bin/python3` 存在、`/opt/intellect/quartz` 存在；
- 启动容器后 `GET /health` = **200**，`GET /` = 200；
- OCI label：`ai.intellect.build-profile=source`、`ai.intellect.team-source-sha=af8fe2d1…`。

## 2. 用例执行结果

| 阶段 | PASS | FAIL | 说明 |
|---|---|---|---|
| 基线（改造前） | 9 | 14 | 缺失功能，见 spec §1 |
| 最终（改造后） | **26** | **0** | `execution-20261119-003049.log` |

分组：G1 静态门禁 3/3、G2 模式判定 6/6、G3 dev 路径 5/5、G4 release 回归 6/6、G5 镜像断言 4/4、G6 任务入口 2/2。

## 3. 交付物清单

| 类型 | 文件 |
|---|---|
| 构建入口 | `ci/build.sh`（模式判定 + dev 源码路径 + release label） |
| 镜像定义 | `Dockerfile.Jenkins-source`（新增） |
| 镜像断言 | `ci/image-checks-source.sh`（新增） |
| 任务入口 | `Jenkinsfile`（`BUILD_PROFILE=dev`） |
| 文档 | `docs/ci-build-modes-manual.md`（新增）、`docs/ci-dual-arch.md §9`（更新） |
| 测试资产 | `tests/e2e-tests/{outline,cases,fixtures,spec,results}/ci-source-mode*` |
| 兼容修订 | `tests/e2e-tests/fixtures/ci-dual-arch/run-selftest.sh`（TC-CI-701 固定 release 模式） |

## 4. 受限注记（R6）

- **R6-1 Jenkins 双架构实跑未执行**：本次仅本机 arm64 单架构真实构建；两架构并行、Harbor 推送与 manifest 合并仍待 Jenkins 侧一次验证（需要 job 触发权限）。
- **R6-2 release 触发依赖 Phase 2**：Managed File `multi-arch-ci` 尚不支持 `refs/tags/v*` 与 tag 版本号；本次 release 路径仅以脚本级回归（tag 校验 + Nuitka 参数）覆盖，未创建 tag 任务。
- **R6-3 既有 ci-dual-arch harness 环境限制已收敛**：docker 桩补齐 bash 3.2 空数组处理、`inspect` 分支与缺失夹具顶替后，本机 macOS 下 **35 PASS / 0 FAIL**；`readelf` 不可用时 TC-CI-505 显式 SKIP（Linux CI 执行）。
- **R6-4 首次构建耗时未精确计量**：含 apt + pip（team[all]）安装，观察约 7–8 分钟；后续层缓存可复用。该数值应在 Jenkins 首跑时以构建耗时为准回填。
- **R6-5 约束导出修复与 uv 版本敏感性**：评审修复过程中发现 `uv export --project <team>` 在 team 位于外层仓库内时会向上解析到外层 `pyproject.toml`（本机 uv 0.11.19 实测报 TOML 解析错误）；已改为 `cd "$TEAM"` 内执行（对 release 同样生效）。另：本机 uv 版本高于 team 锁，`--locked` 判锁过期；Jenkins agent 无 uv 时按影子模式继续，约束生效需 agent/容器 uv 与锁匹配。

## 5. 遗留建议

1. 平台侧 Phase 2：Managed File 支持 tag 检出与 `IMAGE_VERSION=<tag>`，新建 `intellect-webui-release` job。
2. team 侧配套：main 构建切 `--rust-only`，dev webui 使用进程内 Python 后端（已由源码镜像的 `[all]` 安装满足）。
3. 生产护栏：Helm values 的 `webui.image.tag` 强制语义化版本校验。
4. 源码镜像瘦身：当前 2.92 GB（含 venv 与全量源码），可评估剔除 tests/docs 与 pip 缓存层。

## 6. 代码评审修复（第 2 轮）

对实现做质量/安全评审（2 名独立校验员交叉验证）后，10 项问题全部修复：

| # | 问题 | 修复 |
|---|---|---|
| 1 | dev 依赖未经 team 锁约束 | build.sh dev 路径调用 `ci/export-team-constraints.sh`，Dockerfile 以 `-c team-constraints.txt` 安装；缺 uv 时保持影子模式 |
| 2 | CI/工具文件进入镜像 | `.dockerignore` 增加 `ci/`、`Jenkinsfile`；`image-checks-source.sh` 断言上下文无 `.git`/`.env` |
| 3 | 环境契约文档缺新变量 | `docs/ci-dual-arch.md` §2 增补 `BUILD_PROFILE`/`RELEASE_TAG` |
| 4 | 手册“release 无 .py”口径不准 | 改为“无 webui 业务源码，允许版本戳/team 扩展脚本” |
| 5 | dev 仍创建缓存目录 | `cache_dir` 仅 release 创建；cleanup 判空 |
| 6 | tar 漏排 server.onefile-build | dev 排除清单补齐 |
| 7 | TC-SRC-304 断言过弱 | 改为校验 `ci-images.txt` 内容等于仓库名 |
| 8 | 源码断言缺入口检查 | 增加 `docker_init.bash` 存在性断言 |
| 9 | docker 桩重复维护 | 收敛到 `ci-dual-arch/stubs`（吸收 bash 3.2 空数组修正与 inspect 分支），删除分叉副本 |
| 10 | apt 层不可复现 | 记录 `/apptoo/.apt-baseline.txt`（实际包版本），并在 Dockerfile 注明按 §4 轮换 dev 基底 |

回归：`ci-dual-arch` **35 PASS / 0 FAIL**（含新增 release 默认模式与 readelf 条件跳过），`ci-source-mode` **26 PASS / 0 FAIL**。

### 第 3 轮评审（增量：Jenkinsfile.release 等）修复

| # | 问题 | 修复 |
|---|---|---|
| 1 | `Jenkinsfile.release` 在 node 外执行 `sh` 取 tag，缺 FilePath/SCM 上下文 | 移入 `node` + `checkout scm` 内执行 |
| 2 | `.dockerignore` 的 `Jenkinsfile` 不匹配 `Jenkinsfile.release` | 改为 `Jenkinsfile*` |
| 3 | dev 构建因宿主 uv 版本/锁不兼容被硬阻断 | dev 改为告警降级（release 仍致命） |
| 4 | `export-team-constraints.sh` 缺 OUT 目录提示 | 增加显式存在性校验 |
| 5 | 两个 Jenkinsfile 的 `ci.call` 参数重复 | 抽出 `deploy/jenkins/common-call.groovy`，两个入口共享 |
| 7 | `.env` 断言只查根目录 | 改为 `find` 任意层级检测 |

回归复核：两套 harness 仍为 26/0、35/0。

## 7. 九步闭环声明

调研 → 手册 → 双向检视 → 大纲/用例/夹具 → 基线执行 → Spec 批准 → 修复 → 审查/构建验证 → 全量回归，均已执行；新增用例 26/26 全通，单架构真实镜像构建与健康检查通过。受限项已在 §4 逐条登记，未伪造通过。
