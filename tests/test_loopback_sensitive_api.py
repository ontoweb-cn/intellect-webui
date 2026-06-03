"""Loopback gate tests for sensitive POST endpoints (#4, code-review-fixes-2026-06-02).

When WebUI auth is disabled, ``/api/config`` and ``/api/members/bootstrap`` would
otherwise be reachable to any client that bypasses browser CSRF (curl, scripts).
These endpoints must only accept connections from loopback hosts; remote clients
get 403 with a stable error message.
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import pytest

AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", Path.home() / "workspace" / "intellect-agent"))

_LOOPBACK = ("127.0.0.1", 54321)
_REMOTE = ("203.0.113.50", 54321)


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-agent not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


class _FakeHandler:
    """Minimal handler stand-in that captures JSON responses from bad()/j()."""

    def __init__(
        self,
        *,
        client_address: tuple[str, int] = _LOOPBACK,
        body: dict[str, Any] | None = None,
        path: str = "/",
        headers: dict[str, str] | None = None,
    ):
        payload = json.dumps(body or {}).encode("utf-8")
        hdrs = {"Host": "127.0.0.1:8787", "Content-Length": str(len(payload))}
        if headers:
            hdrs.update(headers)
        self.client_address = client_address
        self.path = path
        self.headers = _FakeHeaders(hdrs)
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
def intellect_sandbox(monkeypatch):
    """Point intellect config at the isolated test state dir."""
    from tests.conftest import TEST_STATE_DIR

    _ensure_agent_on_path()
    (TEST_STATE_DIR / "config.yaml").write_text("members:\n  enabled: false\n", encoding="utf-8")
    monkeypatch.setenv("INTELLECT_HOME", str(TEST_STATE_DIR))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(TEST_STATE_DIR / "config.yaml"))
    return TEST_STATE_DIR


def _members_post(path: str, body: dict[str, Any], *, client_address: tuple[str, int]) -> _FakeHandler:
    from api import members as members_api

    _ensure_agent_on_path()
    assert agent_membership_available(), "intellect-agent membership stack required"

    handler = _FakeHandler(client_address=client_address, body=body, path=path)
    parsed = urlparse(path)
    handled = members_api.handle_post(handler, parsed)
    # bad()/j() return None; only an unmatched route returns False.
    assert handled is not False, f"expected members handle_post to handle {path}"
    return handler


def _routes_post(path: str, body: dict[str, Any], *, client_address: tuple[str, int]) -> _FakeHandler:
    from api import routes

    handler = _FakeHandler(client_address=client_address, body=body, path=path)
    parsed = urlparse(path)
    handled = routes.handle_post(handler, parsed)
    assert handled is not False, f"expected routes handle_post to handle {path}"
    return handler


def agent_membership_available() -> bool:
    from api.members import agent_membership_available as _available

    return _available()


@pytest.mark.parametrize(
    "host,expected",
    [
        ("127.0.0.1", True),
        ("localhost", True),
        ("::1", True),
        ("[::1]", True),
        ("127.0.0.1:8787", True),
        ("203.0.113.50", False),
        ("8.8.8.8", False),
        ("192.168.1.10", False),
        ("", False),
    ],
)
def test_is_loopback_host(host: str, expected: bool) -> None:
    from api.auth import is_loopback_host

    assert is_loopback_host(host) is expected


@pytest.mark.parametrize("client_address,expected", [(_LOOPBACK, True), (_REMOTE, False)])
def test_is_loopback_client(client_address: tuple[str, int], expected: bool) -> None:
    from api.auth import is_loopback_client

    handler = SimpleNamespace(client_address=client_address)
    assert is_loopback_client(handler) is expected


def test_bootstrap_rejects_non_loopback(intellect_sandbox) -> None:
    handler = _members_post(
        "/api/members/bootstrap",
        {"admin_login": "owner", "password": "password123"},
        client_address=_REMOTE,
    )
    assert handler.status == 403
    assert handler.json()["error"] == "Bootstrap requires localhost access"


def test_bootstrap_loopback_passes_loopback_gate(intellect_sandbox) -> None:
    """Past loopback check, missing admin_login yields 400 (not 403)."""
    handler = _members_post(
        "/api/members/bootstrap",
        {"password": "password123"},
        client_address=_LOOPBACK,
    )
    assert handler.status == 400
    assert handler.json()["error"] == "admin_login is required"


def test_member_session_rejects_non_loopback(intellect_sandbox) -> None:
    from tests.test_members_webui import _bootstrap_config

    _bootstrap_config(
        "members:\n  enabled: true\n  teams:\n    enabled: true\n"
        "  bootstrap:\n    default_admin_login: alice\n"
        "  oauth:\n    enabled: false\n"
    )
    try:
        handler = _members_post(
            "/api/members/session",
            {"member_id": "alice"},
            client_address=_REMOTE,
        )
        assert handler.status == 403
        assert "Member picker login is disabled" in handler.json()["error"]
    finally:
        intellect_sandbox.joinpath("config.yaml").write_text(
            "members:\n  enabled: false\n", encoding="utf-8"
        )


def test_config_rejects_non_loopback(intellect_sandbox) -> None:
    handler = _routes_post(
        "/api/config",
        {"key": "members.enabled", "value": "true"},
        client_address=_REMOTE,
    )
    assert handler.status == 403
    assert handler.json()["error"] == "Config changes require localhost access"


def test_config_loopback_rejects_disallowed_key(intellect_sandbox) -> None:
    """Loopback allowed; key prefix gate still applies."""
    handler = _routes_post(
        "/api/config",
        {"key": "model.provider", "value": "openai"},
        client_address=_LOOPBACK,
    )
    assert handler.status == 403
    assert "not allowed via API" in handler.json()["error"]


def test_config_loopback_allows_members_key(intellect_sandbox, monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    def _fake_set(key: str, value: str) -> None:
        calls.append((key, value))

    from api import config as api_config
    from intellect_cli import config as cli_config

    monkeypatch.setattr(cli_config, "set_config_value", _fake_set)
    monkeypatch.setattr(api_config, "reload_config", lambda: None)

    handler = _routes_post(
        "/api/config",
        {"key": "members.teams.enabled", "value": True},
        client_address=_LOOPBACK,
    )
    assert handler.status == 200
    assert handler.json()["ok"] is True
    assert calls == [("members.teams.enabled", "true")]


def _request_json(base_url: str, path: str, body: dict[str, Any]) -> tuple[dict[str, Any], int]:
    data = json.dumps(body).encode()
    req = Request(
        base_url + path,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode()), resp.status
    except HTTPError as exc:
        return json.loads(exc.read().decode()), exc.code


def test_live_server_config_loopback_allows_members_prefix(test_server, base_url, intellect_sandbox):
    """test_server binds 127.0.0.1 — real TCP client is loopback."""
    _ensure_agent_on_path()
    payload, status = _request_json(
        base_url,
        "/api/config",
        {"key": "members.oauth.enabled", "value": "false"},
    )
    assert status == 200, payload
    assert payload.get("ok") is True
    assert payload.get("key") == "members.oauth.enabled"


def test_live_server_config_loopback_rejects_non_members_key(test_server, base_url, intellect_sandbox):
    payload, status = _request_json(
        base_url,
        "/api/config",
        {"key": "gateway.port", "value": "9999"},
    )
    assert status == 403, payload
    assert "not allowed via API" in payload.get("error", "")


def test_live_server_bootstrap_loopback_reaches_validation(test_server, base_url, intellect_sandbox):
    """Loopback TCP succeeds past gate; empty body fails validation, not loopback."""
    payload, status = _request_json(base_url, "/api/members/bootstrap", {})
    assert status == 400, payload
    assert payload.get("error") == "admin_login is required"
