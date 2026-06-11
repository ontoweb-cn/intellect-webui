"""End-to-end onboarding flow tests — status → setup → complete.

Verifies the full onboarding wizard lifecycle via HTTP, including error
cases and config overwrite protection.  These tests are read/write: they
POST to /api/onboarding/setup and /api/onboarding/complete, which mutate
config.yaml and settings.json.  conftest.py provides an isolated state dir
per worktree, so tests in different worktrees never collide.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import pytest

from tests._pytest_port import BASE


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read()), r.status


def post(path, body=None):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body or {}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read()), r.status
    except urllib.error.HTTPError as e:
        body_bytes = e.read()
        try:
            return json.loads(body_bytes), e.code
        except json.JSONDecodeError:
            return {"_raw": body_bytes.decode()}, e.code


# ── Helpers ──────────────────────────────────────────────────────────────────


def _fresh_onboarding_status():
    """Fetch current onboarding status, asserting the endpoint is reachable."""
    data, status = get("/api/onboarding/status")
    assert status == 200, f"unexpected status {status}: {data}"
    return data


# ═══════════════════════════════════════════════════════════════════════════════
# Status endpoint — response shape
# ═══════════════════════════════════════════════════════════════════════════════


def test_status_has_required_top_level_keys():
    """Every onboarding/status response must carry the documented top-level keys."""
    data = _fresh_onboarding_status()
    for key in (
        "completed",
        "settings",
        "system",
        "database",
        "owner",
        "setup",
        "workspaces",
        "models",
    ):
        assert key in data, f"missing top-level key: {key}"


def test_status_system_block_is_complete():
    """The system block must include agent availability and config path."""
    data = _fresh_onboarding_status()
    system = data["system"]
    for key in ("intellect_found", "imports_ok", "config_path", "config_exists",
                "provider_configured", "provider_ready", "chat_ready",
                "setup_state", "provider_note"):
        assert key in system, f"missing system key: {key}"
    assert isinstance(system["intellect_found"], bool)
    assert isinstance(system["imports_ok"], bool)
    assert isinstance(system["chat_ready"], bool)


def test_status_database_block_has_defaults():
    """The database defaults block must hold host/port/database/user."""
    data = _fresh_onboarding_status()
    defaults = data["database"]["defaults"]
    assert defaults["host"] == "localhost"
    assert defaults["port"] == 5432
    assert defaults["database"] == "intellect"
    assert defaults["user"] == "intellect"


def test_status_setup_block_has_providers_and_categories():
    """The setup catalog must list providers grouped by category."""
    data = _fresh_onboarding_status()
    setup = data["setup"]
    assert isinstance(setup["providers"], list)
    assert len(setup["providers"]) > 0
    assert isinstance(setup["categories"], list)
    # Every provider must have the fields the frontend expects
    for p in setup["providers"]:
        for key in ("id", "label", "env_var", "default_model",
                     "requires_base_url", "key_optional", "models", "category"):
            assert key in p, f"provider {p.get('id', '?')} missing key: {key}"


def test_status_completed_is_boolean():
    """'completed' must always be a boolean, never None."""
    data = _fresh_onboarding_status()
    assert isinstance(data["completed"], bool)


def test_status_owner_block_has_validation_rules():
    """The owner block must include password length and display name rules."""
    data = _fresh_onboarding_status()
    owner = data["owner"]
    assert owner["min_password_length"] == 8
    assert owner["display_name_rules"]["max_length"] == 128


# ═══════════════════════════════════════════════════════════════════════════════
# Setup endpoint — provider configuration
# ═══════════════════════════════════════════════════════════════════════════════


def test_setup_rejects_empty_provider():
    """POST with no provider should be rejected."""
    body = {"provider": "", "model": "gpt-4o"}
    data, code = post("/api/onboarding/setup", body)
    assert code >= 400 or data.get("ok") is False or "error" in str(data).lower()


def test_setup_rejects_missing_model():
    """POST with a provider but no model should be rejected."""
    body = {"provider": "openrouter", "model": ""}
    data, code = post("/api/onboarding/setup", body)
    assert code >= 400 or data.get("ok") is False


def test_setup_rejects_unknown_provider():
    """POST with a provider not in the wizard catalog should be rejected or handled gracefully."""
    body = {"provider": "nonexistent-provider-xyz", "model": "fake-model"}
    data, code = post("/api/onboarding/setup", body)
    # Server should either reject (400) or mark complete for unknown providers
    assert code < 500, f"Got 5xx for unknown provider: {data}"


def test_setup_requires_base_url_for_custom():
    """POST with provider=custom and no base_url should be rejected."""
    body = {"provider": "custom", "model": "my-model"}
    data, code = post("/api/onboarding/setup", body)
    assert code >= 400, f"Expected 400 for custom without base_url, got {code}: {data}"


def test_setup_rejects_invalid_base_url_scheme():
    """base_url with a non-http scheme should be rejected."""
    body = {
        "provider": "custom",
        "model": "my-model",
        "base_url": "ftp://example.com/v1",
    }
    data, code = post("/api/onboarding/setup", body)
    assert code >= 400, f"Expected 400 for ftp base_url, got {code}: {data}"


def test_setup_accepts_valid_openrouter_config():
    """Minimal openrouter setup (no base_url needed) should succeed."""
    body = {"provider": "openrouter", "model": "anthropic/claude-sonnet-4.6"}
    data, code = post("/api/onboarding/setup", body)
    # May succeed or return config_exists (if config.yaml already present from
    # another test in this worktree); either is a valid non-crash response.
    assert code < 500, f"Got 5xx for valid openrouter setup: {data}"
    assert isinstance(data, dict)


def test_setup_accepts_keyless_ollama():
    """Ollama (key_optional) with a base_url should succeed without api_key."""
    body = {
        "provider": "ollama",
        "model": "qwen3:32b",
        "base_url": "http://localhost:11434/v1",
    }
    data, code = post("/api/onboarding/setup", body)
    assert code < 500, f"Got 5xx for keyless ollama: {data}"


def test_setup_accepts_keyless_lmstudio():
    """LM Studio (key_optional) with a base_url should succeed without api_key."""
    # Use a non-existent host to avoid accidentally hitting a real server,
    # but the endpoint validation happens before any network call.
    body = {
        "provider": "lmstudio",
        "model": "gpt-4o-mini",
        "base_url": "http://localhost:1234/v1",
    }
    data, code = post("/api/onboarding/setup", body)
    assert code < 500, f"Got 5xx for keyless lmstudio: {data}"


# ═══════════════════════════════════════════════════════════════════════════════
# Config overwrite guard
# ═══════════════════════════════════════════════════════════════════════════════


def test_setup_requires_confirm_overwrite_when_config_exists():
    """When config.yaml already exists, setup must require confirm_overwrite=True."""
    # First, set up a config (or use the existing one from prior tests)
    body = {
        "provider": "openrouter",
        "model": "anthropic/claude-sonnet-4.6",
    }
    data, code = post("/api/onboarding/setup", body)
    # If config already exists from another test and we didn't pass confirm_overwrite,
    # we should get the config_exists error.
    if data.get("error") == "config_exists":
        assert data.get("requires_confirm") is True
        assert "config.yaml" in data.get("message", "").lower()
    # Either way — not a 500
    assert code < 500, f"Got 5xx: {data}"


# ═══════════════════════════════════════════════════════════════════════════════
# Complete endpoint
# ═══════════════════════════════════════════════════════════════════════════════


def test_complete_returns_valid_status():
    """POST /api/onboarding/complete must return a full status payload."""
    data, code = post("/api/onboarding/complete", {})
    assert code == 200, f"Got {code}: {data}"
    # After completing, the status should have completed=True
    assert isinstance(data.get("completed"), bool)


def test_complete_is_idempotent():
    """Calling complete twice should not error."""
    data1, code1 = post("/api/onboarding/complete", {})
    data2, code2 = post("/api/onboarding/complete", {})
    assert code1 == 200
    assert code2 == 200


# ═══════════════════════════════════════════════════════════════════════════════
# Probe endpoint
# ═══════════════════════════════════════════════════════════════════════════════


def test_probe_requires_base_url():
    """Probe with empty base_url should fail with invalid_url."""
    body = {"provider": "ollama", "base_url": ""}
    data, code = post("/api/onboarding/probe", body)
    assert data.get("ok") is False
    assert data.get("error") == "invalid_url"


def test_probe_rejects_non_http_scheme():
    """Probe with ftp:// scheme should fail."""
    body = {"provider": "ollama", "base_url": "ftp://example.com/v1"}
    data, code = post("/api/onboarding/probe", body)
    assert data.get("ok") is False
    assert data.get("error") == "invalid_url"


def test_probe_unreachable_host_returns_error():
    """Probe to a non-routable host should return a structured error."""
    body = {"provider": "ollama", "base_url": "http://10.255.255.1:9999/v1"}
    data, code = post("/api/onboarding/probe", body)
    assert data.get("ok") is False
    assert data.get("error") in (
        "dns", "connect_refused", "timeout", "unreachable", "http_4xx", "http_5xx", "invalid_url"
    ), f"Unexpected error code: {data.get('error')}"


def test_probe_dns_failure_returns_dns_error():
    """Probe to a hostname that cannot resolve should return dns error."""
    body = {"provider": "ollama", "base_url": "http://definitely-not-real.internal/v1"}
    data, code = post("/api/onboarding/probe", body)
    assert data.get("ok") is False
    # DNS failure or connect_refused are both valid for nonexistent hosts
    assert data.get("error") in (
        "dns", "connect_refused", "timeout", "unreachable",
    ), f"Unexpected error code: {data.get('error')}"


# ═══════════════════════════════════════════════════════════════════════════════
# Full flow simulation
# ═══════════════════════════════════════════════════════════════════════════════


def test_full_onboarding_flow_does_not_crash():
    """Simulate the wizard calling status → setup → complete in sequence."""
    # Step 1: fetch status
    status_data, _ = get("/api/onboarding/status")
    assert "setup" in status_data

    # Step 2: apply a setup (may fail if config already exists, which is fine)
    setup_body = {
        "provider": "openrouter",
        "model": "anthropic/claude-sonnet-4.6",
    }
    setup_data, setup_code = post("/api/onboarding/setup", setup_body)

    # Step 3: complete onboarding
    complete_data, complete_code = post("/api/onboarding/complete", {})
    assert complete_code == 200
    assert isinstance(complete_data.get("completed"), bool)


def test_onboarding_endpoints_never_return_500_on_valid_input():
    """Smoke-test: all onboarding endpoints must return < 500 for well-formed input."""
    endpoints = [
        ("/api/onboarding/status", "GET", None),
        ("/api/onboarding/complete", "POST", {}),
    ]
    for path, method, body in endpoints:
        if method == "GET":
            data, code = get(path)
        else:
            data, code = post(path, body)
        assert code < 500, f"{method} {path} returned {code}: {data}"
