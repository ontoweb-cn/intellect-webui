"""Plugin-manager runtime capability and toggle-state regressions."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from api import plugins_manage

from tests.agent_gate import requires_team


ROOT = Path(__file__).resolve().parents[1]


def test_host_unavailable_message_is_defined():
    """回归：503 文案常量必须是已定义的字符串。

    曾经误写成自赋值 ``_PLUGIN_HOST_UNAVAILABLE_MSG = _PLUGIN_HOST_UNAVAILABLE_MSG``，
    模块导入即 NameError，整个插件管理路由（含 /manage/list）直接 500。
    """
    msg = plugins_manage._PLUGIN_HOST_UNAVAILABLE_MSG
    assert isinstance(msg, str)
    assert msg.strip()


def test_get_degrades_to_503_when_host_missing(monkeypatch):
    """宿主缺 intellect_cli.plugins 时，GET 路由返回 503 而不是 500。"""
    calls = {}

    def fake_j(handler, payload, status=200):
        calls["payload"] = payload
        calls["status"] = status

    monkeypatch.setattr(plugins_manage, "j", fake_j)
    monkeypatch.setattr(plugins_manage, "_host_plugins_available", lambda: False)

    handled = plugins_manage.handle_get(
        object(), SimpleNamespace(path="/api/plugins/manage/list")
    )

    assert handled is True
    assert calls["status"] == 503
    assert calls["payload"]["code"] == "PLUGIN_HOST_UNAVAILABLE"
    assert calls["payload"]["error"]


def test_local_standalone_plugin_is_toggleable():
    with patch.dict("os.environ", {}, clear=True):
        result = plugins_manage._plugin_management_fields({"kind": "standalone"})

    assert result["toggleable"] is True
    assert result["management_scope"] == "webui"


def test_remote_plugin_toggle_is_disabled():
    with patch.dict(
        "os.environ",
        {"INTELLECT_REMOTE_AGENT_URL": "http://intellect-gateway:9091"},
        clear=True,
    ):
        result = plugins_manage._plugin_management_fields({"kind": "standalone"})

    assert result["toggleable"] is False
    assert result["management_scope"] == "remote"
    assert "Gateway" in result["management_reason"]


def test_subsystem_plugin_toggle_is_disabled_even_locally():
    with patch.dict("os.environ", {}, clear=True):
        with patch.object(plugins_manage, "_get_active_memory_provider", return_value=""):
            for kind in ("exclusive", "model-provider", "rag"):
                result = plugins_manage._plugin_management_fields({"kind": kind})
                assert result["toggleable"] is False
                assert result["management_scope"] == "subsystem"


def test_exclusive_plugin_fields_report_inactive_memory_provider():
    with patch.object(plugins_manage, "_get_active_memory_provider", return_value=""):
        result = plugins_manage._plugin_management_fields({"kind": "exclusive"})

    assert result["toggleable"] is False
    assert result["management_scope"] == "subsystem"
    assert result["provider_active"] is False
    assert result["provider_name"] == ""
    assert "Settings → Memory Provider" in result["management_reason"]


def test_exclusive_plugin_fields_report_active_memory_provider():
    with patch.object(plugins_manage, "_get_active_memory_provider", return_value="intellect-mem"):
        result = plugins_manage._plugin_management_fields({
            "kind": "exclusive",
            "key": "intellect-mem",
            "name": "intellect-mem",
        })

    assert result["toggleable"] is False
    assert result["provider_active"] is True
    assert result["provider_name"] == "intellect-mem"
    assert "intellect-mem" in result["management_reason"]


def test_exclusive_plugin_fields_only_mark_selected_provider_active():
    with patch.object(plugins_manage, "_get_active_memory_provider", return_value="intellect-mem"):
        selected = plugins_manage._plugin_management_fields({
            "kind": "exclusive",
            "key": "intellect-mem",
            "name": "intellect-mem",
        })
        other = plugins_manage._plugin_management_fields({
            "kind": "exclusive",
            "key": "mem0",
            "name": "mem0",
        })

    assert selected["provider_active"] is True
    assert selected["provider_name"] == "intellect-mem"
    assert other["provider_active"] is False
    assert other["provider_name"] == "intellect-mem"


def test_exclusive_display_state_clears_raw_error_and_marks_active():
    inactive = plugins_manage._exclusive_display_state({
        "kind": "exclusive",
        "provider_active": False,
        "error": "kind='exclusive' — plugin is handled by its own category discovery",
        "status": "skipped_exclusive",
    })
    assert inactive["error"] == ""
    assert inactive["status"] == "skipped_exclusive"
    assert inactive["activation"] == "exclusive"
    assert inactive["enabled"] is False

    active = plugins_manage._exclusive_display_state({
        "kind": "exclusive",
        "provider_active": True,
        "provider_name": "intellect-mem",
        "error": "kind='exclusive' — plugin is handled by its own category discovery",
        "status": "skipped_exclusive",
    })
    assert active["error"] == ""
    assert active["status"] == "exclusive_active"
    assert active["activation"] == "exclusive"
    assert active["enabled"] is True


def test_frontend_disables_unavailable_toggles_and_checks_loaded_state():
    source = (ROOT / "static" / "plugins-manage.js").read_text(encoding="utf-8")

    assert "plugin.toggleable === false" in source
    assert "management_reason" in source
    # Only a hard load failure (status "failed") is surfaced as an error —
    # register()-less plugins loaded by a subsystem stay a config success.
    assert "result.status === 'failed'" in source
    assert "p.status === 'failed' && p.error" in source
    assert "disabled'}" in source
    # Bulk collection excludes non-toggleable plugins and counts applied
    # results explicitly instead of falling back to the requested key count.
    assert "p.toggleable !== false" in source
    assert "typeof res.count === 'number'" in source


def test_frontend_renders_exclusive_provider_state_and_config_entry():
    source = (ROOT / "static" / "plugins-manage.js").read_text(encoding="utf-8")

    assert "provider_active" in source
    assert "exclusive_active" in source
    assert "openMemoryProviderSettings" in source
    assert "plugins_configure_provider" in source
    # The raw exclusive-skip note must not be rendered as a red error block.
    assert "data.error && data.status === 'failed'" in source
    assert "p.error && p.status === 'failed'" in source

    i18n = (ROOT / "static" / "i18n.js").read_text(encoding="utf-8")
    assert "plugins_status_exclusive_active:" in i18n
    assert "plugins_configure_provider:" in i18n


@requires_team
def test_bulk_skips_non_toggleable_plugins():
    """The bulk endpoint must not bypass the single-key toggleable gate."""
    from unittest.mock import MagicMock, patch

    handler = MagicMock()
    parsed = MagicMock()
    mgr = MagicMock()

    loaded_rag = MagicMock()
    loaded_rag.manifest.kind = "rag"
    loaded_rag.manifest.key = "rag/hybrid"
    loaded_rag.manifest.name = "rag-hybrid"
    loaded_std = MagicMock()
    loaded_std.manifest.kind = "standalone"
    loaded_std.manifest.key = "disk-cleanup"
    loaded_std.manifest.name = "disk-cleanup"

    def _find_loaded(key):
        return {"rag/hybrid": loaded_rag, "disk-cleanup": loaded_std}.get(key)

    mgr._find_loaded = _find_loaded
    mgr._config_plugin_key = lambda m: m.key or m.name

    captured = {}

    def _fake_ok(handler, payload):
        captured["payload"] = payload
        return True

    with patch.object(plugins_manage, "read_body", return_value={
            "keys": ["rag/hybrid", "disk-cleanup"], "action": "enable"}), \
         patch.object(plugins_manage, "_get_manager", return_value=mgr), \
         patch.object(plugins_manage, "_invalidate_agent_cache"), \
         patch.object(plugins_manage, "_ok", side_effect=_fake_ok), \
         patch("intellect_cli.plugins_cmd._get_enabled_set", return_value=set()), \
         patch("intellect_cli.plugins_cmd._get_disabled_set", return_value=set()), \
         patch("intellect_cli.plugins_cmd._save_enabled_set"), \
         patch("intellect_cli.plugins_cmd._save_disabled_set"):
        plugins_manage._handle_bulk(handler, parsed)

    payload = captured["payload"]
    assert payload["applied"] == ["disk-cleanup"]
    assert {"key": "rag/hybrid", "reason": "not_toggleable"} in payload["skipped"]
    assert payload["count"] == 1


def test_enable_only_rejects_hard_load_failure():
    """A config-level enable of a subsystem-activated plugin must not 409."""
    from unittest.mock import MagicMock, patch

    handler = MagicMock()
    mgr = MagicMock()
    # register()-less plugin: config-enabled but activated by its own subsystem.
    mgr.enable_plugin.return_value = {
        "key": "skills-pack",
        "loaded": False,
        "status": "skipped_no_register",
        "error": "Plugin has no register() function, so the general loader has nothing to activate",
    }
    mgr.get_plugin_detail.return_value = {"kind": "standalone"}

    with patch.object(plugins_manage, "_get_manager", return_value=mgr), \
         patch.object(plugins_manage, "_invalidate_agent_cache") as inval:
        result = plugins_manage._handle_enable(handler, "skills-pack")

    assert result is True
    mgr.enable_plugin.assert_called_once_with("skills-pack")
    inval.assert_called_once()  # toolset did change (config enabled)

    # Hard load failure → 409 error path, and the agent cache is NOT evicted.
    mgr.enable_plugin.return_value = {
        "key": "broken",
        "loaded": False,
        "status": "failed",
        "error": "ImportError: no module named xyz",
    }
    with patch.object(plugins_manage, "_get_manager", return_value=mgr), \
         patch.object(plugins_manage, "_invalidate_agent_cache") as inval, \
         patch.object(plugins_manage, "_error", return_value=True) as err:
        plugins_manage._handle_enable(handler, "broken")

    err.assert_called_once()
    inval.assert_not_called()
