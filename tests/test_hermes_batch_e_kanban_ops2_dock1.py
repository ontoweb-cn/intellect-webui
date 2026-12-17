"""Batch E regression tests: KAN-1 review column/state machine, OPS-2 readiness, DOCK-1."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent


def test_kanban_columns_include_review_and_frontend_supports_it():
    from api import kanban_bridge

    assert "review" in kanban_bridge.BOARD_COLUMNS
    assert kanban_bridge._validate_status("REVIEW") == "review"

    panels = (REPO / "static" / "panels.js").read_text(encoding="utf-8")
    html = (REPO / "static" / "index.html").read_text(encoding="utf-8")
    i18n = (REPO / "static" / "i18n.js").read_text(encoding="utf-8")
    assert "new Set(['triage', 'todo', 'ready', 'review'])" in panels
    assert "status === 'review'" in panels
    assert '<option value="review"' in html
    assert "kanban_status_review" in i18n


class _FakeRepo:
    def __init__(self, task):
        self.task = task
        self.direct = []

    def get_task(self, conn, task_id):
        return self.task

    def transition_status_direct(self, conn, task_id, new_status):
        self.direct.append((task_id, new_status))
        self.task.status = new_status
        return True


def _patch_task_helpers(monkeypatch):
    from api import kanban_bridge as kb

    events = []
    monkeypatch.setattr(
        kb,
        "_kb",
        lambda: SimpleNamespace(_append_event=lambda conn, tid, kind, payload: events.append((tid, kind, payload))),
    )
    return events


def test_review_handoff_state_machine_rejects_duplicates_running_and_done_bypass(monkeypatch):
    from api import kanban_bridge as kb

    events = _patch_task_helpers(monkeypatch)

    # Valid request from ready
    repo = _FakeRepo(SimpleNamespace(id="t1", status="ready", claim_lock=None))
    kb._request_review_transition(None, "t1", {"review_note": "please check"}, repo)
    assert repo.task.status == "review"
    assert repo.direct == [("t1", "review")]
    assert events and events[0][1] == "review_requested"

    # Duplicate request from review rejected
    with pytest.raises(ValueError) as exc:
        kb._request_review_transition(None, "t1", {}, repo)
    assert "already awaiting review" in str(exc.value)

    # Running / claimed rejected
    for task in (
        SimpleNamespace(id="t2", status="running", claim_lock=None),
        SimpleNamespace(id="t3", status="ready", claim_lock="worker-1"),
    ):
        repo2 = _FakeRepo(task)
        with pytest.raises(ValueError):
            kb._request_review_transition(None, task.id, {}, repo2)

    # Done/archived cannot request review
    for status in ("done", "archived"):
        repo3 = _FakeRepo(SimpleNamespace(id="t4", status=status, claim_lock=None))
        with pytest.raises(ValueError):
            kb._request_review_transition(None, "t4", {}, repo3)

    # Patch path: request_review combined with another status rejected
    repo4 = _FakeRepo(SimpleNamespace(id="t5", status="ready", claim_lock=None))
    with pytest.raises(ValueError):
        kb._patch_task(None, "t5", {"status": "done", "request_review": True}, repo=repo4)


def test_patch_done_from_review_is_rejected_without_bypass(monkeypatch):
    from api import kanban_bridge as kb

    repo = _FakeRepo(SimpleNamespace(id="t1", status="review", claim_lock=None))
    # Minimal repo methods used by _patch_task before status dispatch
    repo.complete_task = lambda *a, **k: True
    with pytest.raises(ValueError) as exc:
        kb._patch_task(None, "t1", {"status": "done"}, repo=repo)
    assert "awaiting review" in str(exc.value)
    repo2 = _FakeRepo(SimpleNamespace(id="t2", status="review", claim_lock=None))
    repo2.complete_task = lambda *a, **k: True
    with pytest.raises(ValueError):
        kb._patch_task(None, "t2", {"request_review": True}, repo=repo2)


def test_ops2_remote_channel_lifecycle_cancel_reconciliation_and_watchdog(monkeypatch):
    from api import remote_channel_contract as rc

    now = {"t": 1000.0}
    reg = rc.RemoteChannelRegistry(clock=lambda: now["t"])
    assert reg.open("ch1", session_id="s1")["state"] == "open"
    assert reg.touch("ch1", state="streaming")["state"] == "streaming"
    # Cancel is idempotent and terminal; delayed finish cannot override it.
    reg.cancel("ch1", reason="user")
    reg.cancel("ch1", reason="again")
    assert reg.finish("ch1", outcome="done")["state"] == "cancelled"
    assert reg.get("ch1")["terminal_reason"] == "user"

    # Watchdog: disabled by default
    monkeypatch.delenv("INTELLECT_WEBUI_REMOTE_STAGNATION_SECONDS", raising=False)
    assert rc.is_channel_stagnant(0.0, 10_000.0, state="streaming") is False
    monkeypatch.setenv("INTELLECT_WEBUI_REMOTE_STAGNATION_SECONDS", "60")
    assert rc.is_channel_stagnant(1000.0, 1059.0, state="streaming") is False
    assert rc.is_channel_stagnant(1000.0, 1061.0, state="streaming") is True
    # Long tool calls get grace time (avoid mis-kill)
    assert rc.is_channel_stagnant(1000.0, 1100.0, state="streaming", tool_in_progress=True, tool_grace_seconds=120) is False
    # Terminal/open channels never stagnant
    assert rc.is_channel_stagnant(0.0, 1e9, state="done") is False
    assert rc.is_channel_stagnant(0.0, 1e9, state="open") is False

    payload = rc.minimal_wakeup_payload("s1", "st1", reason="result")
    assert set(payload) == {"session_id", "stream_id", "reason"}


def test_dock1_docker_init_fails_closed_without_deps_marker():
    script = (REPO / "docker_init.bash").read_text(encoding="utf-8")
    assert ".deps_installed" in script
    assert "runtime dependency installation is disabled" in script
    assert "INTELLECT_WEBUI_ALLOW_RUNTIME_INSTALL" in script
    assert "error_exit \"Incomplete virtualenv" in script
    assert "umask 077" in script
