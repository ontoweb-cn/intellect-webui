"""T5 (review G5): import-failure alert + retry wiring in the Providers panel.

Static wiring checks (no browser): the panel fetches /api/providers/status,
renders the alert, and retries via POST /api/providers/import; both locales
carry the new strings.
"""

from pathlib import Path


REPO = Path(__file__).resolve().parent.parent


def _read(name):
    return (REPO / name).read_text(encoding="utf-8")


def test_panels_wire_status_and_retry():
    src = _read("static/panels.js")
    assert "api('/api/providers/status'" in src
    assert "api('/api/providers/import',{method:'POST'" in src
    assert "function _buildProviderImportAlert" in src
    assert "function _retryProviderImport" in src
    assert "function _buildProviderRegistryStatusBar" in src
    assert "importAlert" in src
    assert "statusBar" in src
    assert "p.configurable||p.is_oauth||p.is_custom||p.db_only" in src
    # A 401 redirect makes api() return undefined — the retry must treat
    # that as failure, never as a successful retry (review hardening).
    assert "import status unavailable" in src


def test_i18n_keys_present_in_en_and_zh():
    src = _read("static/i18n.js")
    for key in (
        "provider_import_failed_title",
        "provider_import_retry",
        "provider_import_retrying",
        "provider_import_ok",
        "provider_import_retry_failed",
        "provider_registry_label",
        "provider_registry_phase2_detected",
        "provider_registry_db_primary_on",
        "provider_registry_import_done",
    ):
        assert src.count(key) >= 2, (
            f"{key} must exist in BOTH the en and zh locale bundles "
            f"(found {src.count(key)})"
        )
