"""RAG knowledge-base composer selector — shell + persistence coverage."""
import json
import pathlib
import urllib.error
import urllib.request

import pytest

from tests._pytest_port import BASE


REPO = pathlib.Path(__file__).resolve().parent.parent


def _post(path, body=None, cookie=None):
    data = json.dumps(body or {}).encode()
    headers = {"Content-Type": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read()), resp.status
    except urllib.error.HTTPError as exc:  # noqa: F821
        return json.loads(exc.read()), exc.code


def _get(path, cookie=None):
    headers = {"Cookie": cookie} if cookie else {}
    req = urllib.request.Request(BASE + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read()), resp.status
    except urllib.error.HTTPError as exc:  # noqa: F821
        return json.loads(exc.read()), exc.code


@pytest.fixture(scope="module")
def member_cookie():
    """PR-5 review follow-up: authenticated member session for stateful calls.

    The test server runs with members auth enabled (members.enabled + PG
    storage), so /api/session* endpoints 401 without a member session.
    Bootstrap the default member (alice / test-pass-123) exactly like
    test_session_member_scope does, then exchange it for a session cookie.
    Skips (instead of failing) when the members bootstrap isn't available.
    """
    try:
        from fixtures_members_scope import (
            _bootstrap_members,
            ensure_member_in_default,
        )
    except ImportError:
        pytest.skip("fixtures_members_scope unavailable")
    try:
        ensure_member_in_default("alice")
    except Exception:
        try:
            from tests.conftest import TEST_STATE_DIR
            _bootstrap_members(TEST_STATE_DIR)
            ensure_member_in_default("alice")
        except Exception as exc:
            pytest.skip(f"members bootstrap unavailable: {exc}")
    data = json.dumps({"member_id": "alice"}).encode()
    req = urllib.request.Request(
        BASE + "/api/members/session",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            set_cookie = resp.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as exc:
        pytest.skip(f"member session login failed: HTTP {exc.code}")
    pair = set_cookie.split(";", 1)[0].strip()
    if not pair:
        pytest.skip("member session cookie missing")
    return pair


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
    # PR-5(D1):恒发 rag 对象(webui RAG 恒开),scope 随会话显式传递。
    assert '"knowledge_base_ids": list(knowledge_base_ids or [])' in streaming
    assert 'create_params["rag"]' in streaming
    assert 'create_params["rag"]["scope"] = rag_scope' in streaming
    assert "_composerRagPersistSeq" in panels
    assert "_composerRagPersistChain" in panels
    assert ".composer-rag-chip" in css
    assert ".composer-rag-dropdown" in css
    assert "composer_rag_kb" in i18n
    assert "rag_kb_manage" in i18n
    assert "rag_kb_all" in i18n


def test_session_update_persists_knowledge_base_ids(cleanup_test_sessions, member_cookie):
    data, _ = _post("/api/session/new", {}, cookie=member_cookie)
    sid = data["session"]["session_id"]
    cleanup_test_sessions.append(sid)

    result, status = _post("/api/session/update", {
        "session_id": sid,
        "knowledge_base_ids": ["kb-one", "kb-two"],
    }, cookie=member_cookie)
    assert status == 200, result
    assert result["session"]["knowledge_base_ids"] == ["kb-one", "kb-two"]

    loaded, status = _get(f"/api/session?session_id={sid}", cookie=member_cookie)
    assert status == 200
    assert loaded["session"]["knowledge_base_ids"] == ["kb-one", "kb-two"]

    result, status = _post("/api/session/update", {
        "session_id": sid,
        "knowledge_base_ids": [],
    }, cookie=member_cookie)
    assert status == 200
    assert result["session"]["knowledge_base_ids"] == []


def test_session_update_rejects_non_string_kb_ids(cleanup_test_sessions, member_cookie):
    data, _ = _post("/api/session/new", {}, cookie=member_cookie)
    sid = data["session"]["session_id"]
    cleanup_test_sessions.append(sid)

    result, status = _post("/api/session/update", {
        "session_id": sid,
        "knowledge_base_ids": [123],
    }, cookie=member_cookie)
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
    # PR-5(D2):_rag_chat_context_items 返回 (items, hit_kb_ids) 二元组。
    monkeypatch.setattr(
        routes, "_rag_chat_context_items", lambda *a, **k: (["rag chunk"], ["kb-1"])
    )

    def mem_down(*a, **k):
        raise RuntimeError("mem service down")

    monkeypatch.setattr(routes, "_mem_chat_context_items", mem_down)

    context, rag_count, mem_count, rag_kb_ids = routes._aggregate_chat_context_with_stats(
        None,
        "hello",
        [],
        identity_headers={},
    )
    assert "rag chunk" in context
    assert rag_count == 1
    assert mem_count == 0
    assert rag_kb_ids == ["kb-1"]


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


def test_rag_scope_persistence_wiring():
    """PR-5(D1):rag_scope 在 chat/start、session/update、models 三处接线。"""
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    models = (REPO / "api" / "models.py").read_text(encoding="utf-8")

    # chat/start:解析 body.rag_scope,校验枚举并持久化
    assert 'requested_rag_scope = body.get("rag_scope")' in routes
    assert '"rag_scope must be one of auto|tenant|team|project"' in routes
    # session/update:同名校验 + 持久化(出现两次 = 两个入口)
    assert routes.count('"rag_scope must be one of auto|tenant|team|project"') == 2
    assert 's.rag_scope = rag_scope' in routes
    # models:字段解析 + 持久化字段列表
    assert "raw_rag_scope = kwargs.get('rag_scope')" in models
    assert "'enabled_toolsets', 'composer_draft', 'knowledge_base_ids', 'rag_scope'," in models


def test_retrieval_done_event_carries_hit_kb_ids():
    """PR-5(D2):retrieval done 事件带命中的 dataset_id 列表。"""
    streaming = (REPO / "api" / "streaming.py").read_text(encoding="utf-8")
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")

    assert '"kb_ids": list(rag_kb_ids or [])' in streaming
    assert "rag_kb_ids = sorted" in routes or "sorted(set(rag_kb_ids" in routes
    assert "dataset_aggs" in routes
    # 缓存 key 纳入 scope(F7)
    assert "def _retrieval_cache_key(session_id, workspace, kb_ids, scope" in streaming
