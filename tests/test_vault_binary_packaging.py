from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = (REPO / "build.sh").read_text(encoding="utf-8")
DOCKERFILE = (REPO / "deploy" / "Dockerfile.binary").read_text(encoding="utf-8")
IMAGE_BUILD_SCRIPT = (REPO / "scripts" / "build-image.sh").read_text(encoding="utf-8")
INTEWELL_DOCKERFILE = (REPO / "deploy" / "Dockerfile.intewell").read_text(encoding="utf-8")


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
