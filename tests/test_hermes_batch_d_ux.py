"""UX-1 / UX-2 regression tests (static contracts for frontend accessibility & todos tray)."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_ux1_a11y_helpers_live_region_and_inert():
    ui = (REPO / "static" / "ui.js").read_text(encoding="utf-8")
    html = (REPO / "static" / "index.html").read_text(encoding="utf-8")
    css = (REPO / "static" / "style.css").read_text(encoding="utf-8")

    assert 'id="srLiveRegion"' in html and 'aria-live="polite"' in html
    assert "intellect-screen-reader-mode" in ui
    assert "function isScreenReaderModeEnabled(" in ui
    assert "function setScreenReaderMode(" in ui
    assert "function announceA11y(" in ui
    assert "function applyScreenReaderMode(" in ui
    assert "dataset.screenReader" in ui
    assert "function _setModalBackgroundInert(" in ui
    assert "setAttribute('inert','')" in ui
    assert "_setModalBackgroundInert(true)" in ui
    assert "_setModalBackgroundInert(false)" in ui
    assert 'id="settingsScreenReaderMode"' in html
    assert 'html[data-screen-reader="1"]' in css


def test_ux1_middle_click_and_camera_and_touch_targets():
    sessions = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
    html = (REPO / "static" / "index.html").read_text(encoding="utf-8")
    boot = (REPO / "static" / "boot.js").read_text(encoding="utf-8")
    css = (REPO / "static" / "style.css").read_text(encoding="utf-8")

    assert "onauxclick" in sessions
    assert "e.button===1" in sessions
    assert "e.metaKey||e.ctrlKey" in sessions
    assert "_sessionUrlForSid(s.session_id)" in sessions
    assert "'/session/'+encodeURIComponent" not in sessions
    assert "window.open(" in sessions

    assert 'id="cameraInput"' in html and 'capture="environment"' in html
    assert 'id="btnCamera"' in html
    assert "cameraInput" in boot
    assert "min-width:44px;min-height:44px" in css


def test_ux2_chat_todos_tray_toggle_and_single_entry():
    panels = (REPO / "static" / "panels.js").read_text(encoding="utf-8")
    html = (REPO / "static" / "index.html").read_text(encoding="utf-8")
    ui = (REPO / "static" / "ui.js").read_text(encoding="utf-8")

    assert 'id="chatTodosTray"' in html
    assert 'id="settingsChatTodosTray"' in html
    assert "intellect-chat-todos-tray" in panels
    assert "localStorage.getItem(CHAT_TODOS_TRAY_KEY)==='1'" in panels
    assert "localStorage.setItem(CHAT_TODOS_TRAY_KEY,enabled?'1':'0')" in panels
    assert "function renderChatTodosTray(" in panels
    assert "function setChatTodosTrayEnabled(" in panels
    assert "function _syncTodosNavVisibility(" in panels
    assert "nav-tab-hidden" in panels
    assert "renderChatTodosTray()" in panels
    assert "renderChatTodosTray" in ui  # triggered after renderMessages
