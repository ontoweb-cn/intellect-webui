from __future__ import annotations

import api.members as members


class _FakeStore:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def update_activity(self, member_id, platform, external_id="") -> None:
        self.calls.append((member_id, platform, external_id))


def test_activity_touch_map_prunes_expired_entries(monkeypatch):
    """The throttling map must not grow without bound (W-5 removed legacy pop)."""
    members._activity_touch_at.clear()
    monkeypatch.setattr(members, "_ACTIVITY_TOUCH_MAX_ENTRIES", 2)
    monkeypatch.setattr(members.time, "time", lambda: 1000.0)
    store = _FakeStore()
    members._activity_touch_at[("stale", "old")] = 0.0
    try:
        members._touch_db_member_activity(store, "alice", "t1")
        members._touch_db_member_activity(store, "bob", "t2")
        members._touch_db_member_activity(store, "carol", "t3")
        assert ("stale", "old") not in members._activity_touch_at
        assert ("carol", "t3") in members._activity_touch_at
    finally:
        members._activity_touch_at.clear()
