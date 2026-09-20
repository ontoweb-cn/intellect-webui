"""RAG knowledge-base composer selector — shell + persistence coverage."""
import json
import pathlib
import urllib.error
import urllib.request

import pytest

from tests._pytest_port import BASE


REPO = pathlib.Path(__file__).resolve().parent.parent


def _post(path, body=None):
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read()), resp.status
    except urllib.error.HTTPError as exc:  # noqa: F821
        return json.loads(exc.read()), exc.code


def _get(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as resp:
        return json.loads(resp.read()), resp.status


def test_composer_rag_selector_html_and_js_wired():
    html = (REPO / "static" / "index.html").read_text(encoding="utf-8")
    panels = (REPO / "static" / "panels.js").read_text(encoding="utf-8")
    messages = (REPO / "static" / "messages.js").read_text(encoding="utf-8")
    sessions = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
    css = (REPO / "static" / "style.css").read_text(encoding="utf-8")
    i18n = (REPO / "static" / "i18n.js").read_text(encoding="utf-8")
    ui = (REPO / "static" / "ui.js").read_text(encoding="utf-8")
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    streaming = (REPO / "api" / "streaming.py").read_text(encoding="utf-8")

    assert 'id="composerRagChip"' in html
    assert 'id="composerRagDropdown"' in html
    assert 'id="composerMobileRagAction"' in html
    assert "toggleComposerRagDropdown" in html

    assert "function toggleComposerRagDropdown" in panels
    assert "function renderComposerRagDropdownInto" in panels
    assert "function persistComposerRagSelection" in panels
    assert "function syncRagKbDisplays" in panels
    assert "_composerRagDirty" in panels
    assert "function _composerRagMarkDirty" in panels
    assert "switchKbSidebarTab('rag')" in panels
    assert "const openNow" in panels
    assert "composerRagChip" in ui

    assert "knowledge_base_ids" in messages
    assert "_composerRagSelected" in messages
    assert "_composerRagDirty" in messages
    assert "source.addEventListener('retrieval'" in messages
    assert "'retrieval'" in messages
    assert "pendingKbIds" in sessions
    assert "ThreadPoolExecutor" in routes
    assert "deadline" in routes
    assert "def _prepare_chat_context_async" in streaming
    assert '"retrieval"' in streaming
    assert '_resolve_rag_service_credentials' in streaming
    assert '"service_url"' in streaming
    assert '"rag" not in _toolsets' in streaming
    assert '"llm-service"' in streaming
    assert "knowledge_base_ids or []" not in streaming
    assert "_composerRagPersistSeq" in panels
    assert "_composerRagPersistChain" in panels
    assert ".composer-rag-chip" in css
    assert ".composer-rag-dropdown" in css
    assert "composer_rag_kb" in i18n
    assert "rag_kb_manage" in i18n
    assert "rag_kb_all" in i18n


def test_session_update_persists_knowledge_base_ids(cleanup_test_sessions):
    data, _ = _post("/api/session/new", {})
    sid = data["session"]["session_id"]
    cleanup_test_sessions.append(sid)

    result, status = _post("/api/session/update", {
        "session_id": sid,
        "knowledge_base_ids": ["kb-one", "kb-two"],
    })
    assert status == 200, result
    assert result["session"]["knowledge_base_ids"] == ["kb-one", "kb-two"]

    loaded, status = _get(f"/api/session?session_id={sid}")
    assert status == 200
    assert loaded["session"]["knowledge_base_ids"] == ["kb-one", "kb-two"]

    result, status = _post("/api/session/update", {
        "session_id": sid,
        "knowledge_base_ids": [],
    })
    assert status == 200
    assert result["session"]["knowledge_base_ids"] == []


def test_session_update_rejects_non_string_kb_ids(cleanup_test_sessions):
    data, _ = _post("/api/session/new", {})
    sid = data["session"]["session_id"]
    cleanup_test_sessions.append(sid)

    result, status = _post("/api/session/update", {
        "session_id": sid,
        "knowledge_base_ids": [123],
    })
    assert status == 400
    assert "knowledge_base_ids" in result.get("error", "")


def test_streaming_prefetch_is_non_blocking_and_all_kbs_default():
    streaming = (REPO / "api" / "streaming.py").read_text(encoding="utf-8")

    # The "No restriction (all knowledge bases)" option is an empty selection;
    # it must still trigger retrieval (scope=auto) instead of silently no-oping.
    assert "knowledge_base_ids is not None" in streaming
    assert "not extra_context" in streaming
    assert "knowledge_base_ids and not extra_context" not in streaming
    # Local-mode chats must not spawn prefetch / emit bogus retrieval status.
    assert "remote_agent_url()" in streaming
    # Retrieval must run on a daemon thread while the agent starts immediately.
    assert "_start_background_chat_context_prefetch" in streaming
    assert "threading.Thread" in streaming
    # M1 cache lets a later turn with the same selection start with context.
    assert "_RETRIEVAL_CONTEXT_CACHE" in streaming
    assert "_get_cached_chat_context" in streaming


def test_aggregate_partial_retrieval_keeps_successful_source(monkeypatch):
    import api.config
    from api import routes

    monkeypatch.setattr(api.config, "remote_agent_url", lambda: "http://gateway:9091")
    monkeypatch.setattr(routes, "_rag_chat_context_items", lambda *a, **k: ["rag chunk"])

    def mem_down(*a, **k):
        raise RuntimeError("mem service down")

    monkeypatch.setattr(routes, "_mem_chat_context_items", mem_down)

    context, rag_count, mem_count = routes._aggregate_chat_context_with_stats(
        None,
        "hello",
        [],
        identity_headers={},
    )
    assert "rag chunk" in context
    assert rag_count == 1
    assert mem_count == 0


def test_chat_gateway_post_without_handler_skips_identity_headers(monkeypatch):
    import api.config
    import api.remote_agent_client
    from api import routes

    captured = {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def raw_post(self, path, body, extra_headers=None):
            captured["extra_headers"] = extra_headers
            return {"ok": True}

        def close(self):
            pass

    monkeypatch.setattr(api.config, "remote_agent_url", lambda: "http://gateway:9091")
    monkeypatch.setattr(api.config, "remote_agent_token", lambda: None)
    monkeypatch.setattr(api.remote_agent_client, "RemoteAgentClient", FakeClient)

    data, status = routes._chat_gateway_post(None, "/v1/rag/retrieval", {})
    assert status is None
    assert captured.get("extra_headers") is None


def test_rag_chat_context_items_raises_on_gateway_error():
    from unittest.mock import patch

    import api.routes as routes

    with patch.object(
        routes,
        "_chat_gateway_post",
        return_value=({"error": "gateway down"}, 502),
    ):
        with pytest.raises(routes.ChatRetrievalError):
            routes._rag_chat_context_items(object(), "question", ["kb-one"])


def test_rag_chat_context_items_raises_on_nonzero_code():
    from unittest.mock import patch

    import api.routes as routes

    with patch.object(
        routes,
        "_chat_gateway_post",
        return_value=({"code": 500, "message": "upstream failure"}, None),
    ):
        with pytest.raises(routes.ChatRetrievalError):
            routes._rag_chat_context_items(object(), "question", ["kb-one"])


def test_aggregate_chat_context_raises_on_gateway_failure():
    from unittest.mock import patch

    import api.config as config_mod
    import api.routes as routes

    with patch.object(config_mod, "remote_agent_url", return_value="http://gateway"), \
         patch.object(
             routes,
             "_chat_gateway_post",
             return_value=({"error": "gateway down"}, 502),
         ):
        with pytest.raises(routes.ChatRetrievalError):
            routes._aggregate_chat_context_with_stats(
                object(),
                "question",
                ["kb-one"],
                identity_headers={},
            )
