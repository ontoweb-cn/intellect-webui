"""Tests for api/remote_agent_client.py — RemoteAgentClient HTTP/SSE client.

Covers all 11 endpoints, NDJSON streaming, error handling, and the
RemoteAgentError hierarchy.  Uses Python's built-in http.server for
real HTTP round-trips (no mocking library needed).
"""
from __future__ import annotations

import json
import threading
import time
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse

import pytest

# Ensure the api package is importable
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.remote_agent_client import (
    RemoteAgentClient,
    RemoteAgentError,
    RemoteAgentTimeoutError,
    RemoteAgentConnectionError,
)


# ── Mock Agent HTTP Server ────────────────────────────────────────────────────


class MockAgentHandler(BaseHTTPRequestHandler):
    """Handler that simulates a Gateway/remote agent service.

    Responds to the 11-endpoint protocol with configurable canned responses.
    Subclasses or tests can mutate the class-level ``routes`` dict and
    ``streaming_response`` list to control behaviour.
    """

    # Override per-test to control responses
    routes: dict[str, dict] = {}
    streaming_response: list[dict] = []
    simulate_500: bool = False
    simulate_timeout: bool = False
    request_log: list[dict] = []
    # /api/sessions/{id}/rewind 的返回码（200 = 正常 canned 响应）。
    rewind_status: int = 200

    def _send_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_ndjson(self, events):
        """Send NDJSON streaming response.

        Does NOT set Transfer-Encoding: chunked — Python's http.server
        handles response body writes via wfile directly without explicit
        chunking.  The urllib client reads line-by-line regardless of
        transfer encoding.
        """
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        for event in events:
            line = json.dumps(event) + "\n"
            self.wfile.write(line.encode("utf-8"))
            self.wfile.flush()

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length:
            raw = self.rfile.read(length)
            return json.loads(raw)
        return {}

    def log_message(self, format, *args):
        # Suppress stderr noise during tests
        pass

    def do_GET(self):
        parsed = urlparse(self.path)
        if self.simulate_500:
            self._send_json({"error": "internal error"}, 500)
            return

        if parsed.path == "/health":
            self._send_json({
                "status": "ok",
                "version": "v2026.6.0",
                "protocol_version": "1",
                "capabilities": {"streaming": True, "cancel": True},
            })
        elif parsed.path == "/version":
            self._send_json({
                "version": "v2026.6.0",
                "git_describe": "v2026.6.0-3-gabc1234",
                "dirty": False,
            })
        else:
            self._send_json({"error": {"code": -32601, "message": "not found"}}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        body = self._read_body()
        self.__class__.request_log.append({
            "path": parsed.path,
            "body": body,
        })

        if self.simulate_500:
            self._send_json({"error": "internal error"}, 500)
            return

        if self.simulate_timeout:
            # Just hang — simulates timeout
            time.sleep(10)
            return

        # Check for canned route response first
        route_key = parsed.path
        if route_key in self.__class__.routes:
            canned = self.__class__.routes[route_key]
            if isinstance(canned, bytes):
                # Raw body (e.g. invalid JSON) for parser-error tests.
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(canned)))
                self.end_headers()
                self.wfile.write(canned)
            else:
                self._send_json(canned)
            return

        if parsed.path.startswith("/api/sessions/") and parsed.path.endswith("/rewind"):
            if self.__class__.rewind_status != 200:
                self._send_json(
                    {
                        "error": {
                            "code": "rewind_target_unavailable",
                            "message": "no user turn",
                        }
                    },
                    self.__class__.rewind_status,
                )
                return
            self._send_json({
                "object": "intellect.session.rewind",
                "session_id": parsed.path.split("/")[3],
                "mode": body.get("mode", "truncate"),
                "rewound_count": 2,
                "turns_undone": 1,
                "target": {"message_uid": None, "text": "redo me", "attachments": []},
                "fork_session_id": None,
                "revision": {"message_count": 3, "last_message_uid": None},
                "dry_run": bool(body.get("dry_run")),
            })
            return

        params = body.get("params", {})

        # Default responses for each endpoint
        if parsed.path == "/v1/agent/session.create":
            self._send_json({
                "id": "1",
                "result": {
                    "session_id": params.get("session_id", "unknown"),
                    "created": True,
                    "message_count": len(params.get("messages", [])),
                },
            })
        elif parsed.path == "/v1/agent/run_turn":
            # Streaming endpoint
            self._send_ndjson(self.__class__.streaming_response)
        elif parsed.path == "/v1/agent/run_turn/sync":
            self._send_json({
                "id": "2",
                "result": {
                    "text": "This is a synchronous completion result.",
                    "finish_reason": "stop",
                    "usage": {"input_tokens": 150, "output_tokens": 50},
                },
            })
        elif parsed.path == "/v1/agent/cancel":
            self._send_json({
                "id": "3",
                "result": {"cancelled": True},
            })
        elif parsed.path == "/v1/agent/steer":
            self._send_json({
                "id": "4",
                "result": {"accepted": True, "applied": False, "note": "Will apply at next tool boundary"},
            })
        elif parsed.path == "/v1/agent/compress":
            self._send_json({
                "id": "5",
                "result": {
                    "compressed_messages": [{"role": "user", "content": "Compressed content"}],
                    "original_tokens": 15000,
                    "compressed_tokens": 5000,
                    "reduction_ratio": 0.67,
                },
            })
        elif parsed.path == "/v1/agent/session.close":
            self._send_json({
                "id": "6",
                "result": {"closed": True, "session_id": params.get("session_id", "")},
            })
        elif parsed.path == "/v1/agent/session.commit":
            self._send_json({
                "id": "7",
                "result": {"committed": True},
            })
        elif parsed.path == "/v1/agent/model.catalog":
            self._send_json({
                "id": "8",
                "result": {
                    "providers": {
                        "anthropic": {
                            "display_name": "Anthropic",
                            "models": [{"id": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6"}],
                        },
                    },
                },
            })
        else:
            self._send_json({
                "error": {"code": -32601, "message": f"unknown method: {parsed.path}"},
            })


# ── Fixture ────────────────────────────────────────────────────────────────────


@pytest.fixture(scope="function")
def mock_server():
    """Start a mock agent HTTP server on a random port, yield the base URL."""
    # Reset class state for each test
    MockAgentHandler.routes = {}
    MockAgentHandler.streaming_response = []
    MockAgentHandler.simulate_500 = False
    MockAgentHandler.simulate_timeout = False
    MockAgentHandler.request_log = []
    MockAgentHandler.rewind_status = 200

    server = HTTPServer(("127.0.0.1", 0), MockAgentHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    host, port = server.server_address
    base_url = f"http://{host}:{port}"

    yield base_url

    server.shutdown()
    server.server_close()


@pytest.fixture(scope="function")
def client(mock_server):
    """Return a RemoteAgentClient pointed at the mock server."""
    return RemoteAgentClient(mock_server)


# ── Health & Version ──────────────────────────────────────────────────────────


def test_health_check(client):
    result = client.health_check()
    assert result["status"] == "ok"
    assert result["version"] == "v2026.6.0"
    assert "capabilities" in result


def test_get_version(client):
    result = client.get_version()
    assert result["version"] == "v2026.6.0"
    assert "git_describe" in result


def test_health_check_connection_error():
    client = RemoteAgentClient("http://127.0.0.1:1")  # nothing listening here
    with pytest.raises(RemoteAgentConnectionError):
        client.health_check()


def test_health_check_500(client):
    MockAgentHandler.simulate_500 = True
    with pytest.raises(RemoteAgentError) as exc_info:
        client.health_check()
    assert exc_info.value.code == 500


# ── Session Management ────────────────────────────────────────────────────────


def test_session_create(client):
    result = client.session_create(
        session_id="test-session-1",
        model="claude-sonnet-4-6",
        provider="anthropic",
        base_url=None,
        api_key="sk-test",
        messages=[{"role": "user", "content": "Hello"}],
    )
    assert result["session_id"] == "test-session-1"
    assert result["created"] is True
    assert result["message_count"] == 1


def test_session_create_with_all_options(client):
    result = client.session_create(
        session_id="s-full",
        model="gpt-5.4",
        provider="openai",
        base_url="https://api.openai.com",
        api_key="sk-full",
        platform="webui",
        enabled_toolsets=["terminal", "file"],
        fallback_model="gpt-5.4-mini",
        reasoning_config={"enabled": True, "effort": "high"},
        max_iterations=50,
        max_tokens=32000,
        api_mode="openai",
        member_context={"member_id": "u1", "role": "owner"},
    )
    assert result["session_id"] == "s-full"
    assert result["created"] is True


def test_session_close(client):
    result = client.session_close("test-session-1")
    assert result.get("closed") is True


def test_session_commit(client):
    result = client.session_commit("test-session-1")
    assert result.get("committed") is True


# ── Durable rewind (Phase 3) ─────────────────────────────────────────────────


def test_session_rewind_posts_rest_endpoint(client):
    result = client.session_rewind("s1", user_ordinal=-1)
    assert result["object"] == "intellect.session.rewind"
    assert result["rewound_count"] == 2
    assert result["target"]["text"] == "redo me"
    req = MockAgentHandler.request_log[-1]
    assert req["path"] == "/api/sessions/s1/rewind"
    assert req["body"] == {
        "target": {"user_ordinal": -1},
        "mode": "truncate",
        "dry_run": False,
    }


def test_session_rewind_fork_payload_and_target_validation(client):
    client.session_rewind(
        "s1", user_ordinal=2, mode="fork_before", fork_id="f1", fork_title="T"
    )
    req = MockAgentHandler.request_log[-1]
    assert req["body"]["mode"] == "fork_before"
    assert req["body"]["fork"] == {"id": "f1", "title": "T"}

    # 两个 target 都缺失 / 都提供都是调用方错误。
    with pytest.raises(ValueError):
        client.session_rewind("s1")
    with pytest.raises(ValueError):
        client.session_rewind(
            "s1",
            user_ordinal=1,
            message_uid="00000000-0000-0000-0000-000000000000",
        )


def test_session_rewind_surfaces_gateway_error_code(client):
    MockAgentHandler.rewind_status = 409
    with pytest.raises(RemoteAgentError) as ei:
        client.session_rewind("missing", user_ordinal=-1)
    assert ei.value.code == 409
    assert "no user turn" in ei.value.message


# ── Streaming ─────────────────────────────────────────────────────────────────


def test_run_turn_streaming(client):
    """Test the streaming turn with mock NDJSON events."""
    MockAgentHandler.streaming_response = [
        {"type": "token", "text": "Hello"},
        {"type": "token", "text": " world"},
        {"type": "done", "text": "Hello world", "usage": {"input_tokens": 10, "output_tokens": 2}},
        {"type": "stream_end"},
    ]

    events = []
    done_called = threading.Event()

    def on_event(ev):
        events.append(ev)

    def on_done():
        done_called.set()

    client.run_turn_streaming(
        session_id="test-session-1",
        message="Hi",
        on_event=on_event,
        on_done=on_done,
    )

    # Wait for streaming to complete (max 5 seconds)
    assert done_called.wait(timeout=5), "Streaming did not complete within timeout"

    assert len(events) == 4
    assert events[0]["type"] == "token"
    assert events[0]["text"] == "Hello"
    assert events[1]["type"] == "token"
    assert events[1]["text"] == " world"
    assert events[2]["type"] == "done"
    assert events[3]["type"] == "stream_end"


def test_run_turn_streaming_with_member_context(client):
    """Test streaming with member context passed through."""
    MockAgentHandler.streaming_response = [
        {"type": "done", "text": "OK"},
        {"type": "stream_end"},
    ]

    done_called = threading.Event()
    client.run_turn_streaming(
        session_id="s1",
        message="Hi",
        member_context={"member_id": "u1", "team_id": "t1"},
        on_event=lambda ev: None,
        on_done=lambda: done_called.set(),
    )
    assert done_called.wait(timeout=5)

    # Verify member_context was sent in the request
    run_turn_req = next(
        (r for r in MockAgentHandler.request_log if r["path"] == "/v1/agent/run_turn"),
        None,
    )
    assert run_turn_req is not None
    assert isinstance(run_turn_req["body"]["id"], str)
    assert len(run_turn_req["body"]["id"]) == 32
    assert run_turn_req["body"]["params"].get("member_context") == {
        "member_id": "u1",
        "team_id": "t1",
    }


def test_run_turn_streaming_ephemeral(client):
    """Test ephemeral streaming."""
    MockAgentHandler.streaming_response = [
        {"type": "done", "text": "Ephemeral reply"},
        {"type": "stream_end"},
    ]

    done_called = threading.Event()
    events = []

    client.run_turn_streaming(
        session_id="ephemeral-session",
        message="Quick question",
        ephemeral=True,
        persist_user_message=False,
        on_event=lambda ev: events.append(ev),
        on_done=lambda: done_called.set(),
    )
    assert done_called.wait(timeout=5)
    assert len(events) >= 1


# ── Synchronous Completion ────────────────────────────────────────────────────


def test_run_turn_sync(client):
    result = client.run_turn_sync(
        session_id="sync-test",
        message="Summarize this",
        system_message="You are a summarizer.",
        max_tokens=500,
    )
    assert result["text"] == "This is a synchronous completion result."
    assert result["finish_reason"] == "stop"
    assert result["usage"]["input_tokens"] == 150
    assert result["usage"]["output_tokens"] == 50


# ── Control ───────────────────────────────────────────────────────────────────


def test_cancel(client):
    result = client.cancel("test-session-1", "User requested stop")
    assert result["cancelled"] is True


def test_steer(client):
    result = client.steer("test-session-1", "Try a different approach")
    assert result["accepted"] is True


# ── Compression ───────────────────────────────────────────────────────────────


def test_compress(client):
    result = client.compress(
        session_id="s1",
        messages=[{"role": "user", "content": "A" * 10000}],
        current_tokens=15000,
        focus_topic="Database schema",
        model="claude-haiku-4-5",
        provider="anthropic",
        base_url="https://api.anthropic.com",
        api_key="sk-test",
    )
    assert "compressed_messages" in result
    assert result["original_tokens"] == 15000
    assert result["reduction_ratio"] == 0.67


# ── Model Catalog ─────────────────────────────────────────────────────────────


def test_get_model_catalog(client):
    result = client.get_model_catalog()
    assert isinstance(result["providers"], list)
    anthropic = next(p for p in result["providers"] if p["id"] == "anthropic")
    assert anthropic["models"][0]["id"] == "claude-sonnet-4-6"


def test_get_model_catalog_with_filter(client):
    result = client.get_model_catalog(provider_filter="anthropic")
    assert "providers" in result


# ── Error Handling ────────────────────────────────────────────────────────────


def test_connection_refused():
    """Client to a port with nothing listening should raise connection error."""
    client = RemoteAgentClient("http://127.0.0.1:1")
    with pytest.raises(RemoteAgentConnectionError):
        client.session_create(
            session_id="s1",
            model="m",
            provider="p",
            base_url=None,
            api_key=None,
        )


def test_500_retry_exhausted(client):
    """5xx server errors should be retried, then raise."""
    MockAgentHandler.simulate_500 = True
    with pytest.raises(RemoteAgentConnectionError):
        client.session_create(
            session_id="s1",
            model="m",
            provider="p",
            base_url=None,
            api_key=None,
        )


def test_json_rpc_error_response(client):
    """If the server returns a JSON-RPC error, it should be raised."""
    MockAgentHandler.routes["/v1/agent/session.create"] = {
        "error": {"code": -32000, "message": "Invalid model", "data": {"valid": ["m1"]}},
    }
    with pytest.raises(RemoteAgentError) as exc_info:
        client.session_create(
            session_id="s1",
            model="bad-model",
            provider="p",
            base_url=None,
            api_key=None,
        )
    assert exc_info.value.code == -32000
    assert "Invalid model" in exc_info.value.message


def test_404_unknown_endpoint(client):
    """A 404 on a non-existent path should raise RemoteAgentError."""
    with pytest.raises(RemoteAgentError) as exc_info:
        client._get("/nonexistent")
    assert exc_info.value.code == 404
    assert "not found" in exc_info.value.message.lower()


# ── Error Hierarchy ───────────────────────────────────────────────────────────


def test_remote_agent_error_repr():
    err = RemoteAgentError(-32000, "Something went wrong", data={"key": "val"})
    assert err.code == -32000
    assert err.message == "Something went wrong"
    assert err.data == {"key": "val"}
    assert "[-32000] Something went wrong" in str(err)


def test_remote_agent_timeout_error():
    err = RemoteAgentTimeoutError()
    assert err.code == -32000
    assert "timed out" in err.message.lower()


def test_remote_agent_connection_error():
    err = RemoteAgentConnectionError("Host unreachable")
    assert err.code == -32001
    assert "Host unreachable" in err.message


# ── Streaming Edge Cases ──────────────────────────────────────────────────────


def test_streaming_with_malformed_line(client):
    """Malformed JSON lines should be skipped, not crash the reader."""
    MockAgentHandler.streaming_response = [
        {"type": "token", "text": "valid"},
        {"type": "done", "text": "OK"},
    ]

    done_called = threading.Event()
    events = []

    # Patch _do_stream_request to inject a malformed line
    original = client._do_stream_request

    def patched(method, params):
        for line in original(method, params):
            # Inject malformed line before yielding valid ones
            yield "this is not valid json"
            yield line
        # Don't double-yield — original already yields all lines

    client._do_stream_request = patched

    client.run_turn_streaming(
        session_id="s1",
        message="Hi",
        on_event=lambda ev: events.append(ev),
        on_done=lambda: done_called.set(),
    )
    assert done_called.wait(timeout=5)
    # Should still get the valid events (malformed line skipped)
    assert any(e["type"] == "token" for e in events)
    assert any(e["type"] == "done" for e in events)


def test_streaming_connection_error_triggers_on_done(client):
    """If the connection drops mid-stream, on_done should still be called."""
    MockAgentHandler.streaming_response = [
        {"type": "token", "text": "partial"},
        # No done event — simulate connection drop
    ]

    done_called = threading.Event()
    events = []

    client.run_turn_streaming(
        session_id="s1",
        message="Hi",
        on_event=lambda ev: events.append(ev),
        on_done=lambda: done_called.set(),
    )
    # Should complete (on_done called when stream ends without terminal event)
    assert done_called.wait(timeout=5)
    assert len(events) >= 1
    assert events[0]["type"] == "token"


# ── request_log Verification ──────────────────────────────────────────────────


def test_request_log_captures_all_calls(client):
    """Verify that each call sends the correct HTTP request."""
    client.health_check()
    client.session_create(
        session_id="log-test",
        model="m",
        provider="p",
        base_url=None,
        api_key=None,
        messages=[{"role": "user", "content": "Hi"}],
    )

    health_req = next(
        (r for r in MockAgentHandler.request_log if r["path"] == "/health"),
        None,
    )
    # Health check is a GET, so it may not appear in the POST-only request_log
    # Check session.create was logged
    session_req = next(
        (r for r in MockAgentHandler.request_log if r["path"] == "/v1/agent/session.create"),
        None,
    )
    assert session_req is not None
    assert isinstance(session_req["body"]["id"], str)
    assert len(session_req["body"]["id"]) == 32
    assert session_req["body"]["params"]["session_id"] == "log-test"
    assert len(session_req["body"]["params"]["messages"]) == 1


# ── T5: resolve_approval tests ──────────────────────────────────────────────────


class TestResolveApproval:
    """Unit tests for RemoteAgentClient.resolve_approval()."""

    def test_accept_returns_approval_response(self, client):
        """POST /v1/runs/{sid}/approval with choice=once → 200."""
        MockAgentHandler.routes = {
            "/v1/runs/test-session/approval": {
                "object": "intellect.run.approval_response",
                "run_id": "test-session",
                "choice": "once",
                "resolved": 1,
            },
        }
        result = client.resolve_approval("test-session", "once")
        assert result["object"] == "intellect.run.approval_response"
        assert result["choice"] == "once"
        assert result["resolved"] == 1

    def test_deny_returns_approval_response(self, client):
        """POST /v1/runs/{sid}/approval with choice=deny → 200."""
        MockAgentHandler.routes = {
            "/v1/runs/test-session/approval": {
                "object": "intellect.run.approval_response",
                "run_id": "test-session",
                "choice": "deny",
                "resolved": 1,
            },
        }
        result = client.resolve_approval("test-session", "deny")
        assert result["choice"] == "deny"

    @pytest.mark.parametrize("choice", ["approve", "approved", "allow"])
    def test_choice_aliases_accepted(self, client, choice):
        """Gateway accepts approve/approved/allow → mapped to once."""
        MockAgentHandler.routes = {
            "/v1/runs/test-session/approval": {
                "object": "intellect.run.approval_response",
                "run_id": "test-session",
                "choice": choice,
                "resolved": 1,
            },
        }
        result = client.resolve_approval("test-session", choice)
        assert result["choice"] == choice

    def test_all_pending_flag(self, client):
        """all_pending=True → request body includes 'all': True."""
        MockAgentHandler.routes = {
            "/v1/runs/test-session/approval": {
                "object": "intellect.run.approval_response",
                "run_id": "test-session",
                "choice": "once",
                "resolved": 2,
            },
        }
        result = client.resolve_approval("test-session", "once", all_pending=True)
        assert result["resolved"] == 2
        # Verify the request body included "all": True
        sent = next(
            (r for r in MockAgentHandler.request_log
             if r["path"] == "/v1/runs/test-session/approval"),
            None,
        )
        assert sent is not None
        assert sent["body"].get("all") is True

    def test_not_found_raises_remote_agent_error(self, client):
        """404 from Gateway → RemoteAgentError."""
        # The default mock handler returns 404 for unknown paths
        with pytest.raises(RemoteAgentError) as exc_info:
            client.resolve_approval("nonexistent", "once")
        # The error should contain the HTTP status or a meaningful message
        assert "not found" in str(exc_info.value.message).lower() or \
            exc_info.value.code == -32601

    def test_invalid_json_response_raises_error(self, client):
        """Gateway returns non-JSON → RemoteAgentError with code -32700."""
        MockAgentHandler.routes = {
            "/v1/runs/test-session/approval": b"not json",
        }
        with pytest.raises(RemoteAgentError) as exc_info:
            client.resolve_approval("test-session", "once")
        assert exc_info.value.code == -32700
        assert "Invalid JSON" in exc_info.value.message

    def test_retry_on_connection_error(self, client):
        """First attempt raises ConnectionError → retry succeeds."""
        call_count = [0]

        class _FakeOpener:
            def open(self, req, timeout=None):
                call_count[0] += 1
                if call_count[0] == 1:
                    raise ConnectionError("simulated connection failure")
                # Return a fake response on retry
                import io
                resp = type("_FakeResp", (), {
                    "read": lambda s: b'{"object":"intellect.run.approval_response","run_id":"t","choice":"once","resolved":1}',
                    "__enter__": lambda s: s,
                    "__exit__": lambda s,*a: None,
                })()
                return resp

        client._opener = _FakeOpener()
        result = client.resolve_approval("t", "once")
        assert call_count[0] == 2  # initial + 1 retry
        assert result["resolved"] == 1
