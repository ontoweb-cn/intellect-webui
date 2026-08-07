FROM python:3.12-slim

LABEL maintainer="ontoweb"
LABEL description="Intellect Web UI — browser interface"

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

# Copy intellect-team source for BUILD-TIME dependency installation.
# Stage the agent source into .build-agent-src/ before building:
#   rsync -a --exclude '.git' --exclude 'target' --exclude 'dist' \
#       ../intellect-team/ .build-agent-src/
# The agent source is removed after venv creation — it is NOT shipped in the
# final image; only the pre-built /apptoo/venv/ is retained.
COPY --chown=root:root .build-agent-src /tmp/intellect-team-src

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
