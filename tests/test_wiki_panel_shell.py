"""Shell tests for Wiki panel HTML/JS registration."""

from pathlib import Path


REPO = Path(__file__).resolve().parent.parent


def read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def test_wiki_panel_html_shell():
    html = read("static/index.html")
    assert 'data-panel="wiki"' in html
    assert 'id="panelKb"' in html
    assert 'id="mainKb"' in html
    assert 'id="kbSidebarTabs"' in html
    assert 'data-i18n="kb_sidebar_tab_wiki"' in html
    assert 'id="wikiViewerBody"' in html
    assert 'id="ragCatalog"' in html
    assert 'id="ragCreateBtn"' in html
    assert 'id="ragViewerDetail"' in html
    assert 'id="wikiCatalog"' in html
    assert 'id="wikiVaultFrame"' in html
    assert 'static/rag-kb-panel.js' in html


def test_wiki_panel_js_wired():
    panels = read("static/panels.js")
    wiki = read("static/wiki-panel.js")
    index = read("static/index.html")

    assert "wiki-panel.js" in index
    assert "rag-kb-panel.js" in index
    assert index.index('src="static/rag-kb-panel.js') < index.index('src="static/panels.js')
    assert "showing-wiki" in panels or "'wiki'" in panels
    assert "loadWikiPanel" in panels
    assert "function loadWikiPanel" in wiki
    assert "function switchKbSidebarTab" in wiki
    assert "selectFirstRagKb" in wiki
    assert "wikiViewerBody" in wiki
    assert "function _setKbHeaderMode" in wiki
    assert "_setKbHeaderMode('rag')" in wiki
    assert "_setKbHeaderMode('wiki')" in wiki
    assert "panelKb" in panels
    assert "_wikiStopBuildPoll" in wiki
    assert "switchPanel('wiki'" in index or "switchPanel('wiki'" in panels


def test_wiki_panel_styles():
    css = read("static/style.css")
    assert "showing-wiki" in css
    assert "#mainKb" in css
    assert "#mainKb .wiki-viewer-state.main-view-empty" in css
    assert ".kb-sidebar-tab" in css
    assert ".panel-head-btn[hidden]" in css
    assert ".wiki-vault-frame" in css


def test_rag_kb_panel_first_selection_and_i18n():
    rag = read("static/rag-kb-panel.js")
    i18n = read("static/i18n.js")
    ui = read("static/ui.js")
    css = read("static/style.css")
    assert "function selectFirstRagKb" in rag
    assert "function createRagKbForCurrentScope" in rag
    assert "createBtn.style.display = ''" in rag
    assert "showPromptDialog" in rag
    assert "selectOptions" in rag
    assert "appDialogSelect" in ui
    assert "wikiViewerBody" in rag
    assert "onclick=\"createRagKbForScope(" not in rag
    assert "kb_sidebar_tab_wiki: 'WIKI'" in i18n
    assert "rag_kb_create_scope_hint" in i18n
    assert "rag_kb_name_placeholder" in i18n
    assert ".wiki-build-progress" in css
