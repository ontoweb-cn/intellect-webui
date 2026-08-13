"""P0-1 — RAG settings panel wiring regression tests.

Covers the review fix plan:
  - static/index.html: settings menu entry, settingsPaneRag container, script tag
  - static/panels.js: switchSettingsSection 'rag' branch + loadRagPanel()
  - static/style.css: rag panel styles restored
  - static/rag-settings.js: kag display name
  - api/routes.py: _handle_rag_provider_set_active validates provider exists;
    provider config get/save support lightrag + kag + intellect-rag loaders;
    unwired providers get an explicit 400 instead of a fake success;
    intellect-rag secrets map to INTELLECT_RAG_* env vars
"""

import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]


def read(relpath: str) -> str:
    return (ROOT / relpath).read_text(encoding="utf-8")


# ── static wiring ───────────────────────────────────────────────────────────


def test_index_html_wires_rag_settings_panel():
    html = read("static/index.html")
    assert 'data-settings-section="rag"' in html
    assert "switchSettingsSection('rag')" in html
    assert 'id="settingsPaneRag"' in html
    assert 'id="ragProvidersList"' in html
    assert 'id="ragProvidersEmpty"' in html
    assert 'id="ragProviderConfig"' in html
    assert 'id="ragAgentConfig"' in html
    assert 'src="static/rag-settings.js' in html
    # Script must load before boot.js so panel globals exist at boot time.
    assert html.index('src="static/rag-settings.js') < html.index('src="static/boot.js')


def test_panels_js_switch_settings_handles_rag():
    js = read("static/panels.js")
    assert "name==='rag'" in js
    assert "rag:'Rag'" in js
    assert (
        "['conversation','appearance','preferences','providers',"
        "'oauth-providers','plugins','rag','system']"
    ) in js
    assert "if(section==='rag') loadRagPanel();" in js


def test_style_css_restores_rag_styles():
    css = read("static/style.css")
    for cls in (
        ".rag-config-separator",
        ".rag-provider-card",
        ".rag-provider-card--active",
        ".rag-toggle",
        ".rag-toggle-track",
        ".rag-toggle-thumb",
        ".rag-status-dot",
        ".rag-config-section",
        ".rag-autosave-row",
    ):
        assert cls in css


def test_rag_settings_js_has_kag_display_name():
    js = read("static/rag-settings.js")
    assert "kag: 'KAG'" in js


# ── API behavior: set_active provider validation ────────────────────────────


def _install_fake_plugins_pkg(monkeypatch, known_provider=None):
    """Install a minimal fake plugins.rag package into sys.modules."""
    plugins_mod = types.ModuleType("plugins")
    plugins_mod.__path__ = []
    rag_mod = types.ModuleType("plugins.rag")

    def load_rag_provider(name):
        if known_provider is None:
            return None
        return MagicMock() if name == known_provider else None

    rag_mod.load_rag_provider = load_rag_provider
    monkeypatch.setitem(sys.modules, "plugins", plugins_mod)
    monkeypatch.setitem(sys.modules, "plugins.rag", rag_mod)
    return rag_mod


def _call_set_active(provider: str, enabled: bool):
    import api.routes as routes

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    handler = MagicMock()
    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_set_active(handler, {"provider": provider, "enabled": enabled})
    return captured


def test_set_active_unknown_provider_returns_404(monkeypatch):
    _install_fake_plugins_pkg(monkeypatch, known_provider="lightrag")
    captured = _call_set_active("nonexistent", True)
    assert captured["status"] == 404
    assert "not found" in captured["payload"]["error"]


def test_set_active_known_provider_writes_config(tmp_path, monkeypatch):
    import api.routes as routes

    _install_fake_plugins_pkg(monkeypatch, known_provider="kag")
    saved = {}

    monkeypatch.setattr(routes, "_get_config_path", lambda: str(tmp_path / "config.yaml"))
    monkeypatch.setattr(routes, "_load_yaml_config_file", lambda p: {"rag": {}})
    monkeypatch.setattr(routes, "_save_yaml_config_file", lambda p, data: saved.update(data))
    monkeypatch.setattr(routes, "reload_config", lambda: None)

    captured = _call_set_active("kag", True)
    assert captured["status"] == 200
    assert captured["payload"]["active_provider"] == "kag"
    assert saved["rag"]["enabled"] is True
    assert saved["rag"]["provider"] == "kag"


def test_set_active_disable_is_idempotent_for_unknown_provider(tmp_path, monkeypatch):
    import api.routes as routes

    _install_fake_plugins_pkg(monkeypatch, known_provider=None)
    saved = {}

    monkeypatch.setattr(routes, "_get_config_path", lambda: str(tmp_path / "config.yaml"))
    monkeypatch.setattr(routes, "_load_yaml_config_file", lambda p: {"rag": {}})
    monkeypatch.setattr(routes, "_save_yaml_config_file", lambda p, data: saved.update(data))
    monkeypatch.setattr(routes, "reload_config", lambda: None)

    # Disabling must not require the provider to exist (idempotent off switch).
    captured = _call_set_active("lightrag", False)
    assert captured["status"] == 200
    assert saved["rag"]["enabled"] is False
    assert saved["rag"]["provider"] == ""


# ── API behavior: provider config get/save ──────────────────────────────────


def test_load_rag_provider_config_supports_lightrag_and_kag(monkeypatch):
    import api.routes as routes

    _install_fake_plugins_pkg(monkeypatch)

    kag_cfg = types.ModuleType("plugins.rag.kag.config")
    kag_cfg.load_config = lambda intellect_home: {"kag_server_url": "http://kag:8887"}
    kag_mod = types.ModuleType("plugins.rag.kag")
    kag_mod.config = kag_cfg
    monkeypatch.setitem(sys.modules, "plugins.rag.kag", kag_mod)
    monkeypatch.setitem(sys.modules, "plugins.rag.kag.config", kag_cfg)

    assert routes._load_rag_provider_config("kag", "/tmp/home")["kag_server_url"] == "http://kag:8887"
    assert routes._load_rag_provider_config("unknown", "/tmp/home") is None


def _install_fake_intellect_rag_config(monkeypatch, load_config=None, save_config=None):
    """Register a fake plugins.rag.intellect-rag[.config] module tree.

    Mirrors the runtime state after load_rag_provider("intellect-rag") has
    registered the hyphenated module in sys.modules.
    """
    plugin_mod = types.ModuleType("plugins.rag.intellect-rag")
    plugin_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "plugins.rag.intellect-rag", plugin_mod)

    cfg_mod = types.ModuleType("plugins.rag.intellect-rag.config")
    if load_config is not None:
        cfg_mod.load_config = load_config
    if save_config is not None:
        cfg_mod.save_config = save_config
    plugin_mod.config = cfg_mod
    monkeypatch.setitem(sys.modules, "plugins.rag.intellect-rag.config", cfg_mod)
    return cfg_mod


def test_load_rag_provider_config_supports_intellect_rag(monkeypatch):
    import api.routes as routes

    _install_fake_plugins_pkg(monkeypatch)
    _install_fake_intellect_rag_config(
        monkeypatch,
        load_config=lambda intellect_home: {"server": {"base_url": "http://rag:9380"}},
    )

    cfg = routes._load_rag_provider_config("intellect-rag", "/tmp/home")
    assert cfg["server"]["base_url"] == "http://rag:9380"


def test_rag_secret_env_vars_lightrag_includes_legacy_aliases():
    import api.routes as routes

    assert routes._rag_secret_env_vars("lightrag", "server.api_key") == [
        "SERVER_API_KEY",
        "LIGHTRAG_API_KEY",
        "LIGHTRAG_SERVER_API_KEY",
    ]
    # Non-LightRAG providers keep a single canonical candidate.
    assert routes._rag_secret_env_vars("kag", "writer_token") == ["WRITER_TOKEN"]


def test_rag_secret_env_vars_intellect_rag_canonical_only(monkeypatch):
    import api.routes as routes

    # Canonical INTELLECT_RAG_API_KEY is the only name consulted — a generic
    # SERVER_API_KEY must not be picked up (it would show a false "(set)").
    monkeypatch.setenv("SERVER_API_KEY", "legacy")
    assert routes._rag_secret_env_vars("intellect-rag", "server.api_key") == [
        "INTELLECT_RAG_API_KEY",
    ]
    assert routes._rag_secret_env_vars(
        "intellect-rag", "storage.s3.secret_key"
    ) == ["S3_SECRET_KEY", "STORAGE_S3_SECRET_KEY"]
    assert routes._rag_secret_env_vars(
        "intellect-rag", "storage.s3.session_token"
    ) == ["S3_SESSION_TOKEN", "STORAGE_S3_SESSION_TOKEN"]


def test_rag_env_is_set_checks_process_env_and_dotenv(tmp_path, monkeypatch):
    import api.routes as routes
    import api.intellect_home

    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)
    monkeypatch.delenv("INTELLECT_RAG_API_KEY", raising=False)

    # Nothing set anywhere -> unset.
    assert routes._rag_env_is_set("intellect-rag", "server.api_key") is False

    # Set only in ~/.intellect/.env (save_env_value's target) -> set.
    (tmp_path / ".env").write_text("INTELLECT_RAG_API_KEY=tok\n")
    assert routes._rag_env_is_set("intellect-rag", "server.api_key") is True

    # Process env alone also counts.
    monkeypatch.setenv("INTELLECT_RAG_API_KEY", "proc")
    assert routes._rag_env_is_set("intellect-rag", "server.api_key") is True


def test_rag_env_is_set_detects_lightrag_legacy_alias_in_dotenv(tmp_path, monkeypatch):
    import api.routes as routes
    import api.intellect_home

    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)
    monkeypatch.delenv("SERVER_API_KEY", raising=False)
    monkeypatch.delenv("LIGHTRAG_API_KEY", raising=False)
    monkeypatch.delenv("LIGHTRAG_SERVER_API_KEY", raising=False)

    # Nothing set anywhere -> unset.
    assert routes._rag_env_is_set("lightrag", "server.api_key") is False

    # Legacy alias present only in ~/.intellect/.env -> set (review P3).
    (tmp_path / ".env").write_text("LIGHTRAG_API_KEY=tok\n")
    assert routes._rag_env_is_set("lightrag", "server.api_key") is True

    # The other legacy alias name is detected too.
    (tmp_path / ".env").write_text("LIGHTRAG_SERVER_API_KEY=tok\n")
    assert routes._rag_env_is_set("lightrag", "server.api_key") is True


def test_rag_env_is_set_detects_lightrag_legacy_alias_in_process_env(monkeypatch):
    import api.routes as routes

    monkeypatch.setenv("LIGHTRAG_SERVER_API_KEY", "tok")
    assert routes._rag_env_is_set("lightrag", "server.api_key") is True


def test_rag_save_env_var_maps_intellect_rag_secret():
    import api.routes as routes

    assert routes._rag_save_env_var("intellect-rag", "SERVER_API_KEY") == "INTELLECT_RAG_API_KEY"
    assert routes._rag_save_env_var("intellect-rag", "STORAGE_S3_SECRET_KEY") == "S3_SECRET_KEY"
    assert routes._rag_save_env_var("intellect-rag", "STORAGE_S3_SESSION_TOKEN") == "S3_SESSION_TOKEN"
    # Other providers keep their key verbatim (existing behavior preserved).
    assert routes._rag_save_env_var("kag", "WRITER_TOKEN") == "WRITER_TOKEN"
    assert routes._rag_save_env_var("intellect-rag", "OTHER_SECRET") == "OTHER_SECRET"


def test_save_kag_provider_config(tmp_path, monkeypatch):
    import api.routes as routes

    _install_fake_plugins_pkg(monkeypatch, known_provider="kag")

    # Fake agent-side kag config module so the save branch can be exercised
    # without the kag plugin being installed in this checkout.
    saved = {}
    kag_cfg = types.ModuleType("plugins.rag.kag.config")
    kag_cfg.load_config = lambda intellect_home: {"kag_server_url": "http://old:8887"}
    kag_cfg.save_config = lambda cfg, intellect_home: saved.update(cfg)
    kag_mod = types.ModuleType("plugins.rag.kag")
    kag_mod.config = kag_cfg
    monkeypatch.setitem(sys.modules, "plugins.rag.kag", kag_mod)
    monkeypatch.setitem(sys.modules, "plugins.rag.kag.config", kag_cfg)

    # Fake intellect_cli.config so secrets can be routed to env vars without
    # requiring the intellect-agent package in the test environment.
    cli_mod = types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    cli_cfg = types.ModuleType("intellect_cli.config")

    def fake_save_env_value(name, value):
        saved.setdefault("_env", {})[name] = value

    cli_cfg.save_env_value = fake_save_env_value
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.config", cli_cfg)

    import api.intellect_home

    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    handler = MagicMock()
    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_save(
            handler,
            {"fields": {"kag_server_url": "http://new:8887"}, "secrets": {"WRITER_TOKEN": "tok"}},
            "kag",
        )

    assert captured["status"] == 200
    assert saved["kag_server_url"] == "http://new:8887"
    assert saved["_env"]["WRITER_TOKEN"] == "tok"


def _call_provider_get(provider_name: str):
    import api.routes as routes

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    handler = MagicMock()
    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_get(handler, provider_name)
    return captured


def test_get_rag_provider_returns_schema_values_env(tmp_path, monkeypatch):
    import api.intellect_home

    # The handler imports load_rag_provider from the fake plugins.rag package,
    # so rewire the fake module's loader with the schema-carrying provider.
    rag_mod = _install_fake_plugins_pkg(monkeypatch, known_provider="kag")
    _install_fake_intellect_rag_config(monkeypatch)
    kag_cfg = types.ModuleType("plugins.rag.kag.config")
    kag_cfg.load_config = lambda intellect_home: {"kag_server_url": "http://kag:8887"}
    kag_mod = types.ModuleType("plugins.rag.kag")
    kag_mod.config = kag_cfg
    monkeypatch.setitem(sys.modules, "plugins.rag.kag", kag_mod)
    monkeypatch.setitem(sys.modules, "plugins.rag.kag.config", kag_cfg)

    provider = MagicMock()
    provider.get_config_schema.return_value = [
        {"key": "kag_server_url", "default": "http://default:8887"},
        {"key": "writer_token", "secret": True},
    ]
    rag_mod.load_rag_provider = lambda name: provider if name == "kag" else None

    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)

    captured = _call_provider_get("kag")

    assert captured["status"] == 200
    # Values come from the config file, not the schema default.
    assert captured["payload"]["values"]["kag_server_url"] == "http://kag:8887"
    # Secret key reported via env var state, never its value.
    assert captured["payload"]["env_values"]["writer_token"] is None


def test_get_unwired_provider_returns_400(monkeypatch):
    import api.routes as routes

    _install_fake_plugins_pkg(monkeypatch, known_provider="custom-plugin")

    captured = _call_provider_get("custom-plugin")
    assert captured["status"] == 400
    assert "no WebUI config support" in captured["payload"]["error"]


def test_save_intellect_rag_provider_config(tmp_path, monkeypatch):
    import api.routes as routes
    import api.intellect_home

    _install_fake_plugins_pkg(monkeypatch, known_provider="intellect-rag")
    saved = {}
    # The real plugin save_config re-loads and deep-merges internally, so the
    # handler must pass only the changed fields — never the full merged blob
    # (which would round-trip defaults/env values and api_key into config.yaml).
    _install_fake_intellect_rag_config(
        monkeypatch,
        save_config=lambda cfg, intellect_home: saved.update(cfg),
    )

    cli_mod = types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    cli_cfg = types.ModuleType("intellect_cli.config")

    def fake_save_env_value(name, value):
        saved.setdefault("_env", {})[name] = value

    cli_cfg.save_env_value = fake_save_env_value
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.config", cli_cfg)

    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)

    captured = {}
    handler = MagicMock()

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_save(
            handler,
            {
                "fields": {"server": {"base_url": "http://new:9380"}},
                "secrets": {"SERVER_API_KEY": "tok"},
            },
            "intellect-rag",
        )

    assert captured["status"] == 200
    # Fields merged over existing config and persisted.
    assert saved["server"]["base_url"] == "http://new:9380"
    # Secrets land on the env var the plugin actually reads, not SERVER_API_KEY.
    assert saved["_env"]["INTELLECT_RAG_API_KEY"] == "tok"
    assert "SERVER_API_KEY" not in saved["_env"]


def test_save_intellect_rag_storage_pushes_to_service(tmp_path, monkeypatch):
    import api.routes as routes
    import api.intellect_home

    _install_fake_plugins_pkg(monkeypatch, known_provider="intellect-rag")
    saved = {}
    _install_fake_intellect_rag_config(
        monkeypatch,
        save_config=lambda cfg, intellect_home: saved.update(cfg),
    )

    cli_mod = types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    cli_cfg = types.ModuleType("intellect_cli.config")

    def fake_save_env_value(name, value):
        saved.setdefault("_env", {})[name] = value

    cli_cfg.save_env_value = fake_save_env_value
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.config", cli_cfg)
    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)

    pushed = {}
    monkeypatch.setattr(
        routes,
        "_push_intellect_rag_storage",
        lambda s3_update, intellect_home: (
            pushed.update(s3=s3_update, home=str(intellect_home)) or {"applied": True}
        ),
    )

    captured = {}
    handler = MagicMock()

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_save(
            handler,
            {
                "fields": {
                    "storage": {
                        "s3": {
                            "endpoint_url": "https://s3.example.com",
                            "bucket": "intellect",
                        },
                    },
                },
                "secrets": {"STORAGE_S3_SECRET_KEY": "sk"},
            },
            "intellect-rag",
        )

    assert captured["status"] == 200
    assert saved["storage"]["s3"]["endpoint_url"] == "https://s3.example.com"
    assert saved["_env"]["S3_SECRET_KEY"] == "sk"
    assert pushed["s3"]["secret_key"] == "sk"
    assert pushed["s3"]["endpoint_url"] == "https://s3.example.com"
    assert pushed["home"] == str(tmp_path)


def test_save_unwired_provider_returns_400_not_fake_success(tmp_path, monkeypatch):
    import api.routes as routes
    import api.intellect_home

    _install_fake_plugins_pkg(monkeypatch, known_provider="custom-plugin")

    env_written = {}
    cli_mod = types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    cli_cfg = types.ModuleType("intellect_cli.config")
    cli_cfg.save_env_value = lambda name, value: env_written.update({name: value})
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.config", cli_cfg)
    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)

    captured = {}
    handler = MagicMock()

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_save(
            handler,
            {"fields": {"server": {"base_url": "http://x"}}, "secrets": {"TOKEN": "v"}},
            "custom-plugin",
        )

    assert captured["status"] == 400
    assert "no WebUI config support" in captured["payload"]["error"]
    # Nothing must have been written: no fake success, no env side effects.
    assert env_written == {}


def test_save_unwired_provider_empty_body_still_400(tmp_path, monkeypatch):
    import api.routes as routes
    import api.intellect_home

    _install_fake_plugins_pkg(monkeypatch, known_provider="custom-plugin")
    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    handler = MagicMock()
    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_save(handler, {"fields": {}, "secrets": {}}, "custom-plugin")

    # Even an empty save to an unwired provider must not fake success.
    assert captured["status"] == 400
    assert "no WebUI config support" in captured["payload"]["error"]
