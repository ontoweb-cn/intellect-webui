"""PR-W4: model OAuth token status on Auth Services API."""

from pathlib import Path

from tests.agent_gate import requires_team

REPO_ROOT = Path(__file__).parent.parent.resolve()


class TestOAuthModelTokensWebui:
    @requires_team
    def test_provider_dict_includes_has_token_field(self):
        from api.oauth_providers import _provider_to_public_dict
        from agent.oauth import OAuthProviderConfig  # type: ignore[import-not-found]

        cfg = OAuthProviderConfig(
            id="openai_codex",
            name="OpenAI Codex",
            usage="model",
            auth_flow="device_code",
        )
        row = _provider_to_public_dict(cfg, has_token=True)
        assert row["has_token"] is True
        assert row["usage"] == "model"

    def test_persist_model_token_helper_exists(self):
        src = (REPO_ROOT / "api" / "oauth.py").read_text(encoding="utf-8")
        assert "_persist_model_token_to_db" in src
        assert "persist_model_token" in src

    def test_oauth_providers_js_checks_has_token(self):
        js = (REPO_ROOT / "static" / "oauth-providers.js").read_text(encoding="utf-8")
        assert "p.has_token" in js
        assert "oauth_status_authenticated" in js
