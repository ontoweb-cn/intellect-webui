"""Regression tests for the 8 review fixes landed after Hermes batches B–E.

Covers:
1. QUOTA-1 header capture wired into stream/codex/openrouter/live-model fetches.
2. OPS-1 force-update drain ordering + gate reset on aborted drain.
3. PROJ-1 session/new reasoning_effort stored per-session (not global config).
4. PERF-2 sidebar render signature includes density + search preview state.
5. INS-1 insights member scope fail-closed (no swallow).
6. MOD-1 live models SSRF guard pinned IP, multi-IP fallback, on_headers.
7. SEARCH-1 bounded substring scans + FTS fallback seen/max_results.
8. CHAT-1 idempotency admission before session mutations.
"""

from __future__ import annotations

import json
import threading
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

REPO = Path(__file__).resolve().parent.parent


# ── 1. QUOTA-1 header capture wiring ─────────────────────────────────────────


@pytest.fixture()
def clean_rate_limits():
    from api import rate_limits

    rate_limits.clear_rate_limit_snapshots()
    yield rate_limits
    rate_limits.clear_rate_limit_snapshots()


def test_stream_rate_limit_headers_captured_for_session_provider(monkeypatch, clean_rate_limits):
    from api import remote_agent_client

    monkeypatch.setattr(
        "api.models.get_session",
        lambda sid: SimpleNamespace(model_provider="openai", provider=None),
    )
    monkeypatch.setattr("api.providers._get_provider_api_key", lambda pid: "sk-stream")

    remote_agent_client._record_stream_rate_limit_headers(
        {"x-ratelimit-limit-requests": "50", "x-ratelimit-remaining-requests": "7"},
        {"session_id": "sid-1"},
    )
    snap = clean_rate_limits.get_rate_limit_snapshot("openai", credential="sk-stream")
    assert snap is not None
    assert snap["rate_limits"][0]["limit"] == 50
    assert snap["rate_limits"][0]["remaining"] == 7

    # Non-rate-limit headers are ignored.
    clean_rate_limits.clear_rate_limit_snapshots()
    remote_agent_client._record_stream_rate_limit_headers(
        {"content-type": "application/x-ndjson"}, {"session_id": "sid-1"}
    )
    assert clean_rate_limits.get_rate_limit_snapshot("openai", credential="sk-stream") is None


def test_codex_probe_script_captures_rate_limit_headers():
    from api import providers

    script = providers._ACCOUNT_USAGE_SUBPROCESS_CODE
    # The Codex pool probe runs in an isolated child process; its
    # `_fetch_codex_entry_snapshot` must record rate-limit headers there.
    assert 'record_provider_rate_limit_headers(\n                "openai-codex"' in script
    assert 'getattr(response, "headers", None)' in script
    assert "credential=access_token" in script
    compile(script, "<account-usage-subprocess>", "exec")


def test_openrouter_quota_falls_back_to_captured_headers(monkeypatch, clean_rate_limits):
    from api import providers

    monkeypatch.setattr(providers, "_active_provider_id", lambda: "openrouter")
    monkeypatch.setattr(providers, "_get_provider_api_key", lambda pid: "sk-or")
    monkeypatch.setattr(providers, "_ACCOUNT_USAGE_PROVIDERS", set())
    monkeypatch.setattr(
        providers.urllib.request,
        "urlopen",
        lambda req, timeout=None: (_ for _ in ()).throw(urllib.error.URLError("down")),
    )
    clean_rate_limits.record_provider_rate_limit_headers(
        "openrouter",
        {"x-ratelimit-limit-requests": "20", "x-ratelimit-remaining-requests": "3"},
        credential="sk-or",
    )
    result = providers.get_provider_quota("openrouter")
    assert result["ok"] is True
    assert result["quota"]["source"] == "response_headers"
    assert result["quota"]["rate_limits"][0]["remaining"] == 3


def test_live_models_route_wires_on_headers_capture():
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    assert routes.count("on_headers=lambda") >= 2
    assert routes.count("_capture_live_rate_limit_headers(_p, _h, _k)") >= 2
    assert "record_provider_rate_limit_headers(" in routes


# ── 2. OPS-1 force update drain ordering / gate reset ─────────────────────────


@pytest.fixture()
def isolated_shutdown_gate():
    from api import shutdown_gate

    shutdown_gate.reset_draining_for_tests()
    yield shutdown_gate
    shutdown_gate.reset_draining_for_tests()


def test_force_update_blocked_without_drain_when_streams_active(monkeypatch, tmp_path, isolated_shutdown_gate):
    from api import updates

    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    began = []
    monkeypatch.setattr(updates, "REPO_ROOT", repo)
    monkeypatch.setattr(updates, "_apply_lock", threading.Lock())
    monkeypatch.setattr(updates, "_active_stream_count", lambda: 2)
    monkeypatch.setattr(updates, "_restart_blocked_response", lambda t, n: {"ok": False, "blocked": True, "n": n})
    monkeypatch.setattr(isolated_shutdown_gate, "begin_draining", lambda reason="": began.append(reason))
    result = updates.apply_force_update("webui")
    assert result == {"ok": False, "blocked": True, "n": 2}
    assert began == []
    assert not isolated_shutdown_gate.is_draining()


def test_force_update_fetch_failure_aborts_before_drain(monkeypatch, tmp_path, isolated_shutdown_gate):
    from api import updates

    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    events = []
    monkeypatch.setattr(updates, "REPO_ROOT", repo)
    monkeypatch.setattr(updates, "_apply_lock", threading.Lock())
    monkeypatch.setattr(updates, "_active_stream_count", lambda: 1)
    monkeypatch.setattr(updates, "_run_git", lambda *a, **k: (None, False))
    monkeypatch.setattr(
        isolated_shutdown_gate,
        "begin_draining",
        lambda reason="": (events.append("begin"), isolated_shutdown_gate.__dict__.__setitem__("_DRAINING", True)),
    )
    monkeypatch.setattr(
        isolated_shutdown_gate,
        "drain_active_runs",
        lambda: (events.append("drain"), {"remaining_stream_ids": [], "interrupted_sessions": []})[1],
    )
    monkeypatch.setattr(
        isolated_shutdown_gate,
        "reset_draining",
        lambda reason="": (events.append("reset"), isolated_shutdown_gate.__dict__.__setitem__("_DRAINING", False)),
    )
    result = updates.apply_force_update("webui", drain=True)
    assert result["ok"] is False
    # Connectivity is validated before closing admission or draining, so a
    # failed fetch never persists interrupted sessions or interrupts live runs.
    assert events == []
    assert not isolated_shutdown_gate.is_draining()


def test_force_update_reset_failure_resets_gate(monkeypatch, tmp_path, isolated_shutdown_gate):
    from api import updates

    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    events = []
    git_calls = []

    def fake_git(args, cwd, timeout=10):
        git_calls.append(list(args))
        if args and args[0] == "fetch":
            return ("", True)
        return (None, False)

    monkeypatch.setattr(updates, "REPO_ROOT", repo)
    monkeypatch.setattr(updates, "_apply_lock", threading.Lock())
    monkeypatch.setattr(updates, "_active_stream_count", lambda: 1)
    monkeypatch.setattr(updates, "_run_git", fake_git)
    monkeypatch.setattr(updates, "_select_apply_compare_ref", lambda path: "origin/simon")
    monkeypatch.setattr(
        isolated_shutdown_gate,
        "begin_draining",
        lambda reason="": (events.append("begin"), isolated_shutdown_gate.__dict__.__setitem__("_DRAINING", True)),
    )
    monkeypatch.setattr(
        isolated_shutdown_gate,
        "drain_active_runs",
        lambda: {"remaining_stream_ids": [], "interrupted_sessions": []},
    )
    monkeypatch.setattr(
        isolated_shutdown_gate,
        "reset_draining",
        lambda reason="": (events.append("reset"), isolated_shutdown_gate.__dict__.__setitem__("_DRAINING", False)),
    )
    result = updates.apply_force_update("webui", drain=True)
    assert result["ok"] is False
    assert events == ["begin", "reset"]
    assert not isolated_shutdown_gate.is_draining()


def test_force_update_lock_busy_skips_drain(monkeypatch, tmp_path, isolated_shutdown_gate):
    from api import updates

    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    lock = threading.Lock()
    lock.acquire()
    calls = []
    monkeypatch.setattr(updates, "REPO_ROOT", repo)
    monkeypatch.setattr(updates, "_apply_lock", lock)
    monkeypatch.setattr(updates, "_active_stream_count", lambda: (calls.append("active"), 1)[1])
    monkeypatch.setattr(
        isolated_shutdown_gate, "begin_draining", lambda reason="": calls.append("begin")
    )
    try:
        result = updates.apply_force_update("webui", drain=True)
    finally:
        lock.release()
    assert result == {"ok": False, "message": "Update already in progress"}
    assert calls == []


# ── 3. PROJ-1 session reasoning_effort stored per session ─────────────────────


def test_session_reasoning_effort_is_per_session(tmp_path):
    from api import models

    s = models.Session(
        session_id="sid-effort",
        workspace=str(tmp_path),
        model="m",
        model_provider="p",
        reasoning_effort="HIGH",
    )
    assert s.reasoning_effort == "high"
    plain = models.Session(session_id="sid-plain", workspace=str(tmp_path), model="m", model_provider="p")
    assert getattr(plain, "reasoning_effort", None) is None

    created = None
    try:
        created = models.new_session(
            workspace=str(tmp_path),
            model="m",
            model_provider="p",
            profile="default",
            reasoning_effort="LOW",
        )
        assert created.reasoning_effort == "low"
    finally:
        if created is not None:
            models.SESSIONS.pop(created.session_id, None)


def test_streaming_resolves_session_reasoning_effort_override():
    src = (REPO / "api" / "streaming.py").read_text(encoding="utf-8")
    # W-4 移除了进程内 python 流式路径，只保留 remote 路径的会话 reasoning_effort 覆盖。
    assert src.count("_sess_effort_raw") >= 1
    assert src.count('getattr(_get_session_for_effort(session_id), "reasoning_effort", None)') >= 1


# ── 4. PERF-2 sidebar render signature state ──────────────────────────────────


def test_sidebar_render_signature_includes_density_and_preview_state():
    sessions = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
    sig_start = sessions.index("function _sessionListRenderSignatureFor(")
    sig_end = sessions.index("function renderSessionListFromCache(", sig_start)
    signature = sessions[sig_start:sig_end]
    assert "density:" in signature
    assert "window._sidebarDensity==='detailed'" in signature
    assert "hideSearchPreviews:" in signature
    assert "_hideSearchPreviewsAfterSelect" in signature
    # Selecting a search hit flips the flag so the next signature differs.
    assert "_hideSearchPreviewsAfterSelect=true" in sessions


# ── 5. INS-1 insights member scope fail-closed ────────────────────────────────


def test_insights_member_scope_failure_is_not_swallowed(monkeypatch, tmp_path):
    import api.routes as routes
    import api.session_visibility as vis

    session_dir = tmp_path / "sessions"
    session_dir.mkdir()
    (session_dir / "_index.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(routes, "SESSION_DIR", session_dir)

    def boom(rows):
        raise RuntimeError("member scope unavailable")

    monkeypatch.setattr(vis, "apply_member_scope_to_session_rows", boom)
    with pytest.raises(RuntimeError, match="member scope unavailable"):
        routes._handle_insights(object(), SimpleNamespace(query="days=7"))

    src = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    start = src.index("def _handle_insights")
    block = src[start : src.index("idx = apply_member_scope_to_session_rows(idx)", start) + 120]
    assert "try:" not in block[block.index("apply_member_scope_to_session_rows(idx)") - 80 :]


# ── 6. MOD-1 pinned IP / multi-IP fallback / on_headers ───────────────────────


def test_pinned_connect_falls_back_across_validated_ips(monkeypatch):
    from api import live_models_guard as guard

    attempts = []

    def fake_create(address, timeout, source_address):
        attempts.append(address)
        if len(attempts) == 1:
            raise OSError("first ip refused")
        return "sock-ok"

    monkeypatch.setattr(guard.socket, "create_connection", fake_create)
    sock = guard._connect_pinned(["10.0.0.1", "10.0.0.2"], 8080, 1.0, None)
    assert sock == "sock-ok"
    assert attempts == [("10.0.0.1", 8080), ("10.0.0.2", 8080)]


def test_pinned_http_and_https_connections_use_pinned_ip(monkeypatch):
    from api import live_models_guard as guard

    seen = {}

    def fake_connect(pinned_ips, port, timeout, source_address):
        seen["ips"] = pinned_ips
        seen["port"] = port
        return SimpleNamespace(kind="raw")

    monkeypatch.setattr(guard, "_connect_pinned", fake_connect)

    http_conn = guard._PinnedHTTPConnection("api.example.com", 80, pinned_ips=["93.184.216.34"], timeout=2)
    http_conn.connect()
    assert seen == {"ips": ["93.184.216.34"], "port": 80}
    assert http_conn.sock.kind == "raw"

    class FakeCtx:
        def wrap_socket(self, raw_sock, server_hostname=None):
            seen["server_hostname"] = server_hostname
            return SimpleNamespace(kind="tls")

    https_conn = guard._PinnedHTTPSConnection(
        "api.example.com", 443, pinned_ips=["93.184.216.34"], timeout=2
    )
    https_conn._context = FakeCtx()
    https_conn.connect()
    assert seen["server_hostname"] == "api.example.com"
    assert https_conn.sock.kind == "tls"


def test_safe_fetch_invokes_on_headers_and_uses_pinned_handlers(monkeypatch):
    from api import live_models_guard as guard

    monkeypatch.setattr(
        guard.socket,
        "getaddrinfo",
        lambda host, port, type=None: [
            (2, 1, 6, "", ("93.184.216.34", port)),
            (2, 1, 6, "", ("93.184.216.35", port)),
        ],
    )
    captured_handlers = []

    class FakeResp:
        status = 200
        headers = {"x-ratelimit-limit-requests": "5"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=None):
            return b'{"data": [{"id": "m1"}]}'

    class FakeOpener:
        def open(self, request, timeout=None):
            return FakeResp()

    def fake_build_opener(*handlers):
        captured_handlers.extend(handlers)
        return FakeOpener()

    monkeypatch.setattr(guard.urllib.request, "build_opener", fake_build_opener)
    seen_headers = []
    body = guard.safe_models_fetch_json(
        "https://api.example.com/v1/models",
        on_headers=lambda h: seen_headers.append(dict(h.items())),
    )
    assert body == {"data": [{"id": "m1"}]}
    assert seen_headers == [{"x-ratelimit-limit-requests": "5"}]
    types_ = {type(h).__name__ for h in captured_handlers}
    assert {"_NoRedirectHandler", "_PinnedHTTPHandler", "_PinnedHTTPSHandler"} <= types_


# ── 7. SEARCH-1 bounded scans + FTS fallback safeguards ───────────────────────


def test_search_scan_limits_env_bounds(monkeypatch):
    from api import routes

    monkeypatch.delenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES_PER_SESSION", raising=False)
    monkeypatch.delenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES", raising=False)
    assert routes._session_search_scan_limits() == (500, 20000)
    monkeypatch.setenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES_PER_SESSION", "99999")
    monkeypatch.setenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES", "500000")
    assert routes._session_search_scan_limits() == (10000, 200000)
    monkeypatch.setenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES_PER_SESSION", "bogus")
    monkeypatch.setenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES", "0")
    assert routes._session_search_scan_limits() == (500, 1)


def test_substring_search_respects_per_session_and_total_budget(monkeypatch):
    from api import routes

    class Session:
        def __init__(self, messages):
            self.messages = messages

    sessions = {
        "deep": Session([{"role": "user", "content": f"filler {i}"} for i in range(5)] + [
            {"role": "assistant", "content": "needle"}
        ]),
        "shallow": Session([{"role": "assistant", "content": "needle"}]),
    }
    monkeypatch.setattr(routes, "get_session", lambda sid: sessions[sid])
    scoped = [
        {"session_id": "deep", "title": "Deep"},
        {"session_id": "shallow", "title": "Shallow"},
    ]

    # Per-session cap hides the deep match at idx 5.
    monkeypatch.setenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES_PER_SESSION", "3")
    monkeypatch.setenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES", "100")
    results = routes._handle_sessions_search_substring_rows(
        "needle", content_search=True, depth=50, scoped_rows=scoped
    )
    assert [r["session_id"] for r in results] == ["shallow"]

    # Total budget exhausted by the first session stops scanning the next one.
    monkeypatch.setenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES_PER_SESSION", "50")
    monkeypatch.setenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES", "3")
    results = routes._handle_sessions_search_substring_rows(
        "needle", content_search=True, depth=50, scoped_rows=scoped
    )
    assert results == []

    # max_results bounds the returned rows.
    monkeypatch.setenv("INTELLECT_WEBUI_SESSION_SEARCH_MAX_MESSAGES", "100")
    results = routes._handle_sessions_search_substring_rows(
        "needle", content_search=True, depth=50, scoped_rows=scoped, max_results=1
    )
    assert len(results) == 1


def test_fts_fallback_passes_max_results_and_skips_seen(monkeypatch):
    from api import routes

    class FakeDb:
        _fts_enabled = True

        def search_messages(self, *args, **kwargs):
            return [{"session_id": "s1", "snippet": "docker", "id": 1, "role": "user"}]

    class CM:
        def __enter__(self):
            return FakeDb()

        def __exit__(self, *a):
            return False

    handler = SimpleNamespace(
        headers={},
        wfile=MagicMock(),
        send_response=lambda code: None,
        send_header=lambda *a: None,
        end_headers=lambda: None,
    )
    monkeypatch.setattr(
        routes,
        "all_sessions",
        lambda: [{"session_id": "s1", "title": "A"}, {"session_id": "s2", "title": "B"}],
    )
    monkeypatch.setattr("api.session_visibility.apply_member_scope_to_session_rows", lambda rows: rows)
    monkeypatch.setattr("api.storage_bridge.open_session_db", lambda: CM())
    monkeypatch.setattr(
        routes,
        "get_session",
        lambda sid: SimpleNamespace(messages=[{"id": 1, "role": "user", "content": "docker"}]),
    )
    captured = {}

    def fake_substring(q, *, content_search, depth, scoped_rows, max_results=None):
        captured["sessions"] = [r["session_id"] for r in scoped_rows]
        captured["max_results"] = max_results
        return [{"session_id": "s2", "title": "B", "match_type": "content", "match_message_idx": 0}]

    monkeypatch.setattr(routes, "_handle_sessions_search_substring_rows", fake_substring)
    routes._handle_sessions_search_fts(handler, SimpleNamespace(query="q=docker&mode=fts&limit=2"), "docker")
    payload = json.loads(handler.wfile.write.call_args[0][0].decode("utf-8"))
    assert captured == {"sessions": ["s2"], "max_results": 1}
    assert [item["session_id"] for item in payload["sessions"]] == ["s1", "s2"]
    assert payload["count"] == 2


# ── 8. CHAT-1 idempotency before session mutations ────────────────────────────


def _chat_handler():
    return SimpleNamespace(headers={"Idempotency-Key": "key-1"}, path="/api/chat/start")


def _chat_session():
    return SimpleNamespace(
        session_id="sid-1",
        profile="default",
        model="m",
        model_provider="p",
        messages=[],
        context_messages=[],
        pending_user_message=None,
        knowledge_base_ids=["kb-old"],
        rag_scope="auto",
        workspace="/old/ws",
        member_id=None,
        save=lambda: None,
    )


def _patch_chat_admission(monkeypatch, outcome):
    import api.idempotency as idem
    import api.routes as routes

    session = _chat_session()
    calls = []

    class FakeStore:
        def validate_key(self, key):
            return key

        def begin(self, *args):
            calls.append(("begin", args))
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        def complete(self, *a):
            calls.append(("complete", a))

        def abort(self, *a):
            calls.append(("abort", a))

    monkeypatch.setattr(routes, "get_session", lambda sid: session)
    monkeypatch.setattr("api.members.resolve_member_id", lambda handler, parsed: "member-1")
    monkeypatch.setattr(routes, "_resolve_chat_workspace_with_recovery", lambda s, req, persist=True: "/new/ws")
    monkeypatch.setattr(routes, "_resolve_compatible_session_model_state", lambda m, p: (m or "m", p or "p", "m"))
    monkeypatch.setattr(idem, "get_chat_idempotency_store", lambda: FakeStore())
    responses = []

    def fake_j(handler, payload, status=200, extra_headers=None):
        responses.append((status, payload))

    monkeypatch.setattr(routes, "j", fake_j)
    monkeypatch.setattr(routes, "bad", lambda handler, msg, status=400: responses.append((status, {"error": msg})))
    return routes, session, responses, calls


def test_chat_start_conflict_does_not_mutate_session(monkeypatch):
    import api.idempotency as idem

    err = idem.IdempotencyError("conflict", code="idempotency_conflict", status=409)
    routes, session, responses, calls = _patch_chat_admission(monkeypatch, err)
    routes._handle_chat_start(_chat_handler(), {"session_id": "sid-1", "message": "hi"})
    assert responses and responses[0][0] == 409
    assert responses[0][1]["code"] == "idempotency_conflict"
    assert session.member_id is None
    assert session.knowledge_base_ids == ["kb-old"]
    assert session.workspace == "/old/ws"
    assert [c[0] for c in calls] == ["begin"]


def test_chat_start_replay_does_not_mutate_session(monkeypatch):
    import api.idempotency as idem

    replay = idem.IdempotencyReplay({"stream_id": "st-orig", "session_id": "sid-1"})
    routes, session, responses, calls = _patch_chat_admission(monkeypatch, replay)
    routes._handle_chat_start(_chat_handler(), {"session_id": "sid-1", "message": "hi"})
    assert responses and responses[0][0] == 200
    assert responses[0][1]["stream_id"] == "st-orig"
    assert responses[0][1]["replayed_from_idempotency_key"] is True
    assert session.member_id is None
    assert session.knowledge_base_ids == ["kb-old"]
    assert session.workspace == "/old/ws"
    assert [c[0] for c in calls] == ["begin"]


def test_chat_start_source_orders_idempotency_before_mutations():
    src = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    start = src.index("def _handle_chat_start")
    end = src.index("\ndef _resolve_chat_workspace_with_recovery", start)
    body = src[start:end]
    begin = body.index("_idem_store.begin(")
    assert body.index("persist=False") < begin
    for mutation in ("s.member_id =", "s.knowledge_base_ids =", "s.rag_scope =", "s.workspace =", "s.save()"):
        assert body.index(mutation) > begin, mutation
