from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = (REPO / "build.sh").read_text(encoding="utf-8")
DOCKERFILE = (REPO / "deploy" / "Dockerfile.binary").read_text(encoding="utf-8")
PYTHON_DOCKERFILE = (REPO / "Dockerfile").read_text(encoding="utf-8")
IMAGE_BUILD_SCRIPT = (REPO / "scripts" / "build-image.sh").read_text(encoding="utf-8")
PYTHON_IMAGE_BUILD_SCRIPT = (REPO / "scripts" / "build-python-image.sh").read_text(encoding="utf-8")
INTEWELL_DOCKERFILE = (REPO / "deploy" / "Dockerfile.intewell").read_text(encoding="utf-8")
PYTHON_K8S_MANIFEST = (REPO / "deploy" / "k8s" / "webui-python.yaml").read_text(encoding="utf-8")


def test_nuitka_build_includes_quartz_assets():
    assert '--include-data-dir=quartz="${QUARTZ_DIR}"' in BUILD_SCRIPT
    assert 'QUARTZ_DIR="${INTELLECT_WEBUI_QUARTZ_DIR:-quartz}"' in BUILD_SCRIPT
    assert '"$SCRIPT_DIR/$QUARTZ_DIR/build.sh"' in BUILD_SCRIPT


def test_binary_image_provides_quartz_runtime_dependencies():
    # Node 基础镜像通过可覆盖 ARG 固定到多架构 manifest；实际 FROM 必须引用
    # 该 ARG，不能退回平台专属 amd64 image digest。
    assert "ARG NODE_BASE_IMAGE=node:22-bookworm-slim@sha256:" in DOCKERFILE
    assert "FROM ${NODE_BASE_IMAGE}" in DOCKERFILE
    assert "        git \\\n" in DOCKERFILE
    assert "groupmod --new-name intellect node" in DOCKERFILE
    assert "usermod --login intellect --home /home/intellect --move-home node" in DOCKERFILE
    assert "ENV LANG=en_US.utf8" in DOCKERFILE
    assert "ENV LC_ALL=en_US.utf8" in DOCKERFILE
    assert "ENV PYTHONUTF8=1" in DOCKERFILE
    assert "ENV LC_ALL=C" not in DOCKERFILE


def test_python_image_bundles_offline_quartz_runtime():
    """Python backend 镜像必须在构建阶段固定 Quartz 和 Node，运行时不可临时下载。"""
    assert "AS quartz-runtime" in PYTHON_DOCKERFILE
    assert "ARG QUARTZ_ARCHIVE_URL" in PYTHON_DOCKERFILE
    assert "npm ci --ignore-engines" in PYTHON_DOCKERFILE
    assert "COPY --from=quartz-runtime /usr/local/ /usr/local/" in PYTHON_DOCKERFILE
    assert "COPY --from=quartz-runtime /opt/intellect/quartz" in PYTHON_DOCKERFILE
    assert "COPY --from=intellect_team" in PYTHON_DOCKERFILE
    assert "ENV QUARTZ_OFFLINE=1" in PYTHON_DOCKERFILE
    assert "ENV INTELLECT_WEBUI_AGENT_DIR=/opt/intellect-team" in PYTHON_DOCKERFILE
    assert "ENV INTELLECT_WEBUI_PYTHON=/app/venv/bin/python" in PYTHON_DOCKERFILE


def test_python_image_keeps_quartz_build_templates_in_context():
    """源码镜像不能因 .dockerignore 排除 build.sh 而让 Wiki 首次构建失效。"""
    dockerignore = (REPO / ".dockerignore").read_text(encoding="utf-8")
    assert "quartz/*" in dockerignore
    assert "!quartz/build.sh" in dockerignore
    assert "!quartz/quartz.config.ts" in dockerignore


def test_python_image_build_script_targets_both_cluster_architectures():
    """Python 镜像构建必须显式产出 amd64/arm64 manifest，不能绑定单一架构。"""
    assert "linux/amd64,linux/arm64" in PYTHON_IMAGE_BUILD_SCRIPT
    assert "intellect-webui-python" in PYTHON_IMAGE_BUILD_SCRIPT
    assert '--build-context "intellect_team=${AGENT_STAGE}"' in PYTHON_IMAGE_BUILD_SCRIPT
    assert "--build-arg \"NPM_CONFIG_REGISTRY=" in PYTHON_IMAGE_BUILD_SCRIPT


def test_python_image_context_restores_team_runtime_sources():
    """Team 自带 .dockerignore 不能把 Python 模式所需模块从命名上下文过滤掉。"""
    assert "!agent/**" in PYTHON_IMAGE_BUILD_SCRIPT
    assert "!intellect_cli/**" in PYTHON_IMAGE_BUILD_SCRIPT
    assert "!/run_agent.py" in PYTHON_IMAGE_BUILD_SCRIPT


def test_python_image_uses_configurable_https_debian_mirrors():
    """两个构建阶段都必须使用可覆盖的 HTTPS Debian 源，避免跨架构构建被 HTTP 源阻塞。"""
    assert PYTHON_DOCKERFILE.count(
        "ARG DEBIAN_MIRROR=https://mirrors.aliyun.com/debian"
    ) == 2
    assert PYTHON_DOCKERFILE.count(
        "ARG DEBIAN_SECURITY_MIRROR=https://mirrors.aliyun.com/debian-security"
    ) == 2
    assert "http://mirrors.ustc.edu.cn" not in PYTHON_DOCKERFILE
    assert '--build-arg "DEBIAN_MIRROR=${DEBIAN_MIRROR}"' in PYTHON_IMAGE_BUILD_SCRIPT
    assert (
        '--build-arg "DEBIAN_SECURITY_MIRROR=${DEBIAN_SECURITY_MIRROR}"'
        in PYTHON_IMAGE_BUILD_SCRIPT
    )


def test_quartz_stage_bootstraps_https_with_ca_bundle():
    """Node slim 不含 CA 证书，Quartz 阶段必须先从多架构 Python 基础镜像复制证书。"""
    assert "FROM ${PYTHON_BASE_IMAGE} AS certificate-runtime" in PYTHON_DOCKERFILE
    assert (
        "COPY --from=certificate-runtime /etc/ssl/certs/ca-certificates.crt "
        "/etc/ssl/certs/ca-certificates.crt"
        in PYTHON_DOCKERFILE
    )


def test_python_k8s_deployment_isolated_and_nfs_backed():
    """Python WebUI 使用独立服务、PVC、前缀，并且只引用集群 Secret。"""
    assert "name: intellect-webui-py" in PYTHON_K8S_MANIFEST
    assert "name: intellect-webui-py-data" in PYTHON_K8S_MANIFEST
    assert "storageClassName: nfs-csi" in PYTHON_K8S_MANIFEST
    assert "value: /intellect-python" in PYTHON_K8S_MANIFEST
    assert "path: /intellect-python" in PYTHON_K8S_MANIFEST
    assert "rewrite-target" not in PYTHON_K8S_MANIFEST
    assert "secretKeyRef:" in PYTHON_K8S_MANIFEST
    assert "mkdir -p /home/intellect/.intellect/workspace" in PYTHON_K8S_MANIFEST
    assert "value: CHANGE_ME" not in PYTHON_K8S_MANIFEST
    assert PYTHON_K8S_MANIFEST.count(
        "intellect-webui-python@sha256:2db6f5b4f11066b3c4e468f1f5de22b78291c1f4373180ecfb8a36f185a70fed"
    ) == 2


def test_python_k8s_init_syncs_bundled_skills_into_pvc():
    """Python WebUI 启动时必须把镜像内置 Skill 幂等同步到持久化用户目录。"""
    # initContainer 以 root 身份运行；必须显式指定 Intellect 数据目录和 Team
    # 源码路径，否则同步器会错误写入 /root/.intellect 或无法导入同步模块。
    assert "INTELLECT_HOME=/home/intellect/.intellect" in PYTHON_K8S_MANIFEST
    assert "PYTHONPATH=/opt/intellect-team" in PYTHON_K8S_MANIFEST
    assert "from tools.skills_sync import sync_skills" in PYTHON_K8S_MANIFEST
    assert "sync_skills(quiet=True)" in PYTHON_K8S_MANIFEST


def test_arm64_intewell_image_keeps_full_node_quartz_runtime():
    assert "ARG NODE_BASE_IMAGE=node:22-bookworm-slim@sha256:" in INTEWELL_DOCKERFILE
    assert "FROM ${NODE_BASE_IMAGE} AS runtime" in INTEWELL_DOCKERFILE
    assert "npm ci --ignore-engines" in INTEWELL_DOCKERFILE
    assert "ENV QUARTZ_OFFLINE=1" in INTEWELL_DOCKERFILE
    assert "/opt/intellect/plugins/" in INTEWELL_DOCKERFILE
    assert "/opt/intellect/tools/" in INTEWELL_DOCKERFILE
    assert "${base}/health" in INTEWELL_DOCKERFILE


def test_image_build_bundles_team_python_packages():
    assert "./build.sh --onefile --clean --bundle-agent" in IMAGE_BUILD_SCRIPT


def test_image_build_bundles_team_plugins():
    assert 'AGENT_REPO="${INTELLECT_AGENT_REPO:-${PROJECT_ROOT}/../intellect-team}"' in IMAGE_BUILD_SCRIPT
    assert 'if [ ! -d "$AGENT_REPO/plugins" ]; then' in IMAGE_BUILD_SCRIPT
    # plugins/tools are shipped as tar build contexts (junk excluded) so the
    # whole source trees — .git, __pycache__, *.pyc — do not land in the image.
    assert "tar --exclude='.git' --exclude='__pycache__'" in IMAGE_BUILD_SCRIPT
    assert '--build-context intellect_plugins="${_plugins_ctx}"' in IMAGE_BUILD_SCRIPT
    assert '--build-context intellect_tools="${_tools_ctx}"' in IMAGE_BUILD_SCRIPT
    assert "COPY --from=intellect_plugins / /opt/intellect/plugins/" in DOCKERFILE
    assert "ENV INTELLECT_BUNDLED_PLUGINS=/opt/intellect/plugins" in DOCKERFILE
