# WebUI 构建模式手册（dev 源码 / release Nuitka）

面向：发布与运维人员。本手册只描述「构建模式」的用户可见行为，不涉及实现细节。
配套方案：`docs/plans/2026-11-18-ci-source-vs-nuitka-build-modes.md`。

## 1. 两种模式是什么

| 模式 | 触发场景 | 镜像内容 | 目的 |
|---|---|---|---|
| `dev`（默认） | 日常提交到 `main` | Python 源码 + venv + static + team plugins/tools，入口 `python server.py` | 分钟级产出，供开发/测试环境使用 |
| `release` | 打 tag `vX.Y.Z` | 预编译 `server.bin` + static + team plugins/tools，不含源码 | 发版交付，保护源码 |

两种模式产出的镜像使用**同一仓库** `hub.wust.edu.cn/intellect/intellect-webui`，靠标签形态区分：

- `dev`：`<日期>-<构建号>-<提交8>-<任务hash>`（如 `20261119-7-1a2b3c4d-9f8e7d6c5b4a`）
- `release`：语义化版本 `X.Y.Z`（如 `0.7.2`）

生产环境只允许引用语义化版本标签；引用日期标签视为配置错误。

## 2. 日常使用（dev）

1. 向 `main` 提交并推送。
2. Jenkins 自动构建（最长 5 分钟轮询，或 webhook）。
3. 构建完成后镜像以日期标签推送 Harbor。
4. 开发/测试环境按日期标签部署。

预期耗时：分钟级（不含依赖下载时更短）；构建日志出现 `BUILD_PROFILE=dev` 与源码镜像构建步骤。

## 3. 发版（release）

前置：仓库已具备平台对 tag 的支持（方案 Phase 2）。流程：

1. 确认 `main` 为待发布提交。
2. 打 tag 并推送：`git tag vX.Y.Z && git push origin vX.Y.Z`（或仓库脚本 `ci/tag-release.sh vX.Y.Z`）。
3. 触发 release 构建（tag 触发的 job 或任务页手动带 `RELEASE_TAG` 参数）。
4. 构建校验 tag 指向当前提交；不匹配则失败并提示。
5. 产出双架构 `X.Y.Z` 镜像，可用于生产提版。

预期耗时：小时级（Nuitka 全量编译，属发版固定成本）。

## 4. 错误与提示

| 现象 | 含义 | 处理 |
|---|---|---|
| 日志提示 `BUILD_PROFILE 非法` | 注入了不支持的取值 | 只能填 `dev` / `release` |
| 日志提示 `release 模式缺少 RELEASE_TAG` | 未注入 tag 名 | 检查触发参数或任务配置 |
| 日志提示 `RELEASE_TAG 未指向当前提交` | tag 与检出提交不一致 | 确认 tag 打在了要发布的提交上 |
| 误将日期标签用于生产 | 生产引用了 dev 镜像 | 改回语义化版本标签；生产禁止日期标签 |
| 源码镜像被要求“无源码”验收 | 模式选错 | 确认 `BUILD_PROFILE=release` |

## 5. 运维检查清单

- 生产 values 的 `webui.image.tag` 必须匹配 `^[0-9]+\.[0-9]+\.[0-9]+$`。
- `dev` 镜像内部应存在 webui 业务源码（`server.py`、`api/`、`quartz/`）；`release` 镜像不应包含这些业务源码，仅允许版本戳（`api/_version.py`、`_team_source.py`）与 team 扩展脚本（plugins/tools）。
- 任何模式下容器启动后 `/health` 必须 200；`/intellect/` 返回登录跳转。
- 发版失败不得降级为 dev 镜像上生产。

## 6. 与旧行为的差异

| 项 | 旧（单一 Nuitka） | 新 |
|---|---|---|
| main 构建耗时 | 约 6 小时 | 分钟级 |
| main 产物 | 无源码二进制 | 源码镜像 |
| 发版产物 | 无源码二进制 | 不变 |
| 镜像标签 | 日期 | dev=日期；release=`X.Y.Z` |

回滚：将任务的环境变量 `BUILD_PROFILE` 改回 `release`（或指回旧 Jenkinsfile）即可恢复全量 Nuitka 行为。
