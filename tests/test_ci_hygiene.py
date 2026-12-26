"""Small hygiene regression checks for CI and frontend console noise."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_github_actions_quotes_pyyaml_version_specifier():
    """Unquoted `pyyaml>=6.0` would be parsed by the shell as redirection.

    Dependencies now install from requirements.txt; if an inline specifier is
    ever reintroduced in the workflow it must stay quoted and never read as an
    unquoted redirect.
    """
    workflow = ROOT / ".github" / "workflows" / "tests.yml"
    text = workflow.read_text(encoding="utf-8")

    assert "pip install pyyaml>=6.0" not in text
    assert "pip install -r requirements.txt" in text or (
        '"pyyaml>=6.0"' in text or "'pyyaml>=6.0'" in text
    )


def test_pytest_integration_marker_is_registered():
    config = ROOT / "pytest.ini"
    text = config.read_text(encoding="utf-8")

    assert "markers" in text
    assert "integration:" in text


def test_live_model_success_log_is_debug_not_default_console_log():
    ui = (ROOT / "static" / "ui.js").read_text(encoding="utf-8")

    assert "console.debug('[intellect] Live models loaded" in ui
    assert "console.log('[intellect] Live models loaded" not in ui
