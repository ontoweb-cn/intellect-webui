from __future__ import annotations

import io
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from tests.agent_gate import requires_team
from tests.conftest import TEST_BASE


@requires_team
def test_vault_config_get_returns_merged_defaults(monkeypatch):
    import api.routes as routes

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        return True

    monkeypatch.setattr(routes, "j", fake_j)
    with patch.object(routes, "_vault_config", return_value={"routing": "context", "build_trigger": "auto"}):
        routes._handle_vault_config_get(SimpleNamespace(), SimpleNamespace())

    assert captured["payload"]["routing"] == "context"
    assert captured["payload"]["ok"] is True
    assert "defaults_applied" in captured["payload"]


def test_vault_config_save_rejects_invalid_trigger(monkeypatch):
    import api.routes as routes

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["status"] = status
        return True

    monkeypatch.setattr(routes, "j", fake_j)
    routes._handle_vault_config_save(SimpleNamespace(), {"build_trigger": "nope"})
    assert captured["status"] == 400


@requires_team
def test_vault_config_save_persists_routing(tmp_path, monkeypatch):
    import api.routes as routes

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text("vault:\n  routing: context\n", encoding="utf-8")

    saved = {}

    def fake_load():
        return {"vault": {"routing": "context"}}

    def fake_save(cfg):
        saved["cfg"] = cfg

    monkeypatch.setattr("api.members._load_config", fake_load)
    monkeypatch.setattr("intellect_cli.config.save_config", fake_save)
    monkeypatch.setattr("api.config.reload_config", lambda: None)
    monkeypatch.setattr(routes, "_llm_wiki_members_enabled", lambda: True)

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    monkeypatch.setattr(routes, "j", fake_j)
    routes._handle_vault_config_save(SimpleNamespace(), {"routing": "explicit"})

    assert captured["status"] == 200
    assert captured["payload"]["ok"] is True
    assert saved["cfg"]["vault"]["routing"] == "explicit"


def test_vault_config_save_rejects_invalid_routing(monkeypatch):
    import api.routes as routes

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["status"] = status
        return True

    monkeypatch.setattr(routes, "j", fake_j)
    routes._handle_vault_config_save(SimpleNamespace(), {"routing": "invalid"})

    assert captured["status"] == 400


def test_vault_config_post_route_registered(monkeypatch):
    import api.routes as routes

    body = {"routing": "explicit"}
    payload = json.dumps(body).encode()
    handler = SimpleNamespace(
        path="/api/vault/config",
        headers={"Content-Length": str(len(payload))},
        rfile=io.BytesIO(payload),
    )
    monkeypatch.setattr(routes, "_check_csrf", lambda _h: True)
    monkeypatch.setattr(routes, "_handle_vault_config_save", lambda _h, _b: True)
    assert routes.handle_post(handler, SimpleNamespace(path="/api/vault/config")) is True


def test_vault_config_patch_route_registered(monkeypatch):
    import api.routes as routes

    body = {"routing": "context"}
    payload = json.dumps(body).encode()
    handler = SimpleNamespace(
        path="/api/vault/config",
        headers={"Content-Length": str(len(payload))},
        rfile=io.BytesIO(payload),
    )
    monkeypatch.setattr(routes, "_check_csrf", lambda _h: True)
    monkeypatch.setattr(routes, "_handle_vault_config_save", lambda _h, _b: True)
    assert routes.handle_patch(handler, SimpleNamespace(path="/api/vault/config")) is True


@requires_team
def test_vault_config_http_get_and_post():
    import urllib.request
    import urllib.error

    with urllib.request.urlopen(TEST_BASE + "/api/vault/config", timeout=10) as resp:
        assert resp.status == 200
        data = json.loads(resp.read())
        assert data.get("ok") is True
        assert data.get("routing") in ("context", "explicit")

    # Save a allowed field — build_trigger works in both single-user & multi-user modes
    req = urllib.request.Request(
        TEST_BASE + "/api/vault/config",
        data=json.dumps({"build_trigger": "manual"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.status == 200
        data = json.loads(resp.read())
        assert data.get("ok") is True
        assert data.get("build_trigger") == "manual"

    # Restore default build_trigger
    req2 = urllib.request.Request(
        TEST_BASE + "/api/vault/config",
        data=json.dumps({"build_trigger": "auto"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req2, timeout=10) as resp:
        assert resp.status == 200

    # Routing save is rejected when multi-user mode is not enabled
    req3 = urllib.request.Request(
        TEST_BASE + "/api/vault/config",
        data=json.dumps({"routing": "explicit"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req3, timeout=10) as resp:
            data = json.loads(resp.read())
            # If server has members enabled, routing save should succeed
            assert resp.status == 200
            assert data.get("ok") is True
    except urllib.error.HTTPError as e:
        # Single-user mode: routing save is rejected (expected)
        assert e.code == 400
        body = json.loads(e.read())
        assert "multi-user" in (body.get("error") or "")
