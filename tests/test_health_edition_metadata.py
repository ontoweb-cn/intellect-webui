"""GET /health includes Edition metadata (Community vs Team)."""

import json
import urllib.error
import urllib.request

import pytest

from tests._pytest_port import BASE
from tests.agent_gate import requires_team


def _get_health():
    with urllib.request.urlopen(f"{BASE}/health", timeout=5) as resp:
        return json.loads(resp.read().decode())


def test_health_includes_edition_fields():
    data = _get_health()
    assert data.get("status") == "ok"
    assert "edition" in data
    assert data["edition"] in {"community", "team", "mixed", "unknown"}
    assert "members_enabled" in data
    assert "webui_workers" in data
    assert isinstance(data["webui_workers"], int)
    assert data["webui_workers"] >= 1


@requires_team
def test_edition_health_metadata_unit(monkeypatch, tmp_path):
    """api.editions.get_edition_health_metadata respects config."""
    intellect_home = tmp_path / ".intellect"
    intellect_home.mkdir()
    config_path = intellect_home / "config.yaml"
    config_path.write_text(
        """
edition: community
storage:
  backend: sqlite
cache:
  backend: memory
events:
  backend: memory
members:
  enabled: false
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.setenv("INTELLECT_HOME", str(intellect_home))

    from api.editions import get_edition_health_metadata

    meta = get_edition_health_metadata()
    assert meta["edition"] == "community"
    assert meta["members_enabled"] is False
    assert meta["storage_backend"] == "sqlite"
