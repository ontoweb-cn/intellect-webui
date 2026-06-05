"""W1 tests — api.storage_bridge uses agent storage factory paths."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _session_db_module():
    try:
        import intellect_state
    except ImportError:
        pytest.importorskip("hermes_state")
        import hermes_state as intellect_state
    return intellect_state.SessionDB


@pytest.fixture()
def two_profile_homes(tmp_path, monkeypatch):
    SessionDB = _session_db_module()
    hiyuki_home = tmp_path / "hiyuki"
    maiko_home = tmp_path / "maiko"
    for home in (hiyuki_home, maiko_home):
        home.mkdir(parents=True)
        (home / "state.db").touch()
        SessionDB(home / "state.db").close()

    import api.profiles as profiles_mod

    def fake_resolve(name):
        if name == "hiyuki":
            return hiyuki_home
        if name == "maiko":
            return maiko_home
        raise LookupError(name)

    monkeypatch.setattr(profiles_mod, "_resolve_profile_home_for_name", fake_resolve)
    monkeypatch.setattr(profiles_mod, "get_active_intellect_home", lambda: hiyuki_home)
    return {"hiyuki": hiyuki_home, "maiko": maiko_home}


def test_resolve_state_db_path_honors_profile(two_profile_homes):
    from api.storage_bridge import resolve_state_db_path

    assert resolve_state_db_path(profile="maiko") == two_profile_homes["maiko"] / "state.db"
    assert resolve_state_db_path(profile="hiyuki") == two_profile_homes["hiyuki"] / "state.db"


def test_get_session_db_writes_to_named_profile_only(two_profile_homes):
    import sqlite3

    from api.storage_bridge import get_session_db

    db = get_session_db(profile="maiko")
    if db is None:
        pytest.skip("SessionDB not available in this environment")
    try:
        db.ensure_session(session_id="w1-bridge-probe", source="webui", model="test")
    finally:
        db.close()

    def _read(path: Path):
        conn = sqlite3.connect(path)
        try:
            return conn.execute(
                "SELECT id FROM sessions WHERE id = ?", ("w1-bridge-probe",)
            ).fetchone()
        finally:
            conn.close()

    assert _read(two_profile_homes["maiko"] / "state.db") is not None
    assert _read(two_profile_homes["hiyuki"] / "state.db") is None
