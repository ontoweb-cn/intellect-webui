"""Wire-contract tests for the navigator/LLM endpoints (review F4).

Unit tests exercise the service functions directly; these cover the route
wiring through api/routes.handle_get/handle_post using the repo's FakeHandler
pattern (from test_loopback_sensitive_api.py). The platform auth gate
(auth.check_auth) is deliberately not part of the path under test — these
endpoints intentionally require a session like the rest of /api/* — and the
service internals are sandboxed so no real state is touched.
"""

from __future__ import annotations

import io
import json
import urllib.parse
from typing import Any

import pytest


class _FakeHandler:
    """Minimal handler stand-in that captures JSON responses from bad()/j()."""

    def __init__(
        self,
        *,
        client_address: tuple[str, int] = ("127.0.0.1", 54321),
        body: dict[str, Any] | None = None,
        path: str = "/",
    ):
        payload = json.dumps(body or {}).encode("utf-8")
        self.client_address = client_address
        self.path = path
        self.headers = _FakeHeaders({
            "Host": "127.0.0.1:8787",
            "Content-Length": str(len(payload)),
        })
        self.rfile = io.BytesIO(payload)
        self.status: int | None = None
        self.sent_headers: list[tuple[str, str]] = []
        self.body = bytearray()
        self.wfile = self

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        self.sent_headers.append((key, value))

    def end_headers(self) -> None:
        pass

    def write(self, data: bytes | bytearray | str) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.body.extend(data)

    def json(self) -> dict[str, Any]:
        return json.loads(self.body.decode("utf-8"))


class _FakeHeaders(dict):
    def get(self, key: str, default: str | None = None) -> str | None:
        return super().get(key, default)


@pytest.fixture
def _sandbox(monkeypatch, tmp_path):
    """Isolate the suggestion/ask-hint services from real state and network."""
    from api import ask_hint as ask_hint
    from api import suggestions as suggestions

    monkeypatch.setattr(suggestions, "_cache_path",
                        lambda: tmp_path / "suggestions_cache.json")
    monkeypatch.setattr(suggestions, "_collect_material", lambda: [])
    monkeypatch.setattr(suggestions, "_REGEN_INFLIGHT", set())
    monkeypatch.setattr(suggestions, "_LAST_REGEN_ATTEMPT", {})
    monkeypatch.setattr(suggestions, "_LAST_FINGERPRINT_AT", {})
    monkeypatch.setattr(ask_hint, "_CACHE", {})
    monkeypatch.setattr(ask_hint, "_INFLIGHT", set())
    yield


def _get(path: str) -> _FakeHandler:
    from api import routes

    handler = _FakeHandler(path=path)
    parsed = urllib.parse.urlparse(path)
    handled = routes.handle_get(handler, parsed)
    assert handled is not False, f"expected handle_get to handle {path}"
    return handler


def _post(path: str, body: dict[str, Any] | None = None) -> _FakeHandler:
    from api import routes

    handler = _FakeHandler(path=path, body=body)
    parsed = urllib.parse.urlparse(path)
    handled = routes.handle_post(handler, parsed)
    assert handled is not False, f"expected handle_post to handle {path}"
    return handler


def test_suggestions_shape_is_stable(_sandbox):
    handler = _get("/api/suggestions")
    assert handler.status == 200
    body = handler.json()
    assert isinstance(body.get("suggestions"), list)
    assert isinstance(body.get("stale"), bool)
    for item in body["suggestions"]:
        assert set(item.keys()) == {"label", "prompt"}


def test_suggestions_refresh_accepts_post(_sandbox):
    handler = _post("/api/suggestions/refresh")
    assert handler.status == 200
    assert isinstance(handler.json().get("started"), bool)


def test_ask_hint_without_session_id_is_empty_not_error(_sandbox):
    handler = _get("/api/session/ask-hint")
    assert handler.status == 200
    assert handler.json() == {"hint": ""}


def test_ask_hint_unknown_session_degrades_to_empty(_sandbox, monkeypatch):
    import api.models as models

    monkeypatch.setattr(models, "get_session", lambda sid: None)
    handler = _get("/api/session/ask-hint?session_id=deadbeef0000")
    assert handler.status == 200
    assert handler.json() == {"hint": ""}
