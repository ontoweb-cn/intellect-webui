"""SEC-3 regression tests: passkey RPID/origin trust and malformed payloads."""

from __future__ import annotations

import pytest


class FakeHandler:
    def __init__(self, host="localhost:8787", headers=None, peer=None, tls=False):
        self.headers = {"Host": host}
        if headers:
            self.headers.update(headers)
        if peer is not None:
            self.client_address = (peer, 12345)
        if tls:
            self.request = type("Req", (), {"getpeercert": lambda self: "cert"})()

    def __getitem__(self, item):
        return item


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (
        "INTELLECT_WEBUI_PASSKEY_RP_ID",
        "INTELLECT_WEBUI_PASSKEY_ORIGINS",
        "INTELLECT_WEBUI_SECURE",
    ):
        monkeypatch.delenv(name, raising=False)


def test_rp_context_defaults_and_host_sanitization():
    from api import passkeys

    rp_id, origin = passkeys.rp_context(FakeHandler("example.com:8443"))
    assert rp_id == "example.com"
    assert origin == "http://example.com:8443"

    # Malformed Host falls back to localhost instead of producing garbage.
    rp_id, origin = passkeys.rp_context(FakeHandler("evil.com/path?x=1", headers={}))
    assert rp_id == "localhost"
    assert origin.startswith("http://localhost")


def test_forged_forwarded_proto_ignored_for_untrusted_peer():
    from api import passkeys

    handler = FakeHandler("example.com", headers={"X-Forwarded-Proto": "https"})
    rp_id, origin = passkeys.rp_context(handler)
    assert origin == "http://example.com"
    rp_id, origin = passkeys.rp_context(FakeHandler("example.com", tls=True))
    assert origin == "https://example.com"


def test_trusted_proxy_forwarded_headers_honored(monkeypatch):
    from api import auth, passkeys

    monkeypatch.setattr(auth, "_is_trusted_proxy_peer", lambda peer: peer == "127.0.0.1")
    handler = FakeHandler(
        "internal:8080",
        peer="127.0.0.1",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "chat.example.com",
        },
    )
    rp_id, origin = passkeys.rp_context(handler)
    assert rp_id == "chat.example.com"
    assert origin == "https://chat.example.com"

    untrusted = FakeHandler(
        "internal:8080",
        peer="203.0.113.9",
        headers={
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "chat.example.com",
        },
    )
    rp_id, origin = passkeys.rp_context(untrusted)
    assert rp_id == "internal"
    assert origin == "http://internal:8080"


def test_explicit_rp_id_and_origin_allowlist(monkeypatch):
    from api import passkeys

    monkeypatch.setenv("INTELLECT_WEBUI_PASSKEY_RP_ID", "example.com")
    rp_id, origin = passkeys.rp_context(FakeHandler("chat.example.com:443"))
    assert rp_id == "example.com"
    with pytest.raises(passkeys.PasskeyError) as exc:
        passkeys.rp_context(FakeHandler("evil-example.com"))
    assert exc.value.status == 400

    monkeypatch.setenv(
        "INTELLECT_WEBUI_PASSKEY_ORIGINS", "https://chat.example.com, https://other.example.com"
    )
    monkeypatch.setenv("INTELLECT_WEBUI_SECURE", "1")
    rp_id, origin = passkeys.rp_context(FakeHandler("chat.example.com"))
    assert origin == "https://chat.example.com"
    with pytest.raises(passkeys.PasskeyError) as exc:
        passkeys.rp_context(FakeHandler("desktop.example.com"))
    assert exc.value.status == 403

    # Configured allowlist with only invalid entries denies all (fail-closed).
    monkeypatch.setenv("INTELLECT_WEBUI_PASSKEY_ORIGINS", "not-an-origin")
    with pytest.raises(passkeys.PasskeyError):
        passkeys.rp_context(FakeHandler("chat.example.com"))


def test_malformed_registration_payloads_raise_400_not_500():
    from api import passkeys

    handler = FakeHandler()
    bad_payloads = [
        None,
        "string",
        [],
        {},
        {"response": "not-a-dict"},
        {"response": {}},
        {
            "response": {
                "clientDataJSON": "!!!not-base64!!!",
                "attestationObject": "AA",
            }
        },
        {
            "response": {
                "clientDataJSON": "e30",  # "{}" valid b64 but empty client data
                "attestationObject": "AA",
            }
        },
    ]
    for payload in bad_payloads:
        with pytest.raises(passkeys.PasskeyError) as exc:
            passkeys.finish_registration(payload, handler)
        assert exc.value.status == 400


def test_malformed_login_payloads_raise_401_not_500():
    from api import passkeys

    handler = FakeHandler()
    for payload in (
        None,
        "string",
        [],
        {},
        {"response": "x"},
        {"id": "missing", "response": {}},
    ):
        with pytest.raises(passkeys.PasskeyError) as exc:
            passkeys.finish_login(payload, handler)
        assert exc.value.status == 401


def test_payload_size_bounds():
    from api import passkeys

    with pytest.raises(passkeys.PasskeyError):
        passkeys._b64u_decode_checked("A" * (passkeys._MAX_WEBAUTHN_B64_LEN + 1), "clientDataJSON")
    with pytest.raises(passkeys.PasskeyError):
        passkeys._b64u_decode_checked(123, "signature")
