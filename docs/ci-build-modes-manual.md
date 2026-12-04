# WebUI 构建模式手册（dev / release 统一源码镜像）

面向：发布与运维人员。本手册只描述「构建模式」的用户可见行为，不涉及实现细节。

> 2026-12-04 起：开发与生产**都不做原生编译**，统一交付「Python 源码后端 + 静态前端」
> 的源码镜像。`dev` 与 `release` 只差版本号来源与发布节奏，镜像内容同构。

## 1. 两种模式是什么

| 模式 | 触发场景 | 镜像内容 | 目的 |
|---|---|---|---|
| `dev`（默认） | 日常提交到 `main` | Python 源码 + venv + static + team plugins/tools，入口 `python server.py` | 分钟级产出，供开发/测试环境使用 |
| `release` | 打 tag `vX.Y.Z` | 同 dev（源码 + static + team 扩展），额外校验 tag 指向并打 release 标签 | 生产交付 |

两种模式产出的镜像使用**同一仓库** `hub.wust.edu.cn/intellect/intellect-webui`，靠标签形态区分：

- `dev`：`<日期>-<构建号>-<提交8>-<任务hash>`（如 `20261119-7-1a2b3c4d-9f8e7d6c5b4a`）
- `release`：语义化版本 `X.Y.Z`（如 `0.7.5`）

生产环境只允许引用语义化版本标签；引用日期标签视为配置错误。

## 2. 日常使用（dev）

1. 向 `main` 提交并推送。
2. Jenkins 自动构建（最长 5 分钟轮询，或 webhook）。
3. 构建完成后镜像以日期标签推送 Harbor。
4. 开发/测试环境按日期标签部署。

预期耗时：分钟级；构建日志出现 `BUILD_PROFILE=dev` 与源码镜像构建步骤。

## 3. 发版（release）

前置：release 任务的 Git SCM 分支规格为 `${TAG_REF}`（手动/ webhook 传入 `refs/tags/vX.Y.Z`），
Script Path 为 `Jenkinsfile.release`（或单架构入口 `ci/arm-only-release.Jenkinsfile`）。

1. 确认 `main` 为待发布提交。
2. 打 tag 并推送：`git tag vX.Y.Z && git push origin vX.Y.Z`（或仓库脚本 `ci/tag-release.sh vX.Y.Z`）。
3. 触发 release 构建并传 `TAG_REF=refs/tags/vX.Y.Z`。
4. 构建校验 tag 指向当前提交；不匹配则失败并提示。
5. 产出 `X.Y.Z` 镜像（源码形态），可用于生产提版。

预期耗时：分钟级（与 dev 同一条构建路径，无编译步骤）。

## 4. 错误与提示

| 现象 | 含义 | 处理 |
|---|---|---|
| 日志提示 `BUILD_PROFILE 非法` | 注入了不支持的取值 | 只能填 `dev` / `release` |
| 日志提示 `release 模式缺少 RELEASE_TAG` | 未注入 tag 名 | 检查触发参数或任务配置 |
| 日志提示 `RELEASE_TAG 未指向当前提交` | tag 与检出提交不一致 | 确认 tag 打在了要发布的提交上 |
| 误将日期标签用于生产 | 生产引用了 dev 镜像 | 改回语义化版本标签；生产禁止日期标签 |
| 日志提示 `缺少 Dockerfile.Jenkins-source` | 仓库被裁剪或切错分支 | 确认 checkout 到含该文件的 tag/分支 |

## 5. 运维检查清单

- 生产 values 的 `webui.image.tag` 必须匹配 `^[0-9]+\.[0-9]+\.[0-9]+$`。
- 任何模式下镜像内都应存在 webui 业务源码（`server.py`、`api/`、`static/`）与
  版本戳 `api/_version.py`；已不再有 `server.bin` 形式的二进制产物。
- 容器启动后 `/health` 必须 200；`/intellect/` 返回登录跳转。
- 发版失败不得降级为 dev 镜像上生产。

## 6. 与旧行为的差异

| 项 | 旧（release=Nuitka） | 新 |
|---|---|---|
| main 构建 | 源码镜像（分钟级） | 不变 |
| 发版构建 | Nuitka 全量编译（小时级） | 源码镜像（分钟级） |
| 发版产物 | 无源码 `server.bin` | 与 dev 同构的源码镜像 |
| 镜像标签 | dev=日期；release=`X.Y.Z` | 不变 |
| amd64 agent 依赖 | 需要把工作区 bind 进编译容器 | 不需要（docker build 用目录上下文） |
