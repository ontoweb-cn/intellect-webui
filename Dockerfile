FROM python:3.12-slim

LABEL maintainer="ontoweb"
LABEL description="Intellect Web UI — browser interface for Intellect Agent"

# Proxy support for building behind HTTP proxy.
# Pass via --build-arg: docker build --build-arg HTTP_PROXY=http://proxy:port ...
# These are NOT baked into the image — only used during build.
ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY

# Install system packages
ENV DEBIAN_FRONTEND=noninteractive

# Use USTC Debian mirror for faster installs in China (ARM64/amd64 QEMU builds)
RUN sed -i 's|http://deb.debian.org/debian|http://mirrors.ustc.edu.cn/debian|g' \
    /etc/apt/sources.list.d/debian.sources || true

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
RUN groupadd -g 1024 intellectwebui \
    && useradd -u 1024 -d /home/intellectwebui -g intellectwebui -G users -s /bin/bash -m intellectwebui \
    && mkdir -p /app /uv_cache /workspace \
    && chown -R intellectwebui:intellectwebui /home/intellectwebui /app /uv_cache /workspace \
    && chmod 0755 /home/intellectwebui \
    && chmod 1777 /app /uv_cache /workspace

# Copy the entrypoint script
COPY --chmod=555 intellect-webui/docker_init.bash /intellectwebui_init.bash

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

# Copy intellect-agent source code into the image.
# The init script auto-discovers the agent at /opt/intellect.
COPY --chown=root:root intellect-agent/ /opt/intellect
# Ensure agent source is readable by the runtime user (intellectwebui, uid 1024).
# Without this, rsync inside docker_init.bash fails with Permission denied
# when staging the agent source for `uv pip install`.
RUN chmod -R a+rX /opt/intellect

# Copy intellect-webui source code.
# Frontend assets ship under static/ and index.html references that prefix.
# Keep api/config.py's default INTELLECT_WEBUI_STATIC_DIR=static so /static/*
# resolves in-container; Nuitka onefile builds may override to webui separately.
COPY --chown=root:root intellect-webui/ /apptoo

# ── Pre-install all Python dependencies at BUILD TIME ──────────────────────
# This makes docker run start instantly without internet/PyPI/proxy access.
# The init script will see /app/venv/.deps_installed and skip the runtime
# pip install steps entirely (fast restart path).
RUN if [ -n "${HTTP_PROXY}" ]; then \
        export HTTP_PROXY="${HTTP_PROXY}"; \
        export HTTPS_PROXY="${HTTPS_PROXY}"; \
        export NO_PROXY="${NO_PROXY}"; \
    fi; \
    uv venv /app/venv && \
    VIRTUAL_ENV=/app/venv \
    uv pip install \
        --requirement /apptoo/requirements.txt \
        '/opt/intellect[all]' \
        'hindsight-client>=0.4.22' \
    && touch /app/venv/.deps_installed \
    && chown -R intellectwebui:intellectwebui /app/venv

# Default state directory — required by docker_init.bash, can be overridden at runtime
ENV INTELLECT_WEBUI_STATE_DIR=/home/intellectwebui/.intellect/webui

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
  CMD sh -c 'curl -fsS "http://localhost:${INTELLECT_WEBUI_PORT:-9119}/health" || exit 1'

# docker_init.bash performs root-only bind-mount setup, then drops to intellectwebui
# before starting the WebUI server. The production image does not ship sudo.
USER root
CMD ["/intellectwebui_init.bash"]
