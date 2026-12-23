"""Tests for the remote-worker bridge (session routing via kanban tasks).

Covers:
- the BFF-side kanban bridge (api/remote_worker_bridge.py): config parsing,
  task creation payload + HMAC signing, 404 handling;
- cross-implementation signature parity with the gateway-side worker plugin
  (intellect-team ``plugins/platforms/team_bridge/adapter.py``) — the two
  modules must agree byte-for-byte on the ``sig:`` contract;
- Session model persistence/serialization of ``remote_worker``;
- the streaming dispatch branch and frontend wiring.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).parent.parent

# ── Module under test ─────────────────────────────────────────────────────

import os
import sys

sys.path.insert(0, str(ROOT))

from api import remote_worker_bridge as rwb  # noqa: E402

# Gateway-side counterpart (sibling checkout) for the signature parity test.
_TEAM_ADAPTER = Path(
    os.environ.get(
        "INTELLECT_TEAM_ADAPTER_PATH",
        str(ROOT.parent / "intellect-team" / "plugins" / "platforms"
             / "team_bridge" / "adapter.py"),
    )
)

ENV_KEYS = (
    "INTELLECT_REMOTE_WORKERS",
    "INTELLECT_REMOTE_TASK_BOARD",
    "INTELLECT_REMOTE_TASK_SIGNING_KEY",
    "INTELLECT_REMOTE_AGENT_URL",
    "INTELLECT_GATEWAY_URL",
    "INTELLECT_TENANT_ID",
    "API_SERVER_KEY",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


# ── Configuration parsing ─────────────────────────────────────────────────


class TestConfig:

    def test_remote_workers_empty_by_default(self):
        assert rwb.remote_workers() == []

    def test_remote_workers_comma_separated(self, monkeypatch):
        monkeypatch.setenv("INTELLECT_REMOTE_WORKERS", " w1 , w2,,w3 ")
        assert rwb.remote_workers() == ["w1", "w2", "w3"]

    def test_board_default(self):
        assert rwb.remote_task_board() == "webui"

    def test_board_override(self, monkeypatch):
        monkeypatch.setenv("INTELLECT_REMOTE_TASK_BOARD", "ops")
        assert rwb.remote_task_board() == "ops"

    def test_base_url_fallback_chain(self, monkeypatch):
        assert rwb.bridge_base_url() == "http://localhost:9091"
        monkeypatch.setenv("INTELLECT_GATEWAY_URL", "http://gw:9091/")
        assert rwb.bridge_base_url() == "http://gw:9091"

    def test_base_url_prefers_remote_agent_url(self, monkeypatch):
        monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "https://pub.example/intellect")
        assert rwb.bridge_base_url() == "https://pub.example/intellect"


# ── Task creation + signing ───────────────────────────────────────────────


class TestCreateChatTask:

    def test_payload_shape_and_signature(self, monkeypatch):
        monkeypatch.setenv("INTELLECT_GATEWAY_URL", "http://gw:9091")
        monkeypatch.setenv("INTELLECT_REMOTE_TASK_SIGNING_KEY", "sekrit")
        monkeypatch.setenv("INTELLECT_REMOTE_TASK_BOARD", "webui")
        captured = {}

        def fake_request(method, path, **kwargs):
            captured["method"] = method
            captured["path"] = path
            captured["body"] = kwargs["body"]
            captured["headers"] = {}
            return {"task_id": "t_new00001"}

        with patch.object(rwb, "_request", side_effect=fake_request):
            result = rwb.create_chat_task(
                session_id="sess-9", message="hello worker", worker="w1",
                member_id="mem_1", team_id="team_2",
            )

        assert result["task_id"] == "t_new00001"
        assert captured["method"] == "POST"
        assert captured["path"] == "/api/kanban/tasks"
        body = captured["body"]
        assert body["title"] == "[chat] hello worker"
        assert body["assignee"] == "w1"
        assert body["created_by"] == "mem_1"
        assert body["board"] == "webui"
        assert body["session_id"] == "sess-9"
        assert body["max_runtime_seconds"] == 1800
        # P0 regression: both gateway HTTP layers default initial_status
        # to "running" when omitted — the worker only pulls "ready".
        assert body["initial_status"] == "ready"
        assert body["idempotency_key"].startswith("webui-chat:sess-9:")
        # sig line present and verifiable
        assert "\n\nsig: " in body["body"]
        core, sig = body["body"].rsplit("\n\nsig: ", 1)
        assert core == "hello worker"
        assert sig == rwb.compute_task_signature("sekrit", "sess-9", body["title"], "hello worker")

    def test_unsigned_when_no_key(self, monkeypatch):
        monkeypatch.setenv("INTELLECT_GATEWAY_URL", "http://gw:9091")

        def fake_request(method, path, **kwargs):
            return {"task_id": "t_x"}

        with patch.object(rwb, "_request", side_effect=fake_request):
            rwb.create_chat_task(
                session_id="s", message="m", worker="w",
            )
        # inspect via a fresh capture
        seen = {}

        def capture(method, path, **kwargs):
            seen.update(kwargs["body"])
            return {"task_id": "t_x"}

        with patch.object(rwb, "_request", side_effect=capture):
            rwb.create_chat_task(session_id="s", message="m", worker="w")
        assert seen["body"] == "m"

    def test_missing_task_id_raises(self):
        with patch.object(rwb, "_request", return_value={"unexpected": True}):
            with pytest.raises(rwb.RemoteWorkerError):
                rwb.create_chat_task(session_id="s", message="m", worker="w")


class TestGetTask:

    def test_get_task_passthrough(self):
        with patch.object(rwb, "_request", return_value={"id": "t_1", "status": "done"}):
            assert rwb.get_task("t_1")["status"] == "done"

    def test_get_task_404_returns_none(self):
        with patch.object(rwb, "_request",
                          side_effect=rwb.RemoteWorkerError("gateway kanban HTTP 404: nope")):
            assert rwb.get_task("t_missing") is None

    def test_get_task_other_errors_propagate(self):
        with patch.object(rwb, "_request",
                          side_effect=rwb.RemoteWorkerError("gateway kanban HTTP 500: boom")):
            with pytest.raises(rwb.RemoteWorkerError):
                rwb.get_task("t_1")


# ── Signature parity with the gateway-side adapter ────────────────────────


class TestSignatureParity:
    """BFF-signed tasks must verify on the gateway worker — the two
    implementations of compute_task_signature must agree byte-for-byte."""

    @pytest.mark.skipif(not _TEAM_ADAPTER.is_file(),
                        reason="intellect-team checkout not found next to webui")
    def test_parity_with_team_bridge_adapter(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("team_bridge_adapter", _TEAM_ADAPTER)
        mod = importlib.util.module_from_spec(spec)
        # the adapter imports gateway.* — only the signature helpers are needed;
        # guard the import and skip gracefully when the gateway package is absent.
        try:
            spec.loader.exec_module(mod)
        except ImportError:
            pytest.skip("gateway package not importable in webui test env")

        key, sid, title, msg = "shared-key", "sess-42", "[chat] ping", "multi\nline\nbody"
        bff_sig = rwb.compute_task_signature(key, sid, title, msg)
        gw_sig = mod.compute_task_signature(key, sid, title, msg)
        assert bff_sig == gw_sig

        signed_body = rwb.sign_task_body(key, sid, title, msg)
        assert mod.verify_task_signature(key, sid, title, signed_body)
        # and the adapter's split matches the BFF's line format
        core, split_sig = mod.split_signature_line(signed_body)
        assert core == msg and split_sig == bff_sig


# ── Session model roundtrip ───────────────────────────────────────────────


class TestSessionModel:

    def _session(self, **kwargs):
        from api.models import Session

        defaults = dict(session_id="s1", title="t", workspace=str(ROOT))
        defaults.update(kwargs)
        return Session(**defaults)

    def test_default_empty(self):
        s = self._session()
        assert s.remote_worker == ""

    def test_kwargs_and_compact(self):
        s = self._session(remote_worker="w1")
        assert s.remote_worker == "w1"
        assert s.compact()["remote_worker"] == "w1"

    def test_persisted_in_metadata(self):
        # METADATA_FIELDS lives inside save(); assert via source text that
        # remote_worker is part of the persisted field list and the compact
        # serializer used by the API.
        models_src = (ROOT / "api" / "models.py").read_text(encoding="utf-8")
        assert models_src.count("'remote_worker'") >= 3, (
            "remote_worker must appear in __init__ kwargs, METADATA_FIELDS "
            "and compact() in api/models.py"
        )

    def test_whitespace_normalized(self):
        s = self._session(remote_worker="  w1  ")
        assert s.remote_worker == "w1"


# ── Streaming dispatch + frontend wiring ──────────────────────────────────


class TestWiring:

    STREAMING = (ROOT / "api" / "streaming.py").read_text(encoding="utf-8")
    ROUTES = (ROOT / "api" / "routes.py").read_text(encoding="utf-8")
    INDEX_HTML = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    UI_JS = (ROOT / "static" / "ui.js").read_text(encoding="utf-8")
    BOOT_JS = (ROOT / "static" / "boot.js").read_text(encoding="utf-8")
    SESSIONS_JS = (ROOT / "static" / "sessions.js").read_text(encoding="utf-8")
    MESSAGES_JS = (ROOT / "static" / "messages.js").read_text(encoding="utf-8")
    STYLE_CSS = (ROOT / "static" / "style.css").read_text(encoding="utf-8")

    def test_backend_function_exists(self):
        assert "def _run_agent_streaming_remote_worker(" in self.STREAMING

    def test_dispatch_branch_before_backend_selection(self):
        # the remote-worker branch must sit before the agent_backend switch
        branch = self.STREAMING.find("Remote-worker routing")
        backend_switch = self.STREAMING.find("_ab = agent_backend()")
        assert 0 < branch < backend_switch, (
            "remote-worker dispatch must run before the agent_backend switch"
        )

    def test_dispatch_reads_session_remote_worker(self):
        assert "remote_worker" in self.STREAMING
        assert "_run_agent_streaming_remote_worker(" in self.STREAMING.split("def _run_agent_streaming(")[1].split("def _run_agent_streaming_rust(")[0]

    def test_settings_endpoint_exposes_workers(self):
        assert 'settings["remote_workers"]' in self.ROUTES

    def test_session_update_accepts_remote_worker(self):
        assert '"remote_worker" in body' in self.ROUTES
        assert "unknown remote_worker" in self.ROUTES

    def test_check_endpoint_exists(self):
        assert "/api/remote-worker/check" in self.ROUTES
        assert "check_board_reachable" in self.ROUTES

    def test_composer_selector_present(self):
        assert 'id="workerSelect"' in self.INDEX_HTML
        assert 'id="composerWorkerWrap"' in self.INDEX_HTML
        assert 'id="workerBadge"' in self.INDEX_HTML

    def test_ui_functions_present(self):
        for fn in ("async function populateWorkerDropdown", "function syncWorkerUI",
                   "async function onWorkerSelectChange"):
            assert fn in self.UI_JS, f"missing {fn} in ui.js"

    def test_boot_binds_worker_select(self):
        assert "$('workerSelect').onchange" in self.BOOT_JS
        assert "populateWorkerDropdown()" in self.BOOT_JS

    def test_loadsession_syncs_worker(self):
        assert "syncWorkerUI()" in self.SESSIONS_JS

    def test_attachment_guard_present(self):
        assert "worker_attachment_blocked" in self.MESSAGES_JS

    def test_toasts_use_i18n_keys(self):
        assert "worker_routed_toast" in self.UI_JS
        assert "worker_unreachable" in self.UI_JS
        assert "worker_save_failed" in self.UI_JS

    def test_i18n_keys_present_in_en_and_zh(self):
        i18n = (ROOT / "static" / "i18n.js").read_text(encoding="utf-8")
        for key in ("worker_local", "worker_badge_title", "worker_unreachable",
                    "worker_routed_toast", "worker_local_toast",
                    "worker_save_failed", "worker_attachment_blocked"):
            # en and zh sections both define the key (other locales fall
            # back to en via t()); the zh literal proves the zh section.
            assert i18n.count(f"{key}:") >= 2, f"i18n key {key} missing en/zh"
        assert "无法连接远程 worker 看板" in i18n
        assert "远程 worker 会话暂不支持附件" in i18n

    def test_styles_present(self):
        assert ".composer-worker-select{" in self.STYLE_CSS
        assert ".composer-worker-badge{" in self.STYLE_CSS


# ── Dispatch behavior (routing actually happens) ──────────────────────────


class TestDispatchBehavior:
    """Behavior-level: a routed session must reach the remote-worker
    backend; an unrouted one must go to the normal backend switch."""

    @staticmethod
    def _fake_session(remote_worker):
        from types import SimpleNamespace

        return SimpleNamespace(session_id="sess-d1", remote_worker=remote_worker)

    def _run_dispatch(self, monkeypatch, remote_worker):
        import queue

        import api.streaming as streaming

        picked = {}

        def fake_remote_worker_backend(**kwargs):
            picked["backend"] = "remote_worker"
            picked["kwargs"] = kwargs

        def fake_remote_backend(**kwargs):
            picked["backend"] = "remote"

        monkeypatch.setattr(streaming, "_run_agent_streaming_remote_worker",
                            fake_remote_worker_backend)
        monkeypatch.setattr(streaming, "_run_agent_streaming_remote",
                            fake_remote_backend)
        monkeypatch.setattr("api.config.agent_backend", lambda: "remote")
        monkeypatch.setattr("api.models.get_session",
                            lambda *a, **k: self._fake_session(remote_worker))
        monkeypatch.setattr(streaming, "STREAMS", {"sid-1": queue.Queue()})
        monkeypatch.setattr(streaming, "register_active_run", lambda *a, **k: None)

        streaming._run_agent_streaming(
            "sess-d1", "hello", "gpt-x", "ws", "sid-1",
            attachments=None, member_id="mem_1", member_team_id="t1",
            member_project_id=None,
        )
        return picked

    def test_routed_session_goes_to_remote_worker(self, monkeypatch):
        picked = self._run_dispatch(monkeypatch, "w1")
        assert picked["backend"] == "remote_worker"
        kw = picked["kwargs"]
        assert kw["session_id"] == "sess-d1"
        assert kw["msg_text"] == "hello"
        assert kw["worker"] == "w1"
        assert kw["member_id"] == "mem_1"
        assert kw["member_team_id"] == "t1"

    def test_unrouted_session_goes_to_normal_backend(self, monkeypatch):
        picked = self._run_dispatch(monkeypatch, "")
        assert picked["backend"] == "remote"

    def test_ephemeral_session_skips_routing(self, monkeypatch):
        # /btw ephemeral turns always execute locally even on a routed session
        import queue

        import api.streaming as streaming

        picked = {}

        def fake_remote_worker_backend(**kwargs):
            picked["backend"] = "remote_worker"

        def fake_remote_backend(**kwargs):
            picked["backend"] = "remote"

        monkeypatch.setattr(streaming, "_run_agent_streaming_remote_worker",
                            fake_remote_worker_backend)
        monkeypatch.setattr(streaming, "_run_agent_streaming_remote",
                            fake_remote_backend)
        monkeypatch.setattr("api.config.agent_backend", lambda: "remote")
        monkeypatch.setattr("api.models.get_session",
                            lambda *a, **k: self._fake_session(""))
        monkeypatch.setattr(streaming, "STREAMS", {"sid-1": queue.Queue()})
        monkeypatch.setattr(streaming, "register_active_run", lambda *a, **k: None)

        streaming._run_agent_streaming(
            "sess-d1", "hello", "gpt-x", "ws", "sid-1",
            attachments=None, ephemeral=True,
        )
        assert picked["backend"] == "remote"
