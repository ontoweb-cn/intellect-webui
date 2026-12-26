"""Tests for wiki contribution API (member → global)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.agent_gate import requires_team

pytestmark = requires_team


@pytest.fixture
def wiki_contrib_env(tmp_path, monkeypatch):
    home = tmp_path / "intellect"
    home.mkdir()
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    monkeypatch.setenv("INTELLECT_WEBUI_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir(exist_ok=True)
    return home


def test_validate_contribution_paths(wiki_contrib_env) -> None:
    from intellect_cli.wiki_merge import validate_contribution_page_paths
    from intellect_cli.wiki_scaffold import init_wiki

    wiki = wiki_contrib_env / "members" / "u1" / "wiki"
    init_wiki(wiki, domain="test")
    page = wiki / "entities" / "topic.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text("# Topic\n", encoding="utf-8")
    clean, err = validate_contribution_page_paths(wiki, ["entities/topic.md"])
    assert err is None
    assert clean == ["entities/topic.md"]
    _, err2 = validate_contribution_page_paths(wiki, ["SCHEMA.md"])
    assert err2 is not None


def test_merge_contribution_snapshot(wiki_contrib_env) -> None:
    from intellect_cli.wiki_merge import copy_contribution_snapshot, merge_contribution_snapshot
    from intellect_cli.wiki_scaffold import init_wiki

    member_wiki = wiki_contrib_env / "members" / "u1" / "wiki"
    init_wiki(member_wiki, domain="test")
    page = member_wiki / "entities" / "topic.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text("---\ntitle: T\n---\n\nBody\n", encoding="utf-8")
    cid = "contrib_test123456"
    copy_contribution_snapshot(
        intellect_home=wiki_contrib_env,
        contrib_id=cid,
        source_wiki=member_wiki,
        page_paths=["entities/topic.md"],
        manifest={"id": cid},
    )
    result = merge_contribution_snapshot(
        intellect_home=wiki_contrib_env,
        contrib_id=cid,
        submitter_id="u1",
        page_paths=["entities/topic.md"],
        reviewer_id="admin1",
    )
    assert result.ok
    global_page = wiki_contrib_env / "wiki" / "global" / "entities" / "topic.md"
    assert global_page.is_file()
    text = global_page.read_text(encoding="utf-8")
    assert "promoted_contrib_id" in text
