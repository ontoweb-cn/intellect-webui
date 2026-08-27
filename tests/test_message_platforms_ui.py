"""Static wiring checks for the Settings → 消息平台 panel (P2)."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent


def _read(name):
    return (REPO_ROOT / name).read_text(encoding="utf-8")


def test_index_html_has_message_platforms_menu_and_pane():
    html = _read("static/index.html")
    assert 'data-settings-section="message-platforms"' in html
    assert 'id="settingsPaneMessagePlatforms"' in html
    assert 'id="messagePlatformsList"' in html
    assert 'id="messagePlatformsRollbackBtn"' in html
    assert "static/message-platforms.js" in html


def test_panels_js_wires_section_and_lazy_load():
    js = _read("static/panels.js")
    assert "message-platforms" in js
    assert "loadMessagePlatformsPanel" in js


def test_message_platforms_js_hits_api_and_migrate():
    js = _read("static/message-platforms.js")
    assert "api('/api/message-platforms'" in js
    assert "api('/api/message-platforms/migrate'" in js
    assert "dry_run: true" in js
    assert "api('/api/message-platforms/migrate/rollback'" in js
    assert "window.loadMessagePlatformsPanel" in js


def test_message_platforms_js_only_sends_enabled_when_changed():
    js = _read("static/message-platforms.js")
    assert "data-mp-enabled-original" in js
    assert "if (enabledEl.checked !== originalEnabled) payload.enabled = enabledEl.checked;" in js
    assert "payload = { id: platformId, enabled:" not in js


def test_message_platforms_js_uses_official_logos():
    js = _read("static/message-platforms.js")
    assert "var _MP_LOGOS" in js
    for key in ("telegram", "discord", "slack", "dingtalk", "feishu", "wecom", "weixin", "email"):
        assert key + ": {" in js
    assert 'class="mp-logo"' in js
    # No emoji placeholder should be used for the channel header anymore.
    assert "esc(p.emoji || '📡')" not in js


def test_message_platforms_js_uses_rag_style_switch():
    js = _read("static/message-platforms.js")
    assert 'class="mp-toggle"' in js
    assert 'class="mp-toggle-input"' in js
    assert 'class="mp-toggle-track"' in js
    assert 'class="mp-toggle-thumb"' in js
    assert "window._mpToggleEnabled" in js
    assert "JSON.stringify({ id: platformId, enabled: enabledEl.checked })" in js
    assert "data-mp-enabled-original" in js
    assert "platform_status" in js
    assert "message_platforms_disabled_source_env" in js


def test_message_platforms_js_uses_state_aware_source_label_on_render():
    js = _read("static/message-platforms.js")
    # Initial render routes through the state-aware tooltip helper, so a
    # disabled platform never shows "Enabled by ...".
    assert "_mpToggleTitle({ enabled: p.enabled, enabled_source: p.enabled_source }, envVarName)" in js
    assert "_mpEnabledSourceLabel(status)" in js
    assert "message_platforms_disabled_source_yaml" in js
    assert "message_platforms_disabled_source_credentials" in js


def test_message_platforms_js_disables_toggle_when_env_controlled():
    js = _read("static/message-platforms.js")
    assert "envControlled = p.enabled_source === 'env'" in js
    assert "envControlled ? ' disabled' : ''" in js
    assert "if (enabledEl.disabled) return;" in js
    assert "message_platforms_env_controlled_toggle" in js


def test_message_platforms_js_places_toggle_in_header_with_tooltip():
    js = _read("static/message-platforms.js")
    assert 'class="mp-card-header"' in js
    assert "_mpToggleTitle(" in js
    assert "toggleEl.title" in js
    # Source/status hint is now a tooltip, not an inline row next to the switch.
    assert "'-enabled-source'" not in js


def test_message_platforms_toggle_tooltip_and_error_toast_fixes():
    js = _read("static/message-platforms.js")
    # Tooltip action words must be translated through i18n keys.
    assert "_mpT('message_platforms_disable', 'Disable')" in js
    assert "_mpT('message_platforms_enable', 'Enable')" in js
    # Error toasts use the explicit duration + type signature; no 'error' as duration.
    assert "showToast(" in js
    assert "5000, 'error')" in js
    assert not re.search(r"showToast\([^,]+,\s*'error'\)", js)


def test_style_css_has_message_platform_logo_and_switch():
    css = _read("static/style.css")
    assert ".mp-card-header" in css
    assert ".mp-logo" in css
    assert ".mp-toggle-track" in css
    assert ".mp-toggle-input:checked + .mp-toggle-track" in css


def test_routes_require_admin_for_message_platform_writes():
    routes = _read("api/routes.py")
    assert routes.count("_require_admin(handler)") >= 3


def test_i18n_has_en_and_zh_keys():
    i18n = _read("static/i18n.js")
    assert "settings_tab_message_platforms: 'Message Gateway'" in i18n
    assert "settings_tab_message_platforms: '消息网关'" in i18n
    assert "message_platforms_saved: '已保存，重启 Gateway 后生效。'" in i18n
    assert "message_platforms_rollback: 'Rollback migration'" in i18n
    assert "message_platforms_rollback: '回滚迁移'" in i18n
    assert "message_platforms_enable: 'Enable'" in i18n
    assert "message_platforms_enable: '启用'" in i18n
    assert "message_platforms_disable: 'Disable'" in i18n
    assert "message_platforms_disable: '禁用'" in i18n


def test_index_html_labels_panel_as_message_gateway():
    html = _read("static/index.html")
    assert ">消息网关</span>" in html
    assert "settings_section_message_platforms_title\">消息网关</div>" in html
    assert "消息平台" not in html


def test_password_input_leaves_room_for_show_button():
    js = _read("static/message-platforms.js")
    assert "flex:1;min-width:0;width:auto" in js
    assert "flex-shrink:0" in js
