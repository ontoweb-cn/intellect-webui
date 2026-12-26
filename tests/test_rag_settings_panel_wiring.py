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
        "'oauth-providers','message-platforms','plugins','rag','system']"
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


def test_rag_kb_panel_js_checks_kb_error_codes():
    js = read("static/rag-kb-panel.js")
    assert "function _ragKbApiError(data)" in js
    assert "Number(data.code) !== 0" in js
    assert "_ragKbApiError(data)" in js
    assert "async function loadRagKbCatalog" in js
    assert "async function refreshRagKbDocuments" in js


def test_rag_settings_js_no_longer_owns_kb_management():
    js = read("static/rag-settings.js")
    assert "function refreshRagKbDocuments" not in js
    assert "function deleteRagKbDocument" not in js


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
    # S3 secrets use namespaced INTELLECT_RAG_S3_* names only — a bare
    # S3_SECRET_KEY from AWS/MinIO tooling must not show a false "(set)".
    assert routes._rag_secret_env_vars(
        "intellect-rag", "storage.s3.secret_key"
    ) == ["INTELLECT_RAG_S3_SECRET_KEY"]
    assert routes._rag_secret_env_vars(
        "intellect-rag", "storage.s3.session_token"
    ) == ["INTELLECT_RAG_S3_SESSION_TOKEN"]
    # Legacy names written by earlier panel builds are still read from .env.
    assert routes._rag_secret_dotenv_vars(
        "intellect-rag", "storage.s3.secret_key"
    ) == ["INTELLECT_RAG_S3_SECRET_KEY", "STORAGE_S3_SECRET_KEY", "S3_SECRET_KEY"]
    assert routes._rag_secret_dotenv_vars(
        "intellect-rag", "storage.s3.session_token"
    ) == ["INTELLECT_RAG_S3_SESSION_TOKEN", "STORAGE_S3_SESSION_TOKEN", "S3_SESSION_TOKEN"]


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
    # All accepted S3 wire names normalize to the namespaced env var.
    for wire in ("INTELLECT_RAG_S3_SECRET_KEY", "STORAGE_S3_SECRET_KEY", "S3_SECRET_KEY"):
        assert routes._rag_save_env_var("intellect-rag", wire) == "INTELLECT_RAG_S3_SECRET_KEY"
    for wire in ("INTELLECT_RAG_S3_SESSION_TOKEN", "STORAGE_S3_SESSION_TOKEN", "S3_SESSION_TOKEN"):
        assert routes._rag_save_env_var("intellect-rag", wire) == "INTELLECT_RAG_S3_SESSION_TOKEN"
    # Other providers keep their key verbatim (existing behavior preserved).
    assert routes._rag_save_env_var("kag", "WRITER_TOKEN") == "WRITER_TOKEN"
    assert routes._rag_save_env_var("intellect-rag", "OTHER_SECRET") == "OTHER_SECRET"


def test_rag_kb_key_env_mapping_and_readonly_wiring():
    """W3: kb.key maps to INTELLECT_KB_KEY and KB-derived fields stay readonly."""
    import api.routes as routes

    assert routes._rag_secret_env_vars("intellect-rag", "kb.key") == [
        "INTELLECT_KB_KEY",
    ]
    assert routes._rag_save_env_var("intellect-rag", "KB_KEY") == "INTELLECT_KB_KEY"

    js = read("static/rag-settings.js")
    assert "_ragKbBanner" in js
    assert "readonlyKeys" in js
    assert "el.dataset.ragReadonly = '1'" in js
    assert "'kb': 'Unified KB Entry'" in js
    # Autosave must skip readonly / KB-derived fields.
    assert "el.dataset.ragReadonly === '1'" in js
    assert "_ragCollectPluginFields" in js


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
    # Secrets land on the namespaced env var, never the bare S3_* name.
    assert saved["_env"]["INTELLECT_RAG_S3_SECRET_KEY"] == "sk"
    assert "S3_SECRET_KEY" not in saved["_env"]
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


# ── S3 storage hardening (code-review follow-ups) ──────────────────────────

import json  # noqa: E402


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _install_save_harness(monkeypatch, tmp_path, load_config=None):
    """Shared fake environment for _handle_rag_provider_save tests."""
    import api.routes as routes
    import api.intellect_home

    _install_fake_plugins_pkg(monkeypatch, known_provider="intellect-rag")
    saved = {}
    _install_fake_intellect_rag_config(
        monkeypatch,
        load_config=load_config or (lambda intellect_home: {}),
        save_config=lambda cfg, intellect_home: saved.update(cfg),
    )

    cli_mod = types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    cli_cfg = types.ModuleType("intellect_cli.config")
    cli_cfg.save_env_value = (
        lambda name, value: saved.setdefault("_env", {}).update({name: value})
    )
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.config", cli_cfg)
    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)
    return routes, saved


def _call_provider_save(routes, body, provider_name="intellect-rag"):
    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    handler = MagicMock()
    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_save(handler, body, provider_name)
    return captured


def test_save_s3_pushes_only_changed_keys(tmp_path, monkeypatch):
    """The frontend submits every rendered field per autosave; only keys that
    differ from the pre-save local mirror may be pushed to the service."""
    routes, saved = _install_save_harness(
        monkeypatch,
        tmp_path,
        load_config=lambda home: {
            "storage": {"s3": {"endpoint_url": "https://old", "region": "us-east-1"}}
        },
    )
    pushed = {}
    monkeypatch.setattr(
        routes,
        "_push_intellect_rag_storage",
        lambda s3, home: pushed.update(s3) or {"applied": True},
    )

    captured = _call_provider_save(routes, {
        "fields": {"storage": {"s3": {
            "endpoint_url": "https://old",   # unchanged
            "region": "us-east-1",           # unchanged
            "bucket": "new-bucket",          # changed
        }}},
        "secrets": {},
    })

    assert captured["status"] == 200
    assert pushed == {"bucket": "new-bucket"}


def test_save_s3_no_changes_skips_push(tmp_path, monkeypatch):
    routes, _saved = _install_save_harness(
        monkeypatch,
        tmp_path,
        load_config=lambda home: {"storage": {"s3": {"bucket": "b"}}},
    )
    calls = []
    monkeypatch.setattr(
        routes,
        "_push_intellect_rag_storage",
        lambda s3, home: calls.append(s3) or {"applied": True},
    )

    captured = _call_provider_save(routes, {
        "fields": {"storage": {"s3": {"bucket": "b"}}},
        "secrets": {},
    })

    assert captured["status"] == 200
    assert calls == []
    assert captured["payload"]["storage_push"] is None


def test_save_s3_failed_push_keeps_env_consistent(tmp_path, monkeypatch):
    """On push failure the S3 secret must NOT be written to .env either —
    otherwise .env and the service desync and the next live overlay silently
    reverts the just-saved credential."""
    routes, saved = _install_save_harness(monkeypatch, tmp_path)
    monkeypatch.setattr(
        routes,
        "_push_intellect_rag_storage",
        lambda s3, home: {"applied": False, "error": "RAG service returned HTTP 404"},
    )

    captured = _call_provider_save(routes, {
        "fields": {"storage": {"s3": {"bucket": "b"}}},
        "secrets": {"STORAGE_S3_SECRET_KEY": "sk", "SERVER_API_KEY": "tok"},
    })

    assert captured["status"] == 200
    assert captured["payload"]["storage_push"]["applied"] is False
    # Non-S3 secrets are still written; the S3 secret is held back.
    assert saved["_env"]["INTELLECT_RAG_API_KEY"] == "tok"
    assert "INTELLECT_RAG_S3_SECRET_KEY" not in saved["_env"]
    assert "S3_SECRET_KEY" not in saved["_env"]


def test_save_s3_rejects_non_dict_payload_with_400(tmp_path, monkeypatch):
    """A non-mapping storage/s3 value must 400 before anything is persisted."""
    routes, saved = _install_save_harness(monkeypatch, tmp_path)

    captured = _call_provider_save(routes, {
        "fields": {"storage": {"s3": "oops"}},
        "secrets": {},
    })

    assert captured["status"] == 400
    assert saved == {}


def test_save_other_provider_never_pushes_s3(tmp_path, monkeypatch):
    """A crafted body for lightrag must never reach the intellect-rag service."""
    import api.routes as routes
    import api.intellect_home

    _install_fake_plugins_pkg(monkeypatch, known_provider="lightrag")
    lr_cfg = types.ModuleType("plugins.rag.lightrag.config")
    lr_cfg.load_config = lambda home: {}
    lr_cfg.save_config = lambda cfg, home: None
    lr_mod = types.ModuleType("plugins.rag.lightrag")
    lr_mod.config = lr_cfg
    monkeypatch.setitem(sys.modules, "plugins.rag.lightrag", lr_mod)
    monkeypatch.setitem(sys.modules, "plugins.rag.lightrag.config", lr_cfg)

    cli_mod = types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    cli_cfg = types.ModuleType("intellect_cli.config")
    cli_cfg.save_env_value = lambda name, value: None
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.config", cli_cfg)
    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)

    calls = []
    monkeypatch.setattr(
        routes,
        "_push_intellect_rag_storage",
        lambda s3, home: calls.append(s3) or {"applied": True},
    )

    captured = _call_provider_save(routes, {
        "fields": {"storage": {"s3": {"bucket": "x"}}},
        "secrets": {"STORAGE_S3_SECRET_KEY": "sk"},
    }, provider_name="lightrag")

    assert captured["status"] == 200
    assert calls == []
    assert captured["payload"]["storage_push"] is None


def test_push_checks_logical_code_and_omits_response_body(tmp_path, monkeypatch):
    routes, _saved = _install_save_harness(
        monkeypatch,
        tmp_path,
        load_config=lambda home: {"server": {"base_url": "http://rag:9380"}},
    )

    # RAGFlow-style logical error on HTTP 200 must not read as applied.
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=0: _FakeResp({"code": 50004, "message": "boom", "data": None}),
    )
    result = routes._push_intellect_rag_storage({"bucket": "b"}, str(tmp_path))
    assert result["applied"] is False
    assert "code" in result["error"]

    # Success: the raw response (which may echo secrets) is never embedded.
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=0: _FakeResp({
            "code": 0,
            "data": {
                "storage_impl": "AWS_S3",
                "s3": {"bucket": "b", "secret_key": "(set)"},
                "restart_required": True,
            },
        }),
    )
    result = routes._push_intellect_rag_storage({"bucket": "b"}, str(tmp_path))
    assert result == {
        "applied": True,
        "restart_required": True,
        "storage_impl": "AWS_S3",
    }
    assert "response" not in result


def test_push_error_message_hides_internal_url(tmp_path, monkeypatch):
    import urllib.error

    routes, _saved = _install_save_harness(
        monkeypatch,
        tmp_path,
        load_config=lambda home: {"server": {"base_url": "http://rag:9380"}},
    )

    def raise_http(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr("urllib.request.urlopen", raise_http)
    result = routes._push_intellect_rag_storage({"bucket": "b"}, str(tmp_path))
    assert result["applied"] is False
    assert "HTTP 404" in result["error"]
    assert "rag:9380" not in result["error"]


def test_fetch_tolerates_both_envelopes(tmp_path, monkeypatch):
    routes, _saved = _install_save_harness(
        monkeypatch,
        tmp_path,
        load_config=lambda home: {"server": {"base_url": "http://rag:9380"}},
    )

    # Envelope convention.
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=0: _FakeResp({"code": 0, "data": {"s3": {"bucket": "b"}, "storage_impl": "AWS_S3"}}),
    )
    assert routes._fetch_intellect_rag_storage(str(tmp_path)) == {
        "s3": {"bucket": "b"}, "storage_impl": "AWS_S3",
    }

    # Top-level (healthz-style) convention.
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=0: _FakeResp({"s3": {"bucket": "b"}, "storage_impl": "AWS_S3"}),
    )
    assert routes._fetch_intellect_rag_storage(str(tmp_path))["s3"] == {"bucket": "b"}

    # A non-dict data payload must not reach the overlay (it would crash it).
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=0: _FakeResp({"code": 0, "data": ["not", "a", "dict"]}),
    )
    assert routes._fetch_intellect_rag_storage(str(tmp_path)) is None


def _install_get_harness(monkeypatch, tmp_path, schema, load_config=None, live=None):
    """Shared fake environment for _handle_rag_provider_get overlay tests."""
    import api.routes as routes
    import api.intellect_home

    rag_mod = _install_fake_plugins_pkg(monkeypatch, known_provider="intellect-rag")
    provider = MagicMock()
    provider.get_config_schema.return_value = schema
    rag_mod.load_rag_provider = lambda name: provider if name == "intellect-rag" else None
    _install_fake_intellect_rag_config(
        monkeypatch, load_config=load_config or (lambda home: {})
    )
    monkeypatch.setattr(routes, "_fetch_intellect_rag_storage", lambda home: live)
    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)
    for var in ("INTELLECT_RAG_S3_SECRET_KEY", "S3_SECRET_KEY", "STORAGE_S3_SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)
    return routes


_OVERLAY_SCHEMA = [
    {"key": "storage.s3.endpoint_url", "type": "string", "default": ""},
    {"key": "storage.s3.signature_version", "type": "select", "options": ["v4", "s3"], "default": "v4"},
    {"key": "storage.s3.bucket", "type": "string", "default": ""},
    {"key": "storage.s3.secret_key", "type": "string", "secret": True},
]


def test_overlay_masks_live_secret_and_validates_values(tmp_path, monkeypatch):
    routes = _install_get_harness(
        monkeypatch,
        tmp_path,
        _OVERLAY_SCHEMA,
        live={
            "storage_impl": "AWS_S3",
            "s3": {
                "secret_key": "REALKEY",          # must be masked
                "signature_version": "s3v4",      # not in options → skipped
                "bucket": {"name": "x"},          # structured → skipped
                "endpoint_url": "https://live",   # valid → overlaid
            },
        },
    )

    captured = _call_provider_get("intellect-rag")

    assert captured["status"] == 200
    payload = captured["payload"]
    # The raw live secret never leaves the server.
    assert payload["env_values"]["storage.s3.secret_key"] == "(set)"
    assert "REALKEY" not in json.dumps(payload)
    # Out-of-options select values are not overlaid (schema default remains).
    assert payload["values"]["storage.s3.signature_version"] == "v4"
    # Structured values are not overlaid.
    assert payload["values"]["storage.s3.bucket"] == ""
    # Valid scalars are overlaid, with support metadata surfaced.
    assert payload["values"]["storage.s3.endpoint_url"] == "https://live"
    assert payload["storage_overlay"] == "applied"
    assert payload["storage_impl"] == "AWS_S3"


def test_overlay_unreachable_marks_unavailable_without_breaking_get(tmp_path, monkeypatch):
    routes = _install_get_harness(monkeypatch, tmp_path, _OVERLAY_SCHEMA, live=None)

    captured = _call_provider_get("intellect-rag")

    assert captured["status"] == 200
    assert captured["payload"]["storage_overlay"] == "unavailable"
    assert captured["payload"]["values"]["storage.s3.signature_version"] == "v4"


def test_s3_secret_env_detection_namespaced_and_legacy(tmp_path, monkeypatch):
    import api.routes as routes
    import api.intellect_home

    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path)
    for var in ("INTELLECT_RAG_S3_SECRET_KEY", "STORAGE_S3_SECRET_KEY", "S3_SECRET_KEY"):
        monkeypatch.delenv(var, raising=False)

    # A bare S3_SECRET_KEY in the PROCESS env (AWS/MinIO tooling) must not
    # show a false "(set)" for the RAG panel.
    monkeypatch.setenv("S3_SECRET_KEY", "aws-tooling-key")
    assert routes._rag_env_is_set("intellect-rag", "storage.s3.secret_key") is False
    monkeypatch.delenv("S3_SECRET_KEY")

    # The namespaced process env var counts.
    monkeypatch.setenv("INTELLECT_RAG_S3_SECRET_KEY", "tok")
    assert routes._rag_env_is_set("intellect-rag", "storage.s3.secret_key") is True
    monkeypatch.delenv("INTELLECT_RAG_S3_SECRET_KEY")

    # Legacy names previously written by the panel into .env still count.
    (tmp_path / ".env").write_text("S3_SECRET_KEY=legacy\n")
    assert routes._rag_env_is_set("intellect-rag", "storage.s3.secret_key") is True


# ── §7.4 Step 3: capability suggestions injection ───────────────────────────

_CAP_SCHEMA = [
    {"key": "llm.model", "type": "string", "default": ""},
    {"key": "llm.embedding_model", "type": "string", "default": ""},
    {"key": "search.rerank_id", "type": "string", "default": ""},
]


def test_capability_suggestions_attached_to_matching_fields(tmp_path, monkeypatch):
    routes = _install_get_harness(monkeypatch, tmp_path, [dict(f) for f in _CAP_SCHEMA])
    import api.provider_store as provider_store

    monkeypatch.setattr(
        provider_store, "capability_field_suggestions",
        lambda: {
            "llm.embedding_model": [
                {"value": "text-embedding-3-large", "label": "text-embedding-3-large — openai"},
            ],
            "search.rerank_id": [
                {"value": "bge-reranker-v2-m3", "label": "bge-reranker-v2-m3 — jina"},
            ],
        },
    )

    captured = _call_provider_get("intellect-rag")

    assert captured["status"] == 200
    schema = {f["key"]: f for f in captured["payload"]["schema"]}
    assert schema["llm.embedding_model"]["suggestions"][0]["value"] == "text-embedding-3-large"
    assert schema["search.rerank_id"]["suggestions"][0]["value"] == "bge-reranker-v2-m3"
    # Unrelated fields stay untouched.
    assert "suggestions" not in schema["llm.model"]


def test_capability_suggestions_failure_leaves_schema_untouched(tmp_path, monkeypatch):
    routes = _install_get_harness(monkeypatch, tmp_path, [dict(f) for f in _CAP_SCHEMA])
    import api.provider_store as provider_store

    def boom():
        raise RuntimeError("pg down")

    monkeypatch.setattr(provider_store, "capability_field_suggestions", boom)

    captured = _call_provider_get("intellect-rag")

    assert captured["status"] == 200
    assert all("suggestions" not in f for f in captured["payload"]["schema"])


def test_save_intellect_rag_syncs_auxiliary_bindings(tmp_path, monkeypatch):
    """§7.2(c): saving intellect-rag config mirrors model selections into the
    registry bindings — best-effort: no registry → skipped, save succeeds."""
    import api.routes as routes
    import api.provider_store as provider_store

    _install_fake_plugins_pkg(monkeypatch, known_provider="intellect-rag")

    saved = {}
    cfg_mod = types.ModuleType("plugins.rag.intellect-rag.config")
    cfg_mod.load_config = lambda intellect_home: {}
    cfg_mod.save_config = lambda cfg, intellect_home: saved.update(cfg)
    rag_pkg = types.ModuleType("plugins.rag.intellect-rag")
    rag_pkg.config = cfg_mod
    monkeypatch.setitem(sys.modules, "plugins.rag.intellect-rag", rag_pkg)
    monkeypatch.setitem(sys.modules, "plugins.rag.intellect-rag.config", cfg_mod)

    cli_mod = types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    cli_cfg = types.ModuleType("intellect_cli.config")
    cli_cfg.save_env_value = lambda name, value: None
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.config", cli_cfg)

    import api.intellect_home
    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home",
                        lambda: tmp_path)
    # No registry in this environment → the sync degrades to "skipped" and
    # the save must still succeed.
    monkeypatch.setattr(provider_store, "get_registry", lambda: None)

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    handler = MagicMock()
    # Real payload shape: the frontend submits NESTED fields
    # (fields.llm.embedding_model via _setNestedValue) — review F1.
    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_save(
            handler,
            {"fields": {"llm": {"embedding_model": "text-embedding-3-small"},
                        "search": {"rerank_id": "rerank-v3"}},
             "secrets": {}},
            "intellect-rag",
        )

    assert captured["status"] == 200
    assert saved["llm"]["embedding_model"] == "text-embedding-3-small"
    assert captured["payload"]["binding_sync"]["skipped"] is True


def test_save_intellect_rag_skips_binding_sync_when_fields_unchanged(tmp_path, monkeypatch):
    """The frontend autosaves ALL rendered fields on a 500ms debounce —
    unchanged capability fields must not pay DB round-trips (code-review
    F5)."""
    import api.routes as routes
    import api.provider_store as provider_store

    _install_fake_plugins_pkg(monkeypatch, known_provider="intellect-rag")

    saved = {}
    cfg_mod = types.ModuleType("plugins.rag.intellect-rag.config")
    cfg_mod.load_config = lambda intellect_home: {
        "llm": {"embedding_model": "text-embedding-3-small"},
        "search": {"rerank_id": "rerank-v3"},
    }
    cfg_mod.save_config = lambda cfg, intellect_home: saved.update(cfg)
    rag_pkg = types.ModuleType("plugins.rag.intellect-rag")
    rag_pkg.config = cfg_mod
    monkeypatch.setitem(sys.modules, "plugins.rag.intellect-rag", rag_pkg)
    monkeypatch.setitem(sys.modules, "plugins.rag.intellect-rag.config", cfg_mod)

    cli_mod = types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    cli_cfg = types.ModuleType("intellect_cli.config")
    cli_cfg.save_env_value = lambda name, value: None
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.config", cli_cfg)

    import api.intellect_home
    monkeypatch.setattr(api.intellect_home, "resolve_active_intellect_home",
                        lambda: tmp_path)

    calls = []
    monkeypatch.setattr(provider_store, "sync_auxiliary_bindings",
                        lambda fields, **kw: calls.append(fields) or {})

    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["payload"] = payload
        captured["status"] = status
        return True

    handler = MagicMock()
    with patch.object(routes, "j", side_effect=fake_j):
        routes._handle_rag_provider_save(
            handler,
            {"fields": {"llm": {"embedding_model": "text-embedding-3-small"},
                        "search": {"rerank_id": "rerank-v3"}},
             "secrets": {}},
            "intellect-rag",
        )

    assert captured["status"] == 200
    assert captured["payload"]["binding_sync"]["reason"] == "unchanged"
    assert calls == []  # sync_auxiliary_bindings never ran
