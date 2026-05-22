"""Member/team session list isolation (agent session_visibility parity)."""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

MEMBERS_CONFIG = (
    "members:\n  enabled: true\n  teams:\n    enabled: true\n"
    "  profile_admins:\n    - alice\n"
    "  oauth:\n    enabled: false\n"
)


def _agent_env() -> dict[str, str]:
    from tests.conftest import TEST_STATE_DIR

    env = os.environ.copy()
    env.update(
        {
            "INTELLECT_HOME": str(TEST_STATE_DIR),
            "INTELLECT_CONFIG_PATH": str(TEST_STATE_DIR / "config.yaml"),
        }
    )
    return env


def _run_agent_python(code: str) -> None:
    from tests.conftest import INTELLECT_AGENT, VENV_PYTHON

    if not INTELLECT_AGENT or not Path(VENV_PYTHON).exists():
        pytest.skip("intellect-agent python not available")
    subprocess.run(
        [VENV_PYTHON, "-c", code],
        env=_agent_env(),
        cwd=str(INTELLECT_AGENT),
        check=True,
    )


def _bootstrap_members(state_dir: Path) -> None:
    (state_dir / "config.yaml").write_text(MEMBERS_CONFIG, encoding="utf-8")
    _run_agent_python(
        "from agent.membership import run_bootstrap\n"
        "from intellect_cli.config import load_config\n"
        "run_bootstrap(load_config())"
    )


def _ensure_member_in_default(member_id: str) -> None:
    _run_agent_python(
        "from agent.membership import MembershipStore\n"
        f"mid = {member_id!r}\n"
        "store = MembershipStore()\n"
        "try:\n"
        "    if not store.get_member(mid):\n"
        "        store.create_member(mid, status='active')\n"
        "    store.upsert_membership('default', mid, role='member', status='active')\n"
        "finally:\n"
        "    store.close()"
    )


def _request_json(
    base_url: str,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[dict[str, Any], int, Any]:
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = Request(base_url + path, data=data, method=method, headers=hdrs)
    try:
        with urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode())
            return payload, resp.status, resp.headers
    except HTTPError as exc:
        payload = json.loads(exc.read().decode())
        return payload, exc.code, exc.headers


def _merge_cookie_headers(*header_blobs) -> str:
    jar: dict[str, str] = {}
    for headers in header_blobs:
        if not headers:
            continue
        if hasattr(headers, "get_all"):
            lines = headers.get_all("Set-Cookie") or []
        else:
            raw = headers.get("Set-Cookie", "")
            lines = [raw] if raw else []
        for line in lines:
            pair = line.split(";", 1)[0].strip()
            if "=" in pair:
                name, value = pair.split("=", 1)
                jar[name.strip()] = value.strip()
    return "; ".join(f"{name}={value}" for name, value in jar.items())


def _member_session(base_url: str, member_id: str, *, team_id: str = "default") -> str:
    _ensure_member_in_default(member_id)
    _, status, headers = _request_json(
        base_url, "POST", "/api/members/session", {"member_id": member_id}
    )
    assert status == 200
    cookie = _merge_cookie_headers(headers)
    if team_id:
        _, team_status, team_headers = _request_json(
            base_url,
            "POST",
            "/api/members/active-team",
            {"team_id": team_id},
            headers={"Cookie": cookie},
        )
        assert team_status == 200
        cookie = _merge_cookie_headers(headers, team_headers)
    return cookie


def _new_named_session(
    base_url: str, cookie: str, title: str, *, model: str | None = None, member_id: str | None = None
) -> str:
    body: dict[str, Any] = {}
    if model:
        body["model"] = model
    payload, status, _ = _request_json(
        base_url, "POST", "/api/session/new", body, headers={"Cookie": cookie}
    )
    assert status == 200, payload
    sid = payload["session"]["session_id"]
    if member_id is not None:
        assert payload["session"].get("member_id") == member_id, payload["session"]
    _, rename_status, _ = _request_json(
        base_url,
        "POST",
        "/api/session/rename",
        {"session_id": sid, "title": title},
        headers={"Cookie": cookie},
    )
    assert rename_status == 200
    return sid


def _session_ids(base_url: str, cookie: str) -> set[str]:
    payload, status, _ = _request_json(
        base_url, "GET", "/api/sessions", headers={"Cookie": cookie}
    )
    assert status == 200
    return {s["session_id"] for s in payload.get("sessions", [])}


def _write_legacy_session(state_dir: Path, title: str = "legacy-unscoped") -> str:
    sessions_dir = state_dir / "sessions"
    sid = uuid.uuid4().hex[:12]
    now = time.time()
    data = {
        "session_id": sid,
        "title": title,
        "workspace": str(state_dir / "workspace"),
        "model": "openai/gpt-4o-mini",
        "messages": [{"role": "user", "content": "hello", "timestamp": now}],
        "tool_calls": [],
        "created_at": now,
        "updated_at": now,
    }
    sessions_dir.mkdir(parents=True, exist_ok=True)
    (sessions_dir / f"{sid}.json").write_text(json.dumps(data), encoding="utf-8")
    (sessions_dir / "_index.json").unlink(missing_ok=True)
    return sid


@pytest.fixture
def members_scope_home(test_server):
    from tests.conftest import TEST_STATE_DIR

    _bootstrap_members(TEST_STATE_DIR)
    _ensure_member_in_default("bob")
    _ensure_member_in_default("carol")
    yield TEST_STATE_DIR
    (TEST_STATE_DIR / "config.yaml").write_text(
        "members:\n  enabled: false\n", encoding="utf-8"
    )
    _run_agent_python(
        "from agent.membership import run_bootstrap\n"
        "from intellect_cli.config import load_config\n"
        "run_bootstrap(load_config())"
    )


def test_new_session_stamped_with_member_context(members_scope_home, base_url):
    cookie = _member_session(base_url, "bob")
    payload, status, _ = _request_json(
        base_url, "POST", "/api/session/new", {}, headers={"Cookie": cookie}
    )
    assert status == 200
    session = payload["session"]
    assert session.get("member_id") == "bob"
    assert session.get("team_id") == "default"


def test_sessions_filtered_by_member(members_scope_home, base_url):
    alice_cookie = _member_session(base_url, "alice")
    bob_cookie = _member_session(base_url, "bob")

    alice_sid = _new_named_session(base_url, alice_cookie, "alice-scope-test", member_id="alice")
    bob_sid = _new_named_session(base_url, bob_cookie, "bob-scope-test", member_id="bob")

    bob_ids = _session_ids(base_url, bob_cookie)
    assert bob_sid in bob_ids
    assert alice_sid not in bob_ids

    alice_ids = _session_ids(base_url, alice_cookie)
    assert alice_sid in alice_ids
    assert bob_sid in alice_ids


def test_cross_member_session_load_returns_404(members_scope_home, base_url):
    alice_cookie = _member_session(base_url, "alice")
    carol_cookie = _member_session(base_url, "carol")

    alice_sid = _new_named_session(base_url, alice_cookie, "alice-secret")

    payload, status, _ = _request_json(
        base_url,
        "GET",
        f"/api/session?session_id={alice_sid}&messages=0",
        headers={"Cookie": carol_cookie},
    )
    assert status == 404
    assert "error" in payload


def test_legacy_sessions_hidden_from_scoped_member(members_scope_home, base_url):
    legacy_sid = _write_legacy_session(members_scope_home, title="legacy-no-member")
    bob_cookie = _member_session(base_url, "bob")

    bob_ids = _session_ids(base_url, bob_cookie)
    assert legacy_sid not in bob_ids

    alice_cookie = _member_session(base_url, "alice")
    alice_ids = _session_ids(base_url, alice_cookie)
    assert legacy_sid in alice_ids


def test_sessions_search_respects_member_scope(members_scope_home, base_url):
    alice_cookie = _member_session(base_url, "alice")
    bob_cookie = _member_session(base_url, "bob")

    _new_named_session(base_url, alice_cookie, "search-alice-only")
    _new_named_session(base_url, bob_cookie, "search-bob-only")

    payload, status, _ = _request_json(
        base_url,
        "GET",
        "/api/sessions/search?q=search-alice",
        headers={"Cookie": bob_cookie},
    )
    assert status == 200
    titles = {(s.get("title") or "").lower() for s in payload.get("sessions", [])}
    assert "search-alice-only" not in titles

    payload, status, _ = _request_json(
        base_url,
        "GET",
        "/api/sessions/search?q=search-bob",
        headers={"Cookie": bob_cookie},
    )
    assert status == 200
    titles = {(s.get("title") or "").lower() for s in payload.get("sessions", [])}
    assert "search-bob-only" in titles
