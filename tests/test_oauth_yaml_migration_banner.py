"""PR-W3: Settings banner when members.oauth.providers remains in config.yaml."""

from __future__ import annotations

from pathlib import Path

from tests.agent_gate import requires_team

REPO_ROOT = Path(__file__).parent.parent.resolve()


class TestYamlOAuthMigrationNotice:
    def test_empty_when_no_yaml_providers(self):
        from api.oauth_providers import yaml_oauth_migration_notice

        cfg = {"members": {"oauth": {"enabled": True, "providers": []}}}
        notice = yaml_oauth_migration_notice(cfg)
        assert notice["deprecated"] is False
        assert notice["yaml_provider_count"] == 0

    @requires_team
    def test_deprecated_when_yaml_list_present(self):
        from api.oauth_providers import yaml_oauth_migration_notice

        cfg = {
            "members": {
                "oauth": {
                    "enabled": True,
                    "providers": [{"id": "github", "client_id": "x", "client_secret": "y"}],
                },
            },
        }
        notice = yaml_oauth_migration_notice(cfg)
        assert notice["deprecated"] is True
        assert notice["yaml_provider_count"] == 1
        assert "migrate-from-config" in notice["cli_command"]

    @requires_team
    def test_deprecated_when_yaml_dict_present(self):
        from api.oauth_providers import yaml_oauth_migration_notice

        cfg = {
            "members": {
                "oauth": {
                    "enabled": True,
                    "providers": {"gitee": {"client_id": "a", "enabled": True}},
                },
            },
        }
        notice = yaml_oauth_migration_notice(cfg)
        assert notice["deprecated"] is True
        assert notice["yaml_provider_count"] == 1


class TestOAuthProvidersApiPayload:
    def test_list_payload_includes_yaml_migration(self, monkeypatch):
        from api import oauth_providers as mod

        monkeypatch.setattr(mod, "_load_config", lambda: {"members": {"oauth": {"providers": []}}})
        monkeypatch.setattr(
            mod,
            "_get_engine_with_store",
            lambda: (None, None),
        )

        captured: dict = {}

        class Handler:
            def send_response(self, code):
                self.code = code

            def send_header(self, *args):
                pass

            def end_headers(self):
                pass

        import json as _json

        def fake_json_response(handler, payload):
            captured.update(payload)

        monkeypatch.setattr(mod, "json_response", fake_json_response)
        mod._list_oauth_providers(Handler())
        assert "yaml_migration" in captured
        assert captured["yaml_migration"]["deprecated"] is False


class TestOAuthYamlMigrationI18n:
    I18N = (REPO_ROOT / "static" / "i18n.js").read_text(encoding="utf-8")

    def test_migration_i18n_keys_exist(self):
        for key in (
            "oauth_yaml_migration_title",
            "oauth_yaml_migration_body",
            "oauth_yaml_migration_marker_note",
        ):
            assert key in self.I18N, f"Missing i18n key: {key}"


class TestOAuthProvidersJsBanner:
    JS = (REPO_ROOT / "static" / "oauth-providers.js").read_text(encoding="utf-8")

    def test_banner_helper_referenced_in_render(self):
        assert "_oauthYamlMigrationBannerHTML" in self.JS
        assert "yaml_migration" in self.JS
        assert "_oauthYamlMigrationBannerHTML()" in self.JS
