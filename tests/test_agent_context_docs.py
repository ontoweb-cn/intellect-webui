from pathlib import Path


def test_root_does_not_shadow_agents_md_with_intellect_context_file():
    repo_root = Path(__file__).resolve().parents[1]

    for name in ("INTELLECT.md", ".intellect.md"):
        assert not (repo_root / name).exists(), (
            f"{name} at the repository root is auto-loaded by Intellect Agent as "
            "project context before AGENTS.md; long human-facing Intellect overview "
            "docs belong under docs/."
        )


def test_why_intellect_doc_remains_linked_from_readme():
    repo_root = Path(__file__).resolve().parents[1]
    readme = (repo_root / "docs" / "README.md").read_text(encoding="utf-8")

    assert (repo_root / "docs" / "why-intellect.md").exists()
    assert "docs/why-intellect.md" in readme
    assert "[INTELLECT.md](INTELLECT.md)" not in readme
