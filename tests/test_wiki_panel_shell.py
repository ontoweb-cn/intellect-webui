"""Shell tests for Wiki panel HTML/JS registration."""

from pathlib import Path
import json
import re
import subprocess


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


def test_wiki_vault_absolute_url_does_not_duplicate_base_path():
    """已带子路径前缀的 Vault URL 必须保持站点根路径语义。"""
    wiki = read("static/wiki-panel.js")
    match = re.search(
        r"function _wikiVaultAbsUrl\(relativeUrl\) \{.*?\n\}",
        wiki,
        re.DOTALL,
    )
    assert match, "missing _wikiVaultAbsUrl"

    # 使用真实部署形态模拟浏览器：document.baseURI 已经位于 /intellect/。
    # 如果实现错误地去掉开头斜杠，/intellect/vault 会被再次相对拼接为
    # /intellect/intellect/vault，这正是生产环境 Wiki iframe 的故障路径。
    script = f"""
global.document = {{ baseURI: 'https://ai.wust.edu.cn/intellect/' }};
global.location = {{
  href: 'https://ai.wust.edu.cn/intellect/session/demo',
  origin: 'https://ai.wust.edu.cn'
}};
{match.group(0)}
console.log(JSON.stringify([
  _wikiVaultAbsUrl('/intellect/vault/m/member-a/'),
  _wikiVaultAbsUrl('/vault/m/member-a/'),
  _wikiVaultAbsUrl('vault/m/member-a/')
]));
"""
    result = subprocess.run(
        ["node", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(result.stdout) == [
        "https://ai.wust.edu.cn/intellect/vault/m/member-a/",
        "https://ai.wust.edu.cn/vault/m/member-a/",
        "https://ai.wust.edu.cn/intellect/vault/m/member-a/",
    ]
