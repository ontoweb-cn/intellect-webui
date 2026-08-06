"""P0-1 — RAG settings panel wiring regression tests.

Covers the review fix plan:
  - static/index.html: settings menu entry, settingsPaneRag container, script tag
  - static/panels.js: switchSettingsSection 'rag' branch + loadRagPanel()
  - static/style.css: rag panel styles restored
  - static/rag-settings.js: kag display name
  - api/routes.py: _handle_rag_provider_set_active validates provider exists;
    provider config get/save support lightrag + kag loaders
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


def test_rag_secret_env_var_keeps_lightrag_legacy_alias(monkeypatch):
    import api.routes as routes

    monkeypatch.setenv("LIGHTRAG_API_KEY", "x")
    assert routes._rag_secret_env_var("lightrag", "server.api_key") == "LIGHTRAG_API_KEY"
    assert routes._rag_secret_env_var("kag", "writer_token") == "WRITER_TOKEN"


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
