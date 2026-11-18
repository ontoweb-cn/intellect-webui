# 测试大纲：ci-source-mode（构建模式 dev/release）

- 模块：`ci/build.sh` 构建模式（main 源码 / tag Nuitka）
- 依据：`docs/plans/2026-11-18-ci-source-vs-nuitka-build-modes.md`、`docs/ci-build-modes-manual.md`
- 覆盖策略：静态门禁 × 模式判定 × dev 路径 × release 回归 × 镜像断言 × 任务入口
- 隔离：每用例独立 `mktemp` 沙箱；docker/uv 走桩；不触达真实 Harbor/Jenkins

## 1. 用例组

| 组 | 主题 | 用例 |
|---|---|---|
| G1 | 静态门禁 | TC-SRC-101/102/103 |
| G2 | 模式判定 | TC-SRC-201 ~ 206 |
| G3 | dev 源码路径 | TC-SRC-301 ~ 305 |
| G4 | release 回归 | TC-SRC-401 ~ 403 |
| G5 | 镜像断言 | TC-SRC-501 ~ 504 |
| G6 | 任务入口 | TC-SRC-601 ~ 602 |

## 2. 断言口径

- `dev` 路径：不得拉取 `ci-build` 编译器镜像、不得执行 `build_nuitka_*.sh`、不得读 `server.build` 缓存；必须用 `Dockerfile.Jenkins-source` 构建 `$IMAGE_REF`；必须产出 `ci-images.txt`。
- `release` 路径：与改造前完全一致（拉 builder、执行 Nuitka、用 `Dockerfile.Jenkins-<arch>`）。
- 模式校验：非法值、release 缺 tag、tag 不指向 HEAD 均须退出非 0 并给出可读提示。
- 镜像断言：源码镜像要求 `server.py`/`api/`/`static/`/plugins/tools 齐全且**不含** `server.bin`；二进制镜像断言保持不变。

## 3. 复跑口令

```bash
bash tests/e2e-tests/fixtures/ci-source-mode/run-selftest.sh
```

## 4. 现状差异（步骤 3 双向检视）

| 手册口径 | 代码现状 | 差异 |
|---|---|---|
| dev 默认、分钟级 | `ci/build.sh` 无模式概念，恒 Nuitka | D1 未实现 |
| release 校验 tag 指向 HEAD | 无 | D2 未实现 |
| 源码镜像有 `.py`、无 `server.bin` | 只有二进制 Dockerfile | D3 未实现 |
| 源码镜像断言 | `ci/image-checks.sh` 只断言 `server.bin` | D4 未实现 |
| 生产只允许语义化 tag | 无护栏 | D5 未实现（Phase 2 平台侧） |
