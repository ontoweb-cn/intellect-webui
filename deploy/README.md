# Intellect WebUI — 部署指南

## 目录结构

```
deploy/
├── Dockerfile.binary           # 基于预编译二进制的 Docker 镜像（单阶段）
├── Dockerfile.intewell         # INTEWELL 专用多阶段构建（GLIBC ≤ 2.34 兼容）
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
├── build-image.sh              # 编译 + 容器化 + 推送（通用）
├── build-intewell.sh           # INTEWELL 专用构建（多阶段，GLIBC 2.34 兼容）
├── deploy-k8s.sh               # K8S 部署脚本
scripts/
├── build-image.sh              # 编译 + 容器化 + 推送（通用）
├── build-intewell.sh           # INTEWELL 专用构建（多阶段，GLIBC 2.34 兼容）
└── deploy-k8s.sh               # K8S 部署脚本
```

## INTEWELL 集群部署（重要）

### GLIBC 兼容性问题

INTEWELL 集群运行 openEuler (GLIBC **2.34**，aarch64)。如果 `server.bin` 在 Ubuntu 24.04
(GLIB C 2.39) 上编译，运行时会崩溃：

```
/app/server.bin: /lib/aarch64-linux-gnu/libc.so.6: version `GLIBC_2.38' not found
```

### 解决方案：多阶段 Docker 构建

`Dockerfile.intewell` 在构建阶段使用 `python:3.11-slim-bullseye` (GLIBC 2.31)，
确保产出的 `server.bin` 与 INTEWELL 的 GLIBC 2.34 兼容。

```bash
# 1. 拉取基础镜像（需联网，一次性操作）
docker pull --platform linux/arm64 python:3.11-slim-bullseye
docker pull --platform linux/arm64 debian:bookworm-slim

# 2. 构建 INTEWELL 专用镜像
./scripts/build-intewell.sh --tag intewell

# 3. 部署到 INTEWELL
# 方案 A：离线传输
./scripts/build-intewell.sh --tag intewell --save
scp dist/webui-intewell-arm64.tar.gz root@192.168.118.45:/tmp/
ssh root@192.168.118.45 \
  'gunzip -c /tmp/webui-intewell-arm64.tar.gz | \
   ctr -a /run/detscheduler/containerd/containerd.sock -n k8s.io images import -'

# 方案 B：推送到 INTEWELL Registry
./scripts/build-intewell.sh --tag intewell --push

# 4. 更新 Helm 部署
helm upgrade intellect ./deploy/helm/intellect \
  --namespace intellect \
  --reuse-values \
  --set webui.image.tag=intewell
```

### 镜像标签管理

| 标签 | 构建方式 | GLIBC 兼容 | 适用场景 |
|------|---------|-----------|---------|
| `intewell` | Dockerfile.intewell (多阶段) | ≤ 2.34 ✅ | INTEWELL openEuler |
| `airgap` | 旧版本（兼容机器编译） | ≤ 2.34 ✅ | INTEWELL（历史兼容） |
| `glibc-v2` | 旧版本（Debian Trixie） | ≤ 2.34 ✅ | 备选 |
| `latest` | Dockerfile.binary (单阶段) | ≥ 2.38 ❌ | 云端/新版系统 |
