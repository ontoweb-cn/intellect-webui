# 调研笔记：ci-source-mode（main 源码 / tag Nuitka）

- 日期：2026-11-19
- 方案来源：`docs/plans/2026-11-18-ci-source-vs-nuitka-build-modes.md`
- 范围：Phase 1（仓库内双模式）+ Phase 2/3 的接口预留（平台 tag 支持不在本仓实施）

## 1. 现状链路（实测）

```
Gitee main push → Jenkins job intellect-multi-arch/intellect-webui-build-main (*/main, poll H/5)
  → Managed File multi-arch-ci（仓库外）
      解析 team main → TEAM_SOURCE_SHA（双架构同一提交）
      IMAGE_VERSION = 发布日期-BUILD_NUMBER-提交8-任务hash
  → arm64/amd64 各执行 ci/build.sh（env: TARGET_ARCH/IMAGE_VERSION/REGISTRY/CI_IMAGE_REPOSITORY/TEAM_SOURCE_SHA/GIT_USER/GIT_TOKEN）
  → Nuitka onefile 编译 server.bin（--low-memory --jobs=1）
  → docker build Dockerfile.Jenkins-<arch> → 本地镜像 $IMAGE_REF
  → 公共库推送 Harbor + 阿里云，合并双架构 manifest
```

成功构建耗时实测：363 / 381 / 353 分钟（build 3/4/5）。

## 2. 关键文件与行号（改动基线）

| 文件 | 作用 | 现状要点 |
|---|---|---|
| `ci/build.sh` | 业务构建入口 | 严格校验 env；workspace 白名单 + bind 探测；Nuitka 编译；`ci-images.txt` 上报 |
| `deploy/docker/build_nuitka_*.sh` | Nuitka 编译脚本（容器内） | `--onefile --low-memory --jobs=1`；`pip install "$TEAM[all]"` |
| `Dockerfile.Jenkins-arm64/amd64` | 运行镜像（无源码） | COPY `server.bin` + `static/` + team `plugins/tools` |
| `docker_init.bash` | 源码模式入口 | 从 `/apptoo` seed 到 `/app`，激活 venv，`python server.py` |
| `deploy/docker_init_binary.bash` | 二进制模式入口 | exec `server.bin` |
| `Dockerfile.intranet` | 现有源码镜像参考实现 | venv + `pip install -r requirements.txt` + `pip install <team-src>[all]` |
| `ci/image-checks.sh` | 镜像断言 | 断言 `server.bin`（二进制专用），源码镜像需新增断言 |
| `Jenkinsfile` | 任务入口 | 调 `ci.call(...)`，无 `environment` |

## 3. 平台契约约束（决定方案边界）

- 共享流水线只支持 `*/main` 形式的 branch；检出时拼 `*/${branch}`；无 tag 语义。
- `IMAGE_VERSION` 恒为日期+构建号+提交+任务hash，不从 tag 取。
- 业务脚本只收到 `TARGET_ARCH / IMAGE_VERSION / REGISTRY / CI_IMAGE_REPOSITORY` 等固定 env。
- 唯一可配参数：`MULTI_ARCH_TIMEOUT_MINUTES`。

→ Phase 1 只能实现“仓库内模式开关 + 源码镜像”；tag 触发需 Phase 2 的平台改动。
→ 为避免 Phase 1 期间误切，`BUILD_PROFILE` 默认 `dev`，release 需显式注入并校验 tag。

## 4. 运行库真实性

- Jenkins 控制器：cs2 集群 `jenkins` ns，Pod `jenkins-6984659c96-zhrqd`。
- webui job builds 目录实证：`/var/jenkins_home/jobs/intellect-multi-arch/jobs/intellect-webui-build-main/builds/`。
- amd64 agent：`jenkins-agents/huawei-amd64-agent`，remoteFS `/home/jenkins/agent`（已由运维修正），workspace 与 dind 共享 PVC。
- 本地开发机具备 Docker 29.8.2（arm64），可用于 Phase 1 镜像构建验证。

## 5. 测试资产现状

- `tests/e2e-tests/fixtures/ci-dual-arch/run-selftest.sh`：纯 bash harness + docker/uv 桩，覆盖静态门禁、env 契约、锁、依赖、镜像断言、发布脚本。
- 可复用：`team-fixture.sh`、`stubs/docker`、`stubs/uv`、`image-root-*` 夹具。
- 新增 `ci-source-mode` 资产沿用同一布局：`outline/`、`cases/`、`fixtures/`、`results/`、`spec/`、`reports/`。
