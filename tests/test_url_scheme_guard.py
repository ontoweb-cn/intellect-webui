from __future__ import annotations

import pytest

from api import llm_bridge, remote_worker_bridge
from api.helpers import is_http_url
from api.remote_agent_client import RemoteAgentClient


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://gateway:9091/api", True),
        ("https://gateway.example/base", True),
        ("file:///etc/passwd", False),
        ("ftp://example.com/x", False),
        ("http://", False),
        ("", False),
    ],
)
def test_is_http_url_allows_only_http_schemes(url, expected):
    assert is_http_url(url) is expected


def test_llm_bridge_rejects_non_http_gateway_url(monkeypatch):
    monkeypatch.setenv("INTELLECT_LLM_SERVICE_URL", "file:///etc/passwd")
    monkeypatch.delenv("INTELLECT_GATEWAY_URL", raising=False)
    with pytest.raises(ValueError, match="http"):
        llm_bridge.chat_completion([{"role": "user", "content": "hi"}])


def test_remote_agent_client_rejects_non_http_base_url():
    with pytest.raises(ValueError, match="http"):
        RemoteAgentClient("file:///etc/passwd")


def test_remote_worker_bridge_rejects_non_http_base(monkeypatch):
    monkeypatch.setattr(
        remote_worker_bridge, "bridge_base_url", lambda: "file:///etc/passwd"
    )
    with pytest.raises(remote_worker_bridge.RemoteWorkerError, match="http"):
        remote_worker_bridge._request("GET", "/api/status")
