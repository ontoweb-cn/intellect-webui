"""OPS-1 regression tests: admission fence and bounded graceful shutdown."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _reset_gate():
    from api import shutdown_gate

    shutdown_gate.reset_draining_for_tests()
    yield
    shutdown_gate.reset_draining_for_tests()


@pytest.fixture()
def _clean_registries():
    from api import config as cfg

    with cfg.STREAMS_LOCK:
        saved_streams = dict(cfg.STREAMS)
        cfg.STREAMS.clear()
    with cfg.ACTIVE_RUNS_LOCK:
        saved_runs = dict(cfg.ACTIVE_RUNS)
        cfg.ACTIVE_RUNS.clear()
    yield cfg
    with cfg.STREAMS_LOCK:
        cfg.STREAMS.clear()
        cfg.STREAMS.update(saved_streams)
    with cfg.ACTIVE_RUNS_LOCK:
        cfg.ACTIVE_RUNS.clear()
        cfg.ACTIVE_RUNS.update(saved_runs)


def test_admission_fence_opens_on_drain():
    from api import shutdown_gate

    assert shutdown_gate.admission_rejection() is None
    shutdown_gate.begin_draining("test")
    assert shutdown_gate.is_draining() is True
    rejection = shutdown_gate.admission_rejection()
    assert rejection["code"] == "shutting_down"
    assert "shutting down" in rejection["error"].lower()


def test_drain_timeout_env_parse_and_clamp(monkeypatch):
    from api import shutdown_gate

    monkeypatch.delenv("INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS", raising=False)
    assert shutdown_gate.get_drain_timeout_seconds() == 90.0
    monkeypatch.setenv("INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS", "99999")
    assert shutdown_gate.get_drain_timeout_seconds() == 3600.0
    monkeypatch.setenv("INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS", "-5")
    assert shutdown_gate.get_drain_timeout_seconds() == 0.0
    monkeypatch.setenv("INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS", "abc")
    assert shutdown_gate.get_drain_timeout_seconds() == 90.0


def test_drain_waits_for_active_run_to_finish(_clean_registries):
    from api import shutdown_gate

    cfg = _clean_registries
    cfg.register_active_run("st-1")
    cfg.STREAMS["st-1"] = object()

    def _finish():
        time.sleep(0.25)
        cfg.unregister_active_run("st-1")
        with cfg.STREAMS_LOCK:
            cfg.STREAMS.pop("st-1", None)

    t = threading.Thread(target=_finish)
    t.start()
    report = shutdown_gate.drain_active_runs(timeout=2.0, poll_interval=0.05)
    t.join(timeout=2)
    assert report["timed_out"] is False
    assert report["remaining_stream_ids"] == []
    assert report["interrupted_sessions"] == []
    assert report["waited_seconds"] >= 0.15


def test_drain_timeout_persists_interrupted_session(_clean_registries, monkeypatch):
    from api import config as cfg
    from api import shutdown_gate
    from api import models as models_mod

    cfg.register_active_run("st-timeout")
    cfg.STREAMS["st-timeout"] = object()

    fake_session = SimpleNamespace(
        session_id="sid-timeout",
        profile="default",
        active_stream_id="st-timeout",
        pending_user_message="hello",
        pending_started_at=time.time(),
        messages=[],
        save=lambda *a, **k: None,
    )
    calls = []
    monkeypatch.setattr(
        models_mod, "all_sessions", lambda: [{"session_id": "sid-timeout", "active_stream_id": "st-timeout"}]
    )
    monkeypatch.setattr(models_mod, "get_session", lambda sid: fake_session)

    def fake_repair(session, core_path, *, stream_id_for_recheck=None, require_stream_dead=True, touch_updated_at=True):
        calls.append((session.session_id, stream_id_for_recheck, require_stream_dead))
        return True

    monkeypatch.setattr(models_mod, "_apply_core_sync_or_error_marker", fake_repair)

    report = shutdown_gate.drain_active_runs(timeout=0.05, poll_interval=0.01)
    assert report["timed_out"] is True
    assert report["remaining_stream_ids"] == ["st-timeout"]
    assert report["interrupted_sessions"] == ["sid-timeout"]
    assert calls == [("sid-timeout", "st-timeout", False)]


def test_signal_handlers_are_idempotent_and_close_admission(monkeypatch):
    from api import shutdown_gate

    captured = {}

    def fake_signal(signum, handler):
        captured[signum] = handler

    monkeypatch.setattr(shutdown_gate.signal, "signal", fake_signal)
    fired = []
    shutdown_gate.reset_draining_for_tests()
    assert shutdown_gate.install_signal_handlers(lambda: fired.append("x")) is True
    assert shutdown_gate.install_signal_handlers(lambda: fired.append("y")) is False

    import signal as _signal

    handler = captured[_signal.SIGTERM]
    handler(_signal.SIGTERM, None)
    deadline = time.monotonic() + 1.0
    while not fired and time.monotonic() < deadline:
        time.sleep(0.01)
    handler(_signal.SIGINT, None)
    time.sleep(0.05)
    assert shutdown_gate.is_draining() is True
    assert len(fired) == 1, "repeated signals must not re-run the shutdown callback"


def test_force_update_requires_drain_opt_in_for_active_streams(monkeypatch, tmp_path):
    from api import updates

    monkeypatch.setattr(updates, "_active_stream_count", lambda: 2)
    result = updates.apply_force_update("webui")
    assert result["ok"] is False
    assert result["restart_blocked"] is True

    drain_calls = []
    from api import shutdown_gate

    monkeypatch.setattr(shutdown_gate, "begin_draining", lambda reason="": drain_calls.append(reason))
    monkeypatch.setattr(
        shutdown_gate,
        "drain_active_runs",
        lambda: {
            "timed_out": True,
            "drain_timeout_seconds": 90.0,
            "waited_seconds": 0.0,
            "remaining_stream_ids": ["st-1"],
            "interrupted_sessions": ["sid-1"],
        },
    )

    git_calls = []

    def fake_git(args, cwd, timeout=10):
        git_calls.append(list(args))
        return ("", True)

    monkeypatch.setattr(updates, "_run_git", fake_git)
    monkeypatch.setattr(updates, "_select_apply_compare_ref", lambda path: "origin/simon")
    monkeypatch.setattr(updates, "_schedule_restart", lambda: None)
    monkeypatch.setattr(updates, "REPO_ROOT", tmp_path)
    (tmp_path / ".git").mkdir()

    result = updates.apply_force_update("webui", drain=True)
    assert result["ok"] is True
    assert result["drain_report"]["interrupted_sessions"] == ["sid-1"]
    assert any("force update" in r for r in drain_calls)
    assert any("checkout" in c for c in git_calls)


def test_routes_and_server_wire_shutdown_fence():
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    server = (REPO / "server.py").read_text(encoding="utf-8")
    gate = (REPO / "api" / "shutdown_gate.py").read_text(encoding="utf-8")

    assert "_SHUTDOWN_GATED_POST_PATHS" in routes
    assert '"/api/chat/start"' in routes
    assert '"/api/background"' in routes
    assert '"/api/crons/run"' in routes
    assert "admission_rejection()" in routes
    assert "apply_force_update(target, drain=_drain)" in routes
    assert "install_signal_handlers" in server
    assert "drain_active_runs()" in server
    assert "signal.SIGTERM" in gate and "signal.SIGINT" in gate
    assert "INTELLECT_WEBUI_SHUTDOWN_DRAIN_SECONDS" in gate
