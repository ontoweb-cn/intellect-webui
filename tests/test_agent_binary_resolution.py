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
    monkeypatch.setenv(bridge._RUST_AGENT_BINARY_ENV, "/opt/custom/intellect-agent-rust")
    assert bridge._resolve_binary_path() == "/opt/custom/intellect-agent-rust"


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


def test_bootstrap_agent_discovery_ignores_sibling_checkout(tmp_path, monkeypatch):
    """Install-time discovery must not probe ``../intellect-team`` either.

    ``bootstrap.discover_agent_dir`` used to include ``REPO_ROOT.parent /
    "intellect-team"`` in its candidate list, so an install run next to a
    stale clone silently bound the WebUI to that clone.
    """
    import bootstrap as bootstrap_mod

    fake_repo = tmp_path / "intellect-webui"
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    sibling = tmp_path / "intellect-team"
    sibling.mkdir(parents=True)
    (sibling / "run_agent.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(bootstrap_mod, "REPO_ROOT", fake_repo)
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path / "intellect-home"))
    monkeypatch.delenv("INTELLECT_WEBUI_AGENT_DIR", raising=False)
    monkeypatch.setattr(bootstrap_mod, "_agent_dir_from_intellect_cli", lambda: None)

    assert bootstrap_mod.discover_agent_dir() is None


def test_bootstrap_source_has_no_sibling_probe():
    """Guard: bootstrap.py 不得再出现同级目录探测。"""
    import bootstrap as bootstrap_mod

    source = Path(bootstrap_mod.__file__).read_text(encoding="utf-8")
    assert os.path.join("..", "intellect-team") not in source


def test_config_agent_discovery_ignores_sibling_checkout(tmp_path, monkeypatch):
    """``api.config._discover_agent_dir`` 也不得探测同级 checkout（拆仓 D7）。"""
    from api import config as config_mod

    fake_repo = tmp_path / "intellect-webui"
    fake_repo.mkdir()
    sibling = tmp_path / "intellect-team"
    sibling.mkdir()
    (sibling / "run_agent.py").write_text("", encoding="utf-8")

    monkeypatch.setattr(config_mod, "REPO_ROOT", fake_repo)
    monkeypatch.setattr(config_mod, "get_intellect_home", lambda: tmp_path / "home-a")
    monkeypatch.setattr(
        config_mod, "_platform_default_intellect_home", lambda: tmp_path / "home-b"
    )
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home-c")
    monkeypatch.delenv("INTELLECT_WEBUI_AGENT_DIR", raising=False)

    assert config_mod._discover_agent_dir() is None


def test_config_agent_discovery_ignores_xdg_data_home(tmp_path, monkeypatch):
    """``$XDG_DATA_HOME/intellect-team`` 也不得被当作 agent 安装位。"""
    from api import config as config_mod

    xdg = tmp_path / "xdg"
    pkg = xdg / "intellect-team"
    pkg.mkdir(parents=True)
    (pkg / "run_agent.py").write_text("", encoding="utf-8")

    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    monkeypatch.setattr(config_mod, "get_intellect_home", lambda: tmp_path / "home-a")
    monkeypatch.setattr(
        config_mod, "_platform_default_intellect_home", lambda: tmp_path / "home-b"
    )
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home-c")
    monkeypatch.delenv("INTELLECT_WEBUI_AGENT_DIR", raising=False)

    assert config_mod._discover_agent_dir() is None


def test_config_discovery_only_probes_install_locations(tmp_path, monkeypatch):
    """只允许 3 个安装位参与候选，不得再出现同级/父目录/XDG/系统前缀。"""
    from api import config as config_mod

    seen: list[Path] = []

    def _record(parent):
        seen.append(Path(parent))
        return []

    monkeypatch.setattr(config_mod, "_candidate_agent_dirs", _record)
    monkeypatch.setenv("INTELLECT_WEBUI_AGENT_DIR", str(tmp_path / "explicit"))
    monkeypatch.setattr(config_mod, "get_intellect_home", lambda: tmp_path / "home-a")
    monkeypatch.setattr(
        config_mod, "_platform_default_intellect_home", lambda: tmp_path / "home-b"
    )
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home-c")

    assert config_mod._discover_agent_dir() is None
    assert seen == [tmp_path / "home-a", tmp_path / "home-b", tmp_path / "home-c"]


def _write_intellect_shim(shim: Path, interpreter: Path) -> None:
    shim.parent.mkdir(parents=True, exist_ok=True)
    shim.write_text(f"#!{interpreter}\n", encoding="utf-8")


def test_agent_dir_from_cli_rejects_untrusted_path(tmp_path, monkeypatch):
    """PATH 中的 intellect 指向 home 之外时不得被当作 agent 源码根。"""
    import bootstrap as bootstrap_mod

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    evil = tmp_path / "evil"
    (evil / "venv" / "bin").mkdir(parents=True)
    (evil / "run_agent.py").write_text("", encoding="utf-8")
    shim = tmp_path / "bin" / "intellect"
    _write_intellect_shim(shim, evil / "venv" / "bin" / "python3")

    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.delenv("INTELLECT_HOME", raising=False)
    monkeypatch.setattr(
        bootstrap_mod.shutil, "which", lambda name: str(shim) if name == "intellect" else None
    )

    assert bootstrap_mod._agent_dir_from_intellect_cli() is None


def test_agent_dir_from_cli_accepts_trusted_path(tmp_path, monkeypatch):
    """home 之内的安装位仍可通过 intellect shebang 解析。"""
    import bootstrap as bootstrap_mod

    fake_home = tmp_path / "home"
    install = fake_home / "intellect-team"
    (install / "venv" / "bin").mkdir(parents=True)
    (install / "run_agent.py").write_text("", encoding="utf-8")
    shim = fake_home / "bin" / "intellect"
    _write_intellect_shim(shim, install / "venv" / "bin" / "python3")

    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.delenv("INTELLECT_HOME", raising=False)
    monkeypatch.setattr(
        bootstrap_mod.shutil, "which", lambda name: str(shim) if name == "intellect" else None
    )

    assert bootstrap_mod._agent_dir_from_intellect_cli() == install.resolve()


def test_agent_dir_from_cli_accepts_declared_trusted_root(tmp_path, monkeypatch):
    """系统级安装位可通过 INTELLECT_WEBUI_AGENT_TRUSTED_ROOTS 显式声明。"""
    import bootstrap as bootstrap_mod

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    install = tmp_path / "srv" / "intellect-agent"
    (install / "venv" / "bin").mkdir(parents=True)
    (install / "run_agent.py").write_text("", encoding="utf-8")
    shim = tmp_path / "bin" / "intellect"
    _write_intellect_shim(shim, install / "venv" / "bin" / "python3")

    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.delenv("INTELLECT_HOME", raising=False)
    monkeypatch.setenv("INTELLECT_WEBUI_AGENT_TRUSTED_ROOTS", str(tmp_path))
    monkeypatch.setattr(
        bootstrap_mod.shutil, "which", lambda name: str(shim) if name == "intellect" else None
    )

    assert bootstrap_mod._agent_dir_from_intellect_cli() == install.resolve()


# ── D-22（2026-12-14）：默认名优先新名，兼容别名回退至 2027-06-09 ──────────

def test_default_prefers_new_name_over_legacy_alias(bridge, tmp_path, monkeypatch):
    """PATH 同时存在旧名（旧包）与新名（新包）时，必须解析到新名。"""
    old_dir = tmp_path / "old-pkg"
    new_dir = tmp_path / "new-pkg"
    old_dir.mkdir()
    new_dir.mkdir()
    for d, name in ((old_dir, bridge._LEGACY_BINARY), (new_dir, bridge._DEFAULT_BINARY)):
        binary = d / name
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
    monkeypatch.setenv("PATH", f"{old_dir}{os.pathsep}{new_dir}")
    resolved = bridge._resolve_binary_path()
    assert resolved == str(new_dir / bridge._DEFAULT_BINARY), resolved


def test_legacy_alias_fallback_when_new_name_absent(bridge, tmp_path, monkeypatch):
    """仅有旧名（旧包）时回退解析成功——旧 webui 版本升级窗口内的兼容语义。"""
    legacy_dir = tmp_path / "legacy-pkg"
    legacy_dir.mkdir()
    binary = legacy_dir / bridge._LEGACY_BINARY
    binary.write_text("#!/bin/sh\n")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", str(legacy_dir))
    resolved = bridge._resolve_binary_path()
    assert resolved == str(legacy_dir / bridge._LEGACY_BINARY), resolved
