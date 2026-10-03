"""
Security remediation tests (docs/plans/intellect-agent-security-alerts-
remediation-plan-review.md — the revised checklist, not the superseded plan).

Covers:
  - P1-1a  CredentialRedactionFilter scrubs log records (messages + exc text)
  - P1-1b  bad()/_sanitize_error credential redaction; telegram URL redaction;
           /api/message-platforms/test admin gate (N1)
  - P1-1c  j() must NOT redact read-modify-write payloads (regression guard)
  - P1-3   _serve_static sends security headers
  - P1-4   client_ip_for_rate_limit (trusted-proxy XFF) + preauth limiter
  - N2     login limiter keys stay stable across calls (proxy-aware)

These are unit tests — no live server required.
"""
import io
import json
import logging
import time
from types import SimpleNamespace

import pytest

from api import auth, helpers, routes


# ── shared fakes ──────────────────────────────────────────────────────────────

class _FakeHandler:
    def __init__(self, headers=None, body=b"{}", client_ip="127.0.0.1"):
        self.headers = headers or {}
        self.client_address = (client_ip, 12345)
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status = None
        self.sent_headers = {}

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        self.sent_headers[key] = value

    def end_headers(self):
        pass


_FAKE_SK = "sk-TestFakeOpenAIKey1234567890abcdef"
_FAKE_TG = "1234567890:AAHdqgcv421GRTfMHLGP9xSYXXikHtz5ot"


# ── P1-1a: log-side redaction ────────────────────────────────────────────────

def test_credential_filter_redacts_log_message():
    filt = helpers.CredentialRedactionFilter()
    rec = logging.LogRecord("t", logging.ERROR, __file__, 1,
                            f"key is {_FAKE_SK}", (), None)
    assert filt.filter(rec) is True
    assert _FAKE_SK not in rec.getMessage()
    assert "..." in rec.getMessage() or "***" in rec.getMessage()


def test_credential_filter_redacts_formatted_exception():
    filt = helpers.CredentialRedactionFilter()
    try:
        raise RuntimeError(f"boom {_FAKE_SK}")
    except RuntimeError:
        import sys
        rec = logging.LogRecord("t", logging.ERROR, __file__, 1,
                                "request failed", (), sys.exc_info())
    assert filt.filter(rec) is True
    assert rec.exc_text is not None
    assert _FAKE_SK not in rec.exc_text


def test_credential_filter_leaves_clean_records_alone():
    filt = helpers.CredentialRedactionFilter()
    rec = logging.LogRecord("t", logging.INFO, __file__, 1,
                            "all good %s", ("friend",), None)
    filt.filter(rec)
    assert rec.getMessage() == "all good friend"
    assert rec.args == ("friend",)


def test_install_log_redaction_idempotent_and_attaches(monkeypatch):
    root = logging.getLogger()
    saved = list(root.handlers)
    probe = logging.StreamHandler(io.StringIO())
    try:
        root.addHandler(probe)
        helpers.install_log_redaction()
        helpers.install_log_redaction()  # second call must not stack filters
        redactors = [f for f in probe.filters
                     if isinstance(f, helpers.CredentialRedactionFilter)]
        assert len(redactors) == 1
    finally:
        root.removeHandler(probe)


# ── P1-1b: terminal error surfaces ───────────────────────────────────────────

def test_sanitize_error_strips_paths_and_credentials():
    msg = helpers._sanitize_error(
        RuntimeError(f"cannot fetch /home/alice/.ssh/id_rsa with {_FAKE_SK}")
    )
    assert "/home/alice/.ssh/id_rsa" not in msg
    assert _FAKE_SK not in msg
    assert "<path>" in msg


def test_bad_redacts_error_payload():
    handler = _FakeHandler()
    helpers.bad(handler, f"upstream rejected {_FAKE_TG}", status=502)
    assert handler.status == 502
    body = handler.wfile.getvalue().decode()
    assert _FAKE_TG not in body
    assert _FAKE_SK not in body


def test_fallback_redactor_covers_telegram_url_shape():
    # P1-1b: must hold even without the intellect-team package installed.
    url = f"https://api.telegram.org/bot{_FAKE_TG}/getMe"
    assert _FAKE_TG not in helpers._redact_text(url, _enabled=True)


def test_message_platforms_test_requires_admin(monkeypatch, capsys):
    """N1: /api/message-platforms/test must go through _require_admin."""
    import api.message_platforms as mp
    called = {}

    def _deny(handler):  # _require_admin returns truthy after sending 403
        called["gate"] = True
        handler.send_response(403)
        handler.end_headers()
        return True

    monkeypatch.setattr("api.plugins_manage._require_admin", _deny)
    monkeypatch.setattr(mp, "test_message_platform",
                        lambda pid: pytest.fail("should not reach test"))
    handler = _FakeHandler(body=b'{"id": "telegram"}')
    handler.headers["Content-Length"] = str(len(b'{"id": "telegram"}'))
    handled = routes.handle_post(handler, SimpleNamespace(path="/api/message-platforms/test"))
    assert handled is True
    assert called.get("gate") is True


# ── P1-1c: round-trip payloads must stay untouched (regression guard) ────────

def test_j_does_not_redact_payload():
    """The review's red line: j() must pass read-modify-write data through
    verbatim — blanket redaction here corrupted workspace files."""
    handler = _FakeHandler()
    payload = {"content": f"OPENAI_API_KEY={_FAKE_SK}", "title": "a's b\\"}
    helpers.j(handler, payload)
    body = handler.wfile.getvalue().decode()
    # serialized verbatim (json formatting aside), i.e. credential intact
    assert _FAKE_SK in body
    assert json.loads(body) == payload


# ── P1-3: static assets carry security headers ───────────────────────────────

def test_serve_static_sends_security_headers():
    handler = _FakeHandler(headers={"Accept-Encoding": "identity"})
    parsed = SimpleNamespace(path="/static/manifest.json", query="",
                             headers=handler.headers)
    assert routes._serve_static(handler, parsed) is True
    assert handler.status == 200
    assert handler.sent_headers.get("X-Content-Type-Options") == "nosniff"
    assert handler.sent_headers.get("X-Frame-Options") == "DENY"
    assert "Content-Security-Policy" in handler.sent_headers


# ── P1-4: proxy-aware rate-limit IP derivation ───────────────────────────────

def test_rate_limit_ip_ignores_xff_from_public_peer():
    # NB: use a genuinely public address — CPython treats TEST-NET ranges
    # (203.0.113.0/24) as is_private since 3.12.4, which would flip the branch.
    h = _FakeHandler(headers={"X-Forwarded-For": "10.0.0.9"},
                     client_ip="8.8.8.8")
    assert auth.client_ip_for_rate_limit(h) == "8.8.8.8"


def test_rate_limit_ip_trusts_xff_from_loopback_proxy(monkeypatch):
    monkeypatch.delenv("INTELLECT_WEBUI_TRUSTED_PROXIES", raising=False)
    # last hop = what our own proxy appended (client cannot spoof it)
    h = _FakeHandler(headers={"X-Forwarded-For": "198.51.100.2, 10.1.2.3"},
                     client_ip="127.0.0.1")
    assert auth.client_ip_for_rate_limit(h) == "10.1.2.3"


def test_rate_limit_ip_falls_back_to_real_ip_header(monkeypatch):
    monkeypatch.delenv("INTELLECT_WEBUI_TRUSTED_PROXIES", raising=False)
    h = _FakeHandler(headers={"X-Real-IP": "198.51.100.5"}, client_ip="127.0.0.1")
    assert auth.client_ip_for_rate_limit(h) == "198.51.100.5"


def test_rate_limit_ip_trusted_proxy_env(monkeypatch):
    monkeypatch.setenv("INTELLECT_WEBUI_TRUSTED_PROXIES", "203.0.113.0/24")
    auth._trusted_proxy_env._raw = None  # bust the parse cache
    auth._TRUSTED_PROXIES = ()
    h = _FakeHandler(headers={"X-Forwarded-For": "192.0.2.1"},
                     client_ip="203.0.113.44")
    assert auth.client_ip_for_rate_limit(h) == "192.0.2.1"
    # non-listed peer even private → XFF ignored
    h2 = _FakeHandler(headers={"X-Forwarded-For": "192.0.2.2"},
                      client_ip="10.9.9.9")
    assert auth.client_ip_for_rate_limit(h2) == "10.9.9.9"
    # reset cache for other tests
    monkeypatch.delenv("INTELLECT_WEBUI_TRUSTED_PROXIES")
    auth._trusted_proxy_env._raw = None
    auth._TRUSTED_PROXIES = ()


def test_preauth_rate_limiter_window_and_limit(monkeypatch):
    monkeypatch.delenv("INTELLECT_WEBUI_TRUSTED_PROXIES", raising=False)
    auth._PREAUTH_LIMITS.clear()
    h = _FakeHandler(client_ip="198.51.100.9")
    base = time.time()
    for i in range(30):
        assert auth.preauth_rate_limited(h, "ut", limit=30, now=base + i) is False
    # 31st within the window → limited
    assert auth.preauth_rate_limited(h, "ut", limit=30, now=base + 31) is True
    # different bucket unaffected
    assert auth.preauth_rate_limited(h, "other", limit=30, now=base + 31) is False
    # after window slides, allowed again
    assert auth.preauth_rate_limited(h, "ut", limit=30, now=base + 31 + 61) is False
    auth._PREAUTH_LIMITS.clear()


def test_preauth_limiter_keys_are_proxy_aware(monkeypatch):
    """Behind one proxy two distinct clients must NOT share a bucket."""
    monkeypatch.delenv("INTELLECT_WEBUI_TRUSTED_PROXIES", raising=False)
    auth._PREAUTH_LIMITS.clear()
    proxy = lambda xff: _FakeHandler(
        headers={"X-Forwarded-For": xff}, client_ip="127.0.0.1")
    now = time.time()
    for i in range(30):
        assert auth.preauth_rate_limited(proxy("198.51.100.1"), "ut",
                                         limit=30, now=now + i) is False
    # second client behind same proxy: fresh bucket → allowed
    assert auth.preauth_rate_limited(proxy("198.51.100.2"), "ut",
                                     limit=30, now=now + 31) is False
    auth._PREAUTH_LIMITS.clear()


# ── N2: login limiter key derivation surfaces ────────────────────────────────

def test_owner_login_rate_key_is_proxy_aware(monkeypatch):
    """routes login path must derive its key via client_ip_for_rate_limit,
    not the raw socket address (whole-office lockout regression)."""
    import inspect
    src = inspect.getsource(routes.handle_post)
    # the login branch itself — match the exact statement we introduced
    assert "client_ip = client_ip_for_rate_limit(handler)" in src
    # and it must not ALSO keep the raw derivation next to the rate check
    assert "client_ip = handler.client_address[0]" not in src


def test_member_login_rate_key_is_proxy_aware():
    import inspect
    import api.members as members_api
    src = inspect.getsource(members_api)
    # member login path uses the proxy-aware helper / member-scoped key
    assert "client_ip_for_rate_limit" in src
    assert 'f"member:{actor}"' in src


# ── frontend helper presence (P1-2; JS bodies checked textually) ─────────────

def test_js_helpers_present():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "static"
    ui = (root / "ui.js").read_text(encoding="utf-8")
    assert "const _jsAttr=" in ui, "P1-2c: JS-in-attribute escaper missing"
    assert "replace(/\\\\/g,'\\\\\\\\')" in ui or "replace(/\\\\/g" in ui, \
        "_jsAttr must escape backslashes first"
    canvas = (root / "canvas.js").read_text(encoding="utf-8")
    assert "_canvasSanitize" in canvas, "P1-2a: canvas sanitizer missing"
    wiki = (root / "wiki-panel.js").read_text(encoding="utf-8")
    assert "&amp;" in wiki.split("function _wikiEsc")[1].split("}")[0], \
        "P1-2b: _wikiEsc fallback must escape"
    panels = (root / "panels.js").read_text(encoding="utf-8")
    assert "_jsAttr(msg)" in panels, "checkpoint sink must use _jsAttr"
    assert "encodeURIComponent(s.name).replace(/'/g" in panels, \
        "P1-2c dismiss comment target must keep encodeURIComponent-first shape"
