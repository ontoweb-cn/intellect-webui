# Spec：ci-source-mode 缺陷清单与修复方案（批准门）

- 日期：2026-11-19
- 方案：`docs/plans/2026-11-18-ci-source-vs-nuitka-build-modes.md`（Phase 1）
- 基线执行：`tests/e2e-tests/results/ci-source-mode/execution-20261119-002842.log`
- 基线结果：**PASS=9 / FAIL=14**

## 1. 缺陷清单（基线实测）

| 编号 | 用例 | 现象 | 性质 |
|---|---|---|---|
| F-SRC-1 | TC-SRC-101/102 | 无源码 Dockerfile、无源码断言脚本，静态门禁失败 | 功能缺失 |
| F-SRC-2 | TC-SRC-201a/301/302 | 默认构建仍拉编译器镜像、执行 Nuitka | 功能缺失 |
| F-SRC-3 | TC-SRC-203/204/205/206 | 无 `BUILD_PROFILE` 校验，非法值/缺 tag/坏 tag 均不拒绝 | 功能缺失 |
| F-SRC-4 | TC-SRC-303/305 | 不产出源码镜像，也无 `build-profile` label | 功能缺失 |
| F-SRC-5 | TC-SRC-403 | release 路径无 `build-profile=binary` label（回归护栏缺失） | 增强 |
| F-SRC-6 | TC-SRC-501 | `ci/image-checks-source.sh` 不存在 | 功能缺失 |
| F-SRC-7 | TC-SRC-601 | `Jenkinsfile` 未声明 `BUILD_PROFILE=dev` | 功能缺失 |

非缺陷（基线即通过）：TC-SRC-103/201/304/401/401a/401b/401c/402/602。

## 2. 修复方案（仅 Phase 1，仓库内）

### 2.1 `ci/build.sh` 双模式

1. 顶部新增：
   ```bash
   BUILD_PROFILE="${BUILD_PROFILE:-dev}"
   RELEASE_TAG="${RELEASE_TAG:-}"
   ```
2. 模式校验（先于任何 docker 调用）：
   - 非 `dev|release` → 退出 1，提示 `BUILD_PROFILE`；
   - `release` 缺 `RELEASE_TAG` → 退出 1；
   - `RELEASE_TAG` 不匹配 `^v[0-9]+\.[0-9]+\.[0-9]+$` → 退出 1；
   - `release` 时 `git tag --points-at HEAD` 不含该 tag → 退出 1，提示 `未指向`。
3. 公共前置校验（env、workspace 守卫、team 克隆、镜像名一致性）两模式共用。
4. `dev` 分支（新增 `build_source_image`）：
   - 不拉 builder/runtime 镜像、不校验 quartz/server.build 缓存；
   - 组装上下文：源码（排除 `.git`/`.env*`/`.venv`/`node_modules`/`server.*`）+ `static/` + `deploy/docker_init.bash` + `Dockerfile.Jenkins-source` + team `plugins/tools`；
   - `docker build --build-arg RUNTIME_BASE_IMAGE=... --build-arg INTELLECT_VERSION=$webui_sha --label ai.intellect.build-profile=source -t "$IMAGE_REF" "$context"`；
   - 运行 `ci/image-checks-source.sh`（本地上下文断言，无需容器）；
   - `printf '%s\n' "$IMAGE_REPOSITORY" > ci-images.txt`。
5. `release` 分支：现有 Nuitka 流程原样保留，仅新增 label `ai.intellect.build-profile=binary` 与 `ai.intellect.release-tag=$RELEASE_TAG`。
6. 版本戳：两模式都写 `api/_version.py`（release 由 Dockerfile COPY 已有的 `server.bin` 流程生成；source 在上下文中生成）。

### 2.2 新增 `Dockerfile.Jenkins-source`

```dockerfile
ARG RUNTIME_BASE_IMAGE=...
FROM ${RUNTIME_BASE_IMAGE}
WORKDIR /apptoo
COPY . /apptoo
RUN python3 -m venv /apptoo/venv \
 && /apptoo/venv/bin/pip install --no-cache-dir -r /apptoo/requirements.txt \
 && /apptoo/venv/bin/pip install --no-cache-dir /apptoo/intellect_team[all] \
 && touch /apptoo/venv/.deps_installed
ARG INTELLECT_VERSION=unknown
RUN mkdir -p /apptoo/api \
 && printf "__version__ = '%s'\n" "$INTELLECT_VERSION" > /apptoo/api/_version.py
COPY deploy/docker_init.bash /intellect_init.bash
RUN chmod 555 /intellect_init.bash && touch /.within_container
ENV ... (与 Dockerfile.Jenkins-* 对齐) ...
EXPOSE 9119
USER root
CMD ["/intellect_init.bash"]
```

- team 源码由 build.sh 预置为上下文 `intellect_team/`（`TEAM_SOURCE_SHA` 对应快照）。
- 复用 `docker_init.bash`（源码模式：`cd /app && python server.py`）。

### 2.3 新增 `ci/image-checks-source.sh`

断言（`IMAGE_ROOT` 可指向上下文/镜像根）：
- `server.py` 存在；
- `api/` 非空；
- `static/` 非空；
- `opt/intellect/plugins` 非空；
  （`opt/intellect/tools` 自 team 8dab7f70 迁出主仓，由 toolkit wheel 进 venv，
  不再断言目录非空；工具层存在性改由 build.sh 的 venv 导入断言保证，F-11）
- **不得存在** `server.bin`。

### 2.4 `Jenkinsfile`

新增：
```groovy
environment { BUILD_PROFILE = 'dev' }
```
release 任务属 Phase 2（平台 tag 支持），本次不新建 job。

## 3. 取舍与风险

| 取舍 | 说明 |
|---|---|
| 只做 Phase 1 | tag 触发依赖 Managed File 改造，本次不越界；release 路径用 harness 回归保护 |
| 源码镜像体积/启动 | 接受；dev 环境不敏感 |
| 依赖安装耗时 | 沿用 `requirements.txt` + team constraints 机制；后续可预装进基底 |
| 生产误用源码镜像 | 本次仅在文档与 harness 层约束；强制校验随 Phase 2 落到 Helm 校验脚本 |

## 4. 验收与产物

- 回归：`bash tests/e2e-tests/fixtures/ci-source-mode/run-selftest.sh` 全 PASS；
- 真实镜像构建（本地 docker，arm64）：`BUILD_PROFILE=dev` 构建源码镜像并启动，`/health` 200；
- 报告：`tests/e2e-tests/reports/REPORT-ci-source-mode-2026-11-19.md`；
- 结果归档：`tests/e2e-tests/results/ci-source-mode/`。

## 5. 请批准

批准后按 §2 实施，并连续执行步骤 6-9（修复 → 审查/构建 → 回归 → 报告归档），中途不再逐项确认。
