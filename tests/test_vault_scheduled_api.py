from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.agent_gate import requires_team

pytestmark = requires_team


def test_vault_config_get_includes_scheduler(monkeypatch):
    import api.routes as routes

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        return True

    monkeypatch.setattr(routes, "j", fake_j)
    with patch.object(routes, "_vault_config", return_value={"build_trigger": "scheduled", "build_schedule": "0 * * * *"}):
        with patch("intellect_cli.vault_build.get_scheduler_status", return_value={"active": True, "next_tick_estimate": "2026-06-07T12:00:00Z"}):
            routes._handle_vault_config_get(SimpleNamespace(), SimpleNamespace())

    assert captured["payload"]["scheduler"]["active"] is True


def test_vault_config_save_accepts_build_trigger(tmp_path, monkeypatch):
    import api.routes as routes

    saved = {}

    def fake_load():
        return {"vault": {"routing": "context", "build_trigger": "auto"}}

    def fake_save(cfg):
        saved["cfg"] = cfg

    monkeypatch.setattr("api.members._load_config", fake_load)
    monkeypatch.setattr("intellect_cli.config.save_config", fake_save)
    monkeypatch.setattr("api.config.reload_config", lambda: None)

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["status"] = status
        captured["payload"] = payload
        return True

    monkeypatch.setattr(routes, "j", fake_j)
    with patch("intellect_cli.vault_build.get_scheduler_status", return_value={"active": True}), \
         patch("intellect_cli.vault_build.validate_cron_schedule"):
        routes._handle_vault_config_save(SimpleNamespace(), {"build_trigger": "scheduled", "build_schedule": "0 * * * *"})

    assert captured["status"] == 200
    assert saved["cfg"]["vault"]["build_trigger"] == "scheduled"


def test_vault_tick_endpoint(monkeypatch):
    import api.routes as routes
    from intellect_cli.vault_build import ScheduledTickResult

    monkeypatch.setattr(
        "intellect_cli.vault_build.run_scheduled_vault_tick",
        lambda *a, **k: ScheduledTickResult(ok=True, ran=True, built=1, summary="built 1/1"),
    )

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        return True

    monkeypatch.setattr(routes, "j", fake_j)
    routes._handle_vault_tick(SimpleNamespace(), {"force": False})

    assert captured["payload"]["built"] == 1
