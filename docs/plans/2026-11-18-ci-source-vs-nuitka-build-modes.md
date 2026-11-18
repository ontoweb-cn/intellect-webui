# 方案：main 走源码构建、tag vX.Y.Z 触发 Nuitka

- 编写日期：2026-11-18
- 适用仓库：`intellect-webui`（主）、`intellect-team`（配套）
- 关联文档：[Jenkins 双架构镜像构建差距分析与提升方案](2026-11-18-jenkins-dual-arch-improvement-plan.md)、`docs/ci-dual-arch.md`

## 1. 背景与结论

`intellect-multi-arch/intellect-webui-build-main` 的成功构建实测耗时：

| build | 结果 | 耗时 |
|---|---|---|
| 3 / 4 / 5 | SUCCESS | 363 / 381 / 353 min |

单次约 6 小时，arm64 与 amd64 并行、各自全量编译。耗时来自“全量 Nuitka 编译 × 单线程 × 双架构”：

1. 编译对象大：`ci/build.sh` 先 `pip install "$TEAM[all]"`，Nuitka 再以
   `--onefile --low-memory --jobs=1 --lto=no --include-package=agent --include-package=tools`
   把 webui（75 个 py）+ quartz + static + team（2805 个 py，其中 agent/tools/intellect_cli 430 个）与约 80 个依赖编译成单文件二进制。
2. 强制串行：`--low-memory` 隐含 `NUITKA_JOBS=1`，容器仅 4 CPU / 24 GiB。
3. onefile 收尾压缩整个 dist。
4. 每次 `pip3 install --no-cache-dir`；Nuitka 的 ccache/HOME 缓存不持久，仅 `server.build` 通过 docker cp 缓存。
5. build 3/4/5 耗时接近，说明 `server.build` 复用的收益不足以抵消源码/依赖变化。
6. 双架构各编译一遍，互不复用。

结论：日常 main 不需要二进制形态，改为源码镜像；仅发版 tag 才付 Nuitka 的代价。

## 2. 目标构建矩阵

| 触发 | intellect-team | intellect-webui | 产物形态 |
|---|---|---|---|
| push `main` | `scripts/build-release.sh --rust-only` | 源码镜像（venv + 源码，无 Nuitka） | dev 镜像，tag = 日期 |
| tag `vX.Y.Z` | `scripts/build-release.sh`（Rust + Python） | Nuitka onefile 镜像 | release 镜像，tag = `X.Y.Z` |

## 3. 现状约束（实测）

| 事实 | 证据 |
|---|---|
| 两个 job 都只轮询 `*/main`（`H/5 * * * *`） | Jenkins job `config.xml` |
| 共享流水线不支持 tag：`branch` 取自 SCM 第一个分支规格，检出时强制拼 `*/${branch}` | Managed File `multi-arch-ci`（`multi-arch-ci.groovy`） |
| 镜像版本固定为 `发布日期-BUILD_NUMBER-提交8-任务hash` | 同上 |
| 业务脚本只收到 `TARGET_ARCH / IMAGE_VERSION / REGISTRY / CI_IMAGE_REPOSITORY` 等 | 同上 |
| 任务页唯一被共享库读取的参数是 `MULTI_ARCH_TIMEOUT_MINUTES` | 同上 |

因此 tag 触发必须先解决平台侧检出与版本语义，见 §5。

## 4. 模式判定契约

新增环境变量 `BUILD_PROFILE`，取值 `dev | release`，默认 `dev`：

```bash
# ci/build.sh
BUILD_PROFILE="${BUILD_PROFILE:-dev}"
RELEASE_TAG="${RELEASE_TAG:-}"     # release 时由 CI 注入 vX.Y.Z
case "$BUILD_PROFILE" in
  dev)     build_source_image ;;
  release) verify_tag_matches_head "$RELEASE_TAG"; build_binary_image ;;
  *)       printf 'BUILD_PROFILE 非法\n' >&2; exit 1 ;;
esac
```

- 由 Jenkinsfile 的 `environment { BUILD_PROFILE = 'dev' | 'release' }` 注入，脚本不做猜测。
- release 模式先断言 `git tag --points-at HEAD | grep -qx "$RELEASE_TAG"`，防止用 tag 名构建错提交。

## 5. Jenkins 侧拓扑

| Job | SCM 分支规格 | Script Path | 环境 |
|---|---|---|---|
| `intellect-webui-build-main`（现有） | `*/main` | `Jenkinsfile` | `BUILD_PROFILE=dev` |
| `intellect-webui-release`（新增） | `refs/tags/v*` | `Jenkinsfile.release` | `BUILD_PROFILE=release` |

### 5.1 P0 平台前置：共享流水线支持 tag（Managed File）

不改 Managed File，tag 触发无法成立（会拼出 `*/refs/tags/v0.7.2` 这类非法 spec）。最小改动三处：

1. 检出：`branch` 以 `refs/tags/` 开头时原样使用（不加 `*/`），并跳过 `git check-ref-format --branch`（tag 名不是 branch 名）。
2. 版本：tag 构建时 `IMAGE_VERSION = <tag 去掉 v>`（如 `0.7.2`）；日期标签仍写入 OCI label 与构建报告；非 tag 构建逻辑完全不变。
3. 防重：tag job 关闭 SCM 轮询（`Suppress automatic SCM triggering`），由 Gitee tag push webhook 或手动参数触发，避免 5 分钟轮询重复发版。

实施要求：改动前按 `/var/jenkins_home/backups/jenkins-*` 惯例备份，并在测试 job 上灰度；`*/main` 路径必须零行为变化。

备选 B′（不允许改 Managed File 时）：release job 仍跑 `*/main` + 参数 `RELEASE_TAG`，脚本断言 tag 指向 HEAD；镜像版本只能是日期形态，`vX.Y.Z` 仅作为 OCI label，可追溯性打折，不推荐。

## 6. 产物与标签策略

| 模式 | 镜像 tag | 用途 |
|---|---|---|
| dev | `<日期>-<build>-<sha8>-<jobhash>`（现状） | 开发/测试环境，ArgoCD 可跟踪 |
| release | `<X.Y.Z>`（双架构 manifest 合并后） | 生产 values 固定引用 |

- 同仓 `intellect/intellect-webui`，通过 tag 形状区分来源，不新增 repository、不改 mirror 配置。
- 额外 OCI labels：`ai.intellect.build-profile=source|binary`、`ai.intellect.release-tag=vX.Y.Z`，与现有 `ai.intellect.team-source-sha` 同族。
- 护栏：Helm 生产 values 的 `webui.image.tag` 必须匹配 `^[0-9]+\.[0-9]+\.[0-9]+$`，防止源码镜像进入生产。

## 7. 代码改动清单

### 7.1 intellect-webui

1. `ci/build.sh`
   - 顶部解析 `BUILD_PROFILE`；
   - `dev`：跳过 builder/runtime 镜像拉取、跳过 quartz 与 `server.build` 缓存校验，走 `build_source_image`；
   - `release`：保持现有 Nuitka 流程，仅收敛为函数；
   - `ci-images.txt` 上报逻辑不变。
2. 新增 `Dockerfile.Jenkins-source`（可用 `build-arg` 区分架构）
   - `FROM hub.wust.edu.cn/intellect/intellect-webui-runtime-<arch>-24@sha256:…`（已含 Quartz 离线，无需重建 Node 层）；
   - COPY 源码 + `static/` + `intellect_plugins/`、`intellect_tools/`；
   - `python3 -m venv /apptoo/venv` + `pip install -r requirements.txt` + `pip install <team 源码>[all]`；
   - 入口沿用 `docker_init.bash`（源码模式：`cd /app && python server.py`）。
   - `Dockerfile.intranet` 已是该形态的参考实现，可直接改造。
3. 新增源码镜像验收（`ci/image-checks-source.sh` 或现有脚本分支）：断言 `venv/bin/python -c "import server, api"`、`static/index.html` 存在、`/health` 启动冒烟；源码镜像不含 `server.bin`。
4. `Jenkinsfile` 增加 `environment { BUILD_PROFILE = 'dev' }`；新增 `Jenkinsfile.release`（内容同源 + `release`）。
5. 文档：`docs/ci-dual-arch.md` 增加“双模式”章节与验收口径。

### 7.2 intellect-team（配套）

1. `ci/build.sh`：`dev` 调 `scripts/build-release.sh --rust-only`，`release` 调全量。
2. 一致性约束：`--rust-only` 不生成 `python_tool_server_shim`（`scripts/build-release.sh` 第 225-227 行），dev 镜像不含 Python agent 二进制。因此 **dev 的 webui 必须走进程内 Python 后端**（源码镜像已安装 `team[all]`，`INTELLECT_WEBUI_AGENT_BACKEND=python` 满足），不得依赖 `/opt/data/intellect-agent/bin/intellect-agent`。
3. dev values 中显式设置上述后端参数。

## 8. 验收标准

### dev（main）

- 触发到推送完成 ≤ 20 min；
- 镜像无 `server.bin`、含 `.py` 源码与 venv；
- 容器启动后 `/health` 200、`/intellect/` 302 登录页、静态资源 200；
- OCI label `ai.intellect.build-profile=source`。

### release（tag）

- 打 `vX.Y.Z` → 双架构 manifest 合并为 `X.Y.Z`；
- 镜像内抽查无 `server.py` / `api/` 源码；`readelf` 架构断言通过；
- 生产 values 切 `webui.image.tag=X.Y.Z` 后滚动成功，health 与对话可用。

### 回归

- team：`scripts/run_tests.sh`
- webui：现有 `tests/` 与 `ci/image-checks.sh`

## 9. 回滚与风险

| 风险 | 处置 |
|---|---|
| Managed File 改动波及所有 job | 备份 + 测试 job 灰度 + `*/main` 路径零行为变化 |
| dev 源码镜像被误发生产 | Helm values 校验脚本强制语义化 tag；ArgoCD diff 审查 |
| tag 重复触发造成重复发版 | tag job 关闭轮询，仅 webhook/手动；脚本校验 tag 指向 HEAD |
| dev 镜像缺 Python agent 二进制 | dev 走进程内 Python 后端；release 才用二进制 |
| 源码暴露 | 仅 dev；prod 只接受 release tag |
| 依赖漂移 | 沿用 `requirements.txt` + `ci/export-team-constraints.sh` 锁 |

回滚方式：

- dev：将 job 的 `BUILD_PROFILE` 改回 `release`（或指向旧 Jenkinsfile）即恢复原行为。
- release：停用 tag job；生产 values 回退到上一 release tag。

## 10. 实施顺序

1. **Phase 1（仓库内）**：webui 增加 `BUILD_PROFILE` 与源码镜像路径，main job 使用 `Jenkinsfile` 的 dev 模式；此阶段 tag 仍人工处理。
2. **Phase 2（平台）**：Managed File 支持 tag，新建 `intellect-webui-release` job，打通 `vX.Y.Z`。
3. **Phase 3（team 配套）**：team main 切 `--rust-only`，确认 dev 的 webui 使用进程内 agent 后端。

## 附录 A：Phase 2 实施包（平台侧）

### A1 Managed File `multi-arch-ci` 最小改动

1. 任务 SCM 分支规格为 `refs/...` 时：
   - `git check-ref-format --branch "$CI_BRANCH"` 改为 `git check-ref-format "refs/tags/..."` 形式校验（或对 `refs/` 前缀跳过 branch 校验）；
   - 检出时 `branches: [[name: branch]]` 原样使用，不再拼 `*/`。
2. tag 构建的版本：当 `branch` 匹配 `refs/tags/vX.Y.Z` 时，`IMAGE_VERSION = X.Y.Z`；日期标签仅保留在报告/OCI label。
3. 上述逻辑仅在分支规格以 `refs/` 开头时生效，`*/main` 路径零行为变化。

### A2 新建任务 `intellect-webui-release`

| 配置项 | 值 |
|---|---|
| Pipeline script from SCM | `https://gitee.com/wustbd/intellect-webui.git` |
| 分支规格 | `refs/tags/v*` |
| Script Path | `Jenkinsfile.release`（已落库） |
| 轮询 | **关闭**（Suppress automatic SCM triggering），由 tag push webhook 或手动触发 |
| 参数 | `MULTI_ARCH_TIMEOUT_MINUTES=720`（可选） |

`Jenkinsfile.release` 用 `git describe --tags --exact-match HEAD` 取 tag 并校验 `vX.Y.Z`，通过后注入 `BUILD_PROFILE=release`、`RELEASE_TAG`。

### A3 激活与验收

1. 保存 Managed File 后执行 **Reload Configuration from Disk**（或重启控制器）；
2. 推送测试 tag（如 `v0.0.1-rc1`，验证后删除）→ release job 触发；
3. 验收：双架构 manifest 合并为 `0.0.1-rc1`；镜像 OCI label `ai.intellect.build-profile=binary`、`ai.intellect.release-tag=v0.0.1-rc1`。

> 当前受限：本机无 Jenkins 管理凭据，无法执行 Reload；Managed File 与应用改动尚未应用到控制器，需管理员操作（或授权重启控制器）。

## 附录 B：Phase 3 实施前置（team `--rust-only`）

实测阻塞（2026-11-19）：

- `scripts/build-release.sh --rust-only` 仍产包，但 **不生成** `share/python_tool_server_shim`（脚本 225-227 行按 BUILD_PYTHON 条件生成），包内也没有 `bin/intellect-agent`（Nuitka 产物）。
- 团队镜像定义强依赖上述产物：`Dockerfile.Jenkins-arm64:82-86` COPY `intellect-agent`；`Dockerfile.gateway.Jenkins-arm64:86` COPY `python_tool_server_shim`。
- 因此直接切 `--rust-only` 会让 `intellect-python` 与 `intellect-gateway` 两个镜像构建失败。

结论：Phase 3 需先补 dev 源码镜像（team 版），二选一：

- **B1（推荐）**：新增 `Dockerfile.Jenkins-source`（团队版）：python 镜像改为 `pip install <team 源码>[all]` 的源码运行形态；gateway 的 shim 改为调用源码/直接指向 Rust tool-server。
- **B2**：dev 仍构建完整包（Rust+Nuitka），仅缩短 tag 之外的等待收益有限。

在 B1 落地前，team `ci/build.sh` **不切换** `--rust-only`，避免主流水线失败；webui dev 侧的进程内 Python 后端已由源码镜像满足。
