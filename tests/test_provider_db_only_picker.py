"""T8 (review G8): DB-only providers appear in the /api/models chat picker.

The picker normally detects providers from config/auth/.env; this test pins
the registry merge that adds enabled DB-only providers WITH a live key.
"""

from __future__ import annotations

import json
import sys
import types

import pytest

import api.config as config
import api.profiles as profiles


class DbOnlyFakeRegistry:
    def __init__(self, rows=(), models=(), keys=()):
        self._rows = list(rows)
        self._models = list(models)
        self._keys = set(keys)

    def list_providers(self, enabled_only=True):
        return list(self._rows)

    def has_key(self, provider_id, label="default"):
        return provider_id in self._keys

    def list_models(self, provider_id=None, enabled_only=True):
        return list(self._models)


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
    monkeypatch.delitem(sys.modules, "agent.credential_pool", raising=False)
    monkeypatch.delitem(sys.modules, "agent", raising=False)


def _call_get_available_models(monkeypatch, tmp_path, auth_payload):
    _install_fake_intellect_cli(monkeypatch)
    (tmp_path / "auth.json").write_text(json.dumps(auth_payload), encoding="utf-8")
    monkeypatch.setattr(profiles, "get_active_intellect_home", lambda: tmp_path)

    old_cfg = dict(config.cfg)
    old_mtime = config._cfg_mtime
    config.cfg.clear()
    config.cfg["model"] = {}
    try:
        try:
            config._cfg_mtime = config.Path(
                config._get_config_path()
            ).stat().st_mtime
        except Exception:
            config._cfg_mtime = 0.0
        config.invalidate_models_cache()
        return config.get_available_models()
    finally:
        config.cfg.clear()
        config.cfg.update(old_cfg)
        config._cfg_mtime = old_mtime
        config.invalidate_models_cache()


def _group_by_provider(result):
    return {g["provider"]: g["models"] for g in result.get("groups", [])}


def test_db_only_provider_with_key_appears_in_picker(monkeypatch, tmp_path):
    import api.provider_store as ps

    monkeypatch.setattr(ps, "get_registry", lambda: DbOnlyFakeRegistry(
        rows=[{"id": "newprov", "display_name": "New Prov", "enabled": 1}],
        models=[{"id": "newprov:db-model-1", "display_name": "DB Model 1",
                 "enabled": 1}],
        keys=["newprov"],
    ))

    result = _call_get_available_models(monkeypatch, tmp_path, {})
    by_provider = _group_by_provider(result)

    assert "New Prov" in by_provider
    assert by_provider["New Prov"] == [
        {"id": "@newprov:db-model-1", "label": "DB Model 1"}
    ]


def test_db_only_provider_without_key_stays_hidden(monkeypatch, tmp_path):
    import api.provider_store as ps

    monkeypatch.setattr(ps, "get_registry", lambda: DbOnlyFakeRegistry(
        rows=[{"id": "newprov", "display_name": "New Prov", "enabled": 1}],
        models=[{"id": "newprov:db-model-1", "display_name": "DB Model 1",
                 "enabled": 1}],
        keys=[],
    ))

    result = _call_get_available_models(monkeypatch, tmp_path, {})
    by_provider = _group_by_provider(result)

    assert "New Prov" not in by_provider


def test_db_only_provider_respects_only_configured(monkeypatch, tmp_path):
    import api.provider_store as ps

    monkeypatch.setattr(ps, "get_registry", lambda: DbOnlyFakeRegistry(
        rows=[{"id": "newprov", "display_name": "New Prov", "enabled": 1}],
        models=[{"id": "newprov:db-model-1", "display_name": "DB Model 1",
                 "enabled": 1}],
        keys=["newprov"],
    ))
    old_cfg = dict(config.cfg)
    old_mtime = config._cfg_mtime
    config.cfg.clear()
    config.cfg["model"] = {}
    config.cfg["providers"] = {"only_configured": True}
    try:
        try:
            config._cfg_mtime = config.Path(
                config._get_config_path()
            ).stat().st_mtime
        except Exception:
            config._cfg_mtime = 0.0
        config.invalidate_models_cache()
        result = config.get_available_models()
    finally:
        config.cfg.clear()
        config.cfg.update(old_cfg)
        config._cfg_mtime = old_mtime
        config.invalidate_models_cache()

    by_provider = _group_by_provider(result)
    assert "New Prov" not in by_provider
