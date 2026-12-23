"""Rust agent bridge end-to-end test against a local OpenAI-compatible mock.

Validates R6B-02: the real ``intellect-agent-rust`` binary can complete a
conversation turn through ``RustAgentBridge`` using a local deterministic
provider (no external network or API key required).
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tests.conftest import requires_rust_agent


class _MockOpenAIState:
    def __init__(self):
        self.requests = []
        self.lock = threading.Lock()


class _MockOpenAIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: _MockOpenAIState | None = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        with self.state.lock:
            self.state.requests.append({"path": self.path, "body": body.decode("utf-8", "replace")})
        chunks = [
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "mock-model",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": "ok"},
                        "finish_reason": None,
                    }
                ],
            },
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "mock-model",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            },
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "mock-model",
                "choices": [],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            },
        ]
        payload = (
            "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        self.wfile.flush()


@pytest.fixture
def mock_openai():
    state = _MockOpenAIState()

    class Handler(_MockOpenAIHandler):
        pass

    Handler.state = state
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"port": server.server_address[1], "state": state}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@requires_rust_agent
def test_rust_bridge_mock_provider_completes_turn(mock_openai, tmp_path):
    from api.agent_bridge import RustAgentBridge

    base_url = f"http://127.0.0.1:{mock_openai['port']}/v1"
    bridge = RustAgentBridge()
    bridge.start(
        extra_env={
            "AGENT_BASE_URL": base_url,
            "AGENT_API_KEY": "test-key",
            "AGENT_MODEL": "mock-model",
            # 本机系统代理会拦截 127.0.0.1；显式绕过以便命中本地 mock。
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
        }
    )
    try:
        created = bridge.get_result(
            "session.create",
            {
                "session_id": "mock-provider-1",
                "model": "mock-model",
                "base_url": base_url,
                "api_key": "test-key",
            },
        )
        assert created.get("ok") is True

        events = []
        done = threading.Event()
        bridge.start_streaming(
            "run_turn",
            params={"session_id": "mock-provider-1", "message": "请只回复：ok"},
            on_event=events.append,
            on_done=done.set,
        )
        assert done.wait(timeout=30), f"run_turn did not complete; stderr={bridge.stderr_tail[-10:]}"

        types = [event.get("type") for event in events]
        assert "message.delta" in types
        assert "message.complete" in types
        complete = [event for event in events if event.get("type") == "message.complete"][-1]
        assert complete.get("text") == "ok"
        assert complete.get("usage", {}).get("input") == 10
        assert complete.get("usage", {}).get("output") == 2

        requests = mock_openai["state"].requests
        assert len(requests) == 1
        assert requests[0]["path"] == "/v1/chat/completions"
        assert "messages" in (requests[0].get("body") or "")
    finally:
        bridge.stop()
