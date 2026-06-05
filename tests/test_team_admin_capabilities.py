"""Team-scoped admin capability tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", Path.home() / "workspace" / "intellect-agent"))


def _ensure_agent_on_path() -> None:
    if not AGENT_ROOT.is_dir():
        pytest.skip("intellect-agent not available")
    agent_src = str(AGENT_ROOT)
    if agent_src not in sys.path:
        sys.path.insert(0, agent_src)


def test_team_admin_gets_manage_team_memberships_capability(monkeypatch):
    _ensure_agent_on_path()
    from api import members as mod

    store = MagicMock()
    store.get_member.return_value = {"role": "member"}
    store.conn.execute.return_value.fetchone.return_value = (1,)

    monkeypatch.setattr(mod, "_member_authorize", lambda *a, **k: False)
    monkeypatch.setattr(mod, "_load_config", lambda: {"members": {"enabled": True}})

    caps = mod._actor_capabilities(store, "alice")
    assert caps["can_manage_team_memberships"] is True
