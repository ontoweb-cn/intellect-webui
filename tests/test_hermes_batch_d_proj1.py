"""PROJ-1 regression tests: project workspace/model/reasoning binding."""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture()
def workspace_env(monkeypatch, tmp_path):
    import api.routes as routes

    root = tmp_path / "allowed"
    root.mkdir()

    def fake_resolve(path):
        p = Path(str(path)).expanduser().resolve()
        if p != root and root not in p.parents:
            raise ValueError("Workspace path is outside trusted roots")
        return p

    monkeypatch.setattr(routes, "resolve_trusted_workspace", fake_resolve)
    return root


def test_valid_binding_fields(workspace_env, tmp_path):
    from api.routes import _apply_project_binding_fields

    ws1 = workspace_env / "proj-a"
    ws1.mkdir()
    proj = {"project_id": "p1"}
    _apply_project_binding_fields(
        proj,
        {
            "workspaces": [str(ws1)],
            "default_workspace": str(ws1),
            "model": "gpt-5",
            "model_provider": "openai",
            "reasoning_effort": "HIGH",
        },
    )
    assert proj["workspaces"] == [str(ws1)]
    assert proj["default_workspace"] == str(ws1)
    assert proj["model"] == "gpt-5"
    assert proj["model_provider"] == "openai"
    assert proj["reasoning_effort"] == "high"


def test_clearing_binding_fields(workspace_env):
    from api.routes import _apply_project_binding_fields

    proj = {
        "workspaces": ["/x"],
        "default_workspace": "/x",
        "model": "m",
        "model_provider": "p",
        "reasoning_effort": "low",
    }
    _apply_project_binding_fields(
        proj,
        {
            "workspaces": [],
            "default_workspace": None,
            "model": "",
            "model_provider": None,
            "reasoning_effort": "default",
        },
    )
    assert proj["workspaces"] == []
    assert proj["default_workspace"] is None
    assert proj["model"] is None
    assert proj["model_provider"] is None
    assert proj["reasoning_effort"] is None


@pytest.mark.parametrize(
    "field,value,needle",
    [
        ("workspaces", "not-a-list", "workspaces"),
        ("workspaces", ["/etc"], ""),
        ("workspaces", ["/tmp"] * 33, "workspaces"),
        ("model", "x" * 129, "model"),
        ("model_provider", "y" * 65, "model_provider"),
        ("reasoning_effort", "ultra", "reasoning_effort"),
        ("default_workspace", 123, "default_workspace"),
    ],
)
def test_invalid_binding_rejected(workspace_env, field, value, needle):
    from api.routes import _apply_project_binding_fields

    proj = {"project_id": "p1"}
    with pytest.raises(ValueError) as exc:
        _apply_project_binding_fields(proj, {field: value})
    if needle:
        assert needle in str(exc.value)


def test_bind_route_ownership_and_session_new_prefill_wiring():
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    sessions = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
    assert 'parsed.path == "/api/projects/bind"' in routes
    bind_idx = routes.index('parsed.path == "/api/projects/bind"')
    bind_block = routes[bind_idx:routes.index('parsed.path == "/api/projects/delete"', bind_idx)]
    assert "require(body, \"project_id\")" in bind_block
    assert "_profiles_match(proj.get(\"profile\"), active_profile)" in bind_block
    assert "bad(handler, \"Project not found\", 404)" in bind_block
    assert "_apply_project_binding_fields(proj, body)" in bind_block

    new_idx = routes.index('parsed.path == "/api/session/new"')
    new_block = routes[new_idx:routes.index('parsed.path == "/api/session/duplicate"', new_idx)]
    assert "_project_binding = next(" in new_block
    assert "default_workspace" in new_block
    assert "_project_binding.get(\"model\")" in new_block
    assert "set_reasoning_effort" not in new_block
    assert "reasoning_effort=_prefill_effort" in new_block

    assert "_projectBinding" in sessions
    assert "_projectBinding.default_workspace" in sessions
    assert "_projectBinding.model" in sessions
