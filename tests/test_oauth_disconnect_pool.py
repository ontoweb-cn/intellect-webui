"""PR-W7: OAuth disconnect clears oauth_tokens and oauth_pool_entries without auth.json."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

REPO = Path(__file__).resolve().parents[1]

_AGENT_CANDIDATES = [
    Path(os.environ.get("INTELLECT_WEBUI_AGENT_DIR", "")),
    REPO.parent / "intellect-agent",
    Path.home() / ".intellect" / "intellect-agent",
    Path.home() / "workspace" / "intellect-agent",
]


def _discover_agent_root() -> Path | None:
    for candidate in _AGENT_CANDIDATES:
        if not candidate:
            continue
        path = candidate.expanduser().resolve()
        if path.is_dir() and (path / "run_agent.py").exists():
            return path
    return None


AGENT_ROOT = _discover_agent_root()


def _ensure_agent_on_path() -> None:
    if AGENT_ROOT is None:
        pytest.skip("intellect-agent not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


@pytest.fixture
def isolated_intellect_home(tmp_path, monkeypatch):
    """Isolated INTELLECT_HOME with state.db; no auth.json."""
    _ensure_agent_on_path()
    home = tmp_path / "intellect"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("INTELLECT_HOME", str(home))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(home / "config.yaml"))
    (home / "config.yaml").write_text("members:\n  enabled: true\n", encoding="utf-8")

    from intellect_state import SessionDB

    SessionDB(home / "state.db")
    yield home
    assert not (home / "auth.json").exists()


def _seed_codex_db_credentials(home: Path) -> None:
    from agent.membership import MembershipStore
    from agent.oauth.model_tokens import persist_model_token, provider_has_db_token
    from agent.oauth.pool_storage import read_pool_entries, write_pool_entries

    store = MembershipStore()
    try:
        persist_model_token(
            store,
            "openai-codex",
            access_token="codex-access-test",
            refresh_token="codex-refresh-test",
        )
        write_pool_entries(
            store,
            "openai-codex",
            [
                {
                    "id": "pool-codex-1",
                    "label": "Codex pool",
                    "source": "device_code",
                    "priority": 0,
                    "access_token": "pool-access-test",
                    "refresh_token": "pool-refresh-test",
                    "base_url": "https://chatgpt.com/backend-api/codex",
                }
            ],
        )
        assert provider_has_db_token(store, "openai-codex")
        assert len(read_pool_entries(store, "openai-codex")) == 1
    finally:
        store.close()


def _db_has_codex_credentials() -> bool:
    from agent.membership import MembershipStore
    from agent.oauth.model_tokens import provider_has_db_token
    from agent.oauth.pool_storage import read_pool_entries

    store = MembershipStore()
    try:
        return bool(provider_has_db_token(store, "openai-codex")) or bool(
            read_pool_entries(store, "openai-codex")
        )
    finally:
        store.close()


class _FakeDeleteHandler:
    def __init__(self, *, path: str, client_address: tuple[str, int] = ("127.0.0.1", 8787)):
        self.client_address = client_address
        self.path = path
        self.headers = {"Host": "127.0.0.1:8787"}
        self.rfile = io.BytesIO(b"")
        self.status: int | None = None
        self.body = bytearray()
        self.wfile = self

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, key: str, value: str) -> None:
        pass

    def end_headers(self) -> None:
        pass

    def write(self, data: bytes | bytearray | str) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.body.extend(data)

    def json(self) -> dict:
        return json.loads(self.body.decode("utf-8"))


def test_disconnect_clears_db_pool_and_tokens_without_auth_json(
    isolated_intellect_home, monkeypatch,
):
    import api.oauth as oauth

    import intellect_cli.auth as auth_mod

    _seed_codex_db_credentials(isolated_intellect_home)
    monkeypatch.setattr(auth_mod, "clear_provider_auth", lambda _pid: False)

    result = oauth.disconnect_oauth_provider("openai-codex")

    assert result == {"ok": True, "provider": "openai-codex"}
    assert not _db_has_codex_credentials()


def test_disconnect_clears_pool_when_only_pool_rows_exist(isolated_intellect_home, monkeypatch):
    import api.oauth as oauth
    import intellect_cli.auth as auth_mod

    from agent.membership import MembershipStore
    from agent.oauth.pool_storage import read_pool_entries, write_pool_entries

    store = MembershipStore()
    try:
        write_pool_entries(
            store,
            "xai-oauth",
            [
                {
                    "id": "xai-pool-1",
                    "source": "manual:device_code",
                    "access_token": "xai-access",
                    "refresh_token": "xai-refresh",
                }
            ],
        )
        assert len(read_pool_entries(store, "xai-oauth")) == 1
    finally:
        store.close()

    monkeypatch.setattr(auth_mod, "clear_provider_auth", lambda _pid: False)

    result = oauth.disconnect_oauth_provider("xai-oauth")

    assert result["ok"] is True
    store = MembershipStore()
    try:
        assert read_pool_entries(store, "xai-oauth") == []
    finally:
        store.close()


def test_disconnect_unknown_provider_raises():
    _ensure_agent_on_path()
    import api.oauth as oauth

    with pytest.raises(ValueError, match="Unknown provider"):
        oauth.disconnect_oauth_provider("not-a-real-provider")


def test_delete_oauth_route_disconnects_codex_db_only(
    isolated_intellect_home, monkeypatch,
):
    import intellect_cli.auth as auth_mod
    from api import routes

    _seed_codex_db_credentials(isolated_intellect_home)
    monkeypatch.setattr(auth_mod, "clear_provider_auth", lambda _pid: False)

    handler = _FakeDeleteHandler(path="/api/providers/oauth/openai-codex")
    parsed = urlparse(handler.path)
    handled = routes.handle_delete(handler, parsed)

    # handle_delete returns helpers.j() which is None when the route matched.
    assert handled is not False
    assert handler.status == 200
    payload = handler.json()
    assert payload["ok"] is True
    assert payload["provider"] == "openai-codex"
    assert not _db_has_codex_credentials()


def test_oauth_disconnect_implementation_clears_pool_table():
    src = (REPO / "api" / "oauth.py").read_text(encoding="utf-8")
    block = src[src.find("def disconnect_oauth_provider") : src.find("# ── PKCE helpers")]
    assert "delete_model_token" in block
    assert "delete_pool_entries" in block
