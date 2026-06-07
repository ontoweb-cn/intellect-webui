"""End-to-end tests for Quartz vault static serving (pretty URLs)."""

from __future__ import annotations

import io
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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
