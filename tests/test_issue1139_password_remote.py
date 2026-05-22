"""Tests for issue #1139 — password/auth controls moved to title-bar profile menu."""

import re


def test_system_pane_has_save_button():
    """The System settings pane must include a Save Settings button."""
    with open("static/index.html", encoding="utf-8") as f:
        html = f.read()

    start = html.index('id="settingsPaneSystem"')
    end_marker = "</div>\n      </div>\n    </div>"
    end = html.index(end_marker, start) + len(end_marker)
    pane_block = html[start:end]

    assert "saveSettings()" in pane_block, (
        'System pane must contain a Save Settings button (onclick="saveSettings()")'
    )


def test_system_pane_no_password_or_auth_buttons():
    """Password, disable auth, and sign out moved out of Settings."""
    with open("static/index.html", encoding="utf-8") as f:
        html = f.read()

    start = html.index('id="settingsPaneSystem"')
    end_marker = "</div>\n      </div>\n    </div>"
    end = html.index(end_marker, start) + len(end_marker)
    pane_block = html[start:end]

    assert "settingsPassword" not in pane_block
    assert "btnDisableAuth" not in pane_block
    assert "btnSignOut" not in pane_block


def test_profile_menu_has_password_and_auth_actions():
    with open("static/index.html", encoding="utf-8") as f:
        html = f.read()
    assert 'id="userProfilePassword"' in html
    assert 'id="userProfileDisableAuth"' in html
    assert 'id="userProfileSignOut"' in html


def test_user_profile_saves_password():
    with open("static/user-profile.js", encoding="utf-8") as f:
        src = f.read()
    assert "_set_password" in src


def test_disable_auth_sends_clear_password():
    with open("static/panels.js", encoding="utf-8") as f:
        src = f.read()
    assert "_clear_password:true" in src


def test_all_settings_panes_have_save_button():
    with open("static/index.html", encoding="utf-8") as f:
        html = f.read()

    panes = re.findall(
        r'<div class="settings-pane" id="(settingsPane\w+)"[^>]*>(.*?)</div>\s*</div>',
        html,
        re.DOTALL,
    )

    for pane_id, pane_html in panes:
        if pane_id in ("settingsPaneProviders", "settingsPaneAppearance"):
            continue
        has_inputs = bool(re.search(r"<input|<select|<textarea", pane_html))
        if has_inputs:
            assert "saveSettings()" in pane_html, (
                f"{pane_id} has input fields but no Save Settings button"
            )
