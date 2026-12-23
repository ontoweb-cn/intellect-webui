from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import urlparse

import pytest

from tests.agent_gate import requires_team


def _capture_catalog(handler_path="/api/wiki/catalog", query=""):
    import api.routes as routes

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    path = handler_path + (("?" + query) if query else "")
    handler = MagicMock()
    with patch.object(routes, "j", side_effect=fake_j):
        handled = routes.handle_get(handler, urlparse(path))
    assert handled is True
    return captured["payload"]


def test_wiki_catalog_route_registered(monkeypatch):
    import api.routes as routes

    monkeypatch.setattr(routes, "_handle_wiki_catalog", lambda _h, _p: True)
    assert routes.handle_get(MagicMock(), urlparse("/api/wiki/catalog")) is True


@requires_team
def test_wiki_catalog_single_user_personal_matches_status(tmp_path, monkeypatch):
    """Single-user My Wiki must not check wiki/global/ when legacy ~/wiki exists."""
    import api.routes as routes

    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    (wiki_dir / "index.md").write_text("# Home\n", encoding="utf-8")
    (wiki_dir / "entities").mkdir()
    (wiki_dir / "entities" / "note.md").write_text("# Note\n", encoding="utf-8")

    monkeypatch.setenv("WIKI_PATH", str(wiki_dir))
    monkeypatch.setattr(routes, "_llm_wiki_active_intellect_home", lambda: tmp_path)

    with patch("api.members.resolve_member_id", return_value=None), \
         patch("api.members._load_config", return_value={}), \
         patch("agent.membership.is_members_enabled", return_value=False):
        status = routes._build_llm_wiki_status()
        payload = _capture_catalog()

    assert status["status"] == "ready"
    assert payload["personal"]["wiki"]["status"] == "ready"
    assert payload["personal"]["badge"] != "missing"


@requires_team
def test_wiki_catalog_single_user_personal(tmp_path, monkeypatch):
    import api.routes as routes

    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    (wiki_dir / "index.md").write_text("# Home\n", encoding="utf-8")
    vault_dir = tmp_path / "static" / "vault"
    vault_dir.mkdir(parents=True)
    (vault_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    monkeypatch.setattr(routes, "_llm_wiki_active_intellect_home", lambda: tmp_path)
    def fake_resolve_target(**_kwargs):
        return SimpleNamespace(scope="global", scope_id=None, path=wiki_dir, path_source="default")

    monkeypatch.setattr(routes, "_llm_wiki_resolve_target", fake_resolve_target)

    with patch("api.members.resolve_member_id", return_value=None), \
         patch("api.members._load_config", return_value={}), \
         patch("agent.membership.is_members_enabled", return_value=False):
        payload = _capture_catalog()

    assert payload["ok"] is True
    assert payload["personal"]["scope"] == "global"
    assert payload["personal"]["label"] == "My Wiki"
    assert payload["teams"] == []
    assert payload["projects"] == []


@requires_team
def test_wiki_catalog_vault_built_matches_disk(tmp_path, monkeypatch):
    import api.routes as routes

    member_id = "abc123def456"
    wiki_dir = tmp_path / "members" / member_id / "wiki"
    wiki_dir.mkdir(parents=True)
    (wiki_dir / "entities" / "note").mkdir(parents=True)
    (wiki_dir / "entities" / "note" / "index.md").write_text("# Note\n", encoding="utf-8")

    vault_dir = tmp_path / "vaults" / "members" / member_id
    vault_dir.mkdir(parents=True)
    (vault_dir / "index.html").write_text("<html>vault</html>", encoding="utf-8")

    monkeypatch.setattr(routes, "_llm_wiki_active_intellect_home", lambda: tmp_path)
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    with patch("api.members.resolve_member_id", return_value=member_id), \
         patch("api.profiles.get_active_intellect_home", return_value=str(tmp_path)), \
         patch("api.members._load_config", return_value={"members": {"enabled": True}}), \
         patch("api.members._resolve_actor_display_name", return_value="Alice"), \
         patch("agent.membership.is_members_enabled", return_value=True), \
         patch("agent.membership.is_teams_enabled", return_value=False), \
         patch("agent.membership.is_projects_enabled", return_value=False), \
         patch("api.members._store") as mock_store:
        mock_store.return_value.list_teams_brief.return_value = []
        mock_store.return_value.list_projects_brief.return_value = []
        mock_store.return_value.close = MagicMock()
        payload = _capture_catalog()

    assert payload["personal"]["scope"] == "member"
    assert payload["personal"]["scope_id"] == member_id
    assert payload["personal"]["label"] == "Alice"
    assert payload["personal"]["vault"]["built"] is True
    assert payload["personal"]["vault"]["url"] == f"/vault/m/{member_id}/"


@requires_team
def test_wiki_catalog_teams_filtered_by_access(tmp_path, monkeypatch):
    import api.routes as routes

    member_id = "member11111111"
    monkeypatch.setattr(routes, "_llm_wiki_active_intellect_home", lambda: tmp_path)
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    team_row = {"team_id": "acme-eng", "display_name": "Acme Engineering"}

    def access_check(actor, vault_type, vault_id):
        return vault_type == "team" and vault_id == "acme-eng" and actor == member_id

    with patch("api.members.resolve_member_id", return_value=member_id), \
         patch("api.members._load_config", return_value={"members": {"enabled": True}}), \
         patch("api.members._resolve_actor_display_name", return_value="Bob"), \
         patch("agent.membership.is_members_enabled", return_value=True), \
         patch("agent.membership.is_teams_enabled", return_value=True), \
         patch("agent.membership.is_projects_enabled", return_value=False), \
         patch.object(routes, "_vault_access_check", side_effect=access_check), \
         patch("api.members._store") as mock_store:
        mock_store.return_value.list_teams_brief.return_value = [
            team_row,
            {"team_id": "secret-team", "display_name": "Secret"},
        ]
        mock_store.return_value.list_projects_brief.return_value = []
        mock_store.return_value.close = MagicMock()
        payload = _capture_catalog()

    assert len(payload["teams"]) == 1
    assert payload["teams"][0]["scope_id"] == "acme-eng"
    assert payload["teams"][0]["label"] == "Acme Engineering"


def test_build_status_includes_vault_built_and_progress(monkeypatch):
    import api.routes as routes
    import time

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        return True

    job_key = "member:test-member"
    job = {
        "job_id": "build_test123",
        "job_key": job_key,
        "status": "running",
        "scope": "member",
        "scope_id": "test-member",
        "started_at": time.time() - 30,
        "finished_at": None,
        "error": None,
    }
    monkeypatch.setitem(routes._VAULT_BUILD_JOBS, "build_test123", job)
    monkeypatch.setattr(routes, "j", fake_j)
    monkeypatch.setattr(routes, "_vault_built_status", lambda _s, _id: (False, None))

    routes._handle_vault_build_status(
        SimpleNamespace(),
        urlparse("/api/wiki/build/status?scope=member&scope_id=test-member"),
    )

    payload = captured["payload"]
    assert payload["vault_built"] is False
    assert payload["current_job"]["status"] == "running"
    assert isinstance(payload["current_job"]["progress_pct"], int)
    assert 15 <= payload["current_job"]["progress_pct"] <= 90
