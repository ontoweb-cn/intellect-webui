"""State.db reconciliation must pass session member_id for isolation."""

from __future__ import annotations


def test_reconciled_state_db_messages_passes_member_id(monkeypatch):
    captured: dict = {}

    def _fake_get_state_db(sid, profile=None, member_id=None):
        captured["sid"] = sid
        captured["member_id"] = member_id
        return []

    monkeypatch.setattr(
        "api.models.get_state_db_session_messages",
        _fake_get_state_db,
    )

    from api.models import reconciled_state_db_messages_for_session

    class _Session:
        session_id = "sess-1"
        member_id = "alice"
        messages = []

    reconciled_state_db_messages_for_session(_Session())
    assert captured["sid"] == "sess-1"
    assert captured["member_id"] == "alice"
