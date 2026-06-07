"""Shell tests for Wiki panel HTML/JS registration."""

from pathlib import Path


REPO = Path(__file__).resolve().parent.parent


def read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def test_wiki_panel_html_shell():
    html = read("static/index.html")
    assert 'data-panel="wiki"' in html
    assert 'id="panelWiki"' in html
    assert 'id="mainWiki"' in html
    assert 'id="wikiCatalog"' in html
    assert 'id="wikiVaultFrame"' in html


def test_wiki_panel_js_wired():
    panels = read("static/panels.js")
    wiki = read("static/wiki-panel.js")
    index = read("static/index.html")

    assert "wiki-panel.js" in index
    assert "showing-wiki" in panels or "'wiki'" in panels
    assert "loadWikiPanel" in panels
    assert "function loadWikiPanel" in wiki
    assert "_wikiStopBuildPoll" in wiki
    assert "switchPanel('wiki'" in index or "switchPanel('wiki'" in panels


def test_wiki_panel_styles():
    css = read("static/style.css")
    assert "showing-wiki" in css
    assert ".wiki-vault-frame" in css
    assert ".wiki-build-progress" in css
