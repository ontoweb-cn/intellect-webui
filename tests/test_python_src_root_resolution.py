"""Path contract for the Rust backend's Python source root.

The Rust agent spawns ``python -m python_tool_server`` and relies on
``INTELLECT_PYTHON_SRC_ROOT`` to make that package importable. These tests
pin the resolution order and the explicit-failure behaviour of the WebUI
helper that fills that env var.
"""

import logging
from pathlib import Path

import pytest


@pytest.fixture
def isolated_streaming(tmp_path, monkeypatch):
    """Point ``api.streaming.__file__`` at a temp WebUI checkout."""
    from api import streaming

    real_file = streaming.__file__
    isolated = tmp_path / "intellect-webui" / "api" / "streaming.py"
    isolated.parent.mkdir(parents=True)
    isolated.write_text("")
    monkeypatch.setattr(streaming, "__file__", str(isolated))
    monkeypatch.delenv("INTELLECT_PYTHON_SRC_ROOT", raising=False)
    yield streaming
    streaming.__file__ = real_file


def _make_src_root(parent: Path, name: str = "intellect-team") -> Path:
    root = parent / name
    package = root / "python_tool_server"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    return root


def test_explicit_env_var_wins(tmp_path, monkeypatch, isolated_streaming):
    root = _make_src_root(tmp_path)
    monkeypatch.setenv("INTELLECT_PYTHON_SRC_ROOT", str(root))

    assert isolated_streaming._resolve_python_src_root() == str(root)


def test_explicit_env_var_without_package_warns(tmp_path, monkeypatch, caplog, isolated_streaming):
    missing = tmp_path / "missing"
    monkeypatch.setenv("INTELLECT_PYTHON_SRC_ROOT", str(missing))

    with caplog.at_level(logging.WARNING):
        resolved = isolated_streaming._resolve_python_src_root()

    assert resolved == str(missing)
    assert "python_tool_server/__init__.py" in caplog.text


def test_sibling_checkout_is_ignored(tmp_path, caplog, isolated_streaming):
    """No implicit sibling scan: repos are independent (separation plan D7).

    A checkout that merely sits next to the WebUI must not become the runtime
    dependency — it hid deployment breakage and disappears when the Python repo
    is split out.
    """
    _make_src_root(tmp_path)

    with caplog.at_level(logging.WARNING):
        assert isolated_streaming._resolve_python_src_root() is None

    assert "INTELLECT_PYTHON_SRC_ROOT" in caplog.text


def test_missing_root_logs_actionable_hint(caplog, isolated_streaming):
    with caplog.at_level(logging.WARNING):
        assert isolated_streaming._resolve_python_src_root() is None

    assert "INTELLECT_PYTHON_SRC_ROOT" in caplog.text
    assert "python_tool_server" in caplog.text


def test_src_root_requires_package_init(tmp_path, isolated_streaming):
    """A directory without the package marker is not a valid source root."""
    (tmp_path / "intellect-team" / "python_tool_server").mkdir(parents=True)

    assert isolated_streaming._resolve_python_src_root() is None
