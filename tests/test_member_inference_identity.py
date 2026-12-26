"""Member inference identity (B4 refresh / B5 streaming injection).

Hermetic: the store, token storage and HTTP refresh are all monkeypatched, so
no PostgreSQL or IdP is needed.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from tests.agent_gate import requires_team

AGENT_ROOT = Path(os.environ.get("INTELLECT_AGENT_ROOT", "/workspace/intellect-team"))
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

import api.members as members  # noqa: E402
import api.streaming as streaming  # noqa: E402

CONFIG = {
    "members": {
        "inference": {
            "identity_mode": "token",
            "base_url": "https://ai.wust.edu.cn/aistack/v1",
            "required_scope": "inference:invoke",
        }
    }
}


def _config(mode: str, **extra) -> dict:
    inference = {"identity_mode": mode, "base_url": "https://aistack/v1"}
    inference.update(extra)
    return {"members": {"inference": inference}}


@pytest.fixture
def patched(monkeypatch):
    """Patch provider lookup + token storage; returns a recorder dict."""
    calls: dict = {"stored": [], "deleted": [], "row": None}
    monkeypatch.setattr(members, "_member_login_provider_id", lambda store, mid: "wust-sso")
    monkeypatch.setattr(
        members, "_load_config", lambda: CONFIG
    )

    from agent.oauth import storage as oauth_storage

    monkeypatch.setattr(
        oauth_storage,
        "load_member_oauth_token",
        lambda provider_id, store, mid: calls["row"],
    )
    monkeypatch.setattr(
        oauth_storage,
        "store_oauth_token",
        lambda *a, **kw: calls["stored"].append((a, kw)),
    )
    monkeypatch.setattr(
        oauth_storage,
        "delete_member_oauth_token",
        lambda *a, **kw: calls["deleted"].append((a, kw)),
    )
    return calls


def _row(*, expires_in: float = 3600, scope: str = "inference:invoke", refresh="r1"):
    return {
        "access_token": "access-token",
        "refresh_token": refresh,
        "scope": scope,
        "expires_at": time.time() + expires_in,
    }


def test_settings_defaults_to_off() -> None:
    settings = members._inference_settings({"members": {}})
    assert settings["mode"] == "off"
    assert settings["required_scope"] == "inference:invoke"


def test_scope_check_accepts_lists_and_commas() -> None:
    assert members._scope_has("openid inference:invoke", "inference:invoke")
    assert members._scope_has("openid,inference:invoke", "inference:invoke")
    assert members._scope_has(["openid", "inference:invoke"], "inference:invoke")
    assert not members._scope_has("openid", "inference:invoke")


def test_mode_off_never_touches_storage(monkeypatch) -> None:
    monkeypatch.setattr(
        members, "_store", lambda: pytest.fail("store must not be opened")
    )
    result = members.resolve_member_inference_credentials(
        "m1", config=_config("off")
    )
    assert result["mode"] == "off"
    assert result["status"] == "disabled"
    assert result["use_token"] is False


@requires_team
def test_allowlist_excludes_member(patched) -> None:
    result = members.resolve_member_inference_credentials(
        "m1", config=_config("token", include_member_ids=["m2"]), store=object()
    )
    assert result["status"] == "not_included"
    assert result["use_token"] is False


@requires_team
def test_require_mode_ignores_stale_allowlist(patched) -> None:
    """Allowlist is a token-mode gray-release aid, not a require-mode gate."""
    patched["row"] = _row()
    result = members.resolve_member_inference_credentials(
        "m1", config=_config("require", include_member_ids=["m2"]), store=object()
    )
    assert result["status"] == "ready"
    assert result["use_token"] is True


@requires_team
def test_logout_race_aborts_refresh(patched, monkeypatch) -> None:
    """Row deleted between read and refresh (logout) must not be resurrected."""
    patched["row"] = _row(expires_in=-10)
    monkeypatch.setattr(members, "_oauth_engine", lambda config, store: object())

    from agent.oauth import login_flow

    monkeypatch.setattr(
        login_flow,
        "refresh_login_token",
        lambda *a, **k: pytest.fail("must not refresh after logout"),
    )
    # First read (outer) sees the row; the in-lock re-read sees it gone.
    calls = {"n": 0}

    def _load(provider_id, store, mid):
        calls["n"] += 1
        return patched["row"] if calls["n"] == 1 else None

    from agent.oauth import storage as oauth_storage

    monkeypatch.setattr(oauth_storage, "load_member_oauth_token", _load)

    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object()
    )
    assert result["status"] == "refresh_failed"
    assert not patched["stored"]


@requires_team
def test_missing_token(patched) -> None:
    patched["row"] = None
    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object()
    )
    assert result["status"] == "missing_token"


@requires_team
def test_scope_missing_blocks_injection(patched) -> None:
    patched["row"] = _row(scope="openid profile")
    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object()
    )
    assert result["status"] == "scope_missing"
    assert "inference:invoke" in result["reason"]


@requires_team
def test_valid_token_is_used(patched) -> None:
    patched["row"] = _row()
    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object()
    )
    assert result["status"] == "ready"
    assert result["use_token"] is True
    assert result["access_token"] == "access-token"
    assert result["base_url"] == "https://ai.wust.edu.cn/aistack/v1"


@requires_team
def test_expired_without_refresh(patched) -> None:
    patched["row"] = _row(expires_in=-10, refresh="")
    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object()
    )
    assert result["status"] == "expired"
    assert result["use_token"] is False


@requires_team
def test_status_probe_does_not_refresh(patched, monkeypatch) -> None:
    patched["row"] = _row(expires_in=-10)
    monkeypatch.setattr(
        members, "_refresh_member_inference_token", lambda *a, **k: pytest.fail("no refresh")
    )
    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object(), allow_refresh=False
    )
    assert result["status"] == "expired"


@requires_team
def test_refresh_success_persists_and_uses_new_token(patched, monkeypatch) -> None:
    patched["row"] = _row(expires_in=-10)
    monkeypatch.setattr(members, "_oauth_engine", lambda config, store: object())

    from agent.oauth import login_flow

    monkeypatch.setattr(
        login_flow,
        "refresh_login_token",
        lambda engine, provider_id, refresh: (
            {"access_token": "fresh", "refresh_token": "r2", "expires_in": 3600},
            "",
        ),
    )
    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object()
    )
    assert result["status"] == "refreshed"
    assert result["access_token"] == "fresh"
    assert patched["stored"], "refreshed token must be written back"
    assert patched["stored"][0][1]["refresh_token"] == "r2"


@requires_team
def test_refresh_omitting_scope_and_expiry_keeps_prior_values(patched, monkeypatch) -> None:
    """RFC 6749 §5.1: optional scope/expires_in must not wipe stored state."""
    patched["row"] = _row(expires_in=-10, scope="openid inference:invoke")
    monkeypatch.setattr(members, "_oauth_engine", lambda config, store: object())

    from agent.oauth import login_flow

    monkeypatch.setattr(
        login_flow,
        "refresh_login_token",
        lambda *a, **k: ({"access_token": "fresh"}, ""),
    )
    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object()
    )
    assert result["status"] == "refreshed"
    kwargs = patched["stored"][0][1]
    assert kwargs["scope"] == "openid inference:invoke"
    assert kwargs["expires_in"] == 3600


@requires_team
def test_refresh_invalid_grant_requires_relogin(patched, monkeypatch) -> None:
    patched["row"] = _row(expires_in=-10)
    monkeypatch.setattr(members, "_oauth_engine", lambda config, store: object())

    from agent.oauth import login_flow

    monkeypatch.setattr(
        login_flow,
        "refresh_login_token",
        lambda engine, provider_id, refresh: (None, "invalid_grant: expired"),
    )
    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object()
    )
    assert result["status"] == "reauth_required"
    assert patched["deleted"], "dead refresh token must be deleted"


@requires_team
def test_refresh_transport_error_is_retryable(patched, monkeypatch) -> None:
    patched["row"] = _row(expires_in=-10)
    monkeypatch.setattr(members, "_oauth_engine", lambda config, store: object())
    attempts = {"n": 0}

    from agent.oauth import login_flow

    def _refresh(engine, provider_id, refresh):
        attempts["n"] += 1
        return None, "connection reset"

    monkeypatch.setattr(login_flow, "refresh_login_token", _refresh)
    monkeypatch.setattr(members.time, "sleep", lambda *_a: None)

    result = members.resolve_member_inference_credentials(
        "m1", config=CONFIG, store=object()
    )
    assert result["status"] == "refresh_failed"
    assert attempts["n"] == 2  # one retry
    assert not patched["deleted"]


# ── B5: streaming env injection ────────────────────────────────────────────


def test_apply_identity_overrides_static_key(monkeypatch) -> None:
    monkeypatch.setattr(
        members,
        "resolve_member_inference_credentials",
        lambda mid: {
            "mode": "token",
            "status": "ready",
            "use_token": True,
            "access_token": "user-token",
            "base_url": "https://aistack/v1",
        },
    )
    env = {"AGENT_API_KEY": "shared-key", "AGENT_BASE_URL": "https://legacy/v1"}
    assert streaming._apply_member_inference_identity(env, "m1") is None
    assert env["AGENT_API_KEY"] == "user-token"
    assert env["AGENT_BASE_URL"] == "https://aistack/v1"


def test_require_mode_without_token_returns_error(monkeypatch) -> None:
    monkeypatch.setattr(
        members,
        "resolve_member_inference_credentials",
        lambda mid: {
            "mode": "require",
            "status": "missing_token",
            "use_token": False,
            "access_token": "",
            "base_url": "https://aistack/v1",
        },
    )
    env = {"AGENT_API_KEY": "shared-key"}
    error = streaming._apply_member_inference_identity(env, "m1")
    assert error and "重新" in error
    assert env["AGENT_API_KEY"] == "shared-key"  # never half-applied


def test_token_mode_falls_back_to_shared_key(monkeypatch) -> None:
    monkeypatch.setattr(
        members,
        "resolve_member_inference_credentials",
        lambda mid: {
            "mode": "token",
            "status": "missing_token",
            "use_token": False,
            "access_token": "",
            "base_url": "https://aistack/v1",
        },
    )
    env = {"AGENT_API_KEY": "shared-key"}
    assert streaming._apply_member_inference_identity(env, "m1") is None
    assert env["AGENT_API_KEY"] == "shared-key"


def test_no_member_id_is_a_noop() -> None:
    env = {"AGENT_API_KEY": "shared-key"}
    assert streaming._apply_member_inference_identity(env, None) is None
    assert env["AGENT_API_KEY"] == "shared-key"
