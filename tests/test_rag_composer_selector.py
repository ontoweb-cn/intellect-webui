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
    assert '"rag" not in _params["toolsets"]' in streaming
    assert "Use the search_knowledge tool with kb_ids:" in streaming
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

    # The "No restriction (my accessible knowledge bases)" option is an empty
    # selection; it must still trigger retrieval (scope=auto) instead of
    # silently no-oping.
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
    # PR-5(D2):_rag_chat_context_items 返回 (items, hit_kb_ids) 二元组;
    # P3 扩展为三元组后仍须兼容旧二元组(本 monkeypatch 即旧形态)。
    monkeypatch.setattr(
        routes, "_rag_chat_context_items", lambda *a, **k: (["rag chunk"], ["kb-1"])
    )

    def mem_down(*a, **k):
        raise RuntimeError("mem service down")

    monkeypatch.setattr(routes, "_mem_chat_context_items", mem_down)

    context, rag_count, mem_count, rag_kb_ids, denied_kb_ids = routes._aggregate_chat_context_with_stats(
        None,
        "hello",
        [],
        identity_headers={},
    )
    assert "rag chunk" in context
    assert rag_count == 1
    assert mem_count == 0
    assert rag_kb_ids == ["kb-1"]
    assert denied_kb_ids == []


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


def test_rag_chat_context_items_returns_denied_ids():
    """P3:引擎 denied_dataset_ids 回显须透传,不再被 BFF 静默丢弃。"""
    from unittest.mock import patch

    import api.routes as routes

    payload = {
        "code": 0,
        "data": {
            "chunks": [{"content": "kept chunk", "dataset_name": "kb-ok"}],
            "dataset_aggs": {"kb-ok": 2},
            "denied_dataset_ids": ["kb-gone", "kb-gone"],
        },
    }
    with patch.object(routes, "_chat_gateway_post", return_value=(payload, None)):
        items, hit_kb_ids, denied_kb_ids = routes._rag_chat_context_items(
            object(), "question", ["kb-ok", "kb-gone"]
        )
    assert any("kept chunk" in it for it in items)
    assert hit_kb_ids == ["kb-ok"]
    # 服务端回显去重后的被剔除 id
    assert denied_kb_ids == ["kb-gone"]


def test_rag_chat_context_items_denied_absent_is_empty():
    """denied_dataset_ids 缺省(如 scope 路径)时返回空列表而非报错。"""
    from unittest.mock import patch

    import api.routes as routes

    payload = {"code": 0, "data": {"chunks": [], "dataset_aggs": {}}}
    with patch.object(routes, "_chat_gateway_post", return_value=(payload, None)):
        items, hit_kb_ids, denied_kb_ids = routes._rag_chat_context_items(
            object(), "question", []
        )
    assert items == []
    assert hit_kb_ids == []
    assert denied_kb_ids == []


def test_aggregate_passes_denied_through_even_without_context(monkeypatch):
    """P3:全部被剔除(context 为空)时 denied 也必须上抛——静默缩窄场景本身。"""
    import api.config
    from api import routes

    monkeypatch.setattr(api.config, "remote_agent_url", lambda: "http://gateway:9091")
    monkeypatch.setattr(
        routes,
        "_rag_chat_context_items",
        lambda *a, **k: ([], [], ["kb-gone"]),
    )
    monkeypatch.setattr(
        routes, "_mem_chat_context_items", lambda *a, **k: []
    )

    context, rag_count, mem_count, rag_kb_ids, denied_kb_ids = (
        routes._aggregate_chat_context_with_stats(
            None,
            "hello",
            ["kb-gone"],
            identity_headers={},
        )
    )
    assert context == ""
    assert denied_kb_ids == ["kb-gone"]


def test_retrieval_error_event_surfaces_server_detail():
    """P2-1:前端 error 分支须透传服务端 d.error,不再只显示通用文案。"""
    messages = (REPO / "static" / "messages.js").read_text(encoding="utf-8")
    assert "errDetail" in messages
    assert "String(d.error||'')" in messages
    # 透传后 toast/status 用合并文案,而非丢弃 detail
    assert "errShown" in messages


def test_retrieval_done_event_carries_denied_kb_ids():
    """P3:retrieval done 事件带 denied_kb_ids,前端拼接跳过提示。"""
    streaming = (REPO / "api" / "streaming.py").read_text(encoding="utf-8")
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    messages = (REPO / "static" / "messages.js").read_text(encoding="utf-8")
    i18n = (REPO / "static" / "i18n.js").read_text(encoding="utf-8")

    assert '"denied_kb_ids": list(denied_kb_ids or [])' in streaming
    assert "denied_kb_ids" in routes
    assert "deniedSuffix" in messages
    assert "rag_denied_kbs" in i18n


def test_rag_scope_comment_matches_reject_behavior():
    """P3:注释与实现一致——非法非空值 400 拒绝(而非"忽略")。"""
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    # 两处注释均声明 400 口径
    assert routes.count("非法非空值 → 400") == 2
    # 实现仍是两处 400
    assert routes.count('"rag_scope must be one of auto|tenant|team|project"') == 2
    # 不再宣称"非法值忽略"
    assert "非法值忽略" not in routes


def test_rag_kb_all_wording_claims_accessible_not_all():
    """P3:文案从"全部知识库"改为"我的可见知识库",对齐 auto≠all 语义。"""
    i18n = (REPO / "static" / "i18n.js").read_text(encoding="utf-8")
    panels = (REPO / "static" / "panels.js").read_text(encoding="utf-8")

    assert "不限制（我的可见知识库）" in i18n
    assert "No restriction (my accessible knowledge bases)" in i18n
    assert "不限制（全部知识库）" not in i18n
    assert "No restriction (all knowledge bases)" not in i18n
    # panels.js 的 _composerRagT 兜底文案同步
    assert "No restriction (my accessible knowledge bases)" in panels


def test_rag_dropdown_keeps_all_option_when_catalog_unavailable():
    """P3:RAG 故障态下「不限制」行仍渲染——它是默认态指示器。"""
    panels = (REPO / "static" / "panels.js").read_text(encoding="utf-8")

    # 第一个 renderList 是 composer RAG 下拉的(4980 行还有个 workspace 的)。
    start = panels.index("function renderList()")
    end = panels.index("searchInput.addEventListener", start)
    render_list = panels[start:end]
    all_opt_append = render_list.index("listContainer.appendChild(allOpt)")
    unavailable_branch = render_list.index("if (unavailable)")
    # 「不限制」行的创建/追加必须早于 unavailable 提前返回
    assert all_opt_append < unavailable_branch
    # 故障分支在 allOpt 之后仍追加错误行并返回
    assert "listContainer.appendChild(errorEl)" in render_list[unavailable_branch:]


def test_session_update_truncates_kb_ids_at_100(cleanup_test_sessions, member_cookie):
    """P3:服务端 100 上限的行为契约——前端依赖此回执数触发截断提示。"""
    data, _ = _post("/api/session/new", {}, cookie=member_cookie)
    sid = data["session"]["session_id"]
    cleanup_test_sessions.append(sid)

    many = [f"kb-{i}" for i in range(150)]
    result, status = _post("/api/session/update", {
        "session_id": sid,
        "knowledge_base_ids": many,
    }, cookie=member_cookie)
    assert status == 200, result
    assert len(result["session"]["knowledge_base_ids"]) == 100
    # 首 100 保序截断
    assert result["session"]["knowledge_base_ids"][0] == "kb-0"
    assert result["session"]["knowledge_base_ids"][-1] == "kb-99"


def test_frontend_detects_kb_truncation_via_persist_echo():
    """P3:前端持久化响应回来后对比 发送数/落库数,不一致即提示。"""
    panels = (REPO / "static" / "panels.js").read_text(encoding="utf-8")
    i18n = (REPO / "static" / "i18n.js").read_text(encoding="utf-8")

    assert "applied.length < ids.length" in panels
    assert "rag_kb_truncated" in panels
    assert "rag_kb_truncated" in i18n


# ── 方案B:/btw 继承父会话知识库选择(评审报告 §8.4) ──────────────────


def test_btw_ephemeral_inherits_parent_kb_selection():
    """方案B①:_handle_btw 拷贝父 kb/rag_scope 并把 kb 传入 agent 腿。"""
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    btw_src = routes[routes.index("def _handle_btw("):routes.index("def _handle_background(")]

    assert "ephemeral.knowledge_base_ids = list(getattr(s, 'knowledge_base_ids', None) or [])" in btw_src
    assert "ephemeral.rag_scope = str(getattr(s, 'rag_scope', '') or '')" in btw_src
    # agent 腿按 PR-3 消费继承值(kb 非空即检索,与父会话同经济学)
    assert '"knowledge_base_ids": ephemeral.knowledge_base_ids' in btw_src
    # 拷贝必须先于首次 save()(两者都在 METADATA_FIELDS,不落盘则读记录拿不到)
    assert btw_src.index("ephemeral.rag_scope = str(") < btw_src.index("ephemeral.save()")


def test_resolve_session_rag_scope_reads_record_for_all_sessions():
    """方案B②:去掉 ephemeral 短路——短路会吃掉继承的 scope,
    使 create_params 缺 scope 键 → rust 直连 kb=[]+scope=None 退化 no-op。"""
    import inspect
    import unittest.mock as mock

    import api.models
    import api.streaming

    src = (REPO / "api" / "streaming.py").read_text(encoding="utf-8")
    assert "if ephemeral or not session_id" not in src
    assert (
        "ephemeral"
        not in inspect.signature(api.streaming._resolve_session_rag_scope).parameters
    )

    # behavioral:持久/临时会话同一路径,记录值原样返回
    class _S:
        rag_scope = "team"

    with mock.patch.object(api.models, "get_session", lambda _sid: _S()):
        assert api.streaming._resolve_session_rag_scope("sid-x") == "team"
    # 空 sid 仍短路;读失败回 ''(异常路径不变)
    assert api.streaming._resolve_session_rag_scope("") == ""


def test_m1_gate_excludes_ephemeral_sessions():
    """方案B③:M1 对 ephemeral 关闭——一次性会话的缓存没有消费者(第二轮
    永远不来),预取是徒增的一次引擎查询;旁问知识注入由 agent 腿完成。"""
    streaming = (REPO / "api" / "streaming.py").read_text(encoding="utf-8")

    marker = "from api.config import remote_agent_url\n"
    # The M1 gate lives in _run_agent_streaming (the remote worker function
    # earlier in the module also imports remote_agent_url); use the last
    # occurrence so we scope the check to the actual gate.
    idx = streaming.rindex(marker)
    gate = streaming[idx:idx + 400]
    assert "knowledge_base_ids is not None" in gate
    assert "and not ephemeral" in gate
    assert "and remote_agent_url()" in gate
