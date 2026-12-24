import pathlib


REPO = pathlib.Path(__file__).parent.parent


def read(path):
    return (REPO / path).read_text(encoding="utf-8")


def test_index_contains_onboarding_overlay_markup():
    html = read("static/index.html")
    assert 'id="onboardingOverlay"' in html
    assert 'id="onboardingBody"' in html
    assert 'id="onboardingNextBtn"' in html
    assert 'src="static/onboarding.js?v=__WEBUI_VERSION__"' in html


def test_onboarding_css_rules_exist():
    css = read("static/style.css")
    for selector in (
        ".onboarding-overlay",
        ".onboarding-card",
        ".onboarding-step",
        ".onboarding-status.warn",
    ):
        assert selector in css


def test_onboarding_js_exposes_bootstrap_hooks():
    js = read("static/onboarding.js")
    assert "async function loadOnboardingWizard()" in js
    assert "async function nextOnboardingStep()" in js
    assert "api('/api/onboarding/status')" in js
    assert "api('/api/onboarding/setup'" in js
    assert "api('/api/onboarding/complete'" in js


def test_onboarding_uses_i18n_helpers():
    html = read("static/index.html")
    js = read("static/onboarding.js")
    i18n = read("static/i18n.js")
    assert 'data-i18n="onboarding_title"' in html
    assert 'data-i18n="onboarding_continue"' in html
    assert "t('onboarding_step_system_title')" in js
    assert "t('onboarding_step_setup_title')" in js
    assert "t('onboarding_complete')" in js
    assert "onboarding_title: 'Welcome to Intellect'" in i18n
    assert "onboarding_title: 'Bienvenido a Intellect Web UI'" in i18n


def test_bootstrap_script_does_not_require_agent_installer_and_keeps_windows_guard():
    """W-4b: remote/rust launch no longer bootstraps an in-process Python agent."""
    src = read("bootstrap.py")
    assert "install.sh" not in src
    assert "install_intellect_agent" not in src
    assert "from run_agent" not in src
    assert "Native Windows support is experimental" in src


def test_configured_postgres_reuses_existing_connection():
    """When PostgreSQL is already connected and members tables exist at
    wizard load time, the onboarding flow must reuse the existing DSN
    instead of calling /api/onboarding/database/init with an empty
    browser-form password."""
    js = read("static/onboarding.js")

    # 1. dbUseExisting field is part of the form initialiser.
    assert "dbUseExisting:false" in js or "dbUseExisting: false" in js

    # 2. The guard that skips _initOnboardingPgDatabase.
    assert "if(!ONBOARDING.form.dbUseExisting)" in js

    # 3. dbUseExisting is set true when pg_connected AND members_table_exists.
    assert "dbUseExisting=true" in js or "dbUseExisting = true" in js
    assert "members_table_exists" in js

    # 4. User-triggered connection test resets dbUseExisting.
    assert "form.dbUseExisting=false" in js or "form.dbUseExisting = false" in js

    # 5. A connected but uninitialized database reuses the server-side DSN
    # for schema initialization without exposing its password to the browser.
    assert "dbUseConfiguredDsn" in js
    assert "body.use_existing=true" in js or "body.use_existing = true" in js
