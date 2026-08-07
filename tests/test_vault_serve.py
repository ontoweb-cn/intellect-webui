"""End-to-end tests for Quartz vault static serving (pretty URLs)."""

from __future__ import annotations

import io
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import api.routes as routes


class _FakeHandler:
    def __init__(self, path: str):
        self.path = path
        self.wfile = io.BytesIO()
        self.status = None
        self.sent_headers: dict[str, str] = {}

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        self.sent_headers[key] = value

    def end_headers(self):
        pass

    @property
    def body(self) -> str:
        return self.wfile.getvalue().decode("utf-8")


def _seed_member_vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vaults" / "members" / "alice"
    concepts = vault / "concepts"
    concepts.mkdir(parents=True)
    (concepts / "agent-skills.html").write_text(
        "<html><head><title>Agent Skills</title></head><body>ok</body></html>",
        encoding="utf-8",
    )
    (vault / "404.html").write_text(
        "<html><head><title>无法找到</title></head></html>",
        encoding="utf-8",
    )
    return vault


def test_vault_serve_pretty_url_resolves_html(tmp_path, monkeypatch):
    vault = _seed_member_vault(tmp_path)

    monkeypatch.setattr(routes, "_vault_config", lambda: {"routing": "context"})
    monkeypatch.setattr(routes, "_vault_dir_for_scope", lambda _t, _id: vault)
    with patch("api.members.resolve_member_id", return_value="alice"):
        handler = _FakeHandler("/vault/m/alice/concepts/agent-skills")
        parsed = SimpleNamespace(path=handler.path, query="")
        assert routes._handle_vault_serve(handler, parsed) is True

    assert handler.status == 200
    assert handler.sent_headers.get("Content-Type") == "text/html; charset=utf-8"
    title = re.search(r"<title>([^<]+)</title>", handler.body)
    assert title is not None
    assert title.group(1) == "Agent Skills"


def test_vault_serve_explicit_html_extension(tmp_path, monkeypatch):
    vault = _seed_member_vault(tmp_path)

    monkeypatch.setattr(routes, "_vault_config", lambda: {"routing": "context"})
    monkeypatch.setattr(routes, "_vault_dir_for_scope", lambda _t, _id: vault)
    with patch("api.members.resolve_member_id", return_value="alice"):
        handler = _FakeHandler("/vault/m/alice/concepts/agent-skills.html")
        parsed = SimpleNamespace(path=handler.path, query="")
        assert routes._handle_vault_serve(handler, parsed) is True

    assert handler.status == 200
    assert "Agent Skills" in handler.body


def test_vault_serve_missing_page_returns_vault_404(tmp_path, monkeypatch):
    vault = _seed_member_vault(tmp_path)

    monkeypatch.setattr(routes, "_vault_config", lambda: {"routing": "context"})
    monkeypatch.setattr(routes, "_vault_dir_for_scope", lambda _t, _id: vault)
    with patch("api.members.resolve_member_id", return_value="alice"):
        handler = _FakeHandler("/vault/m/alice/concepts/missing-page")
        parsed = SimpleNamespace(path=handler.path, query="")
        assert routes._handle_vault_serve(handler, parsed) is True

    assert handler.status == 200
    assert "无法找到" in handler.body


def test_vault_catalog_url_includes_configured_webui_base_path(monkeypatch):
    """返回给浏览器的 Vault 链接必须位于 INTELLECT_BASE_PATH 下。"""
    monkeypatch.setattr(routes, "BASE_PATH", "/intellect")

    assert routes._vault_url_for_scope("member", "alice") == "/intellect/vault/m/alice/"
    assert routes._vault_url_for_scope("global", None) == "/intellect/vault/"

    monkeypatch.setattr(routes, "BASE_PATH", "")
    assert routes._vault_url_for_scope("member", "alice") == "/vault/m/alice/"
    assert routes._vault_url_for_scope("global", None) == "/vault/"


def test_vault_context_redirect_includes_configured_webui_base_path(monkeypatch):
    """上下文路由跳转必须留在配置后的公开挂载点内。"""
    monkeypatch.setattr(routes, "BASE_PATH", "/intellect")
    monkeypatch.setattr(routes, "_vault_config", lambda: {"routing": "context"})
    monkeypatch.setattr(routes, "_llm_wiki_members_enabled", lambda: True)
    handler = _FakeHandler("/vault/")
    parsed = SimpleNamespace(path=handler.path, query="")

    with (
        patch("api.members.resolve_member_id", return_value="alice"),
        patch("api.members.resolve_project_id", return_value="project-a"),
        patch("api.members.resolve_team_id", return_value=None),
    ):
        assert routes._handle_vault_serve(handler, parsed) is True

    assert handler.status == 302
    assert handler.sent_headers["Location"] == "/intellect/vault/p/project-a/"


def test_vault_html_rewrites_legacy_root_absolute_assets(tmp_path, monkeypatch):
    """切换到子路径部署后，旧 Quartz 构建产物仍应可以直接使用。"""
    vault = tmp_path / "vaults" / "members" / "alice"
    vault.mkdir(parents=True)
    (vault / "index.html").write_text(
        '<link rel="stylesheet" href="/static/vault/index.css">'
        '<script>fetch("/vault/static/contentIndex.json")</script>'
        '<meta property="og:image" content="https://example.test/static/vault/og.png">',
        encoding="utf-8",
    )

    monkeypatch.setattr(routes, "BASE_PATH", "/intellect")
    monkeypatch.setattr(routes, "_vault_config", lambda: {"routing": "context"})
    monkeypatch.setattr(routes, "_vault_dir_for_scope", lambda _t, _id: vault)
    with patch("api.members.resolve_member_id", return_value="alice"):
        handler = _FakeHandler("/vault/m/alice/")
        parsed = SimpleNamespace(path=handler.path, query="")
        assert routes._handle_vault_serve(handler, parsed) is True

    assert 'href="/intellect/vault/index.css"' in handler.body
    assert 'fetch("/intellect/vault/static/contentIndex.json")' in handler.body
    # 外部绝对 URL 不属于 WebUI，不能被当作本地 Vault 路径改写。
    assert "https://example.test/static/vault/og.png" in handler.body


@pytest.mark.parametrize("base_path", ["/intellect", "/tenant~"])
def test_vault_legacy_path_rewrite_is_idempotent(base_path, monkeypatch):
    """已经带部署前缀的 Vault URL 不能被兼容层重复添加前缀。"""
    monkeypatch.setattr(routes, "BASE_PATH", base_path)
    source = (
        f'<a href="{base_path}/vault/">Vault</a>'
        f'<script src="{base_path}/vault/static/prescript.js"></script>'
    ).encode("utf-8")

    assert routes._rewrite_vault_public_paths(source) == source
