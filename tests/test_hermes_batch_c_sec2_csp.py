"""SEC-2 regression tests: unified CSP builder with strict img-src default."""

from __future__ import annotations


def test_default_img_src_rejects_arbitrary_https(monkeypatch):
    from api import csp

    monkeypatch.delenv("INTELLECT_WEBUI_CSP_IMG_EXTRA", raising=False)
    monkeypatch.delenv("INTELLECT_WEBUI_CSP_IMG_ALLOW_HTTPS", raising=False)
    img = csp.build_img_src()
    assert img == "'self' data: blob:"
    assert "https:" not in img
    assert "img-src 'self' data: blob:;" in csp.build_app_csp()
    assert "img-src 'self' data: blob:;" in csp.build_report_only_policy()


def test_img_extra_allowlist_validated(monkeypatch, caplog):
    from api import csp

    monkeypatch.setenv(
        "INTELLECT_WEBUI_CSP_IMG_EXTRA",
        "https://cdn.example.com https://*.img.example.com:8443",
    )
    img = csp.build_img_src()
    assert "https://cdn.example.com" in img
    assert "https://*.img.example.com:8443" in img
    assert "https:" not in img.split()  # wildcard scheme not granted


def test_img_extra_invalid_tokens_rejected_whole(monkeypatch, caplog):
    from api import csp

    for bad in (
        "https://cdn.example.com; script-src *",
        "https://cdn.example.com/api",
        "https://cdn.example.com:99999",
        "javascript:alert(1)",
    ):
        monkeypatch.setenv("INTELLECT_WEBUI_CSP_IMG_EXTRA", bad)
        caplog.clear()
        with caplog.at_level("WARNING"):
            img = csp.build_img_src()
        assert img == "'self' data: blob:", bad
        assert "Ignoring invalid INTELLECT_WEBUI_CSP_IMG_EXTRA value" in caplog.text


def test_img_rollback_switch_restores_https(monkeypatch):
    from api import csp

    monkeypatch.setenv("INTELLECT_WEBUI_CSP_IMG_ALLOW_HTTPS", "1")
    monkeypatch.setenv("INTELLECT_WEBUI_CSP_IMG_EXTRA", "https://cdn.example.com")
    img = csp.build_img_src()
    assert "https:" in img.split()
    assert "https://cdn.example.com" in img


def test_security_headers_use_unified_policy(monkeypatch):
    from api import helpers

    monkeypatch.delenv("INTELLECT_WEBUI_CSP_IMG_EXTRA", raising=False)
    monkeypatch.delenv("INTELLECT_WEBUI_CSP_IMG_ALLOW_HTTPS", raising=False)
    sent = {}

    class Handler:
        def send_header(self, key, value):
            sent[key] = value

    helpers._security_headers(Handler())
    from api.csp import build_app_csp

    assert sent["Content-Security-Policy"] == build_app_csp()
    assert "img-src 'self' data: blob:" in sent["Content-Security-Policy"]


def test_sandbox_csp_builder():
    from api.csp import build_sandbox_csp

    assert build_sandbox_csp() == "sandbox allow-scripts"
    assert build_sandbox_csp(allow_popups=True) == (
        "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox"
    )
    routes = open("api/routes.py", encoding="utf-8").read()
    assert routes.count("build_sandbox_csp(") >= 2
