# Build a WebUI image that embeds the already-compiled Intellect Agent runtime.
#
# Build from the intellect-webui repository root:
#
#   docker build \
#     --build-arg AGENT_IMAGE=intellect-agent:compiled \
#     -f docker/compiled/Dockerfile \
#     -t intellect-webui:compiled \
#     .
#
# The AGENT_IMAGE must be a source-reduced image produced by the backend
# repository's docker/compiled/Dockerfile.  This Dockerfile intentionally does
# not copy backend source from an outer workspace.

ARG AGENT_IMAGE=intellect-agent:compiled
FROM ${AGENT_IMAGE} AS runtime

ARG HTTP_PROXY
ARG HTTPS_PROXY
ARG NO_PROXY
ARG APT_MIRROR=
ARG APT_SECURITY_MIRROR=

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    LANG=en_US.utf8 \
    LC_ALL=C

USER root

# WebUI's existing docker_init.bash uses rsync during root-side startup.  The
# compiled Agent image is intentionally minimal and does not include it.
RUN set -eux; \
    if [ -n "${APT_MIRROR}" ]; then \
      apt_security="${APT_SECURITY_MIRROR:-${APT_MIRROR%/}-security}"; \
      for source_file in /etc/apt/sources.list /etc/apt/sources.list.d/*.sources; do \
        [ -e "${source_file}" ] || continue; \
        sed -i \
          -e "s|http://deb.debian.org/debian|${APT_MIRROR%/}|g" \
          -e "s|https://deb.debian.org/debian|${APT_MIRROR%/}|g" \
          -e "s|http://security.debian.org/debian-security|${apt_security%/}|g" \
          -e "s|https://security.debian.org/debian-security|${apt_security%/}|g" \
          -e "s|http://deb.debian.org/debian-security|${apt_security%/}|g" \
          -e "s|https://deb.debian.org/debian-security|${apt_security%/}|g" \
          "${source_file}"; \
      done; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends rsync locales; \
    rm -rf /var/lib/apt/lists/*; \
    localedef -i en_US -c -f UTF-8 -A /usr/share/locale/locale.alias en_US.UTF-8 || true

WORKDIR /apptoo

RUN if ! getent group intellectwebui >/dev/null; then groupadd -g 1024 intellectwebui; fi; \
    if ! id -u intellectwebui >/dev/null 2>&1; then \
      useradd -u 1024 -d /home/intellectwebui -g intellectwebui -G users -s /bin/bash -m intellectwebui; \
    fi; \
    mkdir -p /app /uv_cache /workspace /home/intellectwebui/.intellect; \
    chown -R intellectwebui:intellectwebui /home/intellectwebui /app /uv_cache /workspace; \
    chmod 0755 /home/intellectwebui; \
    chmod 1777 /app /uv_cache /workspace

COPY --chmod=555 docker_init.bash /intellectwebui_init.bash
RUN touch /.within_container

# Copy the WebUI repository only.  The backend runtime is inherited from
# AGENT_IMAGE at /opt/intellect and should already be source-reduced.
COPY --chown=root:root . /apptoo

# The compiled Agent venv is the only Python runtime that can import the
# run_agent.cpython-313-*.so extensions.  Install WebUI-only dependencies into
# that venv and let docker_init.bash reuse it through /app/venv.
RUN set -eux; \
    if [ -n "${HTTP_PROXY:-}" ]; then \
      export HTTP_PROXY="${HTTP_PROXY:-}" HTTPS_PROXY="${HTTPS_PROXY:-}" NO_PROXY="${NO_PROXY:-}"; \
    fi; \
    uv pip install --python /opt/intellect/.venv/bin/python \
      --requirement /apptoo/requirements.txt \
      'hindsight-client>=0.4.22' \
      'redis>=5,<6'; \
    touch /opt/intellect/.venv/.deps_installed; \
    chmod -R a+rX /opt/intellect /opt/intellect/.venv; \
    rm -rf /app/venv; \
    ln -s /opt/intellect/.venv /app/venv

ARG INTELLECT_VERSION=unknown
RUN echo "__version__ = '${INTELLECT_VERSION}'" > /apptoo/api/_version.py

ENV INTELLECT_HOME=/home/intellectwebui/.intellect \
    INTELLECT_WEBUI_AGENT_DIR=/opt/intellect \
    INTELLECT_WEBUI_STATE_DIR=/home/intellectwebui/.intellect/webui \
    INTELLECT_WEBUI_HOST=0.0.0.0 \
    INTELLECT_WEBUI_PORT=9119 \
    INTELLECT_WEBUI_DEFAULT_WORKSPACE=/workspace \
    PYTHONPATH=/app:/opt/intellect \
    PATH=/opt/intellect/.venv/bin:/home/intellectwebui/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

EXPOSE 9119

HEALTHCHECK --interval=15s --timeout=5s --start-period=45s --retries=2 \
  CMD sh -c 'curl -fsS "http://localhost:${INTELLECT_WEBUI_PORT:-9119}/health" || exit 1'

# Reset the Agent image's s6 entrypoint; WebUI uses its own init script.
ENTRYPOINT []
CMD ["/intellectwebui_init.bash"]
