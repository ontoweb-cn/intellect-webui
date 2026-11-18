# WebUI 双架构 CI 运维手册（multi-arch-ci 链路）

面向：维护 intellect-webui 发版与 Jenkins 双架构构建的运维/开发。
公共流水线契约见 Jenkins Managed file `multi-arch-ci` 手册；本手册只写 webui 仓自己的事。
配套方案：`docs/plans/2026-11-18-jenkins-dual-arch-improvement-plan.md`（含决策记录 D-1~D-4）。

## 1. 管道拓扑

```
gitee main push / Poll H/5
  └─ Jenkins job intellect-multi-arch/webui（Pipeline from SCM，*/main）
       ├─ 载入 Managed file multi-arch-ci → 归档快照 .multi-arch-ci/public-pipeline.groovy
       ├─ 解析附加仓：team main → TEAM_SOURCE_SHA（双架构同一提交）
       ├─ arm64 Agent + amd64 Agent 并行：各执行 ci/build.sh
       │    └─ Nuitka 编译 server.bin → 打本地镜像 $IMAGE_REF → 写 ci-images.txt
       ├─ 推送 Harbor + 阿里云（repositoryMap 镜像）
       └─ 双架构索引合并 → 统一日期标签 YYYYMMDD
```

构建产物留痕（Jenkins 工作区）：`published-all.txt`（最终地址）、`source-locks.json`
（源码提交锚）、`public-pipeline.groovy`（公共代码快照）。

## 2. 构建环境变量契约（平台注入，ci/build.sh 校验）

| 变量 | 含义 | 校验 |
|---|---|---|
| `TARGET_ARCH` | `arm64` / `amd64` | 白名单 |
| `REGISTRY` / `IMAGE_REPOSITORY` / `IMAGE_VERSION` / `IMAGE_REF` | 发布目标 | `IMAGE_REF == $IMAGE_REPOSITORY:$IMAGE_VERSION-$TARGET_ARCH` |
| `GIT_USER` / `GIT_TOKEN` | team 附加仓拉取凭据（askpass 通道，不进 URL/上下文） | 非空 |
| `TEAM_SOURCE_SHA` | 公共库统一解析的 team main 提交 | 40 位十六进制 + 与 `ci/team-source.lock` 比对（见 §5） |
| `BUILD_PROFILE` | `dev`（默认）/ `release` | 白名单；默认 dev（见 §9） |
| `RELEASE_TAG` | release 模式的 `vX.Y.Z` | 格式校验 + `git tag --points-at HEAD` 必须命中 |

workspace 白名单（对齐 team 18f5c4e8）：arm64 节点 remoteFS 为
`/home/jenkins/agent/workspace/*`，amd64 为 `/home/jenkins/agent-local/workspace/*`，
二者均接受；白名单后紧跟只读 bind-mount 探测（`test -f /probe/ci/build.sh`），
Docker 侧看不到工作区（空挂）时构建即拒。

凭据与杂物隔离（ci/build.sh tar 排除清单）：`.git`、`.env`/`.env.*`、`.venv`、
`server.build`/`server.dist`/`server.bin` 等历史产物不进编译容器；编译容器不挂载
任何宿主目录/socket，源码与产物仅经 tar/docker cp 显式交换。
编译缓存位于 Agent 卷 `/home/jenkins/agent/ci-cache/webui/<arch>/server.build`
（容量 GC 属 P2-1，暂未实现，仅失败路径有原子快照保护）。

## 3. 镜像钉扎清单（4 个摘要，改基底必走 §4 轮换 SOP）

`ci/build.sh` 按 TARGET_ARCH 钉死以下摘要，防 latest 漂移：

| 用途 | arm64 | amd64 |
|---|---|---|
| 编译器（Nuitka 工具链） | `hub.wust.edu.cn/intellect/intellect-webui-ci-build-arm64@sha256:2d9a434e…5157de` | `…ci-build-amd64@sha256:5a09afe8…9cd323` |
| 运行基底 | `…runtime-arm64-24@sha256:0e74fa99…d3648` | `…runtime-amd64-24@sha256:a1f68a28…1e3627`（以 ci/build.sh 为准） |

基底 Dockerfile 源：builder=`deploy/docker/Dockerfile.ci-build-*`、
runtime=`deploy/docker/Dockerfile.runtime-*`。
⚠️ 已知口径矛盾待修（方案 G-5）：`Dockerfile.runtime-arm64` 源文件（bookworm/GLIBC 2.36）
与 `Dockerfile.runtime-amd64` 注释声称的 arm64-24=GLIBC 2.39 互相矛盾，轮换时以
`docker inspect <基底镜像>` 实测 GLIBC 为准并回填源文件。

## 4. 基底镜像轮换 SOP

适用：编译器加工具（如 uv）、基底安全更新、GLIBC 底座升级。

1. 改 `deploy/docker/Dockerfile.ci-build-<arch>`（或 runtime 对应文件）；
2. 本地/任一可达节点双架构构建：`docker build -f deploy/docker/Dockerfile.ci-build-<arch> -t hub.wust.edu.cn/intellect/intellect-webui-ci-build-<arch>:<新日期> .`；
3. 推送 Harbor：`docker push …:<新日期>`；
4. 取新摘要：`docker image inspect --format '{{index .RepoDigests 0}}' …:<新日期>`；
5. 回填 `ci/build.sh` 对应 `builder_image=/runtime_image=` 摘要，提交 push；
6. 触发一次 Jenkins 构建确认两架构全绿；
7. （可选）Harbor 保留旧摘要镜像一个周期以便回滚。

**待办**：builder 镜像目前**没有 uv**——依赖约束（§6）处于影子模式；按本 SOP 装入 uv
后约束自动生效（判定方法见 §6 影子模式说明）。runtime 基底预拉架构校验（P2-3）
已随本次交付落在 ci/build.sh。

## 5. 发布窗口与 team 提交锁（瞬态锁）

发布顺序（发布手册 §1 ②b 的 webui 侧机械化，D-1 已定策：构建只走 main，接受 tag+1 偏移）：

```
bash ci/tag-release.sh vX.Y.Z     # 一条命令完成：写锁 → 打 tag → push
```

- **写入**：脚本取当时 team main HEAD 写入 `ci/team-source.lock` 并随 tag 提交推送；
- **强制**：lock 存在期间，所有构建（含日常）的 `TEAM_SOURCE_SHA` 必须等于 lock 值，
  否则构建失败并提示"存在未消费的发布锁"；
- **删除**：发布构建成功、镜像双戳核验通过后，脚本（或手动 `git rm`）删除 lock——
  **lock 永久留在 main 会让日常构建全部卡死**，删除动作不可省略；
- **对账**：镜像自带双戳（`/apptoo/api/_version.py` 的 `__version__`=webui sha、
  `__team_source_sha__`=内嵌 team 提交；`docker inspect` 读 OCI labels
  `org.opencontainers.image.revision` / `ai.intellect.team-source-sha`）。

故障表：

| 症状 | 根因 | 处置 |
|---|---|---|
| 构建报"存在未消费的发布锁，team main 已前进" | lock 滞留（发版窗口结束未删）或 tag 后 team main 真的前进了 | 前者：确认已发版镜像双戳正确后 `git rm ci/team-source.lock`；后者：重新走 §5 发布顺序 |
| 构建报"TEAM_SOURCE_SHA 必须是平台统一解析的完整提交号" | 公共库附加仓解析异常 | 查 Jenkins source-locks.json 与 multi-arch-ci 快照 |
| 同日重建后部署仍拉旧镜像 | 索引预检未通过（某架构失败，日期标签未更新） | 看 Jenkins 两架构腿日志；部署只引用日期标签，别用 `-arm64/-amd64` 中间标签 |

## 6. 依赖锁定（P0-2）与影子模式

构建期把 team 的 `uv.lock` 导出为约束文件，pip 全部安装走 `-c`：

```
cd "$TEAM" && uv export --extra all --no-dev --locked --no-hashes -o "$OUT/team-constraints.txt"
```
（必须在 team 目录内执行：避免 uv 向上发现外层 pyproject/workspace 而解析错项目。）

- `--extra all`：精确对应 `TEAM[all]`（勿用 `--all-extras`，会拖入 termux-all）；
- `--locked`：lock 与 pyproject 不同步时**构建失败**（失败早于坏镜像；team 侧 CI 校验
  是另一道防线，见方案 T-1）；
- `--no-hashes`：只锁版本不锁哈希（供应链纵深不做，方案 D-3）。

**影子模式判定**：编译器镜像缺 uv 时，构建日志出现
`P0-2 影子模式：builder 未预装 uv，本次构建未施加依赖约束（基底轮换后自动生效）`
警告且继续——此时依赖仍为实时解析。完成 §4 轮换装入 uv 后警告消失即生效。
dev 源码镜像为**尽力而为**：宿主 uv 缺失或版本与锁不兼容时只告警并跳过约束，不阻断日常构建；release 仍要求约束必须生效。
真实数据基线：team 锁导出 293 条约束（2026-11-18，`--locked` 绿）。

## 7. 超时调参（D-2：保留参数，零仓库改动）

公共库内置保留参数 `MULTI_ARCH_TIMEOUT_MINUTES`（手册 §4）：任务配置里设了就用参数，
没设就用 Jenkinsfile 的 `timeoutMinutes: 720`。WebUI 任务需要临时拉长（如 Nuitka 大版本）
→ 在 Jenkins 任务配置加该字符串参数（默认 720），**不改仓库**。
禁止在 Jenkinsfile 里自行 `params.XXX` 拼接（与公共库读取逻辑重复易漂移）。

## 8. 复跑口令

- 本地逻辑回归（无 docker/shellcheck 依赖）：
  `bash tests/e2e-tests/fixtures/ci-dual-arch/run-selftest.sh`（全量用例，执行记录落 `results/ci-dual-arch/`）；
- 语法门禁：`bash -n ci/build.sh ci/tag-release.sh deploy/docker/build_nuitka_*.sh`；
- 真实双架构构建（运维，Jenkins 侧）：触发 `intellect-multi-arch/webui` 任务
  → 两架构腿全绿 → Harbor 出现当日 `YYYYMMDD` 统一标签 → 抽一个镜像
  `docker inspect` 读双 sha label 与 `source-locks.json` 对账。

## 9. 构建模式（dev 源码 / release Nuitka）

方案与取舍见 `docs/plans/2026-11-18-ci-source-vs-nuitka-build-modes.md`，
面向发布人员的口径见 `docs/ci-build-modes-manual.md`。

| 模式 | 注入方式 | 产物 | 入口 |
|---|---|---|---|
| `dev`（默认） | `Jenkinsfile` 的 `withEnv(['BUILD_PROFILE=dev'])` | 源码镜像（`Dockerfile.Jenkins-source`），无 `server.bin` | `docker_init.bash` → `python server.py` |
| `release` | tag 任务注入 `BUILD_PROFILE=release` + `RELEASE_TAG=vX.Y.Z` | 现有 Nuitka onefile 镜像 | `deploy/docker_init_binary.bash` |

- `dev`：不拉编译器镜像、不执行 `build_nuitka_*.sh`、不读写 `server.build`；
  镜像 OCI label `ai.intellect.build-profile=source`。
- `release`：先校验 `RELEASE_TAG` 形如 `vX.Y.Z` 且 `git tag --points-at HEAD` 命中，
  之后流程与改造前一致；label `ai.intellect.build-profile=binary` +
  `ai.intellect.release-tag`。
- `dev` 模式的 team 依赖以源码 `[all]` 安装进 venv（供进程内 Python 后端），
  对应 team 侧 `--rust-only` 的 dev 交付形态。
- 镜像断言：源码模式用 `ci/image-checks-source.sh`（要求无 `server.bin`）；
  二进制模式继续用 `ci/image-checks.sh`。
- 复跑口令：`bash tests/e2e-tests/fixtures/ci-source-mode/run-selftest.sh`。

