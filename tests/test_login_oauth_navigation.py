"""Login page OAuth navigation — root-absolute API URLs and authorize links."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock
from urllib.parse import urlparse

import pytest


REPO = Path(__file__).resolve().parents[1]


def test_login_js_uses_root_absolute_api_paths():
    src = (REPO / "static" / "login.js").read_text(encoding="utf-8")
    assert "window.location.origin" in src
    assert "authorizeUrl: _memberOAuthUrl" in src
    assert "window.location.assign(_memberOAuthUrl(providerId))" in src


def test_member_oauth_providers_login_uses_anchor_href():
    src = (REPO / "static" / "member-oauth-providers.js").read_text(encoding="utf-8")
    assert "authorizeUrl" in src
    assert "document.createElement('a')" in src
    assert "mode === 'login' || mode === 'register'" in src
    assert "mode === 'link' && authorizeUrl" in src


def test_oauth_link_error_redirects_to_members_panel():
    from api.members import _oauth_error_redirect_path

    loc = _oauth_error_redirect_path(
        {"link_member_id": "alice", "return_to": "/"},
        message="bind_failed",
    )
    assert loc.startswith("/?")
    assert "panel=members" in loc
    assert "membersSection=identities" in loc
    assert "oauth_error=bind_failed" in loc


def test_members_identity_link_uses_get_authorize_with_link_flag():
    src = (REPO / "static" / "members.js").read_text(encoding="utf-8")
    assert "function membersOAuthLinkUrl" in src
    assert "membersOAuthReturnPath" in src
    assert "renderMemberOAuthProviders" in src
    assert "mode: 'link'" in src
    assert "membersOAuthLinkUrl" in src
    assert "link: '1'" in src
    assert "function membersApi" in src
    assert "noAuthRedirect" in src


def test_members_link_providers_distinguishes_no_ready_from_all_linked():
    src = (REPO / "static" / "members.js").read_text(encoding="utf-8")
    provider_js = (REPO / "static" / "member-oauth-providers.js").read_text(encoding="utf-8")
    i18n = (REPO / "static" / "i18n.js").read_text(encoding="utf-8")

    assert "p.is_ready !== false" in src
    assert "members_no_ready_providers" in src
    assert "members_provider_not_ready" in provider_js
    assert "members_not_ready_title" in src
    # "All linked" must only be shown when there is at least one ready
    # provider; an empty/not-ready provider list gets its own message.
    assert "members_all_providers_linked" in src
    assert "members_no_ready_providers:" in i18n
    assert "members_provider_not_ready:" in i18n


def test_provider_to_member_dict_includes_is_ready_flag():
    from types import SimpleNamespace

    from api.members import _provider_to_member_dict

    provider = SimpleNamespace(
        id="gitee",
        name="Gitee",
        auth_flow="pkce_loopback",
        scopes=[],
        logo_svg="",
        description="",
    )
    not_ready = _provider_to_member_dict(provider, is_ready=False)
    assert not_ready["id"] == "gitee"
    assert not_ready["is_ready"] is False
    assert not_ready["is_builtin"] is False

    ready = _provider_to_member_dict(provider, is_ready=True)
    assert ready["id"] == "gitee"
    assert ready["is_ready"] is True


def test_ready_login_providers_filters_not_ready():
    from api.auth import _ready_login_providers

    providers = [
        {"id": "gitee", "is_ready": False},
        {"id": "github", "is_ready": True},
        {"id": "legacy"},
    ]
    ready = _ready_login_providers(providers)
    assert [p["id"] for p in ready] == ["github", "legacy"]
    assert _ready_login_providers([]) == []


def test_member_oauth_link_mode_uses_native_anchor():
    src = (REPO / "static" / "member-oauth-providers.js").read_text(encoding="utf-8")
    assert "mode === 'link' && authorizeUrl" in src


def test_member_oauth_provider_logos_use_brand_background_and_disable_not_ready():
    provider_js = (REPO / "static" / "member-oauth-providers.js").read_text(encoding="utf-8")
    members_js = (REPO / "static" / "members.js").read_text(encoding="utf-8")
    style = (REPO / "static" / "style.css").read_text(encoding="utf-8")

    # DB-stored single-color logos must keep the provider brand background.
    assert "resolveIconArt(provider)" in provider_js
    assert "bg: art ? art.bg : '#fff'" in provider_js
    # Built-in providers prefer local official brand icons over DB glyphs.
    assert "provider.is_builtin && art" in provider_js
    # Google uses the official multi-color mark, not a single blue G.
    assert "#34A853" in provider_js
    assert "#FBBC05" in provider_js
    # Not-ready providers render as disabled buttons (with logo), not as
    # clickable links that fail at authorize time.
    assert "is_ready === false" in provider_js
    assert "oauth-provider-btn--disabled" in provider_js
    assert "membersNotReadyProvidersGrid" in members_js
    assert "renderMemberOAuthProviders(grid, notReady" in members_js
    assert ".oauth-provider-btn--disabled" in style
    assert ".oauth-provider-icon svg" in style


def test_oauth_authorize_fail_redirects_to_login():
    src = (REPO / "api" / "members.py").read_text(encoding="utf-8")
    assert "def _oauth_authorize_fail_redirect" in src
    assert '_oauth_authorize_fail_redirect(handler, "Member OAuth is disabled"' in src


def test_gitee_authorize_url_omits_pkce_when_db_pkce_is_one(tmp_path, monkeypatch):
    """Regression: WebUI authorize must not send PKCE for Gitee (token exchange fails)."""
    agent_root = REPO.parent / "intellect-team"
    if not agent_root.is_dir():
        pytest.skip("intellect-team not available")
    import sys

    if str(agent_root) not in sys.path:
        sys.path.insert(0, str(agent_root))
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    (tmp_path / "config.yaml").write_text(
        "members:\n  enabled: true\n  oauth:\n    enabled: true\n",
        encoding="utf-8",
    )
    from agent.membership import MembershipDB, run_bootstrap

    config = {"members": {"enabled": True, "oauth": {"enabled": True}}}
    run_bootstrap(config)
    store = MembershipDB(config=config)
    try:
        store._conn.execute(
            "UPDATE oauth_providers SET pkce=1, enabled=1, client_id='gitee-test' "
            "WHERE id='gitee'"
        )
        store._conn.commit()
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        url, err = members_api._oauth_build_authorize_url(
            config,
            "gitee",
            store=store,
            redirect_uri="http://127.0.0.1:9119/api/members/oauth/callback",
            state="test-state",
            code_challenge=None,
        )
        assert err is None, err
        assert url is not None
        parsed = urlparse(url)
        assert "gitee.com" in parsed.netloc
        assert "code_challenge" not in (parsed.query or "")
        assert "code_challenge_method" not in (parsed.query or "")
    finally:
        store.close()


def test_oauth_authorize_skips_pkce_state_for_gitee(tmp_path, monkeypatch):
    """Regression: /api/members/oauth/authorize must not store a PKCE verifier for Gitee."""
    agent_root = REPO.parent / "intellect-team"
    if not agent_root.is_dir():
        pytest.skip("intellect-team not available")
    import sys

    if str(agent_root) not in sys.path:
        sys.path.insert(0, str(agent_root))
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    (tmp_path / "config.yaml").write_text(
        "members:\n  enabled: true\n  oauth:\n    enabled: true\n",
        encoding="utf-8",
    )
    from agent.membership import MembershipDB, run_bootstrap

    config = {"members": {"enabled": True, "oauth": {"enabled": True}}}
    run_bootstrap(config)
    store = MembershipDB(config=config)
    try:
        store._conn.execute(
            "UPDATE oauth_providers SET pkce=1, enabled=1, client_id='gitee-test' "
            "WHERE id='gitee'"
        )
        store._conn.commit()
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        monkeypatch.setattr(members_api, "_store", lambda: store)
        handler = MagicMock()
        handler.client_address = ("127.0.0.1", 9119)
        handler.headers = {"Host": "127.0.0.1:9119"}
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()

        parsed = urlparse(
            "/api/members/oauth/authorize?provider=gitee&return_to=%2F"
        )
        assert members_api._handle_oauth_authorize(handler, parsed) is True
        location = ""
        for call in handler.send_header.call_args_list:
            if call[0][0].lower() == "location":
                location = call[0][1]
                break
        assert "gitee.com/oauth/authorize" in location
        assert "code_challenge" not in location
    finally:
        store.close()


def test_oauth_authorize_passes_registration_token(tmp_path, monkeypatch):
    """registration_token query param is forwarded as registration_member_id in OAuth state."""
    import json

    agent_root = REPO.parent / "intellect-team"
    if not agent_root.is_dir():
        pytest.skip("intellect-team not available")
    import sys

    if str(agent_root) not in sys.path:
        sys.path.insert(0, str(agent_root))
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    (tmp_path / "config.yaml").write_text(
        "members:\n  enabled: true\n  oauth:\n    enabled: true\n",
        encoding="utf-8",
    )
    from agent.membership import MembershipDB, run_bootstrap

    config = {"members": {"enabled": True, "oauth": {"enabled": True}}}
    run_bootstrap(config)
    store = MembershipDB(config=config)
    registration_id = "abc123def456"
    try:
        store._conn.execute(
            "UPDATE oauth_providers SET pkce=0, enabled=1, client_id='gitee-test' "
            "WHERE id='gitee'"
        )
        store._conn.commit()
        import api.members as members_api

        monkeypatch.setattr(members_api, "_load_config", lambda: config)
        monkeypatch.setattr(members_api, "_store", lambda: store)
        handler = MagicMock()
        handler.client_address = ("127.0.0.1", 9119)
        handler.headers = {"Host": "127.0.0.1:9119"}
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()

        parsed = urlparse(
            "/api/members/oauth/authorize?provider=gitee"
            f"&registration_token={registration_id}&return_to=%2F"
        )
        assert members_api._handle_oauth_authorize(handler, parsed) is True
        location = ""
        for call in handler.send_header.call_args_list:
            if call[0][0].lower() == "location":
                location = call[0][1]
                break
        assert "gitee.com/oauth/authorize" in location
        payload = None
        verify_store = MembershipDB(config=config)
        try:
            row = verify_store._conn.execute(
                "SELECT payload FROM oauth_pending_states ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            if row:
                payload = json.loads(row["payload"] if hasattr(row, "keys") else row[0])
        finally:
            verify_store.close()
        if payload is None:
            pending_dir = tmp_path / ".oauth-pending"
            state_files = list(pending_dir.glob("*.json"))
            assert len(state_files) == 1
            payload = json.loads(state_files[0].read_text(encoding="utf-8"))
        assert payload.get("registration_member_id") == registration_id
    finally:
        store.close()
