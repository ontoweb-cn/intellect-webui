"""T3 (review G3): onboarding wizard mirrors provider files into the DB.

``apply_onboarding_setup`` only writes config.yaml/.env; this closes the gap
where a ``provider_registry_mode=db`` deployment would not see the wizard's
provider/key until the next process start.
"""

from __future__ import annotations

import sys
import types

import pytest

import api.config as config
import api.profiles as profiles


def _install_fake_intellect_cli(monkeypatch):
    fake_pkg = types.ModuleType("intellect_cli")
    fake_pkg.__path__ = []
    fake_models = types.ModuleType("intellect_cli.models")
    fake_models.list_available_providers = lambda: []
    fake_models.provider_model_ids = lambda pid: []
    fake_auth = types.ModuleType("intellect_cli.auth")
    fake_auth.get_auth_status = lambda _pid: {}
    monkeypatch.setitem(sys.modules, "intellect_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "intellect_cli.models", fake_models)
    monkeypatch.setitem(sys.modules, "intellect_cli.auth", fake_auth)


def _isolate_onboarding_writes(monkeypatch, tmp_path):
    from api import onboarding as ob

    monkeypatch.setattr(ob, "_get_active_intellect_home", lambda: tmp_path)
    cfg_path = tmp_path / "config.yaml"
    monkeypatch.setattr(ob, "_get_config_path", lambda: cfg_path)
    monkeypatch.setattr(profiles, "get_active_intellect_home", lambda: tmp_path)
    monkeypatch.delenv("INTELLECT_WEBUI_SKIP_ONBOARDING", raising=False)
    for var in ("LM_API_KEY", "LMSTUDIO_API_KEY", "OLLAMA_API_KEY",
                "OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    return cfg_path


def _patch_run_first_run_import(monkeypatch, result=None, raise_exc=None):
    import api.provider_store as ps

    calls = []

    def _fake(registry=None):
        calls.append(registry)
        if raise_exc is not None:
            raise raise_exc
        return result

    monkeypatch.setattr(ps, "run_first_run_import", _fake)
    return calls


def test_import_hook_runs_when_pg_configured(monkeypatch):
    from api import onboarding as ob

    monkeypatch.setattr(ob, "_configured_onboarding_pg_dsn", lambda: "postgres://x")
    calls = _patch_run_first_run_import(
        monkeypatch, result={"attempted": True, "ok": True, "seed": {}}
    )

    ob._import_onboarding_provider_to_db()

    assert len(calls) == 1


def test_import_hook_skips_without_pg(monkeypatch):
    from api import onboarding as ob

    monkeypatch.setattr(ob, "_configured_onboarding_pg_dsn", lambda: "")
    calls = _patch_run_first_run_import(monkeypatch, result={})

    ob._import_onboarding_provider_to_db()

    assert calls == []


def test_import_hook_failure_degrades(monkeypatch):
    """A failed/incomplete import must never fail the wizard."""
    from api import onboarding as ob

    monkeypatch.setattr(ob, "_configured_onboarding_pg_dsn", lambda: "postgres://x")
    calls = _patch_run_first_run_import(
        monkeypatch, result={"attempted": True, "ok": False, "error": "boom"}
    )
    ob._import_onboarding_provider_to_db()
    assert len(calls) == 1

    calls2 = _patch_run_first_run_import(
        monkeypatch, raise_exc=RuntimeError("pg down")
    )
    ob._import_onboarding_provider_to_db()
    assert len(calls2) == 1


def test_apply_onboarding_setup_triggers_db_import(monkeypatch, tmp_path):
    """End-to-end: the wizard's success path invokes the DB import hook."""
    _install_fake_intellect_cli(monkeypatch)
    _isolate_onboarding_writes(monkeypatch, tmp_path)

    from api import onboarding as ob

    calls = []
    monkeypatch.setattr(
        ob, "_import_onboarding_provider_to_db",
        lambda: calls.append(True),
    )

    ob.apply_onboarding_setup({
        "provider": "lmstudio",
        "model": "qwen3-27b",
        "base_url": "http://example.local:1234/v1",
        "api_key": "",
    })

    assert calls == [True]
