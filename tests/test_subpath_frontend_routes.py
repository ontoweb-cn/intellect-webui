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
