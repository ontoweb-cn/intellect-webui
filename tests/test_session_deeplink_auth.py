"""Session deep-link auth gate and login redirect-loop guards."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_members_webui import members_enabled_home

REPO = Path(__file__).parent.parent
LOGIN_JS = (REPO / "static" / "login.js").read_text(encoding="utf-8")
MEMBERS_PY = (REPO / "api" / "members.py").read_text(encoding="utf-8")


class TestLoginSignedOutNoSessionBounce:
    def test_legacy_no_password_does_not_auto_redirect_to_session_deeplink(self):
        assert "_isSessionDeeplinkPath" in LOGIN_JS
        legacy_block = LOGIN_JS.split("if (ctx.mode === 'legacy')", 1)[1].split(
            "if (singleEl) singleEl.classList.add('hidden');", 1
        )[0]
        assert "loginSignedOut && ctx.login_complete" in legacy_block
        assert "_isSessionDeeplinkPath(nextPath)" in legacy_block

    def test_safe_next_path_strips_session_deeplink_after_sign_out(self):
        body = LOGIN_JS.split("function _safeNextPath()", 1)[1].split("function _isSessionDeeplinkPath", 1)[0]
        assert "loginSignedOut && _isSessionDeeplinkPath(raw)" in body


class TestSignOutLoginNextSessionStrip:
    MEMBER_AUTH_JS = (REPO / "static" / "member-auth.js").read_text(encoding="utf-8")
    SESSIONS_JS = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
    BOOT_JS = (REPO / "static" / "boot.js").read_text(encoding="utf-8")

    def test_member_sign_out_does_not_carry_session_deeplink_in_next(self):
        assert "_memberLoginNextAfterSignOut" in self.MEMBER_AUTH_JS
        assert "isSessionDeeplinkPath" in self.MEMBER_AUTH_JS

    def test_shared_session_deeplink_helper_in_sessions_js(self):
        assert "function isSessionDeeplinkPath(path)" in self.SESSIONS_JS
        assert "window.isSessionDeeplinkPath=isSessionDeeplinkPath" in self.SESSIONS_JS

    def test_boot_validates_url_session_against_sidebar(self):
        assert "let urlSession=" in self.BOOT_JS
        assert "!_sessionIdVisibleInSidebar(urlSession)" in self.BOOT_JS
        assert "_abandonInaccessibleSession(urlSession" in self.BOOT_JS


class TestLoginRedirectLocation:
    def test_session_deeplink_uses_parent_relative_login(self):
        from urllib.parse import ParseResult

        from api.helpers import login_redirect_location

        loc = login_redirect_location(
            ParseResult("", "", "/session/deadbeefcafe", "", "", ""),  # type: ignore[arg-type]
        )
        assert loc.startswith("../login?next=")
        assert "deadbeefcafe" in loc
        assert "/session/login" not in loc

    def test_non_session_path_uses_same_dir_login(self):
        from urllib.parse import ParseResult

        from api.helpers import login_redirect_location

        loc = login_redirect_location(ParseResult("", "", "/", "", "", ""))  # type: ignore[arg-type]
        assert loc.startswith("login?next=")
        assert not loc.startswith("../")


class TestSessionDeeplinkMemberGate:
    def test_members_module_defines_deeplink_helper(self):
        assert "_is_session_deeplink_path" in MEMBERS_PY

    def test_check_member_access_gates_session_deeplink(self):
        assert "_is_session_deeplink_path(parsed.path" in MEMBERS_PY
        assert "login_redirect_location(parsed)" in MEMBERS_PY

    def test_session_deeplink_excludes_login_segment(self):
        from api.members import _is_session_deeplink_path

        assert _is_session_deeplink_path("/session/deadbeef")
        assert not _is_session_deeplink_path("/session/login")

    def test_session_deeplink_redirects_to_login_without_member(
        self, members_enabled_home, test_server, base_url
    ):
        import http.client
        import json
        import urllib.parse

        host = urllib.parse.urlparse(base_url)
        status_conn = http.client.HTTPConnection(host.hostname, host.port, timeout=15)
        status_conn.request("GET", "/api/members/status")
        status_resp = status_conn.getresponse()
        members_status = json.loads(status_resp.read().decode())
        status_conn.close()
        assert members_status.get("enabled") is True, members_status
        assert members_status.get("agent_available") is True, members_status

        conn = http.client.HTTPConnection(host.hostname, host.port, timeout=15)
        conn.request("GET", "/session/deadbeefcafe")
        resp = conn.getresponse()
        location = resp.getheader("Location") or ""
        body_head = resp.read(120)
        conn.close()
        assert resp.status in (301, 302, 303, 307, 308), (
            f"expected redirect, got {resp.status} body={body_head!r} members={members_status}"
        )
        assert "login" in location
        assert "next=" in location
        assert "deadbeefcafe" in location
        assert "/session/login" not in location
        assert location.startswith("../login?") or location.startswith("/login?")

    def test_session_manifest_not_gated(self, members_enabled_home, base_url):
        import json
        import urllib.request

        with urllib.request.urlopen(
            f"{base_url}/session/manifest.json", timeout=15
        ) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode())
        assert data.get("name") or data.get("short_name")
