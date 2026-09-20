"""Tests for the Phase 4d RAG knowledge-base proxy endpoints."""

from __future__ import annotations

import io
import json

import pytest

import api.routes as routes


class _FakeHandler:
    """Minimal BaseHTTPRequestHandler stand-in (same shape as existing tests)."""

    def __init__(
        self,
        body_bytes: bytes = b"",
        headers: dict | None = None,
        path: str = "/api/rag/kb",
    ):
        self.status = None
        self.sent_headers = []
        self.body = bytearray()
        self.wfile = self
        self.rfile = io.BytesIO(body_bytes)
        self.path = path
        self.client_address = ("127.0.0.1", 0)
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
        self.header_calls = []

    def raw_get(self, path, extra_headers=None):
        self.calls.append(("GET", path, None, None))
        self.header_calls.append(dict(extra_headers or {}))
        return {"ok": True, "path": path}

    def raw_post(self, path, body=None, extra_headers=None):
        self.calls.append(("POST", path, body, None))
        self.header_calls.append(dict(extra_headers or {}))
        return {"ok": True}

    def raw_put(self, path, body=None, extra_headers=None):
        self.calls.append(("PUT", path, body, None))
        self.header_calls.append(dict(extra_headers or {}))
        return {"ok": True}

    def raw_delete(self, path, extra_headers=None):
        self.calls.append(("DELETE", path, None, None))
        self.header_calls.append(dict(extra_headers or {}))
        return {"ok": True}

    def raw_post_bytes(self, path, data, content_type, extra_headers=None):
        self.calls.append(("POST_BYTES", path, data, content_type))
        self.header_calls.append(dict(extra_headers or {}))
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


def test_kb_create_passes_canonical_body(fake_gateway):
    # WebUI is a dumb proxy now: the gateway owns visibility -> permission/ext
    # translation, so the canonical body must pass through untouched.
    handler = _FakeHandler()
    routes._handle_rag_kb_create(handler, {"name": "KB", "visibility": "project"})
    body = fake_gateway.calls[0][2]
    assert body == {"name": "KB", "visibility": "project"}


def test_kb_create_forwards_explicit_scope(monkeypatch):
    import api.routes as routes

    captured = {}

    def fake_call(handler, method, path, body=None, files=None, *,
                  scope_mode="active", scope_type=None, scope_id=None):
        captured.update({
            "scope_mode": scope_mode,
            "scope_type": scope_type,
            "scope_id": scope_id,
        })
        return True

    monkeypatch.setattr(routes, "_rag_kb_gateway_call", fake_call)
    handler = _FakeHandler(path="/api/rag/kb?scope=team&scope_id=team-alpha")
    with monkeypatch.context() as m:
        m.setattr("api.members.resolve_member_id", lambda _h, _p: "mem_1")
        m.setattr("api.members._member_has_team", lambda _mid, _tid: True)
        routes._handle_rag_kb_create(handler, {"name": "KB", "visibility": "team"})
    assert captured == {
        "scope_mode": "explicit",
        "scope_type": "team",
        "scope_id": "team-alpha",
    }


def test_kb_gateway_http_error_preserves_status(monkeypatch):
    from api.remote_agent_client import RemoteAgentError

    class _RejectingGateway:
        def raw_post(self, path, body=None, extra_headers=None):
            raise RemoteAgentError(400, "Tenant not found")

    monkeypatch.setattr(routes, "_rag_kb_gateway_client", lambda: _RejectingGateway())
    handler = _FakeHandler()
    routes._handle_rag_kb_create(handler, {"name": "KB"})
    assert handler.status == 400
    assert handler.json_body()["error"] == "Tenant not found"


def test_kb_create_error_code_translated_to_http_error(fake_gateway):
    fake_gateway.raw_post = lambda *a, **kw: {
        "code": 101, "message": "Tenant not found",
    }
    handler = _FakeHandler()
    routes._handle_rag_kb_create(handler, {"name": "KB"})
    assert handler.status == 400
    assert handler.json_body()["error"] == "Tenant not found"


def test_kb_list_error_code_translated_to_http_error(fake_gateway):
    fake_gateway.raw_get = lambda *a, **kw: {
        "code": 102, "message": "Database operation failed",
    }
    handler = _FakeHandler()
    routes._handle_rag_kb_list(handler)
    assert handler.status == 400
    assert handler.json_body()["error"] == "Database operation failed"


def test_kb_list_success_code_zero_passthrough(fake_gateway):
    fake_gateway.raw_get = lambda *a, **kw: {
        "code": 0,
        "data": [{"id": "kb-1", "name": "My KB"}],
        "total_datasets": 1,
    }
    handler = _FakeHandler()
    routes._handle_rag_kb_list(handler)
    assert handler.status == 200
    body = handler.json_body()
    assert body["code"] == 0
    assert body["data"][0]["name"] == "My KB"


def test_kb_identity_headers_forward_member_team_project(monkeypatch):
    monkeypatch.setattr(
        "api.members.resolve_member_id",
        lambda handler, parsed: "mem_123",
    )
    monkeypatch.setattr(
        "api.members.resolve_team_id",
        lambda handler, parsed, *, member_id=None: "team-alpha",
    )
    monkeypatch.setattr(
        "api.members.resolve_project_id",
        lambda handler, parsed, *, member_id=None: "proj-beta",
    )
    handler = _FakeHandler(headers={
        "X-Intellect-Team": "team-alpha",
        "X-Intellect-Project": "proj-beta",
    })
    headers = routes._rag_kb_identity_headers(handler)
    assert headers == {
        "X-Intellect-User": "mem_123",
        "X-Intellect-Team": "team-alpha",
        "X-Intellect-Project": "proj-beta",
    }


def test_kb_identity_headers_drops_unvalidated_team_project(monkeypatch):
    captured = {}

    def fake_resolve_member(handler, parsed):
        return "mem_123"

    def fake_resolve_team(handler, parsed, *, member_id=None):
        captured["team_member_id"] = member_id
        return None  # member not in this team -> rejected

    def fake_resolve_project(handler, parsed, *, member_id=None):
        captured["project_member_id"] = member_id
        return "proj-beta"

    monkeypatch.setattr("api.members.resolve_member_id", fake_resolve_member)
    monkeypatch.setattr("api.members.resolve_team_id", fake_resolve_team)
    monkeypatch.setattr("api.members.resolve_project_id", fake_resolve_project)
    handler = _FakeHandler(headers={
        "X-Intellect-Team": "team-alpha",
        "X-Intellect-Project": "proj-beta",
    })
    headers = routes._rag_kb_identity_headers(handler)
    assert headers == {
        "X-Intellect-User": "mem_123",
        "X-Intellect-Project": "proj-beta",
    }
    # Both scopes must be validated against the resolved member identity.
    assert captured == {
        "team_member_id": "mem_123",
        "project_member_id": "mem_123",
    }


def test_kb_proxy_forwards_identity_headers(monkeypatch, fake_gateway):
    monkeypatch.setattr(
        "api.members.resolve_member_id",
        lambda handler, parsed: "mem_123",
    )
    monkeypatch.setattr(
        "api.members.resolve_team_id",
        lambda handler, parsed, *, member_id=None: "team-alpha",
    )
    monkeypatch.setattr(
        "api.members.resolve_project_id",
        lambda handler, parsed, *, member_id=None: "proj-beta",
    )
    handler = _FakeHandler(headers={
        "X-Intellect-Team": "team-alpha",
        "X-Intellect-Project": "proj-beta",
    })
    routes._handle_rag_kb_list(handler)
    assert fake_gateway.header_calls[-1] == {
        "X-Intellect-User": "mem_123",
        "X-Intellect-Team": "team-alpha",
        "X-Intellect-Project": "proj-beta",
    }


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


def test_upload_auto_triggers_parse(monkeypatch):
    class _UploadParseGateway:
        def __init__(self):
            self.calls = []
            self.header_calls = []

        def raw_post_bytes(self, path, data, content_type, extra_headers=None):
            self.calls.append(("POST_BYTES", path, None, content_type))
            self.header_calls.append(dict(extra_headers or {}))
            return {"code": 0, "data": [{"id": "doc-1", "name": "x"}]}

        def raw_post(self, path, body=None, extra_headers=None):
            self.calls.append(("POST", path, body, None))
            self.header_calls.append(dict(extra_headers or {}))
            return {"code": 0, "data": {"started": True}}

    gw = _UploadParseGateway()
    monkeypatch.setattr(routes, "_rag_kb_gateway_client", lambda: gw)
    content_type, payload = _multipart_body(
        "notes.txt", b"hello", {"kb_id": "kb-1"},
    )
    handler = _FakeHandler(payload, headers={"Content-Type": content_type})
    routes._handle_rag_kb_document_upload(handler, "kb-1")
    assert handler.status == 200
    assert gw.calls[0][0] == "POST_BYTES"
    assert gw.calls[1] == (
        "POST",
        "/v1/rag/knowledge-bases/kb-1/documents/parse",
        {"document_ids": ["doc-1"]},
        None,
    )
    assert handler.json_body()["parse_triggered"] is True


def test_upload_parse_failure_returns_warning(monkeypatch):
    class _ParseFailGateway:
        def __init__(self):
            self.calls = []

        def raw_post_bytes(self, path, data, content_type, extra_headers=None):
            self.calls.append(("POST_BYTES", path))
            return {"code": 0, "data": [{"id": "doc-1", "name": "x"}]}

        def raw_post(self, path, body=None, extra_headers=None):
            self.calls.append(("POST", path))
            return {"code": 101, "message": "queue unavailable"}

    gw = _ParseFailGateway()
    monkeypatch.setattr(routes, "_rag_kb_gateway_client", lambda: gw)
    content_type, payload = _multipart_body(
        "notes.txt", b"hello", {"kb_id": "kb-1"},
    )
    handler = _FakeHandler(payload, headers={"Content-Type": content_type})
    routes._handle_rag_kb_document_upload(handler, "kb-1")
    assert handler.status == 200
    body = handler.json_body()
    assert "parse_triggered" not in body
    assert "parse_warning" in body
    assert "queue unavailable" in body["parse_warning"]


def test_kb_documents_parse_proxies_post(fake_gateway):
    handler = _FakeHandler()
    routes._handle_rag_kb_documents_parse(
        handler, "kb-1", {"document_ids": ["doc-1"]},
    )
    assert handler.status == 200
    assert fake_gateway.calls[0] == (
        "POST",
        "/v1/rag/knowledge-bases/kb-1/documents/parse",
        {"document_ids": ["doc-1"]},
        None,
    )


def test_gateway_error_maps_to_502(monkeypatch):
    class _BoomGateway:
        def raw_get(self, path, extra_headers=None):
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
