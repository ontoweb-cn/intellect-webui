from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.agent_gate import requires_team


REPO = Path(__file__).resolve().parents[1]


@requires_team
def test_wiki_init_creates_scaffold_global_env(tmp_path, monkeypatch):
    import api.routes as routes

    wiki = tmp_path / "custom-wiki"
    monkeypatch.setenv("WIKI_PATH", str(wiki))

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["status"] = status
        captured["payload"] = payload
        return True

    handler = SimpleNamespace(path="/api/wiki/init")
    monkeypatch.setattr(routes, "j", fake_j)
    monkeypatch.setattr(
        routes,
        "_llm_wiki_tenant_context",
        lambda _h, _p: ("member-1", None, "project-1"),
    )
    monkeypatch.setattr(routes, "_queue_vault_build", lambda _h, _b, **kw: {"queued": False, "ok": True})

    with patch.object(routes, "_vault_config", return_value={"build_trigger": "manual"}):
        routes._handle_wiki_init(handler, {"domain": "Test domain", "trigger_build": True})

    assert captured["status"] == 200
    payload = captured["payload"]
    assert payload["ok"] is True
    assert payload["status"] == "empty"
    assert payload["scope"] == "global"
    assert wiki.is_dir()
    assert (wiki / "SCHEMA.md").is_file()
    assert "Test domain" in (wiki / "SCHEMA.md").read_text(encoding="utf-8")


@requires_team
def test_wiki_init_member_scoped(tmp_path, monkeypatch):
    import api.routes as routes

    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.delenv("WIKI_PATH", raising=False)
    monkeypatch.setattr(routes, "_llm_wiki_active_intellect_home", lambda: tmp_path)

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    handler = SimpleNamespace(path="/api/wiki/init")
    monkeypatch.setattr(routes, "j", fake_j)
    monkeypatch.setattr(
        routes,
        "_llm_wiki_tenant_context",
        lambda _h, _p: ("member-1", None, None),
    )
    monkeypatch.setattr(routes, "_queue_vault_build", lambda _h, _b, **kw: {"queued": True, "ok": True, "job_id": "build_x"})

    with patch.object(routes, "_vault_config", return_value={"build_trigger": "auto"}):
        routes._handle_wiki_init(handler, {"trigger_build": True})

    wiki = tmp_path / "members" / "member-1" / "wiki"
    assert wiki.is_dir()
    assert (wiki / "SCHEMA.md").is_file()
    assert captured["payload"]["scope"] == "member"
    assert captured["payload"]["scope_id"] == "member-1"
    assert "Sensitive" not in repr(captured["payload"])


@requires_team
def test_wiki_init_refuses_existing(tmp_path, monkeypatch):
    import api.routes as routes

    wiki = tmp_path / "members" / "m1" / "wiki"
    wiki.mkdir(parents=True)
    (wiki / "SCHEMA.md").write_text("# existing\n", encoding="utf-8")

    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setattr(routes, "_llm_wiki_active_intellect_home", lambda: tmp_path)
    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["status"] = status
        captured["payload"] = payload
        return True

    monkeypatch.setattr(routes, "j", fake_j)
    monkeypatch.setattr(
        routes,
        "_llm_wiki_tenant_context",
        lambda _h, _p: ("m1", None, None),
    )
    routes._handle_wiki_init(SimpleNamespace(path="/api/wiki/init"), {})

    assert captured["status"] == 400
    assert captured["payload"]["error_code"] == "wiki_already_exists"


@requires_team
def test_wiki_init_single_user_scope_global_legacy_path(tmp_path, monkeypatch):
    """Wiki panel sends scope=global for personal wiki; single-user must not require admin."""
    import api.routes as routes

    wiki = tmp_path / "wiki"
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("WIKI_PATH", str(wiki))
    monkeypatch.setattr(routes, "_llm_wiki_active_intellect_home", lambda: tmp_path)
    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["status"] = status
        captured["payload"] = payload
        return True

    monkeypatch.setattr(routes, "j", fake_j)
    monkeypatch.setattr(
        routes,
        "_llm_wiki_tenant_context",
        lambda _h, _p: (None, None, None),
    )
    monkeypatch.setattr(routes, "_queue_vault_build", lambda _h, _b, **kw: {"queued": False, "ok": True})

    with patch("agent.membership.is_members_enabled", return_value=False), patch.object(
        routes, "_vault_config", return_value={"build_trigger": "manual"}
    ):
        routes._handle_wiki_init(
            SimpleNamespace(path="/api/wiki/init"),
            {"scope": "global", "trigger_build": True},
        )

    assert captured["status"] == 200
    assert captured["payload"]["ok"] is True
    assert wiki.is_dir()
    assert (wiki / "SCHEMA.md").is_file()
    assert captured["payload"]["scope"] == "global"


def test_api_wiki_init_route_registered():
    src = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    assert 'parsed.path == "/api/wiki/init"' in src
    assert "_handle_wiki_init" in src
