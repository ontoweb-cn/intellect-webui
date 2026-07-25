"""Regression tests for frontend routing under subpath mounts like /intellect/."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_workspace_api_401_redirect_uses_relative_login_path():
    src = read("static/workspace.js")
    assert "res.status===401" in src
    assert "window.location.href='login?next='" in src, (
        "workspace api() must redirect to relative login?next= so /intellect/ "
        "does not escape to the personal site root /login."
    )
    assert "window.location.href='/login?next='" not in src


def test_ui_401_redirect_helper_uses_relative_login_path():
    src = read("static/ui.js")
    assert "function _redirectIfUnauth" in src
    # Must resolve login URL via document.baseURI so subpath mounts
    # (e.g. /intellect/) stay within the mount rather than escaping to root.
    assert "document.baseURI" in src, (
        "UI auth-expiry redirect must use document.baseURI to stay under the "
        "current subpath mount."
    )
    assert "loginUrl.searchParams.set('next'" in src, (
        "UI auth-expiry redirect must append ?next= via URLSearchParams for "
        "correct encoding under subpath mounts."
    )
    assert "window.location.href='/login?next='" not in src


def test_server_auth_redirect_uses_relative_login_path_with_encoded_next():
    src = read("api/auth.py")
    assert "login_redirect_location(parsed)" in src
    assert "handler.send_header('Location', '/login?next='" not in src


def test_session_deeplink_auth_redirect_uses_parent_relative_login():
    helpers = read("api/helpers.py")
    assert "def login_redirect_location" in helpers
    assert "../login" in helpers
    assert "_is_session_deeplink_path" in helpers


def test_direct_frontend_fetches_are_relative_to_current_mount():
    for path in ("static/boot.js", "static/sessions.js", "static/ui.js",
                 "static/commands.js", "static/member-auth.js",
                 "static/messages.js", "static/user-profile.js"):
        src = read(path)
        assert "fetch('/api/" not in src, (
            f"{path} must not fetch root /api/* because /intellect/ is subpath mounted."
        )
        assert 'fetch("/api/' not in src
    # Ontology files must resolve paths through the shared _resolveUrl() helper
    for path in ("static/ontology-panel.js", "static/ontology-sidebar.js",
                 "static/ontology-graph-overview.js", "static/ontology-editor.js"):
        src = read(path)
        assert "window._resolveUrl" in src, (
            f"{path} must delegate to window._resolveUrl for subpath-safe URL resolution."
        )
        assert "fetch(_resolveUrl(" in src, (
            f"{path} must route fetch() through _resolveUrl() for subpath safety."
        )
    # boot.js defines the canonical window._resolveUrl shared by all modules
    assert "window._resolveUrl" in read("static/boot.js")
    assert "document.baseURI" in read("static/boot.js")
    assert "fetch('/health'" not in read("static/ui.js")
    assert "new URL('health'" in read("static/ui.js")


def test_direct_frontend_event_sources_are_relative_to_current_mount():
    src = read("static/messages.js")
    assert "EventSource('/api/" not in src
    assert 'EventSource("/api/' not in src
    for endpoint in ("api/approval/stream", "api/clarify/stream", "api/chat/stream"):
        assert endpoint in src
        assert "new URL(" in src


def test_login_register_api_urls_use_base_uri_not_origin():
    """login.js _loginApi() and register.js _api() must resolve paths against
    document.baseURI so subpath mounts like /intellect/ are preserved. Using
    window.location.origin escapes the mount prefix and causes 404s."""
    for path in ("static/login.js", "static/register.js"):
        src = read(path)
        assert "document.baseURI" in src, (
            f"{path} must use document.baseURI for subpath-safe URL resolution."
        )
        # The URL-construction pattern must not use window.location.origin as the
        # base — it should use document.baseURI || window.location.href.
        assert "new URL(p, window.location.origin)" not in src, (
            f"{path} must not use window.location.origin as the URL base — "
            "it escapes subpath mounts."
        )


def test_login_safe_next_path_uses_home_path_for_subpath_safety():
    """login.js _safeNextPath() must not return a bare root / when the server
    generates ?next=/ (backend-relative, without the subpath prefix).  The
    catch fallback must also use _homePath() instead of the hardcoded '/'."""
    src = read("static/login.js")
    # Catch block must not hardcode '/'; must fall through to _homePath().
    assert "return _homePath();" in src, (
        "login.js _safeNextPath() catch block must return _homePath() instead "
        "of '/' so the post-login redirect stays within the subpath mount."
    )
    # Must have the subpath-prefix normalisation: check hp (home path) and
    # prepend it when the raw next value lacks the prefix.
    assert "var hp = _homePath()" in src, (
        "login.js _safeNextPath() must compute home path and prepend it when "
        "next= is a server-generated backend-relative path without the subpath prefix."
    )
    assert "hp + raw.slice(1)" in src, (
        "login.js _safeNextPath() must prepend the home path to server-generated "
        "next values that are missing the subpath prefix."
    )
    assert "hp !== '/' && raw.indexOf(hp) === 0" in src, (
        "login.js _safeNextPath() must detect whether raw already has the "
        "subpath prefix and only return raw when it does."
    )
    # The redundant 'if (raw === \"/\") return hp' special case must not be present
    # — the general fallthrough handles it identically.
    assert "raw === '/'" not in src, (
        "login.js _safeNextPath() must not have a redundant raw === '/' check; "
        "the fallthrough already produces the same result."
    )


def test_register_safe_next_path_subpath_aware():
    """register.js _safeNextPath() must also handle server-generated ?next=/
    values that lack the subpath prefix, and must use _homePath() for all
    fallback paths (not './') for consistency with login.js."""
    src = read("static/register.js")
    assert "function _homePath()" in src, (
        "register.js must define _homePath() so _safeNextPath() can compute "
        "the subpath prefix for normalising server-generated ?next= values."
    )
    assert "document.baseURI" in src, (
        "register.js _homePath() must use document.baseURI to detect the "
        "subpath mount prefix."
    )
    assert "var hp = _homePath()" in src, (
        "register.js _safeNextPath() must compute the home path and use it "
        "to normalise server-generated (subpath-less) ?next= values."
    )
    assert "hp + raw.slice(1)" in src, (
        "register.js _safeNextPath() must prepend the home path to "
        "server-generated ?next= values that are missing it."
    )
    # Must use _homePath() everywhere the old code returned './' — the
    # catch block and the missing-next / validation-failure branches.
    assert "return _homePath()" in src, (
        "register.js _safeNextPath() must return _homePath() (not './') so "
        "the fallback is an absolute path safe for OAuth return_to round-trips."
    )
    assert "return './'" not in src, (
        "register.js _safeNextPath() must not fall back to './'; relative paths "
        "lose their meaning when round-tripped through OAuth server redirects."
    )


def test_is_session_deeplink_path_finds_session_anywhere_in_path():
    """Both login.js and sessions.js must locate /session/ at any position in
    the path, not just at position 0.  Under subpath mounts like /intellect/
    the path is /intellect/session/<id> — index 0 would miss it."""
    login = read("static/login.js")
    sessions = read("static/sessions.js")

    # login.js _isSessionDeeplinkPath
    assert "var idx = path.indexOf('/session/')" in login or \
           "idx = path.indexOf('/session/')" in login, (
        "login.js _isSessionDeeplinkPath must search for /session/ at any "
        "position to support subpath-prefixed session deep-links."
    )
    assert "idx === -1" in login, (
        "login.js _isSessionDeeplinkPath must check for /session/ not-found "
        "before extracting the tail."
    )

    # sessions.js isSessionDeeplinkPath
    assert "const idx=p.indexOf('/session/')" in sessions or \
           "idx=p.indexOf('/session/')" in sessions, (
        "sessions.js isSessionDeeplinkPath must search for /session/ at any "
        "position to support subpath-prefixed session deep-links."
    )
    assert "idx===-1" in sessions, (
        "sessions.js isSessionDeeplinkPath must check for /session/ not-found."
    )


def test_oauth_error_redirect_path_uses_relative_urls():
    """_oauth_error_redirect_path must use relative paths (../../../) from the
    OAuth callback endpoint so the browser preserves the subpath mount prefix
    in HTTP redirects."""
    src = read("api/members.py")
    assert "_UP = \"../../../\"" in src or "_UP = '../../../'" in src, (
        "api/members.py _oauth_error_redirect_path must use relative paths "
        "(../../../) from the callback endpoint so subpath mounts like "
        "/intellect/ are preserved in HTTP 302 redirects."
    )
    # Must not return root-absolute /login or /register paths.
    assert "\"/login\"" not in src.split("def _oauth_error_redirect_path")[1].split("def _oauth_link_return_to")[0], (
        "api/members.py _oauth_error_redirect_path must not return root-absolute "
        "/login paths that escape the subpath mount."
    )


def test_static_vendor_import_is_relative_to_current_mount():
    """Import must use `./static/vendor/smd.min.js` form so the URL resolves
    relative to the document URL. Bare specifier (no leading `./` or `/`)
    is invalid per ES module spec and breaks markdown streaming silently
    (#1849). Root-absolute (`/static/...`) escapes subpath mounts like
    `/intellect/`. The `./` form satisfies both constraints.
    """
    src = read("static/index.html")
    assert "import * as smd from './static/vendor/smd.min.js'" in src
    # Bare specifier — broken per ES module spec (#1849)
    assert "import * as smd from 'static/vendor/smd.min.js'" not in src
    # Root-absolute — breaks /intellect/ subpath mounts
    assert "import * as smd from '/static/vendor/smd.min.js'" not in src
