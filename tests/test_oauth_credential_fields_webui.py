"""W0: Settings OAuth panel uses API credential_fields from builtin catalog."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.resolve()

from tests.agent_gate import requires_team


class TestOAuthCredentialFieldsWebui:
    @requires_team
    def test_store_returns_fresh_instance_each_call(self, monkeypatch):
        from unittest.mock import MagicMock

        from api import oauth_providers as mod

        instances = []

        def fake_store(config=None):
            store = MagicMock()
            instances.append(store)
            return store

        monkeypatch.setattr("agent.membership.MembershipStore", fake_store)
        monkeypatch.setattr(mod, "_load_config", lambda: {})

        first = mod._store()
        first.close()
        second = mod._store()

        # Closing one store must never poison the next request (regression:
        # a shared cached singleton had _db set to None by close()).
        assert first is not second
        assert len(instances) == 2
        first.close.assert_called_once()

    @requires_team
    def test_provider_dict_includes_wecom_credential_fields(self):
        from api.oauth_providers import _provider_to_public_dict
        from agent.oauth import OAuthProviderConfig  # type: ignore[import-not-found]

        cfg = OAuthProviderConfig(
            id="wecom",
            name="WeCom",
            usage="login",
            auth_flow="oauth2_wecom",
            tenant_config={"corp_id": "ww1"},
        )
        row = _provider_to_public_dict(cfg)
        keys = [f["key"] for f in row.get("credential_fields") or []]
        assert "corp_id" in keys
        assert "agent_id" in keys
        assert "client_secret" in keys
        assert row["tenant_config"] == {"corp_id": "ww1"}
        assert "has_client_secret" in row

    def test_oauth_providers_js_uses_credential_fields(self):
        js = (REPO_ROOT / "static" / "oauth-providers.js").read_text(encoding="utf-8")
        assert "credential_fields" in js
        assert "_editFieldsForProvider" in js
        assert "_collectCredentialBody" in js

    def test_update_oauth_provider_merges_tenant_config(self, monkeypatch, tmp_path):
        import sqlite3

        from api import oauth_providers as mod

        db_path = tmp_path / "state.db"
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE oauth_providers (
                id TEXT PRIMARY KEY,
                name TEXT,
                usage TEXT,
                auth_flow TEXT,
                enabled INTEGER,
                client_id TEXT,
                client_secret_encrypted TEXT,
                tenant_config TEXT,
                is_builtin INTEGER,
                updated_at REAL
            )
            """
        )
        conn.execute(
            "INSERT INTO oauth_providers (id, name, usage, auth_flow, enabled, tenant_config, is_builtin) "
            "VALUES ('wecom', 'WeCom', 'login', 'oauth2_wecom', 0, ?, 1)",
            ('{"corp_id":"old"}',),
        )
        conn.commit()

        class FakeStore:
            _conn = conn

            def close(self):
                return None

        monkeypatch.setattr(mod, "_store", lambda: FakeStore())
        monkeypatch.setattr(mod, "_require_admin", lambda *a, **k: "admin")

        class Handler:
            def __init__(self):
                self.status = None
                self._wfile = __import__("io").BytesIO()

            def send_response(self, code):
                self.status = code

            def send_header(self, *args):
                pass

            def end_headers(self):
                pass

            @property
            def wfile(self):
                return self._wfile

        h = Handler()
        mod._update_oauth_provider(
            h,
            None,
            "wecom",
            {"tenant_config": {"corp_id": "newcorp", "agent_id": "1001"}},
        )
        row = conn.execute("SELECT tenant_config FROM oauth_providers WHERE id='wecom'").fetchone()
        import json

        data = json.loads(row[0])
        assert data["corp_id"] == "newcorp"
        assert data["agent_id"] == "1001"
        conn.close()


@requires_team
def test_oauth_provider_update_encrypts_client_secret(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    from api import oauth_providers as mod
    from agent.oauth.provider_resolution import resolve_client_secret_stored

    db_path = tmp_path / "state.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE oauth_providers (
            id TEXT PRIMARY KEY,
            name TEXT,
            usage TEXT,
            auth_flow TEXT,
            enabled INTEGER,
            client_id TEXT,
            client_secret_encrypted TEXT,
            tenant_config TEXT,
            is_builtin INTEGER,
            updated_at REAL
        )
        """
    )
    conn.execute(
        "INSERT INTO oauth_providers (id, name, usage, auth_flow, enabled, client_secret_encrypted, is_builtin) "
        "VALUES ('gitee', 'Gitee', 'login', 'pkce_loopback', 1, '', 1)"
    )
    conn.commit()

    class FakeStore:
        _conn = conn

        def close(self):
            return None

    monkeypatch.setattr(mod, "_store", lambda: FakeStore())
    monkeypatch.setattr(mod, "_require_admin", lambda *a, **k: "admin")
    monkeypatch.setattr(mod, "json_response", lambda h, body: body)

    mod._update_oauth_provider(object(), None, "gitee", {"client_secret": "plain-gitee-secret"})
    row = conn.execute(
        "SELECT client_secret_encrypted FROM oauth_providers WHERE id='gitee'"
    ).fetchone()
    stored = row["client_secret_encrypted"]
    assert stored.startswith("gAAAA")
    assert resolve_client_secret_stored(stored) == "plain-gitee-secret"
    conn.close()
