"""Vault static file resolution — Quartz pretty URLs without .html extension."""

from pathlib import Path

from api.routes import _vault_resolve_static_file


def test_vault_resolve_index(tmp_path: Path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "index.html").write_text("<html>home</html>", encoding="utf-8")
    resolved = _vault_resolve_static_file(vault, "")
    assert resolved is not None
    assert resolved.name == "index.html"


def test_vault_resolve_pretty_html(tmp_path: Path):
    vault = tmp_path / "vault"
    concepts = vault / "concepts"
    concepts.mkdir(parents=True)
    (concepts / "agent-skills.html").write_text("<html>skills</html>", encoding="utf-8")
    resolved = _vault_resolve_static_file(vault, "concepts/agent-skills")
    assert resolved is not None
    assert resolved.name == "agent-skills.html"


def test_vault_resolve_folder_index(tmp_path: Path):
    vault = tmp_path / "vault"
    concepts = vault / "concepts"
    concepts.mkdir(parents=True)
    (concepts / "index.html").write_text("<html>folder</html>", encoding="utf-8")
    resolved = _vault_resolve_static_file(vault, "concepts")
    assert resolved is not None
    assert resolved.name == "index.html"


def test_vault_resolve_missing(tmp_path: Path):
    vault = tmp_path / "vault"
    vault.mkdir()
    assert _vault_resolve_static_file(vault, "concepts/missing") is None
