"""Test agent backend mode selection and discovery gating.

Validates that ``_INTELLECT_FOUND`` and ``verify_intellect_imports()``
behave correctly for each ``INTELLECT_WEBUI_AGENT_BACKEND`` value:
rust and remote. Legacy ``python`` and retired ``llm-service`` values
fall back to ``remote``.

IMPORTANT: These tests run in a subprocess to achieve clean module isolation.
The real ``~/.intellect/.env`` may set ``INTELLECT_WEBUI_AGENT_BACKEND``,
and ``init_profile_state()`` (called at the end of ``api.config`` import)
overrides ``os.environ`` from that file.  We set ``INTELLECT_HOME`` to a
temp directory so profile init loads no .env override.
"""

import os
import shutil
import subprocess
import tempfile

import pytest
import sys


_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT = os.path.dirname(_HERE)


def _run(backend, agent_dir=None, intellect_home=None):
    """Run a subprocess that imports api.config under the given env and
    returns a dict of the relevant module-level state.

    ``HOME`` / ``USERPROFILE`` are pointed at a throwaway directory so the
    discovery under test never depends on the developer's real home (a real
    ``~/intellect-team`` would otherwise make the assertions non-hermetic).
    """
    fake_home = tempfile.mkdtemp(prefix="intellect-test-home-")
    try:
        env = os.environ.copy()
        env["HOME"] = fake_home
        env["USERPROFILE"] = fake_home
        env["INTELLECT_WEBUI_AGENT_BACKEND"] = backend
        if agent_dir is not None:
            env["INTELLECT_WEBUI_AGENT_DIR"] = agent_dir
        if intellect_home is not None:
            env["INTELLECT_HOME"] = intellect_home

        code = (
            "import os, sys, json\n"
            "import api.config as cfg\n"
            "result = {\n"
            '    "backend": cfg.agent_backend(),\n'
            '    "found": cfg._INTELLECT_FOUND,\n'
            '    "dir": str(cfg._AGENT_DIR) if cfg._AGENT_DIR is not None else None,\n'
            "}\n"
            "ok, missing, errors = cfg.verify_intellect_imports()\n"
            'result["verify_ok"] = ok\n'
            'result["verify_missing"] = list(missing)\n'
            "print(json.dumps(result))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True,
            cwd=_PROJECT, env=env, timeout=15,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Subprocess failed (backend={backend}):\n"
                f"STDERR:\n{proc.stderr[:800]}\n"
                f"STDOUT:\n{proc.stdout[:200]}"
            )
        import json
        return json.loads(proc.stdout.strip().splitlines()[-1])
    finally:
        shutil.rmtree(fake_home, ignore_errors=True)


# ── _INTELLECT_FOUND gating ────────────────────────────────────────────


class TestIntellectFound:
    """_INTELLECT_FOUND reflects whether the configured backend is viable."""

    def test_rust_mode_without_agent_dir(self, tmp_path):
        """Rust mode sets _INTELLECT_FOUND=True even without a Python agent dir."""
        home = tmp_path / "intellect_home"
        home.mkdir()
        result = _run("rust", agent_dir=str(tmp_path / "nonexistent"),
                       intellect_home=str(home))
        assert result["backend"] == "rust"
        assert result["found"] is True, (
            f"Rust mode must set _INTELLECT_FOUND=True; got {result}"
        )

    def test_rust_mode_with_agent_dir(self, tmp_path):
        """When an agent checkout IS present in Rust mode, _AGENT_DIR is still set."""
        agent_dir = tmp_path / "intellect-team"
        agent_dir.mkdir()
        (agent_dir / "run_agent.py").write_text("# stub")
        home = tmp_path / "intellect_home"
        home.mkdir()

        result = _run("rust", agent_dir=str(agent_dir), intellect_home=str(home))

        assert result["backend"] == "rust"
        assert result["found"] is True
        assert result["dir"] is not None
        assert "intellect-team" in result["dir"]

    def test_legacy_python_mode_falls_back_to_remote(self, tmp_path):
        """Legacy python mode is retired and must fall back to remote."""
        home = tmp_path / "intellect_home"
        home.mkdir()
        result = _run("python", agent_dir=str(tmp_path / "nonexistent"),
                      intellect_home=str(home))
        assert result["backend"] == "remote", (
            f"Retired python backend must fall back to remote; got {result}"
        )
        assert result["found"] is True
        assert result["dir"] is None

    def test_retired_llm_service_falls_back_to_remote(self, tmp_path):
        """Retired llm-service backend must fall back to remote."""
        home = tmp_path / "intellect_home"
        home.mkdir()
        result = _run("llm-service", intellect_home=str(home))
        assert result["backend"] == "remote", (
            f"Retired llm-service backend must fall back to remote; got {result}"
        )
        assert result["found"] is True

    def test_remote_mode_unchanged(self, tmp_path):
        """Remote mode _INTELLECT_FOUND=True as before."""
        home = tmp_path / "intellect_home"
        home.mkdir()
        result = _run("remote", intellect_home=str(home))
        assert result["backend"] == "remote"
        assert result["found"] is True
        assert result["dir"] is None


# ── verify_intellect_imports ───────────────────────────────────────────


class TestVerifyIntellectImports:
    """verify_intellect_imports() skips agent imports for non-python backends."""

    def test_rust_mode_skips_imports(self, tmp_path):
        """Rust mode returns (True, [], {}) without importing run_agent."""
        home = tmp_path / "intellect_home"
        home.mkdir()
        result = _run("rust", agent_dir=str(tmp_path / "nonexistent"),
                       intellect_home=str(home))
        assert result["verify_ok"] is True, (
            f"Rust mode must skip imports; got {result}"
        )
        assert result["verify_missing"] == []

    def test_remote_mode_skips_imports(self, tmp_path):
        """Remote mode also skips Python agent imports."""
        home = tmp_path / "intellect_home"
        home.mkdir()
        result = _run("remote", intellect_home=str(home))
        assert result["verify_ok"] is True
        assert result["verify_missing"] == []

    def test_legacy_python_mode_skips_imports(self, tmp_path):
        """Legacy python mode resolves to remote and skips agent imports."""
        agent_dir = tmp_path / "intellect-team"
        agent_dir.mkdir()
        (agent_dir / "run_agent.py").write_text("")
        home = tmp_path / "intellect_home"
        home.mkdir()

        result = _run("python", agent_dir=str(agent_dir), intellect_home=str(home))

        assert result["backend"] == "remote"
        assert result["verify_ok"] is True
        assert result["verify_missing"] == []


# ── Backend selection ──────────────────────────────────────────────────


class TestBackendSelection:
    """agent_backend() resolves correctly for all valid values."""

    def test_default_is_remote(self, tmp_path):
        """When unset, agent_backend() returns 'remote' (WebUI ↔ Gateway over HTTP)."""
        home = tmp_path / "intellect_home"
        home.mkdir()
        env = os.environ.copy()
        env.pop("INTELLECT_WEBUI_AGENT_BACKEND", None)
        env["INTELLECT_HOME"] = str(home)
        code = "import api.config as cfg; print(cfg.agent_backend())"
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True, cwd=_PROJECT, env=env, timeout=10,
        )
        assert proc.stdout.strip() == "remote"

    def test_rust_mode(self, tmp_path):
        home = tmp_path / "intellect_home"
        home.mkdir()
        result = _run("rust", intellect_home=str(home))
        assert result["backend"] == "rust"

    def test_remote_mode(self, tmp_path):
        home = tmp_path / "intellect_home"
        home.mkdir()
        result = _run("remote", intellect_home=str(home))
        assert result["backend"] == "remote"

    def test_invalid_falls_back_to_remote(self, tmp_path):
        home = tmp_path / "intellect_home"
        home.mkdir()
        env = os.environ.copy()
        env["INTELLECT_WEBUI_AGENT_BACKEND"] = "invalid_mode"
        env["INTELLECT_HOME"] = str(home)
        code = "import api.config as cfg; print(cfg.agent_backend())"
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True, text=True, cwd=_PROJECT, env=env, timeout=10,
        )
        assert proc.stdout.strip() == "remote"

    @pytest.mark.parametrize("raw,expected", [
        ("RUST", "rust"),
        ("Remote", "remote"),
        ("Python", "remote"),
        ("  rust  ", "rust"),
        ("\tremote\n", "remote"),
    ])
    def test_case_insensitive_and_whitespace(self, tmp_path, raw, expected):
        """agent_backend() strips whitespace and is case-insensitive."""
        home = tmp_path / "intellect_home"
        home.mkdir()
        result = _run(raw, intellect_home=str(home))
        assert result["backend"] == expected, (
            f"raw={raw!r} should normalize to {expected!r}; got {result['backend']!r}"
        )
