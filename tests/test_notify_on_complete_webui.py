from pathlib import Path


def test_webui_drains_only_matching_background_completion_events():
    src = Path("api/streaming.py").read_text(encoding="utf-8")

    assert "def _drain_webui_process_notifications(session_id: str)" in src
    assert "from tools.process_registry import process_registry" in src
    assert "proc = process_registry.get(evt_sid)" in src
    assert "getattr(proc, 'session_key', None) != session_id" in src
    assert "skipped_events.append(evt)" in src
    assert "completion_queue.put(evt)" in src


def test_webui_injects_process_notifications_without_persisting_them_as_user_text():
    src = Path("api/streaming.py").read_text(encoding="utf-8")

    assert "_process_notifications = _drain_webui_process_notifications(session_id)" in src
    assert "[*_process_notifications, msg_text]" in src
    assert "_build_native_multimodal_message(workspace_ctx, _agent_msg_text" in src
    assert "persist_user_message=msg_text" in src


def test_webui_binds_gateway_session_platform_via_contextvars():
    src = Path("api/streaming.py").read_text(encoding="utf-8")

    # Thread-local env still exposes platform for legacy WebUI readers.
    assert "'INTELLECT_SESSION_PLATFORM': 'webui'" in src
    # Per-run session identity is bound via ContextVars, not process-global env.
    assert "begin_stream_session_context" in src
    assert "end_stream_session_context" in src
    assert "os.environ['INTELLECT_SESSION_PLATFORM'] = 'webui'" not in src
    assert "os.environ['INTELLECT_SESSION_KEY'] = session_id" not in src
    assert "os.environ['INTELLECT_SESSION_ID'] = session_id" not in src
