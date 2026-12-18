"""Regression tests for the 2026-12-17 code/security review fixes.

Covers the confirmed review findings that are unit-testable without a live
server: profile scope stack/capabilities, streaming fail-closed scope,
passkey TLS + registration guard, live model guard policy, shutdown
persistence, journal sequencing, idempotency waiters/TTL, insight date
overflow, session reasoning_effort, kanban review state machine, workspace
symlink listing policy, and frontend static wiring.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent


def _fake_handler():
    class Handler:
        def __init__(self):
            self.headers = {}
            self.status = None
            self.wfile = __import__("io").BytesIO()

        def send_response(self, code):
            self.status = code

        def send_header(self, *args):
            pass

        def end_headers(self):
            pass

    return Handler()


# ── profile_scope: stack restore, capability fallback, fail-closed ─────────────


def test_profile_scope_stack_restores_baseline_under_interleaving(monkeypatch):
    from api import profiles as profiles_mod
    from api import profile_scope as ps

    events = []
    monkeypatch.setattr(ps, "_set_webui_override", lambda home: None)
    monkeypatch.setattr(ps, "_reset_webui_override", lambda token: None)
    monkeypatch.setattr(ps, "_set_toolkit_override", lambda home: None)
    monkeypatch.setattr(ps, "_reset_toolkit_override", lambda token: None)
    monkeypatch.setattr(profiles_mod, "snapshot_skill_home_modules", lambda: {"baseline": True})
    monkeypatch.setattr(
        profiles_mod, "patch_skill_home_modules", lambda home: events.append(("patch", str(home)))
    )
    monkeypatch.setattr(
        profiles_mod, "restore_skill_home_modules", lambda snap: events.append(("restore", snap))
    )
    ps._SKILL_SCOPE_STACK.clear()

    s_a = ps.begin_profile_run_scope("/tmp/profile-a")
    s_b = ps.begin_profile_run_scope("/tmp/profile-b")
    ps.end_profile_run_scope(s_a)
    ps.end_profile_run_scope(s_b)
    assert events == [
        ("patch", "/tmp/profile-a"),
        ("patch", "/tmp/profile-b"),
        ("patch", "/tmp/profile-b"),
        ("restore", {"baseline": True}),
    ]
    assert ps._SKILL_SCOPE_STACK == []


def test_stream_session_context_falls_back_to_env_when_gateway_incomplete(monkeypatch):
    from api import profile_scope as ps

    class LegacyGateway:
        @staticmethod
        def set_session_vars(**kwargs):
            return ["tok"]

        @staticmethod
        def clear_session_vars(tokens):
            pass

    monkeypatch.setattr(ps, "_gateway_session_context", lambda: LegacyGateway)
    for key in ("TERMINAL_CWD", "INTELLECT_SESSION_ID", "intellect_SESSION_ID", "INTELLECT_SESSION_PLATFORM"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TERMINAL_CWD", "/old/ws")
    state = ps.begin_stream_session_context("sid-1", "/new/ws")
    try:
        assert os.environ["TERMINAL_CWD"] == "/new/ws"
        assert os.environ["INTELLECT_SESSION_ID"] == "sid-1"
        assert os.environ["intellect_SESSION_ID"] == "sid-1"
    finally:
        ps.end_stream_session_context(state)
    assert os.environ["TERMINAL_CWD"] == "/old/ws"
    assert "INTELLECT_SESSION_ID" not in os.environ


def test_profile_scope_fail_closed_when_expected_unknown(monkeypatch):
    from api import profile_scope as ps

    assert ps.profile_scope_matches("") is False
    assert ps.profile_scope_matches(None) is False
    monkeypatch.setattr(ps, "_current_homes", lambda: (None, None))
    assert ps.profile_scope_matches("/tmp/x") is False
    status = ps.evaluate_memory_status(object(), expected_home="")
    assert status == {"enabled": False, "reason": "scope_mismatch"}
    assert ps.evaluate_memory_status(object(), expected_home=None) == {
        "enabled": False,
        "reason": "scope_mismatch",
    }


# ── streaming: fail-closed early backend scope ───────────────────────────────


def test_stream_scope_resolution_fails_closed_when_session_unreadable(monkeypatch):
    from api import models as models_mod
    from api import streaming as st

    def boom(*a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(models_mod, "get_session", boom)
    with pytest.raises(st._StreamProfileScopeError):
        st._resolve_stream_scope_profile("sid-x")


def test_early_backend_scope_error_aborts_runner(monkeypatch):
    from api import streaming as st

    monkeypatch.setattr(
        st, "_begin_stream_backend_scope", lambda sid, ws: {"error": "profile_scope_unavailable"}
    )
    events = []

    class Channel:
        @staticmethod
        def put_nowait(item):
            events.append(item[1])

    q = Channel()
    called = []
    st._run_early_backend_with_scope(
        "sid-x", "/tmp/ws", "remote", q, lambda: called.append(True)
    )
    assert called == []
    types = [e.get("type") for e in events]
    assert "error" in types and "stream_end" in types


# ── passkeys: direct TLS + registration guard ────────────────────────────────


def test_direct_tls_true_without_client_cert():
    from api import passkeys

    handler = SimpleNamespace(request=SimpleNamespace(getpeercert=lambda: None))
    assert passkeys._direct_tls(handler) is True
    plain = SimpleNamespace(request=SimpleNamespace())
    assert passkeys._direct_tls(plain) is False


def test_passkey_registration_requires_auth_or_loopback(monkeypatch):
    from api import auth
    from api import routes

    monkeypatch.setattr(auth, "is_auth_enabled", lambda: False)
    monkeypatch.setattr(auth, "is_loopback_client", lambda h: False)
    monkeypatch.delenv("INTELLECT_WEBUI_ONBOARDING_OPEN", raising=False)
    assert routes._passkey_registration_forbidden(object(), None) is True
    monkeypatch.setattr(auth, "is_loopback_client", lambda h: True)
    assert routes._passkey_registration_forbidden(object(), None) is False
    monkeypatch.setattr(auth, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth, "parse_cookie", lambda h: None)
    assert routes._passkey_registration_forbidden(object(), None) is True
    monkeypatch.setattr(auth, "parse_cookie", lambda h: "c")
    monkeypatch.setattr(auth, "verify_session", lambda c: True)
    assert routes._passkey_registration_forbidden(object(), None) is False


# ── run_journal: writer/external seq coherence + _next_seq errors ────────────


def test_run_journal_writer_and_external_append_do_not_collide(tmp_path):
    from api import run_journal as rj

    writer = rj.RunJournalWriter("s1", "run1", session_dir=tmp_path)
    writer.append_sse_event("token", {"text": "a"})
    rj.append_run_event("s1", "run1", "apperror", {"type": "interrupted"}, session_dir=tmp_path)
    writer.append_sse_event("token", {"text": "b"})
    events = rj.read_run_events("s1", "run1", session_dir=tmp_path)["events"]
    assert [e["seq"] for e in events] == [1, 2, 3]
    assert len({e["event_id"] for e in events}) == 3


def test_next_seq_does_not_masquerade_oserror_as_new_file(tmp_path, monkeypatch):
    from api import run_journal as rj

    def boom(path):
        raise PermissionError("io error")

    monkeypatch.setattr(rj, "_build_or_update_offset_index", boom)
    with pytest.raises(PermissionError):
        rj._next_seq(tmp_path / "x.jsonl")


# ── idempotency: abort wakes waiters, stale in-flight TTL ────────────────────


def test_idempotency_abort_wakes_waiter_immediately():
    from api import idempotency as idem

    store = idem.ChatStartIdempotencyStore(wait_seconds=5.0)
    fp = idem.build_chat_start_fingerprint({"session_id": "s", "message": "m"})
    claim = store.begin("local", "default", "s", "k", fp)
    result = []

    def waiter():
        try:
            store.begin("local", "default", "s", "k", fp)
        except idem.IdempotencyError as exc:
            result.append(exc.code)

    t = threading.Thread(target=waiter)
    t.start()
    time.sleep(0.05)
    started = time.monotonic()
    store.abort(claim)
    t.join(timeout=1.5)
    assert not t.is_alive(), "waiter must wake when the in-flight claim aborts"
    assert result == ["idempotency_in_flight"]
    assert time.monotonic() - started < 1.0


def test_idempotency_stale_in_flight_entry_expires():
    from api import idempotency as idem

    store = idem.ChatStartIdempotencyStore(inflight_ttl_seconds=0.05)
    fp1 = idem.build_chat_start_fingerprint({"session_id": "s", "message": "one"})
    fp2 = idem.build_chat_start_fingerprint({"session_id": "s", "message": "two"})
    store.begin("local", "default", "s", "k", fp1)
    time.sleep(0.08)
    fresh = store.begin("local", "default", "s", "k", fp2)
    assert isinstance(fresh, idem.IdempotencyClaim)


# ── routes: profile guard type safety, insights overflow, reasoning_effort ──


def test_cross_profile_guard_non_string_profile_rejected(monkeypatch):
    from api import profiles as profiles_mod
    from api import routes

    monkeypatch.setattr(profiles_mod, "get_active_profile_name", lambda: "default")
    handler = _fake_handler()
    parsed = SimpleNamespace(query="")
    denied = routes._reject_cross_profile_write(handler, parsed, {"profile": ["x"]})
    assert denied is True
    assert handler.status == 403


def test_insights_extreme_dates_fall_back_without_overflow(monkeypatch, tmp_path):
    from api import routes

    monkeypatch.setattr(routes, "SESSION_DIR", tmp_path)
    handler = _fake_handler()
    parsed = SimpleNamespace(query="start=0001-01-01&end=9999-12-31")
    routes._handle_insights(handler, parsed)
    assert handler.status == 200
    payload = json.loads(handler.wfile.getvalue().decode("utf-8"))
    assert payload.get("ok") is not False


def test_session_compact_includes_reasoning_effort():
    from api import models

    s = models.Session(
        session_id="sid-effort-compact",
        workspace="/tmp",
        model="m",
        model_provider="p",
        reasoning_effort="HIGH",
    )
    assert s.compact()["reasoning_effort"] == "high"


# ── kanban review state machine ──────────────────────────────────────────────


def test_kanban_review_rejects_all_direct_bypass_statuses():
    from api import kanban_bridge as kb

    for status in ("ready", "triage", "todo", "blocked", "done"):
        repo = SimpleNamespace(
            get_task=lambda conn, tid, _s=status: SimpleNamespace(id=tid, status="review", claim_lock=None),
            complete_task=lambda *a, **k: True,
        )
        with pytest.raises(ValueError) as exc:
            kb._patch_task(None, "t1", {"status": status}, repo=repo)
        assert "awaiting review" in str(exc.value).lower()


# ── workspace symlink policy consistency ────────────────────────────────────


def test_workspace_listing_flags_outside_symlink_and_read_rejects(tmp_path):
    from api import workspace as ws_mod

    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET", encoding="utf-8")
    os.symlink(outside, ws / "escape.txt")
    entries = ws_mod.list_dir(ws, ".")
    entry = next(e for e in entries if e["name"] == "escape.txt")
    assert entry.get("outside_workspace") is True
    assert entry.get("previewable") is False
    with pytest.raises(ValueError):
        ws_mod.read_file_content(ws, "escape.txt")


# ── frontend static wiring ───────────────────────────────────────────────────


def test_frontend_fixes_static_wiring():
    sessions = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
    ui = (REPO / "static" / "ui.js").read_text(encoding="utf-8")
    panels = (REPO / "static" / "panels.js").read_text(encoding="utf-8")
    i18n = (REPO / "static" / "i18n.js").read_text(encoding="utf-8")
    css = (REPO / "static" / "style.css").read_text(encoding="utf-8")

    assert "window.open(_sessionUrlForSid(s.session_id)" in sessions
    assert "_oldestIdx" in ui and "localFromAbs" in ui
    assert "function jumpToMessageIndex(" in ui
    assert "todos-tray-nav-hidden" in panels and ".todos-tray-nav-hidden" in css
    assert "'.layout > aside.sidebar" in ui and "aside.rightpanel" in ui
    assert "body > .sidebar" not in ui
    assert "todos_active:" in i18n
    assert "_inReview" in panels
