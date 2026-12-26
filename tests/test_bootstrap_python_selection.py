from pathlib import Path
from unittest.mock import patch

import bootstrap


def test_ensure_python_prefers_agent_venv_when_launcher_cannot_import_webui_deps(
    monkeypatch, tmp_path
):
    """Reuse an agent venv only when it can import the WebUI dependencies."""
    local_python = tmp_path / "webui" / ".venv" / "bin" / "python"
    agent_python = tmp_path / "agent" / "venv" / "bin" / "python"
    agent_python.parent.mkdir(parents=True)
    agent_python.write_text("", encoding="utf-8")

    probes = []

    def fake_can_run(python_exe: str) -> bool:
        probes.append(Path(python_exe))
        return Path(python_exe) == agent_python

    monkeypatch.setattr(bootstrap, "_python_can_run_webui", fake_can_run)

    selected = bootstrap.ensure_python_has_webui_deps(
        str(local_python), tmp_path / "agent"
    )

    assert selected == str(agent_python)
    assert probes == [local_python, agent_python]


def test_ensure_python_fails_loudly_when_no_interpreter_has_webui_deps(
    monkeypatch, tmp_path
):
    """Fail with a clear message instead of starting without WebUI deps."""
    local_python = tmp_path / "webui" / ".venv" / "bin" / "python"
    agent_python = tmp_path / "agent" / "venv" / "bin" / "python"
    agent_python.parent.mkdir(parents=True)
    agent_python.write_text("", encoding="utf-8")

    # Pretend REPO_ROOT/.venv already exists with a python binary so the function
    # skips venv.EnvBuilder.create() entirely.
    monkeypatch.setattr(bootstrap, "REPO_ROOT", tmp_path)
    venv_subdir = tmp_path / ".venv" / "bin"
    venv_subdir.mkdir(parents=True, exist_ok=True)
    (venv_subdir / "python").write_text("", encoding="utf-8")

    monkeypatch.setattr(bootstrap, "_python_can_run_webui", lambda *a, **k: False)
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **k: None)

    try:
        bootstrap.ensure_python_has_webui_deps(str(local_python), tmp_path / "agent")
    except RuntimeError as exc:
        assert "cannot import WebUI dependencies" in str(exc)
    else:
        raise AssertionError("expected RuntimeError")


def test_local_venv_is_created_with_symlinks(monkeypatch, tmp_path):
    """Regression: mise/asdf macOS Pythons need symlinks=True to avoid SIGABRT."""
    local_python = tmp_path / "webui" / ".venv" / "bin" / "python"
    monkeypatch.setattr(bootstrap, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(bootstrap, "_python_can_run_webui", lambda *a, **k: False)
    monkeypatch.setattr(bootstrap.subprocess, "run", lambda *a, **k: None)

    with patch.object(bootstrap.venv, "EnvBuilder") as mock_builder:
        venv_python = tmp_path / ".venv" / "bin" / "python"

        def fake_create(target):
            venv_python.parent.mkdir(parents=True, exist_ok=True)
            venv_python.write_text("", encoding="utf-8")

        mock_builder.return_value.create.side_effect = fake_create

        try:
            bootstrap.ensure_python_has_webui_deps(str(local_python), None)
        except RuntimeError:
            pass  # expected — fake _python_can_run_webui always returns False

        mock_builder.assert_called_once_with(with_pip=True, symlinks=True)


def test_bootstrap_does_not_require_agent_python_or_auto_install():
    """W-4b: launcher must not import run_agent/AIAgent or auto-install the agent."""
    src = Path(bootstrap.__file__).read_text(encoding="utf-8")
    assert "from run_agent" not in src
    assert "AIAgent" not in src
    assert "install_intellect_agent" not in src
    assert "--skip-agent-install" not in src


def test_ensure_python_returns_existing_interpreter_when_webui_deps_ok(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(bootstrap, "_python_can_run_webui", lambda exe: True)
    assert bootstrap.ensure_python_has_webui_deps(str(tmp_path / "python")) == str(
        tmp_path / "python"
    )
