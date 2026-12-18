"""MOD-1 regression tests: live model cache scoping/fail-closed and SSRF guard."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from urllib.parse import urlparse

import pytest

REPO = Path(__file__).resolve().parent.parent


def _install_provider_model_ids(monkeypatch, fn):
    intellect_cli = types.ModuleType("intellect_cli")
    intellect_cli.__path__ = []
    models = types.ModuleType("intellect_cli.models")
    models.provider_model_ids = fn
    monkeypatch.setitem(sys.modules, "intellect_cli", intellect_cli)
    monkeypatch.setitem(sys.modules, "intellect_cli.models", models)


def _patch_routes(monkeypatch, cfg):
    import api.config as config
    import api.profiles as profiles
    import api.routes as routes

    routes._clear_live_models_cache()
    monkeypatch.setattr(routes, "j", lambda _h, payload, status=200, extra_headers=None: payload)
    monkeypatch.setattr(config, "get_config", lambda: cfg)
    monkeypatch.setattr(config, "_resolve_provider_alias", lambda provider: provider)
    monkeypatch.setattr(profiles, "get_active_profile_name", lambda: "default")
    return routes


def test_cache_key_includes_credential_and_member(monkeypatch):
    routes = _patch_routes(monkeypatch, {"model": {"provider": "openai", "api_key": "sk-a"}})
    calls = []
    _install_provider_model_ids(monkeypatch, lambda p: (calls.append(1), ["openai/m"])[1])
    parsed = urlparse("/api/models/live?provider=openai")
    routes._handle_live_models(object(), parsed)
    routes._handle_live_models(object(), parsed)
    assert len(calls) == 1

    # Rotating the API key changes the cache key -> refetch.
    routes._clear_live_models_cache()
    monkeypatch.setattr(
        routes, "_live_models_credential_fingerprint", lambda provider, cfg=None: "cred-b"
    )
    routes._handle_live_models(object(), parsed)
    routes._handle_live_models(object(), parsed)
    assert len(calls) == 2

    # Different member id isolates cache entries.
    routes._clear_live_models_cache()
    monkeypatch.setattr(routes, "_live_models_cache_key", lambda provider, cfg=None, member_id="local": ("default", member_id, provider, "c"))
    monkeypatch.setattr(
        "api.members.resolve_member_id", lambda handler, parsed: "member-a"
    )
    routes._handle_live_models(object(), parsed)
    assert len(calls) == 3


def test_profile_resolution_error_disables_cache_fail_closed(monkeypatch):
    import api.profiles as profiles
    import api.routes as routes

    routes._clear_live_models_cache()
    monkeypatch.setattr(routes, "j", lambda _h, payload, status=200, extra_headers=None: payload)
    import api.config as config

    monkeypatch.setattr(config, "get_config", lambda: {"model": {"provider": "openai"}})
    monkeypatch.setattr(config, "_resolve_provider_alias", lambda p: p)

    def boom():
        raise RuntimeError("profile state unavailable")

    monkeypatch.setattr(profiles, "get_active_profile_name", boom)
    assert routes._active_profile_for_live_models_cache() is None
    assert routes._live_models_cache_key("openai", cfg={}) is None
    calls = []
    _install_provider_model_ids(monkeypatch, lambda p: (calls.append(1), ["openai/m"])[1])
    parsed = urlparse("/api/models/live?provider=openai")
    routes._handle_live_models(object(), parsed)
    routes._handle_live_models(object(), parsed)
    assert len(calls) == 2, "cache must be skipped when profile cannot be resolved"
    assert len(routes._LIVE_MODELS_CACHE) == 0


def test_ssrf_guard_rejects_metadata_redirects_and_bad_schemes(monkeypatch):
    from api import live_models_guard as guard

    monkeypatch.setattr(
        guard.socket,
        "getaddrinfo",
        lambda host, port, type=None: [(2, 1, 6, "", ("169.254.169.254", port))],
    )
    with pytest.raises(guard.ModelEndpointError):
        guard.validate_models_endpoint("http://169.254.169.254/latest/meta-data")

    for bad in (
        "file:///etc/passwd",
        "ftp://example.com/v1/models",
        "https://user:pass@example.com/v1/models",
        "http://metadata.google.internal/v1/models",
        "",
    ):
        with pytest.raises(guard.ModelEndpointError):
            guard.validate_models_endpoint(bad)

    # Non-metadata public IP passes.
    monkeypatch.setattr(
        guard.socket,
        "getaddrinfo",
        lambda host, port, type=None: [(2, 1, 6, "", ("93.184.216.34", port))],
    )
    assert guard.validate_models_endpoint("https://api.example.com/v1/models") == (
        "https://api.example.com/v1/models"
    )
    # Private/loopback endpoints are denied by default and require explicit
    # opt-in for local inference.
    monkeypatch.setattr(
        guard.socket,
        "getaddrinfo",
        lambda host, port, type=None: [(2, 1, 6, "", ("127.0.0.1", port))],
    )
    monkeypatch.delenv("INTELLECT_WEBUI_MODELS_ALLOW_PRIVATE", raising=False)
    with pytest.raises(guard.ModelEndpointError):
        guard.validate_models_endpoint("http://localhost:1234/v1/models")
    monkeypatch.setenv("INTELLECT_WEBUI_MODELS_ALLOW_PRIVATE", "1")
    assert guard.validate_models_endpoint("http://localhost:1234/v1/models").startswith("http://localhost")
    monkeypatch.setenv("INTELLECT_WEBUI_MODELS_ALLOW_PRIVATE", "0")
    with pytest.raises(guard.ModelEndpointError):
        guard.validate_models_endpoint("http://localhost:1234/v1/models")

    # Metadata IPv6 ULA and CGNAT/shared address space are always rejected,
    # even when private endpoints are explicitly allowed.
    monkeypatch.setenv("INTELLECT_WEBUI_MODELS_ALLOW_PRIVATE", "1")
    for addr, verdict in (
        ("fd00:ec2::254", True),
        ("100.64.0.1", True),
        ("fd00::1", True),
        ("10.1.2.3", False),
        ("192.168.1.10", False),
    ):
        family = 10 if ":" in addr else 2
        monkeypatch.setattr(
            guard.socket,
            "getaddrinfo",
            lambda host, port, type=None, _a=addr, _f=family: [(_f, 1, 6, "", (_a, port))],
        )
        if verdict:
            with pytest.raises(guard.ModelEndpointError):
                guard.validate_models_endpoint("http://internal.example/v1/models")
        else:
            assert guard.validate_models_endpoint(
                "http://internal.example/v1/models"
            ) == "http://internal.example/v1/models"


def test_safe_fetch_refuses_redirects(monkeypatch):
    from api import live_models_guard as guard
    import urllib.error

    monkeypatch.setattr(
        guard.socket,
        "getaddrinfo",
        lambda host, port, type=None: [(2, 1, 6, "", ("93.184.216.34", port))],
    )

    class Opener:
        def open(self, request, timeout=8):
            raise urllib.error.HTTPError(request.full_url, 302, "Found", {}, None)

    monkeypatch.setattr(guard.urllib.request, "build_opener", lambda *a, **k: Opener())
    with pytest.raises(guard.ModelEndpointError) as exc:
        guard.safe_models_fetch_json("https://api.example.com/v1/models")
    assert "redirect" in str(exc.value).lower() or "302" in str(exc.value)


def test_wiring_and_contract_docs():
    routes = (REPO / "api" / "routes.py").read_text(encoding="utf-8")
    config = (REPO / "api" / "config.py").read_text(encoding="utf-8")
    doc = (REPO / "docs" / "model-identity-contract.md").read_text(encoding="utf-8")
    assert "safe_models_fetch_json" in routes
    assert routes.count("_clear_live_models_cache()") >= 5
    assert "_clear_live_models_cache()" in config
    assert "_LIVE_MODELS_CACHE" in doc
    assert "credential_fingerprint" in doc
    assert "SSRF" in doc
    assert "Provider / Model" in doc or "Provider" in doc
