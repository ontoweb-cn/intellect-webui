"""Frontend guards for per-member session sidebar (multi-user)."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).parent.parent
SESSIONS_JS = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
BOOT_JS = (REPO / "static" / "boot.js").read_text(encoding="utf-8")


def test_boot_resolves_member_before_session_list():
    init_pos = BOOT_JS.index("await initMemberAuth();")
    render_pos = BOOT_JS.index("await renderSessionList();", init_pos)
    assert render_pos > init_pos


def test_no_legacy_localstorage_fallback_on_boot():
    assert "localStorage.getItem('intellect-webui-session')" not in BOOT_JS


def test_member_scoped_storage_no_shared_key_when_multi_user():
    assert "_multiUserMembersEnabled()" in SESSIONS_JS
    assert "if(!mid) return null" in SESSIONS_JS
    assert "_filterSessionsForCurrentMember" in SESSIONS_JS
    assert "if(!actor) return list" in SESSIONS_JS


def test_bfcache_refetches_session_list():
    pageshow = BOOT_JS.split("window.addEventListener('pageshow'", 1)[1]
    handler = pageshow.split("});", 1)[0]
    assert "await Promise.all([_bfcacheChrome, renderSessionList()])" in handler


def test_load_session_rejects_foreign_member():
    assert "_rejectSessionIfWrongMember" in SESSIONS_JS
    assert "_reconcileActiveSessionWithSidebarScope" in SESSIONS_JS
    assert "_abandonInaccessibleSession" in SESSIONS_JS
    assert "_sessionVisibleInServerSidebar" in SESSIONS_JS
    assert "_rejectSessionIfWrongMember(data.session, sid)" in SESSIONS_JS
    assert "if(!actor) return true" in SESSIONS_JS
    assert "if(!owner) return true" in SESSIONS_JS
    assert "if(deeplink||savedMatch)" in SESSIONS_JS
    tap = SESSIONS_JS.split("_tapTimer=setTimeout(async", 1)[1].split("}, delay);", 1)[0]
    assert "try{" in tap and "await loadSession" in tap and "catch(_loadErr)" in tap


def test_server_maps_session_access_denied_to_404():
    server = (REPO / "server.py").read_text(encoding="utf-8")
    assert "from api.session_visibility import SessionAccessDenied" in server
    assert "except SessionAccessDenied:" in server
    assert "'code': 'session_not_found'" in server


def test_session_access_denied_not_cli_fallback():
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    marker = 'if parsed.path == "/api/session":'
    block = routes.split(marker, 1)[1].split('if parsed.path == "/api/session/lineage/report"', 1)[0]
    assert "except SessionAccessDenied:" in block
    deny_pos = block.index("except SessionAccessDenied:")
    key_pos = block.index("except KeyError:")
    assert deny_pos < key_pos
