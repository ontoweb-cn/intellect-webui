"""Provider-inference tests.

When config.yaml carries ``model.default`` but no ``model.provider`` (configs
written by the CLI's `intellect model`, the Settings default-model save path, or
an onboarding setup that was blocked by the config_exists guard), the model was
reported as "not configured":

  - /api/models returned active_provider=None and an empty configured_model_badges
  - /api/settings returned default_model_provider=null
  - saving via the Settings picker never wrote model.provider back (self-perpetuating)

The fix infers the owning provider from the static _PROVIDER_MODELS catalog in
three surfaces: get_available_models() (active_provider), load_settings()
(default_model_provider), and set_intellect_default_model() (persist provider).
"""

import json
import sys
import types

import api.config as config


def _reset_memory_cache() -> None:
    with config._available_models_cache_lock:
        config._available_models_cache = None
        config._available_models_cache_ts = 0.0
        if hasattr(config, "_available_models_cache_source_fingerprint"):
            config._available_models_cache_source_fingerprint = None
        config._cache_build_in_progress = False
        config._cache_build_cv.notify_all()


def _configure_isolated_sources(tmp_path, monkeypatch, model_cfg_text: str) -> object:
    """Point config at a temp config.yaml and fake out intellect_cli so the tests
    stay hermetic (no intellect-team package required in CI)."""
    intellect_home = tmp_path / "intellect-home"
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    intellect_home.mkdir(parents=True, exist_ok=True)

    config_path = intellect_home / "config.yaml"
    config_path.write_text(model_cfg_text, encoding="utf-8")
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(config_path))

    import api.profiles as profiles

    monkeypatch.setattr(profiles, "get_active_intellect_home", lambda: intellect_home)
    monkeypatch.setattr(config, "_models_cache_path", state_dir / "models_cache.json")
    monkeypatch.setattr(config, "SETTINGS_FILE", state_dir / "settings.json")

    # Inject a tiny intellect_cli surface get_available_models() imports.
    fake_pkg = types.ModuleType("intellect_cli")
    fake_pkg.__path__ = []
    fake_models = types.ModuleType("intellect_cli.models")
    fake_models._PROVIDER_ALIASES = {}
    fake_models.list_available_providers = lambda: []
    fake_auth = types.ModuleType("intellect_cli.auth")
    fake_auth.get_auth_status = lambda provider_id: {"logged_in": False, "key_source": ""}
    monkeypatch.setitem(sys.modules, "intellect_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "intellect_cli.models", fake_models)
    monkeypatch.setitem(sys.modules, "intellect_cli.auth", fake_auth)

    config.reload_config()
    _reset_memory_cache()
    return intellect_home


def _write_auth_store(intellect_home, provider_id: str) -> None:
    (intellect_home / "auth.json").write_text(
        json.dumps({"active_provider": provider_id, "credential_pool": {}}),
        encoding="utf-8",
    )


# ── get_available_models: active_provider inference ──────────────────────────

def test_models_infers_active_provider_from_default_model(tmp_path, monkeypatch):
    """model.default set but no model.provider and no auth store → the owning
    provider must be inferred so configured_model_badges/active_provider work."""
    _configure_isolated_sources(
        tmp_path, monkeypatch, "model:\n  default: deepseek-v4-flash\n"
    )

    result = config.get_available_models()

    assert result["active_provider"] == "deepseek"
    badges = result["configured_model_badges"]
    # The primary badge must exist (it only renders when active_provider is set).
    assert badges.get("deepseek-v4-flash", {}).get("role") == "primary"
    assert badges.get("deepseek-v4-flash", {}).get("provider") == "deepseek"


def test_models_does_not_override_auth_store_active_provider(tmp_path, monkeypatch):
    """Auth-store active_provider stays authoritative — inference only fills a
    gap, it never overrides an explicit provider."""
    home = _configure_isolated_sources(
        tmp_path, monkeypatch, "model:\n  default: glm-5.1\n"
    )
    _write_auth_store(home, "opencode-go")
    config.reload_config()
    _reset_memory_cache()

    result = config.get_available_models()

    assert result["active_provider"] == "opencode-go"


def test_models_infers_active_provider_from_bare_string_model(tmp_path, monkeypatch):
    """`model: deepseek-v4-flash` (bare-string form, no model dict) also resolves
    the provider."""
    _configure_isolated_sources(tmp_path, monkeypatch, "model: deepseek-v4-flash\n")

    result = config.get_available_models()

    assert result["active_provider"] == "deepseek"


def test_models_unknown_model_leaves_active_provider_none(tmp_path, monkeypatch):
    """A default model absent from the static catalog (e.g. gpt-4, which the
    catalog no longer ships) yields no inference — active_provider stays None and
    nothing crashes.  Matches onboarding._extract_current_provider's exact-match
    behavior."""
    _configure_isolated_sources(tmp_path, monkeypatch, "model: gpt-4\n")

    result = config.get_available_models()

    assert result["active_provider"] is None


# ── set_intellect_default_model: persist provider ────────────────────────────

def test_set_default_model_persists_inferred_provider(tmp_path, monkeypatch):
    """Saving a bare catalog model with no configured provider must write
    model.provider back — otherwise the missing-provider state self-perpetuates."""
    intellect_home = _configure_isolated_sources(
        tmp_path, monkeypatch, "model:\n  default: deepseek-v4-flash\n"
    )

    config.set_intellect_default_model("deepseek-v4-flash")

    import yaml as _yaml
    persisted = _yaml.safe_load((intellect_home / "config.yaml").read_text(encoding="utf-8"))
    model_cfg = persisted.get("model", {})
    assert model_cfg.get("provider") == "deepseek"
    assert model_cfg.get("default") == "deepseek-v4-flash"


def test_set_default_model_skips_inference_with_custom_base_url(tmp_path, monkeypatch):
    """When a custom endpoint base_url is in play, the base_url governs routing —
    inference must NOT mislabel the provider."""
    intellect_home = _configure_isolated_sources(
        tmp_path,
        monkeypatch,
        "model:\n  default: deepseek-v4-flash\n  base_url: http://127.0.0.1:1234/v1\n",
    )

    config.set_intellect_default_model("deepseek-v4-flash")

    import yaml as _yaml
    persisted = _yaml.safe_load((intellect_home / "config.yaml").read_text(encoding="utf-8"))
    model_cfg = persisted.get("model", {})
    assert not (model_cfg.get("provider") or "").strip()


# ── load_settings: default_model_provider inference ──────────────────────────

def test_settings_infers_default_model_provider(tmp_path, monkeypatch):
    """/api/settings must report the provider even when config.yaml lacks it."""
    _configure_isolated_sources(
        tmp_path, monkeypatch, "model:\n  default: deepseek-v4-flash\n"
    )

    settings = config.load_settings()

    assert settings.get("default_model") == "deepseek-v4-flash"
    assert settings.get("default_model_provider") == "deepseek"


def test_settings_infers_provider_for_bare_string_model(tmp_path, monkeypatch):
    _configure_isolated_sources(tmp_path, monkeypatch, "model: deepseek-v4-flash\n")

    settings = config.load_settings()

    assert settings.get("default_model_provider") == "deepseek"


# ── slash-prefix guard (#7): only a KNOWN provider head is a routing hint ─────

def test_infer_known_provider_slash_prefix_resolves(tmp_path, monkeypatch):
    """`provider/model` with a known provider head resolves to that provider."""
    _configure_isolated_sources(tmp_path, monkeypatch, "model:\n  default: anthropic/claude-sonnet-4.6\n")

    result = config.get_available_models()

    assert result["active_provider"] == "anthropic"


def test_infer_unknown_provider_slash_prefix_not_relabeled(tmp_path, monkeypatch):
    """A '/' in a bare id whose head is NOT a known provider must not strip the
    tail and relabel it to whatever provider first owns the tail."""
    _configure_isolated_sources(
        tmp_path, monkeypatch, "model:\n  default: org/unknown-slash-id\n"
    )

    result = config.get_available_models()

    assert result["active_provider"] is None


def test_models_does_not_infer_provider_for_custom_provider_model(tmp_path, monkeypatch):
    """A catalog-named default model served by a custom_providers endpoint must
    NOT be inferred to the catalog provider — the endpoint governs routing, so
    labeling it 'deepseek' (or any catalog owner) would mislabel the endpoint."""
    _configure_isolated_sources(
        tmp_path,
        monkeypatch,
        "model:\n"
        "  default: deepseek-v4-flash\n"
        "custom_providers:\n"
        "  - name: local-llm\n"
        "    base_url: http://127.0.0.1:1234/v1\n"
        "    models:\n"
        "      - id: deepseek-v4-flash\n",
    )

    result = config.get_available_models()

    assert result["active_provider"] is None
    assert not result["configured_model_badges"]
