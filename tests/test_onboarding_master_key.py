"""Tests for §4.4 full version — onboarding INTELLECT_SECRET_KEY provisioning.

api/onboarding.py: ensure_master_key() resolution (env → .env → generate),
never-clobber semantics, and _master_key_status_safe() mapping.

Team modules are faked via sys.modules injection (mirroring
tests/test_provider_store.py) except in the contract test at the bottom,
which exercises the REAL intellect_cli.secret_crypto when the sibling
intellect-team checkout is present.
"""

import base64
import sys
import types
from pathlib import Path

import pytest

import api.onboarding as onboarding


@pytest.fixture(autouse=True)
def _scrub_key_env(monkeypatch):
    monkeypatch.delenv("INTELLECT_SECRET_KEY", raising=False)


def _fake_secret_crypto(monkeypatch, status="unset"):
    """Inject a fake intellect_cli.secret_crypto with a controllable status."""
    sc_mod = types.ModuleType("intellect_cli.secret_crypto")
    sc_mod.master_key_status = lambda: status
    cli_mod = sys.modules.get("intellect_cli") or types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.secret_crypto", sc_mod)
    return sc_mod


# ── ensure_master_key ────────────────────────────────────────────────────────


def test_generates_persists_and_activates(tmp_path, monkeypatch):
    _fake_team = _fake_secret_crypto(monkeypatch, status="unset")
    monkeypatch.setattr(
        onboarding, "_get_active_intellect_home", lambda: tmp_path
    )
    written = {}
    monkeypatch.setattr(
        onboarding, "_write_env_file",
        lambda path, kv: written.update(kv),
    )

    result = onboarding.ensure_master_key()

    assert result["status"] == "ok"
    assert result["generated"] is True
    assert result["source"] == "generated"
    # The key material is never exposed through the result…
    assert "INTELLECT_SECRET_KEY" not in str(result)
    key = written["INTELLECT_SECRET_KEY"]
    # …but it is persisted to .env and activated for this process.
    assert key and "=" not in key  # URL_SAFE_NO_PAD — no padding chars
    assert len(base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))) == 32
    import os
    assert os.environ["INTELLECT_SECRET_KEY"] == key


def test_existing_env_key_untouched(tmp_path, monkeypatch):
    _fake_secret_crypto(monkeypatch, status="ok")
    monkeypatch.setattr(onboarding, "_get_active_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(
        onboarding, "_write_env_file",
        lambda path, kv: pytest.fail("must never write .env when key exists"),
    )

    result = onboarding.ensure_master_key()

    assert result == {"status": "ok", "generated": False, "source": "env"}


def test_invalid_env_key_reported_never_clobbered(tmp_path, monkeypatch):
    _fake_secret_crypto(monkeypatch, status="invalid")
    monkeypatch.setattr(onboarding, "_get_active_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(
        onboarding, "_write_env_file",
        lambda path, kv: pytest.fail("must never overwrite an operator-set key"),
    )

    result = onboarding.ensure_master_key()

    assert result["status"] == "invalid"
    assert result["generated"] is False


def test_dotenv_key_loaded_without_regenerating(tmp_path, monkeypatch):
    statuses = iter(["unset", "ok"])  # before / after os.environ is populated
    sc_mod = types.ModuleType("intellect_cli.secret_crypto")
    sc_mod.master_key_status = lambda: next(statuses)
    cli_mod = sys.modules.get("intellect_cli") or types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.secret_crypto", sc_mod)

    (tmp_path / ".env").write_text("INTELLECT_SECRET_KEY=from-file\n")
    monkeypatch.setattr(onboarding, "_get_active_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(
        onboarding, "_write_env_file",
        lambda path, kv: pytest.fail("key already in .env — no write expected"),
    )

    result = onboarding.ensure_master_key()

    assert result == {"status": "ok", "generated": False, "source": "dotenv"}
    import os
    assert os.environ["INTELLECT_SECRET_KEY"] == "from-file"


def test_dotenv_invalid_key_reported(tmp_path, monkeypatch):
    statuses = iter(["unset", "invalid"])
    sc_mod = types.ModuleType("intellect_cli.secret_crypto")
    sc_mod.master_key_status = lambda: next(statuses)
    cli_mod = sys.modules.get("intellect_cli") or types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.secret_crypto", sc_mod)

    (tmp_path / ".env").write_text("INTELLECT_SECRET_KEY=!!!bad!!!\n")
    monkeypatch.setattr(onboarding, "_get_active_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(
        onboarding, "_write_env_file",
        lambda path, kv: pytest.fail("invalid .env key must not be replaced"),
    )

    result = onboarding.ensure_master_key()

    assert result["status"] == "invalid"
    assert result["generated"] is False


def test_unavailable_without_team_crypto(monkeypatch):
    monkeypatch.setitem(sys.modules, "intellect_cli.secret_crypto", None)
    assert onboarding.ensure_master_key() == {
        "status": "unavailable", "generated": False,
    }


def test_persist_failure_reported_not_raised(tmp_path, monkeypatch):
    _fake_secret_crypto(monkeypatch, status="unset")
    monkeypatch.setattr(onboarding, "_get_active_intellect_home", lambda: tmp_path)

    def boom(path, kv):
        raise OSError("read-only filesystem")

    monkeypatch.setattr(onboarding, "_write_env_file", boom)

    result = onboarding.ensure_master_key()

    assert result["status"] == "error"
    assert result["generated"] is False


def test_write_failure_leaves_no_ephemeral_key_in_env(tmp_path, monkeypatch):
    """A mid-write failure of the REAL _write_env_file must not leave the
    generated key in os.environ: _write_env_file activates env vars before
    the atomic file write, so without cleanup this process would encrypt DB
    secrets with a key that vanishes on restart (rows become undecryptable).
    """
    import os

    _fake_secret_crypto(monkeypatch, status="unset")
    monkeypatch.setattr(onboarding, "_get_active_intellect_home", lambda: tmp_path)

    def boom_replace(src, dst):
        raise OSError("simulated atomic-replace failure")

    monkeypatch.setattr(os, "replace", boom_replace)

    result = onboarding.ensure_master_key()

    assert result["status"] == "error"
    assert result["generated"] is False
    assert "INTELLECT_SECRET_KEY" not in os.environ
    # Nothing persisted — and _write_env_file's own cleanup removed the
    # temp file it created before the failed replace.
    assert not (tmp_path / ".env").exists()
    assert not list(tmp_path.glob(".env_*.tmp"))


# ── _master_key_status_safe ──────────────────────────────────────────────────


def test_status_safe_passthrough(monkeypatch):
    _fake_secret_crypto(monkeypatch, status="ok")
    assert onboarding._master_key_status_safe() == "ok"


def test_status_safe_unavailable_on_import_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "intellect_cli.secret_crypto", None)
    assert onboarding._master_key_status_safe() == "unavailable"


def test_status_safe_unavailable_on_weird_failure(monkeypatch):
    sc_mod = types.ModuleType("intellect_cli.secret_crypto")

    def boom():
        raise RuntimeError("unexpected")

    sc_mod.master_key_status = boom
    cli_mod = sys.modules.get("intellect_cli") or types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.secret_crypto", sc_mod)
    assert onboarding._master_key_status_safe() == "unavailable"


# ── contract: generated key must satisfy the REAL team decoder ───────────────

_TEAM_REPO = Path(__file__).resolve().parents[1].parent / "intellect-team"


@pytest.mark.skipif(
    not (_TEAM_REPO / "intellect_cli" / "secret_crypto.py").exists(),
    reason="sibling intellect-team checkout not present",
)
def test_generated_key_decodes_with_real_team_crypto(tmp_path, monkeypatch):
    """The generated key must pass the real URL_SAFE_NO_PAD → 32-byte check."""
    monkeypatch.syspath_prepend(str(_TEAM_REPO))
    for mod in ("intellect_cli.secret_crypto", "intellect_cli"):
        monkeypatch.delitem(sys.modules, mod, raising=False)
    from intellect_cli.secret_crypto import get_master_key, master_key_status

    monkeypatch.setattr(onboarding, "_get_active_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(
        onboarding, "_write_env_file",
        lambda path, kv: monkeypatch.setenv("INTELLECT_SECRET_KEY", kv["INTELLECT_SECRET_KEY"]),
    )

    result = onboarding.ensure_master_key()

    assert result["generated"] is True
    assert master_key_status() == "ok"
    assert len(get_master_key()) == 32
