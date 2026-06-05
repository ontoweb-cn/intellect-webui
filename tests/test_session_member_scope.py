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

from fixtures_members_scope import (
    ensure_member_in_default,
    members_scope_home,
    write_legacy_session,
)

MEMBERS_CONFIG = (
    "members:\n  enabled: true\n  teams:\n    enabled: true\n"
    "  bootstrap:\n    default_admin_login: alice\n"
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


def _member_session(base_url: str, member_id: str, *, team_id: str | None = None) -> tuple[str, str]:
    ensure_member_in_default(member_id)
    payload, status, headers = _request_json(
        base_url, "POST", "/api/members/session", {"member_id": member_id}
    )
    assert status == 200, payload
    cookie = _merge_cookie_headers(headers)
    resolved_mid = str(payload.get("member_id") or member_id)
    if team_id:
        resolved_team = team_id
        if team_id == "default":
            teams_payload, teams_status, _ = _request_json(
                base_url, "GET", "/api/teams", headers={"Cookie": cookie}
            )
            assert teams_status == 200, teams_payload
            resolved_team = None
            for row in teams_payload.get("teams", []):
                if isinstance(row, dict) and row.get("slug") == "default":
                    resolved_team = row.get("id")
                    break
                if row == "default":
                    resolved_team = "default"
                    break
            assert resolved_team, teams_payload
        _, team_status, team_headers = _request_json(
            base_url,
            "POST",
            "/api/members/active-team",
            {"team_id": resolved_team},
            headers={"Cookie": cookie},
        )
        assert team_status == 200
        cookie = _merge_cookie_headers(headers, team_headers)
    return cookie, resolved_mid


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
        stamped = payload["session"].get("member_id")
        assert stamped == member_id, payload["session"]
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


def test_new_session_stamped_with_member_context(members_scope_home, base_url):
    cookie, bob_id = _member_session(base_url, "bob")
    payload, status, _ = _request_json(
        base_url, "POST", "/api/session/new", {}, headers={"Cookie": cookie}
    )
    assert status == 200
    session = payload["session"]
    assert session.get("member_id") == bob_id
    assert session.get("member_id")


def test_sessions_filtered_by_member(members_scope_home, base_url):
    alice_cookie, alice_id = _member_session(base_url, "alice")
    bob_cookie, bob_id = _member_session(base_url, "bob")

    alice_sid = _new_named_session(base_url, alice_cookie, "alice-scope-test", member_id=alice_id)
    bob_sid = _new_named_session(base_url, bob_cookie, "bob-scope-test", member_id=bob_id)

    bob_ids = _session_ids(base_url, bob_cookie)
    assert bob_sid in bob_ids
    assert alice_sid not in bob_ids

    alice_ids = _session_ids(base_url, alice_cookie)
    assert alice_sid in alice_ids
    assert bob_sid not in alice_ids


def test_cross_member_session_load_returns_404(members_scope_home, base_url):
    alice_cookie, _ = _member_session(base_url, "alice")
    carol_cookie, _ = _member_session(base_url, "carol")

    alice_sid = _new_named_session(base_url, alice_cookie, "alice-secret")

    payload, status, _ = _request_json(
        base_url,
        "GET",
        f"/api/session?session_id={alice_sid}&messages=0",
        headers={"Cookie": carol_cookie},
    )
    assert status == 404
    assert "error" in payload
    assert "session" not in payload

    full_payload, full_status, _ = _request_json(
        base_url,
        "GET",
        f"/api/session?session_id={alice_sid}&messages=1",
        headers={"Cookie": carol_cookie},
    )
    assert full_status == 404
    assert "session" not in full_payload


def test_legacy_sessions_hidden_from_scoped_member(members_scope_home, base_url):
    legacy_sid = write_legacy_session(members_scope_home, title="legacy-no-member")
    bob_cookie, _ = _member_session(base_url, "bob")

    bob_ids = _session_ids(base_url, bob_cookie)
    assert legacy_sid not in bob_ids

    alice_cookie, _ = _member_session(base_url, "alice")
    alice_ids = _session_ids(base_url, alice_cookie)
    # strict legacy_null_visibility: NULL member_id rows are hidden from all members
    assert legacy_sid not in alice_ids


def test_sessions_search_respects_member_scope(members_scope_home, base_url):
    alice_cookie, _ = _member_session(base_url, "alice")
    bob_cookie, _ = _member_session(base_url, "bob")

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


def test_cross_member_session_rename_returns_404(members_scope_home, base_url):
    alice_cookie, _ = _member_session(base_url, "alice")
    carol_cookie, _ = _member_session(base_url, "carol")
    alice_sid = _new_named_session(base_url, alice_cookie, "alice-rename-guard")

    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/session/rename",
        {"session_id": alice_sid, "title": "hijacked"},
        headers={"Cookie": carol_cookie},
    )
    assert status == 404


def test_cross_member_session_delete_returns_404(members_scope_home, base_url):
    alice_cookie, _ = _member_session(base_url, "alice")
    carol_cookie, _ = _member_session(base_url, "carol")
    alice_sid = _new_named_session(base_url, alice_cookie, "alice-delete-guard")

    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/session/delete",
        {"session_id": alice_sid},
        headers={"Cookie": carol_cookie},
    )
    assert status == 404


def test_cross_member_session_draft_returns_404(members_scope_home, base_url):
    alice_cookie, _ = _member_session(base_url, "alice")
    carol_cookie, _ = _member_session(base_url, "carol")
    alice_sid = _new_named_session(base_url, alice_cookie, "alice-draft-guard")

    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/session/draft",
        {"session_id": alice_sid, "text": "secret draft"},
        headers={"Cookie": carol_cookie},
    )
    assert status == 404


def test_cross_member_session_export_returns_404(members_scope_home, base_url):
    alice_cookie, _ = _member_session(base_url, "alice")
    carol_cookie, _ = _member_session(base_url, "carol")
    alice_sid = _new_named_session(base_url, alice_cookie, "alice-export-guard")

    payload, status, _ = _request_json(
        base_url,
        "GET",
        f"/api/session/export?session_id={alice_sid}",
        headers={"Cookie": carol_cookie},
    )
    assert status == 404
    assert "error" in payload


def test_null_state_db_cli_session_hidden_when_show_cli_enabled(
    members_scope_home, base_url,
):
    """Test matrix #6: NULL member_id state.db rows do not leak via CLI bridge."""
    import sqlite3
    from contextlib import closing

    sid = "cli_null_scope_test"
    db_path = members_scope_home / "state.db"
    t0 = time.time()
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO sessions
            (id, source, title, model, started_at, message_count, member_id)
            VALUES (?, 'cli', 'hidden cli', 'gpt-test', ?, 1, NULL)
            """,
            (sid, t0),
        )
        conn.execute(
            """
            INSERT INTO messages (session_id, role, content, timestamp)
            VALUES (?, 'user', 'hi', ?)
            """,
            (sid, t0),
        )
        conn.commit()

    _, settings_status, _ = _request_json(
        base_url, "POST", "/api/settings", {"show_cli_sessions": True},
    )
    assert settings_status == 200

    bob_cookie, _ = _member_session(base_url, "bob")
    bob_ids = _session_ids(base_url, bob_cookie)
    assert sid not in bob_ids

    try:
        _request_json(
            base_url, "POST", "/api/settings", {"show_cli_sessions": False},
        )
    except Exception:
        pass


def test_cross_member_list_dir_returns_404(members_scope_home, base_url):
    alice_cookie, _ = _member_session(base_url, "alice")
    carol_cookie, _ = _member_session(base_url, "carol")
    alice_sid = _new_named_session(base_url, alice_cookie, "alice-files-guard")

    payload, status, _ = _request_json(
        base_url,
        "GET",
        f"/api/list?session_id={alice_sid}&path=.",
        headers={"Cookie": carol_cookie},
    )
    assert status == 404
    assert "error" in payload


def test_cross_member_chat_start_returns_404(members_scope_home, base_url):
    alice_cookie, _ = _member_session(base_url, "alice")
    carol_cookie, _ = _member_session(base_url, "carol")
    alice_sid = _new_named_session(base_url, alice_cookie, "alice-chat-guard")

    payload, status, _ = _request_json(
        base_url,
        "POST",
        "/api/chat/start",
        {
            "session_id": alice_sid,
            "message": "hello",
            "model": "openai/gpt-4o-mini",
        },
        headers={"Cookie": carol_cookie},
    )
    assert status == 404
