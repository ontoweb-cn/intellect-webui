"""MEM-1 regression tests: per-profile skills stats stale-while-revalidate cache."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _clean_cache():
    from api import profiles

    profiles.invalidate_profile_skills_cache()
    yield
    profiles.invalidate_profile_skills_cache()


def _info(name, skill_count, path=None, is_default=False):
    return SimpleNamespace(
        name=name,
        path=Path(path or f"/tmp/profiles/{name}"),
        is_default=is_default,
        gateway_running=False,
        model=None,
        provider=None,
        has_env=False,
        skill_count=skill_count,
    )


def test_first_call_populates_cache_and_second_call_is_served_from_cache(monkeypatch):
    from api import profiles

    calls = []

    def fake_upstream():
        calls.append(1)
        return [_info("default", 4, is_default=True), _info("work", 9)]

    monkeypatch.setattr(profiles, "_upstream_profile_infos", fake_upstream)
    monkeypatch.setattr(profiles, "get_active_profile_name", lambda: "work")
    rows = profiles.list_profiles_api()
    assert [(r["name"], r["skill_count"], r["is_active"]) for r in rows] == [
        ("default", 4, False),
        ("work", 9, True),
    ]
    assert len(calls) == 1
    rows2 = profiles.list_profiles_api()
    assert len(calls) == 1, "fresh cache must not re-scan profiles"
    assert [r["skill_count"] for r in rows2] == [4, 9]


def test_profile_switch_keeps_cache_and_updates_active_flag(monkeypatch):
    from api import profiles

    calls = []

    def fake_upstream():
        calls.append(1)
        return [_info("default", 4, is_default=True), _info("alpha", 2), _info("beta", 7)]

    monkeypatch.setattr(profiles, "_upstream_profile_infos", fake_upstream)
    active = {"name": "alpha"}
    monkeypatch.setattr(profiles, "get_active_profile_name", lambda: active["name"])
    profiles.list_profiles_api()
    active["name"] = "beta"
    rows = profiles.list_profiles_api()
    assert len(calls) == 1
    by_name = {r["name"]: r for r in rows}
    assert by_name["alpha"]["skill_count"] == 2
    assert by_name["beta"]["skill_count"] == 7
    assert by_name["beta"]["is_active"] is True and by_name["alpha"]["is_active"] is False


def test_stale_cache_returns_immediately_and_refreshes_singleflight(monkeypatch):
    from api import profiles

    calls = []
    release = threading.Event()
    refreshed = threading.Event()

    def fake_upstream():
        calls.append(1)
        if len(calls) > 1:
            release.wait(timeout=2)
            refreshed.set()
        return [_info("default", 99 if len(calls) > 1 else 3, is_default=True)]

    monkeypatch.setattr(profiles, "_upstream_profile_infos", fake_upstream)
    monkeypatch.setattr(profiles, "_profile_skills_ttl_seconds", lambda: 0.01)
    monkeypatch.setattr(profiles, "get_active_profile_name", lambda: "default")
    first = profiles.list_profiles_api()
    assert first[0]["skill_count"] == 3
    time.sleep(0.03)  # expire cache
    stale_rows = profiles.list_profiles_api()
    assert stale_rows[0]["skill_count"] == 3, "stale value must be served immediately"
    # Additional calls while refresh is in flight must not spawn duplicate refreshes.
    profiles.list_profiles_api()
    profiles.list_profiles_api()
    time.sleep(0.05)
    assert len(calls) == 2, "background refresh must be single-flight"
    release.set()
    refreshed.wait(timeout=2)
    deadline = time.time() + 2
    while time.time() < deadline:
        rows = profiles.list_profiles_api()
        if rows[0]["skill_count"] == 99:
            break
        time.sleep(0.01)
    assert profiles.list_profiles_api()[0]["skill_count"] == 99


def test_invalidation_clears_cache_and_cold_reloads(monkeypatch):
    from api import profiles

    calls = []
    monkeypatch.setattr(
        profiles,
        "_upstream_profile_infos",
        lambda: (calls.append(1), [_info("default", 1, is_default=True)])[1],
    )
    monkeypatch.setattr(profiles, "get_active_profile_name", lambda: "default")
    profiles.list_profiles_api()
    profiles.list_profiles_api()
    assert len(calls) == 1
    profiles.invalidate_profile_skills_cache()
    profiles.list_profiles_api()
    assert len(calls) == 2


def test_fallback_when_upstream_unavailable(monkeypatch):
    from api import profiles

    monkeypatch.setattr(profiles, "_upstream_profile_infos", lambda: None)
    rows = profiles.list_profiles_api()
    assert rows and rows[0]["name"] == "default"


def test_profile_mutation_hooks_wired():
    src = (REPO / "api" / "profiles.py").read_text(encoding="utf-8")
    assert "stale-while-revalidate" in src
    assert "invalidate_profile_skills_cache()" in src
    assert "_schedule_profile_skills_refresh(force=False)" in src
    assert "INTELLECT_WEBUI_PROFILE_SKILLS_TTL_SECONDS" in src
    assert "_PROFILE_SKILLS_CACHE.pop(name, None)" in src
