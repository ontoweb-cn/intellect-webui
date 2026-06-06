FROM python:3.12-slim

LABEL maintainer="ontoweb"
LABEL description="Intellect Web UI — browser interface for Intellect Agent"

# Install system packages
ENV DEBIAN_FRONTEND=noninteractive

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

COPY --chmod=555 docker_init.bash /intellectwebui_init.bash

RUN touch /.within_container

# Remove APT proxy configuration and clean up APT downloaded files
RUN rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/01proxy \
    && apt-get clean

USER root

# Pre-install uv system-wide so the container doesn't need internet access at runtime.
# Installing as root places uv in /usr/local/bin, available to all users.
# The init script will skip the download when uv is already on PATH.
RUN curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh

COPY --chown=root:root . /apptoo
# The server resolves static assets at <repo_root>/$INTELLECT_WEBUI_STATIC_DIR
# (see api/config.py). The frontend ships under static/, so materialize a
# webui/ copy to match the configured path; otherwise index.html and all
# JS/CSS/icons resolve to a non-existent /app/webui and 404.
RUN cp -r /apptoo/static /apptoo/webui
# Ensure webui static files are accessible at the configured STATIC_DIR path
ENV INTELLECT_WEBUI_STATIC_DIR=webui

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

