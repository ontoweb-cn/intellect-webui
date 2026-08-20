"""Static wiring checks for the Settings → 消息平台 panel (P2)."""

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


def test_routes_require_admin_for_message_platform_writes():
    routes = _read("api/routes.py")
    assert routes.count("_require_admin(handler)") >= 3


def test_i18n_has_en_and_zh_keys():
    i18n = _read("static/i18n.js")
    assert "settings_tab_message_platforms: 'Message Platforms'" in i18n
    assert "settings_tab_message_platforms: '消息平台'" in i18n
    assert "message_platforms_saved: '已保存，重启 Gateway 后生效。'" in i18n
    assert "message_platforms_rollback: 'Rollback migration'" in i18n
    assert "message_platforms_rollback: '回滚迁移'" in i18n
