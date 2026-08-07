"""Tests for the Phase 4d RAG knowledge-base proxy endpoints."""

from __future__ import annotations

import io
import json

import pytest

import api.routes as routes


class _FakeHandler:
    """Minimal BaseHTTPRequestHandler stand-in (same shape as existing tests)."""

    def __init__(self, body_bytes: bytes = b"", headers: dict | None = None):
        self.status = None
        self.sent_headers = []
        self.body = bytearray()
        self.wfile = self
        self.rfile = io.BytesIO(body_bytes)
        self.headers = {"Content-Length": str(len(body_bytes))}
        if headers:
            self.headers.update(headers)

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.sent_headers.append((name, value))

    def end_headers(self):
        pass

    def write(self, data):
        self.body.extend(data)

    def json_body(self):
        return json.loads(bytes(self.body).decode("utf-8"))


class _FakeGateway:
    def __init__(self):
        self.calls = []

    def raw_get(self, path):
        self.calls.append(("GET", path, None, None))
        return {"ok": True, "path": path}

    def raw_post(self, path, body=None):
        self.calls.append(("POST", path, body, None))
        return {"ok": True}

    def raw_put(self, path, body=None):
        self.calls.append(("PUT", path, body, None))
        return {"ok": True}

    def raw_delete(self, path):
        self.calls.append(("DELETE", path, None, None))
        return {"ok": True}

    def raw_post_bytes(self, path, data, content_type):
        self.calls.append(("POST_BYTES", path, data, content_type))
        return {"ok": True}


@pytest.fixture
def fake_gateway(monkeypatch):
    gw = _FakeGateway()
    monkeypatch.setattr(routes, "_rag_kb_gateway_client", lambda: gw)
    return gw


def _multipart_body(filename: str | None, data: bytes, fields: dict | None = None):
    boundary = "----TestBoundary"
    chunks: list[bytes] = []
    for key, value in (fields or {}).items():
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"'
                f"\r\n\r\n{value}\r\n"
            ).encode("utf-8")
        )
    if filename is not None:
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="{filename}"\r\nContent-Type: text/plain\r\n\r\n'
            ).encode("utf-8")
            + data
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


def test_kb_list_proxies_get(fake_gateway):
    handler = _FakeHandler()
    routes._handle_rag_kb_list(handler)
    assert handler.status == 200
    assert fake_gateway.calls == [("GET", "/v1/rag/knowledge-bases", None, None)]
    assert handler.json_body()["path"] == "/v1/rag/knowledge-bases"


def test_kb_detail_proxies_get(fake_gateway):
    handler = _FakeHandler()
    routes._handle_rag_kb_list(handler, "kb-1")
    assert fake_gateway.calls[0][1] == "/v1/rag/knowledge-bases/kb-1"


def test_kb_create_proxies_post(fake_gateway):
    handler = _FakeHandler()
    routes._handle_rag_kb_create(handler, {"name": "KB", "visibility": "team"})
    assert handler.status == 200
    assert fake_gateway.calls[0][0] == "POST"
    assert fake_gateway.calls[0][1] == "/v1/rag/knowledge-bases"
    assert fake_gateway.calls[0][2]["name"] == "KB"


def test_kb_update_proxies_put(fake_gateway):
    handler = _FakeHandler()
    routes._handle_rag_kb_update(handler, "kb-1", {"description": "new"})
    assert fake_gateway.calls[0][0] == "PUT"
    assert fake_gateway.calls[0][1] == "/v1/rag/knowledge-bases/kb-1"


def test_kb_delete_proxies_delete_and_quotes(fake_gateway):
    handler = _FakeHandler()
    routes._handle_rag_kb_delete(handler, "kb/a b")
    assert fake_gateway.calls[0][0] == "DELETE"
    assert fake_gateway.calls[0][1] == "/v1/rag/knowledge-bases/kb%2Fa%20b"


def test_kb_documents_list_proxies_get(fake_gateway):
    handler = _FakeHandler()
    routes._handle_rag_kb_documents_list(handler, "kb-1")
    assert fake_gateway.calls[0][1] == "/v1/rag/knowledge-bases/kb-1/documents"


def test_kb_document_delete_proxies_delete(fake_gateway):
    handler = _FakeHandler()
    routes._handle_rag_kb_document_delete(handler, "kb-1", "doc-1")
    assert fake_gateway.calls[0][0] == "DELETE"
    assert fake_gateway.calls[0][1] == "/v1/rag/knowledge-bases/kb-1/documents/doc-1"


def test_kb_stats_proxies_get(fake_gateway):
    handler = _FakeHandler()
    routes._handle_rag_kb_stats(handler, "kb-1")
    assert fake_gateway.calls[0][1] == "/v1/rag/knowledge-bases/kb-1/stats"


def test_upload_proxies_multipart(fake_gateway):
    content_type, payload = _multipart_body(
        "notes.txt", b"hello", {"kb_id": "kb-1"},
    )
    handler = _FakeHandler(payload, headers={"Content-Type": content_type})
    routes._handle_rag_kb_document_upload(handler, "kb-1")
    assert handler.status == 200
    method, path, data, ct = fake_gateway.calls[0]
    assert method == "POST_BYTES"
    assert path == "/v1/rag/knowledge-bases/kb-1/documents"
    assert b"notes.txt" in data
    assert "multipart/form-data; boundary=" in ct
    assert b'name="kb_id"' in data


def test_upload_requires_file(fake_gateway):
    content_type, payload = _multipart_body(None, b"", {"kb_id": "kb-1"})
    handler = _FakeHandler(payload, headers={"Content-Type": content_type})
    routes._handle_rag_kb_document_upload(handler, "kb-1")
    assert handler.status == 400
    assert "file" in handler.json_body()["error"]
    assert fake_gateway.calls == []


def test_gateway_error_maps_to_502(monkeypatch):
    class _BoomGateway:
        def raw_get(self, path):
            raise RuntimeError("gateway down")

    monkeypatch.setattr(routes, "_rag_kb_gateway_client", lambda: _BoomGateway())
    handler = _FakeHandler()
    routes._handle_rag_kb_list(handler)
    assert handler.status == 502
    assert "gateway down" in handler.json_body()["error"]


def test_non_remote_returns_503(monkeypatch):
    monkeypatch.setattr(routes, "_rag_kb_gateway_client", lambda: None)
    handler = _FakeHandler()
    routes._handle_rag_kb_list(handler)
    assert handler.status == 503


def test_remote_client_raw_put_and_post_bytes():
    from api.remote_agent_client import RemoteAgentClient

    captured = {}

    class _FakeResp:
        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _FakeOpener:
        def open(self, req, timeout=None):
            captured["req"] = req
            return _FakeResp()

    client = RemoteAgentClient("http://gw:9091", api_token="tok", timeout=5)
    client._opener = _FakeOpener()

    assert client.raw_put("/v1/rag/knowledge-bases/kb-1", {"name": "x"}) == {"ok": True}
    req = captured["req"]
    assert req.method == "PUT"
    assert req.get_header("Authorization") == "Bearer tok"
    assert json.loads(req.data) == {"name": "x"}

    payload = b"--B\r\nfile\r\n--B--\r\n"
    assert client.raw_post_bytes(
        "/v1/rag/knowledge-bases/kb-1/documents", payload,
        "multipart/form-data; boundary=B",
    ) == {"ok": True}
    req = captured["req"]
    assert req.method == "POST"
    assert req.data == payload
    headers_lower = {k.lower(): v for k, v in req.headers.items()}
    assert headers_lower["content-type"] == "multipart/form-data; boundary=B"
