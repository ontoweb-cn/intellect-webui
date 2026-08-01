"""Plugin-manager runtime capability and toggle-state regressions."""

from pathlib import Path
from unittest.mock import patch

from api import plugins_manage


ROOT = Path(__file__).resolve().parents[1]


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
        for kind in ("exclusive", "model-provider", "rag"):
            result = plugins_manage._plugin_management_fields({"kind": kind})
            assert result["toggleable"] is False
            assert result["management_scope"] == "subsystem"


def test_frontend_disables_unavailable_toggles_and_checks_loaded_state():
    source = (ROOT / "static" / "plugins-manage.js").read_text(encoding="utf-8")

    assert "plugin.toggleable === false" in source
    assert "management_reason" in source
    assert "result.loaded !== true" in source
    assert "disabled'}" in source
