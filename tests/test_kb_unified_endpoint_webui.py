"""Unified KB endpoint WebUI tests (v3 C3/W3).

Covers the local resolver fallback, KB-aware direct RAG paths, and the
RAG Settings panel KB key secret mapping.
"""

from __future__ import annotations

import pytest

from api import kb_endpoint


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "INTELLECT_KB_URL", "INTELLECT_KB_KEY", "INTELLECT_KB_TENANT",
        "INTELLECT_RAG_SERVICE_URL", "INTELLECT_RAG_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    kb_endpoint.clear_cache()
    # Force the local env-only fallback (no team package dependency).
    monkeypatch.setattr(kb_endpoint, "_team_resolve", lambda *a, **k: None)
    yield
    kb_endpoint.clear_cache()


def test_resolve_disabled_keeps_legacy(monkeypatch):
    res = kb_endpoint.resolve("rag", "http://legacy:9380", "legacy-key")
    assert res["mode"] == "disabled"
    assert res["base_url"] == "http://legacy:9380"
    assert res["api_key"] == "legacy-key"


def test_resolve_kb_mode_derives_facade(monkeypatch):
    monkeypatch.setenv("INTELLECT_KB_URL", "https://host/intellect-kb")
    monkeypatch.setenv("INTELLECT_KB_KEY", "kb-secret")
    monkeypatch.setenv("INTELLECT_KB_TENANT", "tenant-a")
    monkeypatch.setattr(kb_endpoint, "_probe_status", lambda url, **k: "ok")
    res = kb_endpoint.resolve("rag", "http://legacy:9380", "legacy-key")
    assert res["mode"] == "kb"
    assert res["base_url"] == "https://host/intellect-kb/kb/rag"
    assert res["api_key"] == "kb-secret"
    assert res["tenant"] == "tenant-a"
    headers = kb_endpoint.kb_headers(res, user="member-1")
    assert headers["Authorization"] == "Bearer kb-secret"
    assert headers["X-KB-Tenant"] == "tenant-a"
    assert headers["X-KB-User"] == "member-1"
    assert not any(k.startswith("X-Intellect-") for k in headers)


def test_resolve_meta_404_falls_back(monkeypatch):
    monkeypatch.setenv("INTELLECT_KB_URL", "https://host/intellect-kb")
    monkeypatch.setenv("INTELLECT_KB_KEY", "kb-secret")
    monkeypatch.setattr(kb_endpoint, "_probe_status", lambda url, **k: "absent")
    res = kb_endpoint.resolve("rag", "http://legacy:9380", "legacy-key")
    assert res["mode"] == "legacy"
    assert res["reason"] == "kb_endpoint_fallback"
    assert res["base_url"] == "http://legacy:9380"
    assert res["api_key"] == "legacy-key"


def test_resolve_meta_5xx_is_unavailable(monkeypatch):
    monkeypatch.setenv("INTELLECT_KB_URL", "https://host/intellect-kb")
    monkeypatch.setattr(kb_endpoint, "_probe_status", lambda url, **k: "error")
    res = kb_endpoint.resolve("rag", "http://legacy:9380", "legacy-key")
    assert res["mode"] == "unavailable"
    assert res["base_url"] == ""
    assert res["api_key"] == ""


def test_routes_kb_key_secret_mapping():
    from api import routes

    assert routes._rag_secret_env_vars("intellect-rag", "kb.key") == ["INTELLECT_KB_KEY"]
    assert routes._rag_save_env_var("intellect-rag", "KB_KEY") == "INTELLECT_KB_KEY"
    assert routes._rag_save_env_var("intellect-rag", "SERVER_API_KEY") == "INTELLECT_RAG_API_KEY"


def test_routes_direct_rag_paths_kb_aware(monkeypatch):
    from api import routes

    monkeypatch.setenv("INTELLECT_KB_URL", "https://host/intellect-kb")
    monkeypatch.setenv("INTELLECT_KB_KEY", "kb-secret")
    monkeypatch.setenv("INTELLECT_KB_TENANT", "tenant-a")
    monkeypatch.setattr(kb_endpoint, "_probe_status", lambda url, **k: "ok")

    assert routes._rag_direct_base_url() == "https://host/intellect-kb/kb/rag"
    assert routes._rag_direct_service_token() == "kb-secret"
    base, key = routes._intellect_rag_service_base("/tmp/does-not-exist")
    assert base == "https://host/intellect-kb/kb/rag"
    assert key == "kb-secret"
    headers = routes._rag_kb_auth_headers(user="member-1")
    assert headers["X-KB-Tenant"] == "tenant-a"
    assert headers["X-KB-User"] == "member-1"


def test_streaming_rag_credentials_kb_aware(monkeypatch):
    from api import streaming

    monkeypatch.setenv("INTELLECT_KB_URL", "https://host/intellect-kb")
    monkeypatch.setenv("INTELLECT_KB_KEY", "kb-secret")
    monkeypatch.setenv("INTELLECT_KB_TENANT", "tenant-a")
    monkeypatch.setenv("INTELLECT_TENANT_ID", "tenant-a")
    monkeypatch.setattr(kb_endpoint, "_probe_status", lambda url, **k: "ok")
    base, key, tenant = streaming._resolve_rag_service_credentials()
    assert base == "https://host/intellect-kb/kb/rag"
    assert key == "kb-secret"
    assert tenant == "tenant-a"
