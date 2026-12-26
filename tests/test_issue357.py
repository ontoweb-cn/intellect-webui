"""
Tests for GitHub issue #357: Docker container fails to start without internet access.

Structural tests — verify Dockerfile and docker_init.bash contain the expected
patterns for pre-installed uv and workspace permission fixes.

Two problems fixed:
1. uv was downloaded at container startup; fails in air-gapped / firewalled environments.
   Fix: pre-install uv in the Docker image at build time (system-wide in /usr/local/bin).
2. workspace directory setup must happen before the server drops privileges;
   bind-mount dirs created by Docker as root are unwritable by intellect.
   Fix: root init mkdir/chown, then runtime verifies access without sudo.
"""
import pathlib
import re

REPO = pathlib.Path(__file__).parent.parent
DOCKERFILE = (REPO / "Dockerfile").read_text(encoding="utf-8")
INIT_SCRIPT = (REPO / "docker_init.bash").read_text(encoding="utf-8")


# ── Dockerfile: uv pre-installed at build time ───────────────────────────────

class TestDockerfileUvPreinstall:

    def test_dockerfile_installs_uv_at_build_time(self):
        """Dockerfile must install uv via the official installer at build time."""
        assert "astral.sh/uv/install.sh" in DOCKERFILE and "UV_INSTALL_DIR=/usr/local/bin" in DOCKERFILE, (
            "Dockerfile must install uv at build time via astral.sh/uv/install.sh "
            "into /usr/local/bin"
        )

    def test_dockerfile_uv_installed_system_wide(self):
        """uv must be installed to a system-wide directory (/usr/local/bin) accessible
        to all users, not to a user-specific ~/.local/bin that another user can't see."""
        # The install command must target /usr/local/bin or use root to install globally
        uv_install_line = next(
            (line for line in DOCKERFILE.splitlines() if "uv/install.sh" in line),
            None,
        )
        assert uv_install_line is not None, "Could not find uv install line in Dockerfile"
        # Must either use UV_INSTALL_DIR pointing to /usr/local/bin, or run as root
        # (so the default install location is accessible to intellect user)
        has_system_dir = "/usr/local/bin" in uv_install_line or "UV_INSTALL_DIR=/usr/local/bin" in DOCKERFILE
        assert has_system_dir, (
            "uv must be installed to /usr/local/bin (system-wide) so intellect user "
            "can find it. Installing as intellecttoo puts it in /home/intellecttoo/.local/bin "
            "which is NOT on intellect's PATH."
        )

    def test_dockerfile_uv_installed_before_copy(self):
        """uv installation must happen before COPY . /apptoo so it's in the image."""
        import re
        uv_pos = DOCKERFILE.find("uv/install.sh")
        # Match COPY regardless of flags (e.g. --chown=...) — only the destination matters.
        m = re.search(r"^COPY\b.*\s/apptoo\b", DOCKERFILE, re.MULTILINE)
        assert uv_pos != -1, "uv install not found in Dockerfile"
        assert m is not None, "COPY ... /apptoo not found in Dockerfile"
        copy_pos = m.start()
        assert uv_pos < copy_pos, "uv must be installed before COPY . /apptoo"

    def test_dockerfile_uv_installed_as_root_or_before_user_switch(self):
        """uv must be installed as root (USER root) to reach /usr/local/bin.
        If installed as intellecttoo, it lands in ~intellecttoo/.local/bin,
        which the intellect user at runtime can't see.
        """
        lines = DOCKERFILE.splitlines()
        uv_line_idx = next(i for i, l in enumerate(lines) if "uv/install.sh" in l)
        # Find the last USER directive before the uv install line
        user_before = None
        for i in range(uv_line_idx - 1, -1, -1):
            if lines[i].strip().startswith("USER "):
                user_before = lines[i].strip().split()[1]
                break
        assert user_before == "root", (
            f"uv install must run as USER root (found USER {user_before!r}). "
            "Installing as intellecttoo puts uv in /home/intellecttoo/.local/bin "
            "which is not accessible to the intellect runtime user."
        )


# ── docker_init.bash: no runtime network/uv download ────────────────────────

class TestInitScriptNoRuntimeDownload:
    """Runtime init must stay offline: uv + venv deps are baked at build time."""

    def test_init_script_does_not_download_uv_at_runtime(self):
        assert "uv/install.sh" not in INIT_SCRIPT, (
            "docker_init.bash must not download uv at runtime; uv is pre-installed "
            "system-wide by the Dockerfile (#357)"
        )

    def test_init_script_does_not_install_packages_at_runtime(self):
        assert "uv pip install" not in INIT_SCRIPT, (
            "docker_init.bash must not run runtime dependency installation; "
            "dependencies are pre-installed into /apptoo/venv at build time"
        )

    def test_init_script_requires_prebuilt_venv_marker(self):
        assert "/app/venv/.deps_installed" in INIT_SCRIPT and "error_exit" in INIT_SCRIPT, (
            "docker_init.bash must require the pre-built /app/venv (.deps_installed) "
            "and fail loudly if it is missing"
        )


# ── docker_init.bash: workspace directory permissions ────────────────────────

class TestWorkspacePermissions:

    def test_workspace_uses_root_init_mkdir(self):
        """docker_init.bash must create missing workspaces during root init.

        Docker auto-creates bind-mount directories as root if they don't exist,
        leaving them unwritable by intellect. The production image no longer
        ships sudo, so root init handles mkdir before dropping privileges.
        """
        root_section = INIT_SCRIPT[
            INIT_SCRIPT.find('if [ "A${whoami}" == "Aroot" ]; then'):
            INIT_SCRIPT.find('exec su')
        ]
        assert 'mkdir -p "$INTELLECT_WEBUI_DEFAULT_WORKSPACE"' in root_section, (
            "docker_init.bash must mkdir the workspace during root init "
            "to handle Docker-created bind-mount dirs (#357)"
        )

    def test_workspace_uses_root_init_chown(self):
        """docker_init.bash must chown the workspace before dropping privileges.

        The server runtime does not have sudo; the privileged init phase may
        chown writable bind mounts, while read-only mounts continue with a warning.
        """
        root_section = INIT_SCRIPT[
            INIT_SCRIPT.find('if [ "A${whoami}" == "Aroot" ]; then'):
            INIT_SCRIPT.find('exec su')
        ]
        assert 'chown intellect:intellect "$INTELLECT_WEBUI_DEFAULT_WORKSPACE"' in root_section, (
            "docker_init.bash must chown the workspace during root init "
            "so the app user can write to it when possible (#357)"
        )

    def test_workspace_mkdir_before_chown(self):
        """Root init mkdir must come before root init chown in docker_init.bash."""
        mkdir_pos = INIT_SCRIPT.find('mkdir -p "$INTELLECT_WEBUI_DEFAULT_WORKSPACE"')
        chown_pos = INIT_SCRIPT.find('chown intellect:intellect "$INTELLECT_WEBUI_DEFAULT_WORKSPACE"')
        assert mkdir_pos != -1, "root init mkdir for workspace not found"
        assert chown_pos != -1, "root init chown for workspace not found"
        assert mkdir_pos < chown_pos, "root init mkdir must come before root init chown"

    def test_workspace_error_exit_on_mkdir_failure(self):
        """Root init mkdir must call error_exit on failure."""
        assert 'mkdir -p "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" || error_exit' in INIT_SCRIPT, (
            "workspace mkdir must call error_exit on failure"
        )

    def test_workspace_write_test_is_conditional_on_writable(self):
        """Write-test must be skipped for read-only workspace mounts (#670).

        The runtime phase must check [ -w "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" ] before
        attempting a write test, so :ro bind-mounts don't crash startup.
        """
        assert '[ -w "$INTELLECT_WEBUI_DEFAULT_WORKSPACE" ]' in INIT_SCRIPT, (
            "docker_init.bash must guard the workspace write-test with [ -w ] "
            "to support read-only workspace mounts (:ro) without crashing (#670)"
        )
        # Read-only path must log a clear message rather than calling error_exit
        assert "read-only workspace is supported" in INIT_SCRIPT, (
            "docker_init.bash must print a clear message when workspace is read-only (#670)"
        )

    def test_init_script_syntax_valid(self):
        """docker_init.bash must pass bash -n syntax check."""
        import subprocess
        result = subprocess.run(
            ["bash", "-n", str(REPO / "docker_init.bash")],
            capture_output=True, text=True
        )
        assert result.returncode == 0, (
            f"docker_init.bash failed bash -n syntax check:\n{result.stderr}"
        )
