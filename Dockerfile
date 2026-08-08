# Python backend 镜像也必须携带完整的 Quartz/Node 离线运行时。这里使用官方
# Node 多架构镜像作为独立构建阶段，避免在 Python 运行层通过 apt 固定单一
# 架构的 Node 版本；最终镜像只复制 Node 用户态文件和已经安装好的 Quartz。
ARG NODE_BASE_IMAGE=docker.m.daocloud.io/library/node:22-bookworm-slim
ARG PYTHON_BASE_IMAGE=docker.m.daocloud.io/library/python:3.12-slim

# Node bookworm-slim 为缩小体积没有预装 CA bundle，直接切换 HTTPS apt 源会
# 在安装 ca-certificates 之前就失败。复用最终 Python 多架构基础镜像自带的
# 证书文件完成引导，不需要临时退回 HTTP，也不会引入任何平台专属二进制。
FROM ${PYTHON_BASE_IMAGE} AS certificate-runtime

FROM ${NODE_BASE_IMAGE} AS quartz-runtime

ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
ARG QUARTZ_GIT_URL=https://github.com/jackyzha0/quartz.git
ARG QUARTZ_GIT_REF=d25a6eabf96751ffca56f8a8139272def7a65041
ARG QUARTZ_ARCHIVE_URL
ARG NPM_CONFIG_REGISTRY=https://registry.npmmirror.com
ARG DEBIAN_MIRROR=https://mirrors.aliyun.com/debian
ARG DEBIAN_SECURITY_MIRROR=https://mirrors.aliyun.com/debian-security

ENV DEBIAN_FRONTEND=noninteractive

# 证书必须在第一次 apt-get update 之前存在；后续 apt 安装会用 Debian 包
# 更新完整证书集合。该文件是平台无关的 PEM bundle，可同时用于 amd64/arm64。
COPY --from=certificate-runtime /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt

# Quartz 的源码和 npm 依赖只在镜像构建阶段下载一次。构建参数支持使用
# 固定提交归档、国内 npm 镜像和可覆盖的 Debian HTTPS 镜像，运行时由
# QUARTZ_OFFLINE=1 强制禁止回源。security 地址必须先替换，避免被普通
# Debian 地址的前缀规则提前吞掉。
RUN set -eux; \
    for source_file in /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources; do \
        [ -f "${source_file}" ] || continue; \
        sed -i \
            -e "s|https\?://deb.debian.org/debian-security|${DEBIAN_SECURITY_MIRROR}|g" \
            -e "s|https\?://security.debian.org/debian-security|${DEBIAN_SECURITY_MIRROR}|g" \
            -e "s|https\?://deb.debian.org/debian|${DEBIAN_MIRROR}|g" \
            "${source_file}"; \
    done; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl git; \
    rm -rf /var/lib/apt/lists/*; \
    mkdir -p /opt/intellect/quartz/project; \
    cd /opt/intellect/quartz/project; \
    if [ -n "${QUARTZ_ARCHIVE_URL:-}" ]; then \
        curl -fsSL --retry 5 --retry-delay 2 "${QUARTZ_ARCHIVE_URL}" \
            | tar -xz --strip-components=1; \
    else \
        git init; \
        git remote add origin "${QUARTZ_GIT_URL}"; \
        if git fetch --depth 1 origin "${QUARTZ_GIT_REF}"; then :; \
        else git fetch --depth 1 origin; fi; \
        git checkout --detach FETCH_HEAD; \
    fi; \
    npm_attempt=1; \
    until npm ci --ignore-engines --registry "${NPM_CONFIG_REGISTRY}"; do \
        if [ "${npm_attempt}" -ge 5 ]; then \
            echo "npm ci failed after ${npm_attempt} attempts" >&2; exit 1; \
        fi; \
        npm_attempt=$((npm_attempt + 1)); sleep 5; \
    done; \
    npm cache clean --force; \
    rm -rf /root/.npm /opt/intellect/quartz/project/.git

FROM ${PYTHON_BASE_IMAGE}

LABEL maintainer="ontoweb"
LABEL description="Intellect Web UI — browser interface"

# Proxy support for building behind HTTP proxy.
# Pass via --build-arg: docker build --build-arg HTTP_PROXY=http://proxy:port ...
# These are NOT baked into the image — only used during build.
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
ARG DEBIAN_MIRROR=https://mirrors.aliyun.com/debian
ARG DEBIAN_SECURITY_MIRROR=https://mirrors.aliyun.com/debian-security

# Install system packages
ENV DEBIAN_FRONTEND=noninteractive

# Python 运行阶段与 Quartz 阶段使用同一组可覆盖的 HTTPS 镜像参数。
# 同时兼容 Debian 新版 deb822 文件和旧版 sources.list，保证 amd64、arm64
# 基础镜像格式变化时仍能正确替换，并优先处理 security 仓库地址。
RUN set -eux; \
    for source_file in /etc/apt/sources.list /etc/apt/sources.list.d/debian.sources; do \
        [ -f "${source_file}" ] || continue; \
        sed -i \
            -e "s|https\?://deb.debian.org/debian-security|${DEBIAN_SECURITY_MIRROR}|g" \
            -e "s|https\?://security.debian.org/debian-security|${DEBIAN_SECURITY_MIRROR}|g" \
            -e "s|https\?://deb.debian.org/debian|${DEBIAN_MIRROR}|g" \
            "${source_file}"; \
    done

# Make use of apt-cacher-ng if available
RUN if [ "A${BUILD_APT_PROXY:-}" != "A" ]; then \
        echo "Using APT proxy: ${BUILD_APT_PROXY}"; \
        printf 'Acquire::http::Proxy "%s";\n' "$BUILD_APT_PROXY" > /etc/apt/apt.conf.d/01proxy; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates wget gnupg \
    && rm -rf /var/lib/apt/lists/* \
    && apt-get clean

RUN apt-get update -y --fix-missing --no-install-recommends \
    && apt-get install -y --no-install-recommends \
    apt-utils \
    locales \
    ca-certificates \
    curl \
    rsync \
    openssh-client \
    git \
    libstdc++6 \
    xz-utils \
    && apt-get upgrade -y \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# UTF-8
RUN localedef -i en_US -c -f UTF-8 -A /usr/share/locale/locale.alias en_US.UTF-8
ENV LANG=en_US.utf8
ENV LC_ALL=C

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8

WORKDIR /apptoo

# Create the unprivileged runtime user. The entrypoint starts as root only for
# UID/GID alignment and filesystem preparation, then execs the server as this user.
RUN groupadd -g 1000 intellect \
    && useradd -u 1000 -d /home/intellect -g intellect -G users -s /bin/bash -m intellect \
    && mkdir -p /app /uv_cache /workspace \
    && chown -R intellect:intellect /home/intellect /app /uv_cache /workspace \
    && chmod 0755 /home/intellect \
    && chmod 1777 /app /uv_cache /workspace

# Copy the entrypoint script
COPY --chmod=555 docker_init.bash /intellect_init.bash

RUN touch /.within_container

# Remove APT proxy configuration and clean up APT downloaded files
RUN rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/01proxy \
    && apt-get clean

USER root

# Pre-install uv system-wide so the container doesn't need internet access at runtime.
# Installing as root places uv in /usr/local/bin, available to all users.
# The init script will skip the download when uv is already on PATH.
RUN if [ -n "${HTTP_PROXY}" ]; then \
        export HTTP_PROXY="${HTTP_PROXY}"; \
        export HTTPS_PROXY="${HTTPS_PROXY}"; \
    fi; \
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh

# Copy intellect-webui source code.
# Frontend assets ship under static/ and index.html references that prefix.
# Keep api/config.py's default INTELLECT_WEBUI_STATIC_DIR=static so /static/*
# resolves in-container. Nuitka builds (build.sh) also default to static.
COPY --chown=root:root . /apptoo

# 复制构建阶段的 Node/Quartz 运行时。此处不复制 npm 缓存，也不允许启动脚本
# 在运行时执行 npm install；Wiki 首次构建只能使用镜像内的固定依赖。
COPY --from=quartz-runtime /usr/local/ /usr/local/
COPY --from=quartz-runtime /opt/intellect/quartz /opt/intellect/quartz

# Wiki 构建由降权后的 intellect 用户执行，需要能够更新 Quartz 配置、content
# 链接和 public 输出目录；目录内的固定 Node/npm 依赖仍保持只读语义之外的可执行权限。
RUN chown -R intellect:intellect /opt/intellect/quartz \
    && chmod -R u+rwX,go+rX /opt/intellect/quartz

# intellect-team 通过 BuildKit 独立上下文传入，避免其源码被 COPY . 重复写入
# /apptoo。构建脚本会先排除 Git、缓存、.env 和本地产物，再传入该上下文：
#   docker build --build-context intellect_team=.build-agent-src ...
COPY --from=intellect_team --chown=root:root . /tmp/intellect-team-src

# Python backend 的能力探测要求磁盘上存在包含 run_agent.py 的 Team 根目录；
# pip 安装只提供模块，不会满足 WebUI 的 _INTELLECT_FOUND 判定。将同一份
# 已审计源码以只读方式放入固定路径，避免再挂载第三方源码卷。
COPY --from=intellect_team --chown=root:root . /opt/intellect-team

# ── Pre-install ALL Python dependencies at BUILD TIME ──────────────────────
# The venv is placed under /apptoo/ so the K8S seed-app init container copies
# it into the /app emptyDir alongside the application code.  This eliminates
# the need for internet/PyPI access at container startup — the init script
# will see /app/venv/.deps_installed and skip the runtime pip install entirely.
#
# Dependencies installed:
#   1. requirements.txt        — WebUI direct deps (pyyaml, cryptography)
#   2. hindsight-client        — memory provider
#   3. intellect-team[all]    — full agent suite (~220 transitive deps)
#
RUN set -eux; \
    _http_proxy="${HTTP_PROXY:-}"; \
    _https_proxy="${HTTPS_PROXY:-}"; \
    _no_proxy="${NO_PROXY:-}"; \
    if [ -n "$_http_proxy" ]; then \
        export HTTP_PROXY="$_http_proxy"; \
        export HTTPS_PROXY="$_https_proxy"; \
        export NO_PROXY="$_no_proxy"; \
    fi; \
    echo "== Creating venv with pre-installed dependencies"; \
    uv venv /apptoo/venv; \
    VIRTUAL_ENV=/apptoo/venv; \
    export VIRTUAL_ENV; \
    echo "== Installing WebUI requirements"; \
    uv pip install \
        --requirement /apptoo/requirements.txt \
        "hindsight-client>=0.4.22"; \
    echo "== Installing intellect-team[all]"; \
    uv pip install "/tmp/intellect-team-src[all]"; \
    echo "== Cleaning up agent source (not needed at runtime)"; \
    rm -rf /tmp/intellect-team-src; \
    echo "== Marking deps as pre-installed (fast-restart path)"; \
    touch /apptoo/venv/.deps_installed; \
    echo "== Setting ownership"; \
    chown -R intellect:intellect /apptoo/venv; \
    echo "== Pre-install complete"

# Default state directory — required by docker_init.bash, can be overridden at runtime
ENV INTELLECT_WEBUI_STATE_DIR=/home/intellect/.intellect/webui
ENV INTELLECT_WEBUI_AGENT_DIR=/opt/intellect-team
ENV INTELLECT_WEBUI_PYTHON=/app/venv/bin/python
ENV QUARTZ_HOME=/opt/intellect/quartz
ENV QUARTZ_OFFLINE=1

# Bake the git version tag into the image so the settings badge works even
# when .git is not present (it is excluded by .dockerignore).
# CI passes: --build-arg INTELLECT_VERSION=$(git describe --tags --always)
# Local builds that omit the arg get "unknown" as the fallback.
ARG INTELLECT_VERSION=unknown
RUN echo "__version__ = '${INTELLECT_VERSION}'" > /apptoo/api/_version.py

# Default to binding all interfaces (required for container networking)
ENV INTELLECT_WEBUI_HOST=0.0.0.0
ENV INTELLECT_WEBUI_PORT=9119

EXPOSE 9119

# P4-5: improved health check with longer start-period for agent bootstrap
# and tighter retry for faster container restart on failure.
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=2 \
  CMD sh -c 'base="${INTELLECT_BASE_PATH:-}"; [ "$base" = "/" ] && base=""; [ -z "$base" ] || { base="/${base#/}"; base="${base%/}"; }; curl -fsS "http://localhost:${INTELLECT_WEBUI_PORT:-9119}${base}/health" || exit 1'

# docker_init.bash performs root-only bind-mount setup, then drops to intellect
# before starting the WebUI server. The production image does not ship sudo.
USER root
CMD ["/intellect_init.bash"]
