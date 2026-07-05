# Intellect WebUI — 部署指南

## 目录结构

```
deploy/
├── Dockerfile.binary           # 基于预编译二进制的 Docker 镜像
├── docker_init_binary.bash     # 二进制模式的轻量 entrypoint
├── config-team.docker.yaml     # Team Edition Docker 配置（已有）
├── k8s/                        # K8S 部署 manifests
│   ├── namespace.yaml          # 共用 intellect namespace
│   ├── webui-configmap.yaml    # ConfigMap
│   ├── webui-secret.yaml       # Secret 模板
│   ├── webui-shared-pvc.yaml   # 方式一：共享目录 PVC
│   ├── webui-shared-deployment.yaml  # 方式一：Deployment + Service
│   ├── webui-sse-deployment.yaml     # 方式二：SSE 模式 Deployment + Service
│   └── webui-ingress.yaml      # Ingress（可选）
scripts/
├── build-image.sh              # 编译 + 容器化 + 推送
└── deploy-k8s.sh               # K8S 部署脚本
```

## 快速开始

### 1. 编译 + 容器化 + 推送

```bash
# 仅编译 + 构建镜像（不推送）
./scripts/build-image.sh

# 编译 + 构建 + 推送到阿里云 ACR
./scripts/build-image.sh --tag v1.0.0 --push

# 跳过编译，仅构建镜像（server.bin 已存在）
./scripts/build-image.sh --skip-build --push
```

### 2. K8S 部署

```bash
# 方式一：共享目录模式
./scripts/deploy-k8s.sh --mode shared

# 方式二：SSE 模式
./scripts/deploy-k8s.sh --mode sse

# 预览（不实际 apply）
./scripts/deploy-k8s.sh --mode sse --dry-run

# 卸载
./scripts/deploy-k8s.sh --mode sse --delete
```

## 两种部署模式对比

| 特性 | 方式一：共享目录 | 方式二：SSE |
|------|-----------------|------------|
| Agent 运行位置 | WebUI 容器内（in-process） | intellect-team Gateway |
| 数据共享 | 共享 PVC `/opt/data` | 独立 PVC |
| 网络通信 | 无（同进程） | HTTP/SSE (port 9091) |
| 扩缩容 | 受限（共享存储） | 独立扩缩容 |
| 适用场景 | 本地/小规模部署 | 生产/大规模部署 |
| 前置条件 | 同节点 + 共享 PVC | Gateway 部署完成 |

## 配置说明

### 环境变量

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `INTELLECT_WEBUI_AGENT_BACKEND` | Agent 后端模式 | `python` (shared) / `remote` (sse) |
| `INTELLECT_REMOTE_AGENT_URL` | Gateway SSE 地址 | `http://intellect-gateway.intellect.svc:9091` |
| `INTELLECT_REMOTE_AGENT_TOKEN` | Gateway 鉴权 Token | 可选 |
| `INTELLECT_HOME` | 数据目录 | `/opt/data` |
| `INTELLECT_WEBUI_STATE_DIR` | 状态目录 | `/opt/data/webui` |
| `INTELLECT_WEBUI_PORT` | 监听端口 | `9119` |
| `WANTED_UID` / `WANTED_GID` | 容器用户映射 | `1000` |

### 镜像仓库

- ACR: `crpi-okdl7kgk1p2exqcm.cn-hangzhou.personal.cr.aliyuncs.com/ontoweb/intellect-webui`

### 自建集群注意事项

- **StorageClass**: PVC 使用 `local-path`（Rancher）或自定义 StorageClass
- **Ingress**: 使用 nginx-ingress controller
- **TLS**: 配合 cert-manager 自动签发证书
- **workspace hostPath**: 修改 `webui-*-deployment.yaml` 中的 `hostPath.path` 为实际工作目录
