import copy

import api.config as config
import api.profiles as profiles


def _with_config(monkeypatch, tmp_path, cfg):
    old_cfg = copy.deepcopy(config.cfg)
    old_mtime = config._cfg_mtime
    config.cfg.clear()
    config.cfg.update(copy.deepcopy(cfg))
    config._cfg_mtime = 0.0
    config.invalidate_models_cache()
    monkeypatch.setattr(profiles, "get_active_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(config, "_get_config_path", lambda: tmp_path / "missing-config.yaml")

    def restore():
        config.cfg.clear()
        config.cfg.update(old_cfg)
        config._cfg_mtime = old_mtime
        config.invalidate_models_cache()

    return restore


def test_xai_oauth_is_known_oauth_provider():
    from api.providers import _OAUTH_PROVIDERS
    from api.config import _PROVIDER_DISPLAY

    assert "xai-oauth" in _OAUTH_PROVIDERS
    assert _PROVIDER_DISPLAY["xai-oauth"] == "xAI Grok OAuth"


def test_xai_oauth_provider_card_uses_oauth_status_and_models(monkeypatch, tmp_path):
    restore = _with_config(
        monkeypatch,
        tmp_path,
        {
            "model": {"provider": "xai-oauth", "default": "grok-4.20"},
            "providers": {},
        },
    )
    monkeypatch.setattr(config, "_read_live_provider_model_ids", lambda pid: ["grok-4.20"] if pid == "xai-oauth" else [])
    try:
        from api.providers import get_providers
        import api.providers as providers

        monkeypatch.setattr(providers, "_read_live_provider_model_ids", lambda pid: ["grok-4.20"] if pid == "xai-oauth" else [])

        result = get_providers()
        grok = next(p for p in result["providers"] if p["id"] == "xai-oauth")
        assert grok["display_name"] == "xAI Grok OAuth"
        assert grok["is_oauth"] is True
        assert grok["configurable"] is False
        assert grok["key_source"] == "oauth"
        ids = [m["id"] for m in grok["models"]]
        # The card renders the shared catalog for this provider; the model set
        # is owned by the generated agent catalog, so assert the wiring.
        catalog = [m["id"] for m in config._PROVIDER_MODELS.get("xai-oauth", [])]
        assert ids == catalog, ids
        assert grok["models_total"] == len(ids)
    finally:
        restore()


def test_xai_oauth_model_picker_group_uses_live_catalog(monkeypatch, tmp_path):
    restore = _with_config(
        monkeypatch,
        tmp_path,
        {
            "model": {"provider": "xai-oauth", "default": "grok-4.20"},
            "providers": {"xai-oauth": {}},
        },
    )
    monkeypatch.setattr(config, "_read_live_provider_model_ids", lambda pid: ["grok-4.20"] if pid == "xai-oauth" else [])
    try:
        result = config.get_available_models()
        group = next(g for g in result["groups"] if g["provider_id"] == "xai-oauth")
        assert group["provider"] == "xAI Grok OAuth"
        ids = [m["id"] for m in group["models"]]
        assert "grok-4.20" in ids, f"live model dropped: {ids}"
        catalog = {m["id"] for m in config._PROVIDER_MODELS.get("xai-oauth", [])}
        assert set(ids) <= catalog | {"grok-4.20"}, ids
        assert result["active_provider"] == "xai-oauth"
    finally:
        restore()
