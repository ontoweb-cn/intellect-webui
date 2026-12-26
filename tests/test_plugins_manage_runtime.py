"""plugins_manage pure Gateway proxy contract tests (C1-Rust).

Local Python ``PluginManager`` business logic was removed; WebUI only maps
``/api/plugins/manage/*`` onto Gateway ``/v1/intellect/plugins*``.
"""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest

from api import plugins_manage


def _capture(monkeypatch):
    calls = []

    def fake_j(handler, payload, status=200):
        calls.append({"payload": payload, "status": status})

    monkeypatch.setattr(plugins_manage, "j", fake_j)
    return calls


def test_module_has_no_local_plugin_manager_imports():
    src = open(plugins_manage.__file__, encoding="utf-8").read()
    assert "from intellect_cli" not in src
    assert "import intellect_cli" not in src
    assert "get_plugin_manager" not in src


def test_get_list_proxies_to_gateway(monkeypatch):
    calls = _capture(monkeypatch)
    monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "http://127.0.0.1:8642")
    monkeypatch.setattr(plugins_manage, "_resolve_gateway_token", lambda h, p: "tok")
    seen = {}

    def fake_proxy(method, path, **kw):
        seen.update({"method": method, "path": path, **kw})
        return 200, {"plugins": [{"key": "disk-cleanup"}], "total": 1}

    monkeypatch.setattr(plugins_manage, "_proxy_request", fake_proxy)
    handled = plugins_manage.handle_get(
        object(), SimpleNamespace(path="/api/plugins/manage/list", query="")
    )
    assert handled is True
    assert seen["method"] == "GET"
    assert seen["path"] == "/v1/intellect/plugins"
    assert seen["token"] == "tok"
    assert calls[-1]["status"] == 200
    assert calls[-1]["payload"]["total"] == 1


def test_path_mapping_preserves_encoded_keys_and_query(monkeypatch):
    monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "http://127.0.0.1:8642")
    monkeypatch.setattr(plugins_manage, "_resolve_gateway_token", lambda h, p: "tok")
    seen = []

    def fake_proxy(method, path, **kw):
        seen.append((method, path))
        return 200, {}

    monkeypatch.setattr(plugins_manage, "_proxy_request", fake_proxy)
    _capture(monkeypatch)

    parsed = SimpleNamespace(
        path="/api/plugins/manage/memory%2Fintellect-mem/logs", query="limit=200"
    )
    plugins_manage.handle_get(object(), parsed)
    assert seen[-1] == (
        "GET",
        "/v1/intellect/plugins/memory%2Fintellect-mem/logs?limit=200",
    )

    plugins_manage.handle_get(
        object(), SimpleNamespace(path="/api/plugins/manage/market", query="")
    )
    assert seen[-1] == ("GET", "/v1/intellect/plugins/market")


def test_gateway_error_shape_is_normalised(monkeypatch):
    calls = _capture(monkeypatch)
    monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "http://127.0.0.1:8642")
    monkeypatch.setattr(plugins_manage, "_resolve_gateway_token", lambda h, p: "tok")

    def fake_proxy(method, path, **kw):
        raise plugins_manage._GatewayHTTPError(
            404,
            {
                "error": {
                    "code": "PLUGIN_NOT_FOUND",
                    "message": "Plugin 'x' not found",
                    "details": {"key": "x"},
                }
            },
        )

    monkeypatch.setattr(plugins_manage, "_proxy_request", fake_proxy)
    handled = plugins_manage.handle_get(
        object(), SimpleNamespace(path="/api/plugins/manage/x", query="")
    )
    assert handled is True
    assert calls[-1]["status"] == 404
    assert calls[-1]["payload"]["code"] == "PLUGIN_NOT_FOUND"
    assert calls[-1]["payload"]["error"] == "Plugin 'x' not found"
    assert calls[-1]["payload"]["details"] == {"key": "x"}


def test_gateway_unavailable_returns_503(monkeypatch):
    calls = _capture(monkeypatch)
    monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "http://127.0.0.1:8642")
    monkeypatch.setattr(plugins_manage, "_resolve_gateway_token", lambda h, p: "tok")

    def fake_proxy(method, path, **kw):
        raise plugins_manage._GatewayUnavailable("connection refused")

    monkeypatch.setattr(plugins_manage, "_proxy_request", fake_proxy)
    plugins_manage.handle_get(
        object(), SimpleNamespace(path="/api/plugins/manage/list", query="")
    )
    assert calls[-1]["status"] == 503
    assert calls[-1]["payload"]["code"] == "PLUGIN_GATEWAY_UNAVAILABLE"


def test_non_remote_mode_returns_503_without_local_fallback(monkeypatch):
    calls = _capture(monkeypatch)
    monkeypatch.delenv("INTELLECT_REMOTE_AGENT_URL", raising=False)
    handled = plugins_manage.handle_get(
        object(), SimpleNamespace(path="/api/plugins/manage/list", query="")
    )
    assert handled is True
    assert calls[-1]["status"] == 503
    assert calls[-1]["payload"]["code"] == "PLUGIN_HOST_UNAVAILABLE"
    assert calls[-1]["payload"]["error"]


def test_missing_token_returns_401(monkeypatch):
    calls = _capture(monkeypatch)
    monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "http://127.0.0.1:8642")
    monkeypatch.setattr(plugins_manage, "_resolve_gateway_token", lambda h, p: None)
    plugins_manage.handle_get(
        object(), SimpleNamespace(path="/api/plugins/manage/list", query="")
    )
    assert calls[-1]["status"] == 401
    assert calls[-1]["payload"]["code"] == "AUTH_REQUIRED"


def test_post_checks_admin_before_proxy(monkeypatch):
    calls = _capture(monkeypatch)
    monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "http://127.0.0.1:8642")
    monkeypatch.setattr(
        plugins_manage,
        "_require_admin",
        lambda handler: plugins_manage._error(
            handler, "FORBIDDEN", "Admin privileges required", status=403
        ),
    )
    called = []
    monkeypatch.setattr(
        plugins_manage,
        "_proxy_request",
        lambda *a, **kw: called.append(True) or (200, {}),
    )
    plugin_handler = SimpleNamespace(
        headers={"Content-Type": "application/json", "Content-Length": "0"},
        rfile=io.BytesIO(b""),
        _body_cache={},
    )
    handled = plugins_manage.handle_post(
        plugin_handler, SimpleNamespace(path="/api/plugins/manage/bulk", query="")
    )
    assert handled is True
    assert called == []
    assert calls[-1]["status"] == 403


def test_post_json_forwards_body(monkeypatch):
    calls = _capture(monkeypatch)
    monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "http://127.0.0.1:8642")
    monkeypatch.setattr(plugins_manage, "_require_admin", lambda handler: None)
    monkeypatch.setattr(plugins_manage, "_resolve_gateway_token", lambda h, p: "tok")
    seen = {}

    def fake_proxy(method, path, **kw):
        seen.update({"method": method, "path": path, **kw})
        return 200, {"key": "disk-cleanup", "config_saved": True}

    monkeypatch.setattr(plugins_manage, "_proxy_request", fake_proxy)
    payload_bytes = b'{"config":{"greeting":"hi"},"reload":false}'
    handler = SimpleNamespace(
        headers={
            "Content-Type": "application/json",
            "Content-Length": str(len(payload_bytes)),
        },
        rfile=io.BytesIO(payload_bytes),
    )
    handled = plugins_manage.handle_post(
        handler,
        SimpleNamespace(
            path="/api/plugins/manage/disk-cleanup/config", query=""
        ),
    )
    assert handled is True
    assert seen["method"] == "POST"
    assert seen["path"] == "/v1/intellect/plugins/disk-cleanup/config"
    assert seen["body"] == {"config": {"greeting": "hi"}, "reload": False}


def test_post_multipart_forwards_raw_body(monkeypatch):
    calls = _capture(monkeypatch)
    monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "http://127.0.0.1:8642")
    monkeypatch.setattr(plugins_manage, "_require_admin", lambda handler: None)
    monkeypatch.setattr(plugins_manage, "_resolve_gateway_token", lambda h, p: "tok")
    seen = {}

    def fake_proxy(method, path, **kw):
        seen.update({"method": method, "path": path, **kw})
        return 200, {"ok": True, "path": "/tmp/rules.pie"}

    monkeypatch.setattr(plugins_manage, "_proxy_request", fake_proxy)
    raw = b"--bnd\r\nContent-Disposition: form-data; name=\"file\"; filename=\"r.pie\"\r\n\r\nRules:\r\n--bnd--\r\n"
    ctype = "multipart/form-data; boundary=bnd"
    handler = SimpleNamespace(
        headers={"Content-Type": ctype, "Content-Length": str(len(raw))},
        rfile=io.BytesIO(raw),
    )
    handled = plugins_manage.handle_post(
        handler,
        SimpleNamespace(
            path="/api/plugins/manage/knowledge-graph/upload-rules-file",
            query="",
        ),
    )
    assert handled is True
    assert seen["path"] == (
        "/v1/intellect/plugins/knowledge-graph/upload-rules-file"
    )
    assert seen["raw_body"] == raw
    assert seen["content_type"] == ctype
    assert calls[-1]["payload"]["ok"] is True


def test_get_config_passthrough_keeps_w1_fields(monkeypatch):
    """W1/W2: Gateway config payload (stored/effective/sources/env_vars) is proxied verbatim."""
    calls = _capture(monkeypatch)
    monkeypatch.setenv("INTELLECT_REMOTE_AGENT_URL", "http://127.0.0.1:8642")
    monkeypatch.setattr(plugins_manage, "_resolve_gateway_token", lambda h, p: "tok")
    payload = {
        "key": "rag/intellect-rag",
        "config": {"kb.url": "https://kb.example", "kb.key": "(set)"},
        "stored": {"kb.url": "https://kb.example", "kb.key": "(set)"},
        "effective": {"kb.url": "https://kb.example", "kb.key": "(set)"},
        "sources": {"kb.url": "env", "kb.key": "env"},
        "env_vars": {"kb.url": "INTELLECT_KB_URL", "kb.key": "INTELLECT_KB_KEY"},
        "schema": {"type": "object", "properties": {"kb.url": {"type": "string"}}},
    }

    def fake_proxy(method, path, **kw):
        return 200, payload

    monkeypatch.setattr(plugins_manage, "_proxy_request", fake_proxy)
    handled = plugins_manage.handle_get(
        object(),
        SimpleNamespace(path="/api/plugins/manage/rag%2Fintellect-rag/config", query=""),
    )
    assert handled is True
    assert calls[-1]["status"] == 200
    assert calls[-1]["payload"] == payload
    # secret plaintext never appears in the proxied payload
    assert "super-secret" not in repr(calls[-1]["payload"])


def test_proxy_timeout_covers_slow_install_requests():
    assert (
        plugins_manage._proxy_timeout(
            "POST", "/v1/intellect/plugins/install"
        )
        == 360.0
    )
    assert (
        plugins_manage._proxy_timeout(
            "POST", "/v1/intellect/plugins/install?x=1"
        )
        == 360.0
    )
    assert (
        plugins_manage._proxy_timeout(
            "POST", "/v1/intellect/plugins/e2e-plugin/config"
        )
        == 60.0
    )
    assert (
        plugins_manage._proxy_timeout(
            "GET", "/v1/intellect/plugins"
        )
        == 30.0
    )


def test_token_falls_back_to_profile_only_when_auth_disabled(monkeypatch):
    monkeypatch.delenv("INTELLECT_REMOTE_AGENT_TOKEN", raising=False)
    monkeypatch.setenv("API_SERVER_KEY", "profile-key")
    monkeypatch.setattr(
        "api.auth.is_auth_enabled", lambda: False, raising=False
    )
    monkeypatch.setattr(
        "api.members._gateway_token_from_request", lambda h, p=None: None, raising=False
    )
    assert plugins_manage._resolve_gateway_token(object(), None) == "profile-key"

    monkeypatch.setattr("api.auth.is_auth_enabled", lambda: True, raising=False)
    assert plugins_manage._resolve_gateway_token(object(), None) is None
