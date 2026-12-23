"""Tests for the RAG knowledge-base catalog endpoint and scope headers."""

from __future__ import annotations

from unittest.mock import MagicMock, patch
from urllib.parse import urlparse

from tests.agent_gate import requires_team


def _capture(handler_path="/api/rag/kb/catalog"):
    import api.routes as routes

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    handler = MagicMock()
    handler.path = handler_path
    with patch.object(routes, "j", side_effect=fake_j):
        handled = routes.handle_get(handler, urlparse(handler_path))
    assert handled is True
    return captured["payload"]


def test_rag_kb_catalog_route_not_swallowed_by_kb_id(monkeypatch):
    import api.routes as routes

    monkeypatch.setattr(routes, "_handle_rag_kb_catalog", lambda _h: True)
    assert routes.handle_get(MagicMock(), urlparse("/api/rag/kb/catalog")) is True


def test_rag_kb_catalog_unavailable_without_gateway(monkeypatch):
    import api.routes as routes

    monkeypatch.setattr(routes, "remote_agent_url", lambda: "")
    payload = _capture()
    assert payload["ok"] is False
    assert payload["available"] is False
    assert payload["personal"] == []
    assert payload["teams"] == []
    assert payload["global"] == []


def test_rag_kb_catalog_classifies_personal_and_global(monkeypatch):
    import api.routes as routes

    monkeypatch.setattr(routes, "remote_agent_url", lambda: "http://gateway")
    rows = [
        {"id": "kb-p", "name": "Private", "visibility": "private",
         "owner_user_id": "mem_1", "doc_num": 2, "chunk_num": 5},
        {"id": "kb-g", "name": "Tenant", "visibility": "tenant",
         "document_count": 3, "chunk_count": 7},
    ]

    def fake_fetch(handler, *, scope_mode="none", scope_type=None, scope_id=None,
                   page_size=200, max_pages=20):
        assert scope_mode == "none"
        return [routes._rag_kb_normalize_kb(row) for row in rows]

    monkeypatch.setattr(routes, "_rag_kb_fetch_kbs", fake_fetch)
    with patch("api.members.resolve_member_id", return_value="mem_1"), \
         patch("api.members._load_config", return_value={}):
        payload = _capture()
    assert payload["available"] is True
    assert [kb["id"] for kb in payload["personal"]] == ["kb-p"]
    assert [kb["id"] for kb in payload["global"]] == ["kb-g"]
    assert payload["global"][0]["doc_num"] == 3
    assert payload["global"][0]["chunk_num"] == 7


@requires_team
def test_rag_kb_catalog_team_group_uses_explicit_scope(monkeypatch):
    import api.routes as routes

    monkeypatch.setattr(routes, "remote_agent_url", lambda: "http://gateway")
    captured = []

    def fake_fetch(handler, *, scope_mode="none", scope_type=None, scope_id=None,
                   page_size=200, max_pages=20):
        captured.append((scope_mode, scope_type, scope_id))
        if scope_type == "team":
            return [routes._rag_kb_normalize_kb({
                "id": "kb-t", "name": "Team KB", "visibility": "team",
                "team_id": scope_id, "doc_num": 1,
            })]
        return []

    monkeypatch.setattr(routes, "_rag_kb_fetch_kbs", fake_fetch)
    store = MagicMock()
    store.list_teams_brief.return_value = [
        {"team_id": "team-a", "display_name": "Team A"},
    ]
    store.list_projects_brief.return_value = []
    store.close = MagicMock()

    with patch("api.members.resolve_member_id", return_value="mem_1"), \
         patch("api.members._load_config", return_value={}), \
         patch("api.members._store", return_value=store), \
         patch("agent.membership.is_members_enabled", return_value=True), \
         patch("agent.membership.is_teams_enabled", return_value=True), \
         patch("agent.membership.is_projects_enabled", return_value=True):
        payload = _capture()
    assert payload["teams"][0]["scope_id"] == "team-a"
    assert payload["teams"][0]["kbs"][0]["id"] == "kb-t"
    assert ("none", None, None) in captured
    assert ("explicit", "team", "team-a") in captured


def test_rag_kb_identity_headers_scope_modes(monkeypatch):
    import api.routes as routes

    handler = MagicMock()
    handler.path = "/api/rag/kb"
    handler.headers = {"X-Intellect-Team": "team-active"}
    with patch("api.members.resolve_member_id", return_value="mem_1"), \
         patch("api.members.resolve_team_id", return_value="team-active"), \
         patch("api.members.resolve_project_id", return_value=None):
        active = routes._rag_kb_identity_headers(handler)
        none_scope = routes._rag_kb_identity_headers(handler, scope_mode="none")
        explicit = routes._rag_kb_identity_headers(
            handler, scope_mode="explicit", scope_type="team", scope_id="team-b"
        )
    assert active.get("X-Intellect-Team") == "team-active"
    assert "X-Intellect-Team" not in none_scope
    assert explicit.get("X-Intellect-Team") == "team-b"
