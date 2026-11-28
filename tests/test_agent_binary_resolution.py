"""Agent binary resolution must not depend on sibling checkouts.

Separation plan D7: the WebUI, the Rust agent and the Python agent live in
independent repos. Probing ``../intellect-team/...`` made the WebUI silently
depend on whatever build tree happened to be next to it, which breaks once the
Python side is split into its own repository.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    from api import agent_bridge

    real_file = agent_bridge.__file__
    fake = tmp_path / "intellect-webui" / "api" / "agent_bridge.py"
    fake.parent.mkdir(parents=True)
    fake.write_text("")
    monkeypatch.setattr(agent_bridge, "__file__", str(fake))
    monkeypatch.delenv(agent_bridge._RUST_AGENT_BINARY_ENV, raising=False)
    monkeypatch.delenv(agent_bridge._PYTHON_AGENT_BINARY_ENV, raising=False)
    monkeypatch.delenv("INTELLECT_WEBUI_AGENT_DIR", raising=False)
    yield agent_bridge
    agent_bridge.__file__ = real_file


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_rust_binary_env_override_wins(bridge, monkeypatch):
    monkeypatch.setenv(bridge._RUST_AGENT_BINARY_ENV, "/opt/custom/intellect-team-rust")
    assert bridge._resolve_binary_path() == "/opt/custom/intellect-team-rust"


def test_rust_binary_sibling_target_is_ignored(bridge, tmp_path, monkeypatch):
    """`../intellect-team/target/debug/<bin>` must not be picked up."""
    _exe(tmp_path / "intellect-team" / "target" / "debug" / bridge._DEFAULT_BINARY)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))

    assert bridge._resolve_binary_path() == bridge._DEFAULT_BINARY


def test_rust_binary_uses_path_lookup(bridge, tmp_path, monkeypatch):
    _exe(tmp_path / "bin" / bridge._DEFAULT_BINARY)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))

    assert bridge._resolve_binary_path() == str(tmp_path / "bin" / bridge._DEFAULT_BINARY)


def test_python_agent_env_override_wins(bridge, monkeypatch):
    monkeypatch.setenv(bridge._PYTHON_AGENT_BINARY_ENV, "/opt/agent/bin/intellect-agent")
    assert bridge._resolve_python_agent_binary() == "/opt/agent/bin/intellect-agent"


def test_python_agent_sibling_dist_is_ignored(bridge, tmp_path, monkeypatch):
    """`../intellect-team/dist/release/intellect-agent` must not be picked up."""
    _exe(tmp_path / "intellect-team" / "dist" / "release" / "intellect-agent")
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))

    assert bridge._resolve_python_agent_binary() == bridge._DEFAULT_PYTHON_AGENT_BINARY


def test_python_agent_dir_env_is_used(bridge, tmp_path, monkeypatch):
    agent_dir = tmp_path / "agent-home"
    _exe(agent_dir / "bin" / bridge._DEFAULT_PYTHON_AGENT_BINARY)
    monkeypatch.setenv("INTELLECT_WEBUI_AGENT_DIR", str(agent_dir))

    assert bridge._resolve_python_agent_binary() == str(
        agent_dir / "bin" / bridge._DEFAULT_PYTHON_AGENT_BINARY
    )


def test_no_hardcoded_sibling_reference_remains():
    """Guard: api/ must not mention an intellect-team sibling path again."""
    from api import agent_bridge

    source = Path(agent_bridge.__file__).read_text(encoding="utf-8")
    assert os.path.join("..", "intellect-team") not in source
