"""Regression tests for the five code-review findings on Hermes batch A.

C1: profile scope + memory_status must cover active remote/rust/llm-service
    backend paths (not only the retired Python path).
C2: archive validation accepts tar root "./" entries and "a:b.txt" filenames.
C3: terminal cwd / session identity use ContextVars instead of global env.
C4: read_text_file_abs fails closed when the fd realpath cannot be resolved.
C5: skill-tool prewarm happens before the profile-scope snapshot.
"""

from __future__ import annotations

import asyncio
import io
import os
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest


# ---------------------------------------------------------------------------
# C1 / C5: active backend scope, memory_status, prewarm ordering
# ---------------------------------------------------------------------------


def test_early_backend_scope_prewarms_before_snapshot_and_emits_memory_status(
    monkeypatch, tmp_path,
):
    from api import streaming

    events: list[str] = []
    workspace = str(tmp_path / "ws")
    session = SimpleNamespace(
        session_id="sid-1",
        workspace=workspace,
        profile=None,
        memory_status=None,
        save=lambda: events.append("session_save"),
    )

    monkeypatch.setattr(streaming, "get_session", lambda sid: session)
    monkeypatch.setattr(
        streaming,
        "_resolve_stream_scope_profile",
        lambda sid: (tmp_path, str(tmp_path), {"CUSTOM_PROFILE_KEY": "v", "TERMINAL_CWD": "/bad"}),
    )
    monkeypatch.setattr(
        streaming, "_prewarm_skill_tool_modules",
        lambda: events.append("prewarm"),
    )
    monkeypatch.setattr(
        streaming, "begin_profile_run_scope",
        lambda home: events.append("begin_profile") or {"home": str(home)},
    )
    monkeypatch.setattr(
        streaming, "end_profile_run_scope",
        lambda state: events.append("end_profile"),
    )
    monkeypatch.setattr(
        streaming, "_set_thread_env",
        lambda **kw: events.append("set_thread_env"),
    )
    monkeypatch.setattr(
        streaming, "_clear_thread_env",
        lambda: events.append("clear_thread_env"),
    )
    monkeypatch.setattr(
        streaming, "begin_stream_session_context",
        lambda sid, ws: events.append("begin_session") or {"sid": sid},
    )
    monkeypatch.setattr(
        streaming, "end_stream_session_context",
        lambda state: events.append("end_session"),
    )
    emitted: list[dict] = []
    monkeypatch.setattr(
        streaming, "_write_to_queue",
        lambda q, event: emitted.append(event),
    )

    streaming._run_early_backend_with_scope(
        "sid-1", workspace, "remote", object(),
        lambda: events.append("backend_ran"),
    )

    assert events[0] == "prewarm"
    assert events.index("prewarm") < events.index("begin_profile")
    assert "backend_ran" in events
    assert "end_profile" in events
    assert "end_session" in events
    assert events.index("end_session") < events.index("end_profile")
    assert events[-1] == "clear_thread_env"

    assert any(e["type"] == "memory_status" for e in emitted)
    mem_event = next(e for e in emitted if e["type"] == "memory_status")
    assert mem_event["enabled"] is False
    assert mem_event["reason"] == "backend_external"
    assert session.memory_status == {
        "enabled": False,
        "reason": "backend_external",
    }
    assert "session_save" in events


def test_llm_service_backend_memory_status_reason(monkeypatch, tmp_path):
    from api import streaming

    session = SimpleNamespace(
        workspace=str(tmp_path), profile=None, memory_status=None, save=lambda: None,
    )
    monkeypatch.setattr(streaming, "get_session", lambda sid: session)
    monkeypatch.setattr(
        streaming, "_resolve_stream_scope_profile",
        lambda sid: (tmp_path, str(tmp_path), {}),
    )
    monkeypatch.setattr(streaming, "_prewarm_skill_tool_modules", lambda: None)
    monkeypatch.setattr(
        streaming, "begin_profile_run_scope", lambda home: {"home": str(home)},
    )
    monkeypatch.setattr(
        streaming, "begin_stream_session_context", lambda sid, ws: {},
    )
    monkeypatch.setattr(
        streaming, "end_stream_session_context", lambda state: None,
    )
    emitted: list[dict] = []
    monkeypatch.setattr(
        streaming, "_write_to_queue", lambda q, event: emitted.append(event),
    )

    streaming._run_early_backend_with_scope(
        "sid-2", str(tmp_path), "llm-service", object(), lambda: None,
    )
    mem_event = next(e for e in emitted if e["type"] == "memory_status")
    assert mem_event["reason"] == "backend_passthrough"


def test_python_path_prewarms_before_profile_snapshot_in_source():
    src = Path("api/streaming.py").read_text(encoding="utf-8")
    python_path_start = src.index("# ── Python AIAgent path (default)")
    scope_idx = src.index("_prewarm_skill_tool_modules()", python_path_start)
    begin_idx = src.index("begin_profile_run_scope(_profile_home_path)", python_path_start)
    assert scope_idx < begin_idx


# ---------------------------------------------------------------------------
# C2: archive validation compatibility
# ---------------------------------------------------------------------------


def test_tar_root_directory_entry_is_accepted(tmp_path):
    from api.upload import extract_archive

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        root = tarfile.TarInfo("./")
        root.type = tarfile.DIRTYPE
        root.mode = 0o755
        tf.addfile(root)
        data = b"hello"
        info = tarfile.TarInfo("./hello.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))

    result = extract_archive(buf.getvalue(), "bundle.tar.gz", tmp_path)
    assert result["extracted"] == 1
    assert (Path(result["dest"]) / "hello.txt").read_text() == "hello"


def test_zip_root_directory_and_colon_filename_accepted(tmp_path):
    from api.upload import extract_archive

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        root = zipfile.ZipInfo("./")
        root.external_attr = 0o40755 << 16
        zf.writestr(root, b"")
        zf.writestr("a:b.txt", b"colon")

    result = extract_archive(buf.getvalue(), "bundle.zip", tmp_path)
    assert result["extracted"] == 1
    assert (tmp_path / "bundle" / "a:b.txt").read_bytes() == b"colon"


def test_archive_still_rejects_absolute_and_drive_paths():
    from api.upload import _validate_archive_member_name

    for bad in ("/etc/passwd", "C:/Windows/win.ini", "C:\\Windows\\win.ini", "../x"):
        with pytest.raises(ValueError):
            _validate_archive_member_name(bad)

    norm, is_dir = _validate_archive_member_name("a:b.txt")
    assert norm == "a:b.txt" and is_dir is False
    assert _validate_archive_member_name("./") == ("", True)


# ---------------------------------------------------------------------------
# C3: ContextVar-based session/terminal environment
# ---------------------------------------------------------------------------


def test_stream_session_context_uses_contextvars_not_global_env(monkeypatch):
    pytest.importorskip("intellect_toolkit.session_context")
    from intellect_toolkit.session_context import get_session_env
    from api.profile_scope import (
        begin_stream_session_context,
        end_stream_session_context,
    )

    for key in (
        "TERMINAL_CWD",
        "intellect_SESSION_ID",
        "INTELLECT_SESSION_KEY",
        "intellect_SESSION_PLATFORM",
    ):
        monkeypatch.delenv(key, raising=False)

    state = begin_stream_session_context("sid-ctx", "/tmp/ws-ctx")
    try:
        assert get_session_env("TERMINAL_CWD", "") == "/tmp/ws-ctx"
        assert get_session_env("intellect_SESSION_ID", "") == "sid-ctx"
        assert get_session_env("INTELLECT_SESSION_KEY", "") == "sid-ctx"
        assert get_session_env("intellect_SESSION_PLATFORM", "") == "webui"
        assert "TERMINAL_CWD" not in os.environ
        assert "INTELLECT_SESSION_KEY" not in os.environ
        assert "INTELLECT_SESSION_ID" not in os.environ
    finally:
        end_stream_session_context(state)

    assert get_session_env("TERMINAL_CWD", "") == ""
    assert get_session_env("intellect_SESSION_ID", "") == ""


def test_streaming_source_has_no_global_session_or_cwd_env_writes():
    src = Path("api/streaming.py").read_text(encoding="utf-8")
    assert "os.environ['TERMINAL_CWD'] =" not in src
    assert "os.environ['INTELLECT_SESSION_KEY'] =" not in src
    assert "os.environ['INTELLECT_SESSION_ID'] =" not in src
    assert "os.environ['INTELLECT_SESSION_PLATFORM'] =" not in src


def test_toolkit_get_session_env_reads_contextvar(monkeypatch):
    pytest.importorskip("intellect_toolkit.session_context")
    from intellect_toolkit.intellect_constants import get_session_env
    from intellect_toolkit.session_context import set_terminal_cwd, reset_terminal_cwd

    monkeypatch.delenv("TERMINAL_CWD", raising=False)
    token = set_terminal_cwd("/tmp/context-ws")
    try:
        assert get_session_env("TERMINAL_CWD", "") == "/tmp/context-ws"
    finally:
        reset_terminal_cwd(token)


# ---------------------------------------------------------------------------
# C4: safe file read fails closed when fd realpath cannot be resolved
# ---------------------------------------------------------------------------


def test_read_text_file_abs_fails_closed_when_fd_realpath_missing(monkeypatch, tmp_path):
    from api import safe_file_read

    root = tmp_path / "root"
    root.mkdir()
    target = root / "note.txt"
    target.write_text("secret", encoding="utf-8")

    monkeypatch.setattr(safe_file_read, "_fd_real_path", lambda fd: None)
    with pytest.raises(ValueError, match="Unable to verify file path"):
        safe_file_read.read_text_file_abs(target, max_bytes=1024, anchor_dir=root)
