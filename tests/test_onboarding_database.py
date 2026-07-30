"""Onboarding database step tests — PostgreSQL connection test, schema init, and OAuth seeding.

Tests the /api/onboarding/database/test and /api/onboarding/database/init endpoints
as well as the database section in /api/onboarding/status.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
import unittest.mock as mock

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


# ═══════════════════════════════════════════════════════════════════════════
# /api/onboarding/status — database section
# ═══════════════════════════════════════════════════════════════════════════


def test_onboarding_status_includes_database_section():
    """The onboarding status response must include a 'database' key."""
    data, status = get("/api/onboarding/status")
    assert status == 200
    assert "database" in data, data
    db = data["database"]
    assert isinstance(db, dict)
    assert "pg_deps_available" in db
    assert "pg_configured" in db
    assert "storage_backend" in db
    assert "defaults" in db
    defaults = db["defaults"]
    assert isinstance(defaults, dict)
    for key in ("host", "port", "database", "user"):
        assert key in defaults, f"defaults missing key: {key}"


def test_onboarding_database_section_has_required_fields():
    """Each database status field should be the expected type."""
    data, status = get("/api/onboarding/status")
    db = data["database"]
    assert isinstance(db["pg_deps_available"], bool)
    assert isinstance(db["pg_configured"], bool)
    assert isinstance(db["pg_connected"], bool)
    assert db["storage_backend"] in ("sqlite", "postgresql")
    assert isinstance(db["defaults"]["host"], str)
    assert isinstance(db["defaults"]["port"], int)
    assert db["defaults"]["port"] == 5432


# ═══════════════════════════════════════════════════════════════════════════
# /api/onboarding/database/test — Postgres connection test
# ═══════════════════════════════════════════════════════════════════════════


def test_database_test_requires_host_or_dsn():
    """POST with no connection parameters should return an error."""
    body = {}
    data, code = post("/api/onboarding/database/test", body)
    assert data.get("ok") is False
    # Response should have an error code field
    assert "error" in data or "message" in data


def test_database_test_with_nonexistent_host():
    """Connecting to a non-routable host should fail gracefully."""
    body = {
        "host": "10.255.255.1",
        "port": 5432,
        "database": "test",
        "user": "test",
        "password": "",
        "ssl_mode": "disable",
    }
    data, code = post("/api/onboarding/database/test", body)
    # Should fail — unreachable host
    assert data.get("ok") is False, f"Expected failure for unreachable host, got: {data}"
    assert "error" in data


def test_database_test_invalid_dsn_format():
    """A malformed DSN should fail."""
    body = {"dsn": "not-a-valid-dsn"}
    data, code = post("/api/onboarding/database/test", body)
    assert data.get("ok") is False


def test_database_test_with_dsn():
    """DSN mode should be accepted (will fail because no real PG, but should not crash)."""
    body = {"dsn": "postgresql://user:pass@localhost:5432/testdb"}
    data, code = post("/api/onboarding/database/test", body)
    # Will fail (no real PG), but endpoint should not 500
    assert code < 500, f"Got 5xx: {data}"
    assert "ok" in data


def test_database_test_with_field_mode():
    """Field mode should be accepted."""
    body = {
        "host": "localhost",
        "port": 5432,
        "database": "intellect",
        "user": "intellect",
        "password": "",
        "ssl_mode": "prefer",
    }
    data, code = post("/api/onboarding/database/test", body)
    # Should get a structured response, not a crash
    assert code < 500, f"Got 5xx: {data}"
    assert "ok" in data


def test_database_test_response_structure_on_failure():
    """Even on failure, the response should have a predictable structure."""
    body = {"host": "255.255.255.255", "port": 5432, "database": "x", "user": "x"}
    data, code = post("/api/onboarding/database/test", body)
    assert data.get("ok") is False
    assert "message" in data
    assert isinstance(data["message"], str)
    assert "error" in data


# ═══════════════════════════════════════════════════════════════════════════
# /api/onboarding/database/init — schema init + OAuth seeding
# ═══════════════════════════════════════════════════════════════════════════


def test_database_init_requires_host_or_dsn():
    """POST with no connection parameters should return an error."""
    body = {}
    data, code = post("/api/onboarding/database/init", body)
    assert data.get("ok") is False


def test_database_init_verify_only_mode():
    """verify_only=True should validate without writing."""
    body = {
        "host": "localhost",
        "port": 5432,
        "database": "nonexistent",
        "user": "test",
        "verify_only": True,
    }
    data, code = post("/api/onboarding/database/init", body)
    # Should return a structured error, not crash
    assert code < 500, f"Got 5xx: {data}"


def test_database_init_response_structure():
    """Response should have expected fields."""
    body = {
        "host": "255.255.255.255",
        "port": 5432,
        "database": "nonexistent",
        "user": "test",
    }
    data, code = post("/api/onboarding/database/init", body)
    assert "ok" in data
    if not data.get("ok"):
        assert "error" in data
    assert "message" in data


def test_database_init_handles_missing_deps_gracefully():
    """Even if pg deps are missing, init should not crash."""
    body = {"host": "localhost", "port": 5432, "database": "test", "user": "test"}
    data, code = post("/api/onboarding/database/init", body)
    # Should not 500
    assert code < 500, f"Got 5xx: {data}"
    assert isinstance(data, dict)


# ═══════════════════════════════════════════════════════════════════════════
# Unit tests — _onboarding_pg_deps_available
# ═══════════════════════════════════════════════════════════════════════════

# The api module requires Python 3.10+ (uses X | Y type syntax). Unit tests
# that import api.* directly must guard against older test-runner Pythons.
_can_import_api = sys.version_info >= (3, 10)
_skip_pre_310 = pytest.mark.skipif(
    not _can_import_api, reason="api module requires Python 3.10+"
)


@_skip_pre_310
def test_pg_deps_check_returns_bool():
    """_onboarding_pg_deps_available must return a boolean."""
    from api.onboarding import _onboarding_pg_deps_available

    result = _onboarding_pg_deps_available()
    assert isinstance(result, bool)


@_skip_pre_310
def test_pg_deps_check_does_not_throw():
    """_onboarding_pg_deps_available must never throw."""
    from api.onboarding import _onboarding_pg_deps_available

    try:
        _onboarding_pg_deps_available()
    except Exception as e:
        pytest.fail(f"_onboarding_pg_deps_available raised: {e}")


@_skip_pre_310
def test_build_onboarding_pg_dsn_from_fields():
    """DSN builder should produce correct DSNs from field inputs."""
    from api.onboarding import _build_onboarding_pg_dsn

    dsn = _build_onboarding_pg_dsn({
        "host": "db.example.com",
        "port": 5432,
        "database": "mydb",
        "user": "admin",
        "password": "secret",
        "ssl_mode": "require",
    })
    assert "postgresql://" in dsn
    assert "admin:secret" in dsn
    assert "db.example.com" in dsn
    assert ":5432" in dsn
    assert "mydb" in dsn
    assert "sslmode=require" in dsn


@_skip_pre_310
def test_build_onboarding_pg_dsn_from_dsn_string():
    """When dsn is passed directly, it should be returned as-is."""
    from api.onboarding import _build_onboarding_pg_dsn

    direct = "postgresql://u:p@host:9876/dbname"
    dsn = _build_onboarding_pg_dsn({"dsn": direct})
    assert dsn == direct


@_skip_pre_310
def test_build_onboarding_pg_dsn_defaults():
    """Missing fields should use documented defaults."""
    from api.onboarding import _build_onboarding_pg_dsn

    dsn = _build_onboarding_pg_dsn({})
    assert "localhost" in dsn
    assert "5432" in dsn
    assert "intellect" in dsn  # database name


@_skip_pre_310
def test_build_onboarding_pg_dsn_no_password():
    """When password is empty, it should not appear in the DSN."""
    from api.onboarding import _build_onboarding_pg_dsn

    dsn = _build_onboarding_pg_dsn({
        "host": "localhost",
        "user": "intellect",
        "password": "",
        "database": "test",
    })
    # Should not contain ":@" which indicates empty password
    assert "intellect:localhost" not in dsn
    assert "intellect@localhost" in dsn


# ═══════════════════════════════════════════════════════════════════════════
# Unit tests — _get_database_status
# ═══════════════════════════════════════════════════════════════════════════


@_skip_pre_310
def test_get_database_status_returns_expected_keys():
    """_get_database_status must return all expected keys."""
    from api.onboarding import _get_database_status, get_config

    cfg = get_config()
    status = _get_database_status(cfg)
    for key in (
        "pg_deps_available",
        "pg_configured",
        "pg_connected",
        "storage_backend",
        "defaults",
    ):
        assert key in status, f"Missing key: {key}"


@_skip_pre_310
def test_get_database_status_defaults_structure(monkeypatch):
    """The defaults block must include host, port, database, user."""
    import api.onboarding as onboarding

    monkeypatch.delenv("INTELLECT_PG_DSN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    onboarding._invalidate_db_status_cache()
    status = onboarding._get_database_status({"storage": {"backend": "postgresql"}})
    defaults = status["defaults"]
    assert defaults["host"] == "localhost"
    assert defaults["port"] == 5432
    assert defaults["database"] == "intellect"
    assert defaults["user"] == "intellect"


@_skip_pre_310
def test_get_database_status_defaults_follow_configured_dsn(monkeypatch):
    """Container DSNs must populate the form without exposing the password."""
    import api.onboarding as onboarding

    monkeypatch.setenv(
        "INTELLECT_PG_DSN",
        "postgresql://docker%2Duser:secret@postgres:5544/team%2Ddb",
    )
    onboarding._invalidate_db_status_cache()

    status = onboarding._get_database_status({"storage": {"backend": "postgresql"}})

    assert status["defaults"] == {
        "host": "postgres",
        "port": 5544,
        "database": "team-db",
        "user": "docker-user",
    }
    assert "password" not in status["defaults"]
    onboarding._invalidate_db_status_cache()


@_skip_pre_310
def test_resolve_onboarding_pg_dsn_can_reuse_server_configuration(monkeypatch):
    """Schema initialization can reuse a container DSN without browser secrets."""
    from api.onboarding import _resolve_onboarding_pg_dsn

    configured = "postgresql://intellect:secret@postgres:5432/intellect"
    monkeypatch.setenv("INTELLECT_PG_DSN", configured)

    assert _resolve_onboarding_pg_dsn({"use_existing": True}, {}) == configured


# ═══════════════════════════════════════════════════════════════════════════
# Unit tests — _seed_builtin_oauth_providers
# ═══════════════════════════════════════════════════════════════════════════


@_skip_pre_310
def test_seed_builtin_oauth_handles_missing_agent():
    """When agent is not importable, _seed_builtin_oauth_providers should return 0."""
    from api.onboarding import _seed_builtin_oauth_providers

    # Use a mock store that has no real connection
    store = mock.MagicMock()
    store._conn = None
    result = _seed_builtin_oauth_providers(store)
    assert isinstance(result, int)


@_skip_pre_310
def test_seed_builtin_oauth_smoke():
    """Smoke test: call _seed_builtin_oauth_providers with a minimal mock and ensure no crash."""
    from api.onboarding import _seed_builtin_oauth_providers

    store = mock.MagicMock()
    store._conn = None
    try:
        result = _seed_builtin_oauth_providers(store)
        assert isinstance(result, int)
    except Exception as e:
        pytest.fail(f"_seed_builtin_oauth_providers raised: {e}")
