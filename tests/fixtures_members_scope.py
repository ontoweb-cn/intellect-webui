"""Shared pytest fixtures for multi-user session isolation integration tests."""

from __future__ import annotations

import os
import subprocess
import time
import uuid
from pathlib import Path

import pytest

MEMBERS_CONFIG = (
    "members:\n  enabled: true\n  teams:\n    enabled: true\n"
    "  projects:\n    enabled: true\n"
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


def ensure_member_in_default(login: str) -> None:
    _run_agent_python(
        "from agent.membership import MembershipStore\n"
        "from intellect_cli.config import load_config\n"
        f"login = {login!r}\n"
        "store = MembershipStore(config=load_config())\n"
        "try:\n"
        "    row = store.get_member_by_login(login)\n"
        "    if not row:\n"
        "        mid = store.create_member(login.capitalize(), login_name=login)\n"
        "        if not mid:\n"
        "            raise RuntimeError(f'create_member failed for {login}')\n"
        "    else:\n"
        "        mid = row['id']\n"
        "    from agent.teams import TeamDB\n"
        "    tdb = TeamDB(config=load_config())\n"
        "    try:\n"
        "        team = tdb.get_team_by_slug('default')\n"
        "        if team:\n"
        "            tdb.add_team_member(team['id'], mid, role='member', actor_role='owner')\n"
        "    finally:\n"
        "        tdb.close()\n"
        "    store.set_member_password(mid, 'test-pass-123')\n"
        "finally:\n"
        "    store.close()"
    )


def default_team_id() -> str:
    from tests.conftest import INTELLECT_AGENT, VENV_PYTHON

    if not INTELLECT_AGENT or not Path(VENV_PYTHON).exists():
        pytest.skip("intellect-agent python not available")
    result = subprocess.run(
        [VENV_PYTHON, "-c", (
            "from agent.teams import TeamDB\n"
            "from intellect_cli.config import load_config\n"
            "tdb = TeamDB(config=load_config())\n"
            "try:\n"
            "    team = tdb.get_team_by_slug('default')\n"
            "    print(team['id'] if team else '')\n"
            "finally:\n"
            "    tdb.close()\n"
        )],
        env=_agent_env(),
        cwd=str(INTELLECT_AGENT),
        capture_output=True,
        text=True,
        check=True,
    )
    tid = (result.stdout or "").strip()
    if not tid:
        pytest.skip("default team not bootstrapped")
    return tid


def write_legacy_session(state_dir: Path, title: str = "legacy-unscoped") -> str:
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
    (sessions_dir / f"{sid}.json").write_text(
        __import__("json").dumps(data), encoding="utf-8"
    )
    (sessions_dir / "_index.json").unlink(missing_ok=True)
    return sid


@pytest.fixture
def members_scope_home(test_server):
    from tests.conftest import TEST_STATE_DIR

    _bootstrap_members(TEST_STATE_DIR)
    ensure_member_in_default("bob")
    ensure_member_in_default("carol")
    yield TEST_STATE_DIR
    (TEST_STATE_DIR / "config.yaml").write_text(
        "members:\n  enabled: false\n", encoding="utf-8"
    )
