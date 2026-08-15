"""Tests for the get_providers() DB merge (Step 0) and set_provider_key()
dual-write (Step 1) — docs/plans/webui-llm-provider-db-backend.md §6.

The registry is faked at the api.provider_store boundary; no real DB.
"""

import sys
import types
from unittest import mock

import pytest

import api.config as config
import api.provider_store as provider_store
import api.providers as providers_mod


class MergeFakeRegistry:
    def __init__(self, providers=(), keys=(), models=None, capabilities=()):
        self._providers = list(providers)
        self._keys = list(keys)
        self._models = dict(models or {})
        self._capabilities = list(capabilities)

    def list_providers(self, enabled_only=True):
        return list(self._providers)

    def list_keys(self, provider_id=None):
        return list(self._keys)

    def list_models(self, provider_id=None, enabled_only=True):
        return list(self._models.get(provider_id, []))

    def list_provider_capabilities(self, provider_id=None):
        if provider_id:
            return [r for r in self._capabilities
                    if r.get("provider_id") == provider_id]
        return list(self._capabilities)


def _install_fake_intellect_cli(monkeypatch):
    fake_pkg = types.ModuleType("intellect_cli")
    fake_pkg.__path__ = []
    fake_models = types.ModuleType("intellect_cli.models")
    fake_models.list_available_providers = lambda: []
    fake_models.provider_model_ids = lambda pid: []
    fake_auth = types.ModuleType("intellect_cli.auth")
    fake_auth.get_auth_status = lambda _pid: {}
    monkeypatch.setitem(sys.modules, "intellect_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "intellect_cli.models", fake_models)
    monkeypatch.setitem(sys.modules, "intellect_cli.auth", fake_auth)
    monkeypatch.delitem(sys.modules, "agent.credential_pool", raising=False)
    # Block a real team install leaking back in via lazy
    # `from agent.inference_registry import ...` (db_primary_active).  The
    # real team package sits on sys.path (the venv), so an absent parent or
    # empty __path__ is NOT enough — Python still finds the submodule from
    # disk.  Deterministic: explicitly shadow the submodule with a stub that
    # lacks provider_registry_mode (AttributeError → gate off).  Tests that
    # want a specific mode replace it via _set_registry_mode.
    fake_ir = types.ModuleType("agent.inference_registry")
    monkeypatch.setitem(sys.modules, "agent.inference_registry", fake_ir)
    monkeypatch.delitem(sys.modules, "agent", raising=False)
    config.invalidate_models_cache()


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    _install_fake_intellect_cli(monkeypatch)
    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text("model:\n  provider: openai\n", encoding="utf-8")
    monkeypatch.setattr(config, "_get_config_path", lambda: cfgfile)
    monkeypatch.setattr(config, "_get_auth_store_path",
                        lambda: tmp_path / "auth.json")
    # Point .env lookups at the empty tmp home (dev machine .env isolation).
    monkeypatch.setattr(providers_mod, "_get_intellect_home", lambda: tmp_path)
    for var in ("GOOGLE_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY",
                "NEWPROV_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(provider_store, "get_registry", lambda: None)
    config.reload_config()
    yield
    config.reload_config()


def _with_registry(monkeypatch, registry):
    monkeypatch.setattr(provider_store, "get_registry", lambda: registry)


def _cards(result):
    return {p["id"]: p for p in result["providers"]}


# ── Step 0: DB merge into get_providers() ───────────────────────────────────


def test_db_only_provider_readonly_card(tmp_path, monkeypatch):
    _with_registry(monkeypatch, MergeFakeRegistry(
        providers=[{"id": "newprov", "display_name": "New Prov",
                    "auth_type": "api_key", "enabled": 1}],
        keys=[{"provider_id": "newprov", "label": "default"}],
        models={"newprov": [
            {"id": "newprov:np-large", "display_name": "NP Large"},
        ]},
    ))

    cards = _cards(providers_mod.get_providers())

    assert "newprov" in cards
    card = cards["newprov"]
    assert card["display_name"] == "New Prov"
    assert card["configurable"] is False       # R8: no env mapping known
    assert card["has_key"] is True
    assert card["key_source"] == "db"
    assert card["db_only"] is True
    assert card["models"] == [{"id": "np-large", "label": "NP Large"}]


def test_alias_normalization_prevents_duplicate_cards(tmp_path, monkeypatch):
    # DB holds canonical "gemini"; the hardcoded tables use the "google" id.
    _with_registry(monkeypatch, MergeFakeRegistry(
        providers=[{"id": "gemini", "display_name": "Google Gemini",
                    "auth_type": "api_key", "enabled": 1}],
    ))

    cards = _cards(providers_mod.get_providers())

    assert "google" in cards          # hardcoded card stays
    assert "gemini" not in cards      # no duplicate canonical card


def test_db_key_counts_as_configured(tmp_path, monkeypatch):
    _with_registry(monkeypatch, MergeFakeRegistry(
        providers=[{"id": "gemini", "display_name": "Google Gemini",
                    "auth_type": "api_key", "enabled": 1}],
        keys=[{"provider_id": "gemini", "label": "default"}],
    ))

    cards = _cards(providers_mod.get_providers())

    # "google" has no env/file credential, but the DB key for the canonical
    # id "gemini" counts (Step 0 enhanced read).
    assert cards["google"]["has_key"] is True
    assert cards["google"]["key_source"] == "db"


def test_team_disabled_db_provider_hidden(tmp_path, monkeypatch):
    _with_registry(monkeypatch, MergeFakeRegistry(
        providers=[{"id": "newprov", "display_name": "New Prov",
                    "auth_type": "api_key", "enabled": 0}],
    ))

    assert "newprov" not in _cards(providers_mod.get_providers())


# ── Step 3: capability badges (design §7.4) ─────────────────────────────


def test_capability_badges_on_cards(tmp_path, monkeypatch):
    _with_registry(monkeypatch, MergeFakeRegistry(
        providers=[
            {"id": "gemini", "display_name": "Google Gemini", "enabled": 1},
            {"id": "newprov", "display_name": "New Prov", "enabled": 1},
        ],
        capabilities=[
            {"provider_id": "gemini", "capability": "chat", "enabled": 1},
            {"provider_id": "gemini", "capability": "vlm", "enabled": 1},
            {"provider_id": "newprov", "capability": "embedding", "enabled": 1},
            # Disabled capability rows are hidden.
            {"provider_id": "newprov", "capability": "asr", "enabled": 0},
        ],
    ))

    cards = _cards(providers_mod.get_providers())

    # Hardcoded "google" card resolves capabilities via the canonical alias.
    assert cards["google"]["capabilities"] == ["chat", "vlm"]
    # DB-only card reads its own rows.
    assert cards["newprov"]["capabilities"] == ["embedding"]
    # Providers without capability rows get an empty list (key present —
    # the DB backend IS available here).
    assert cards["openai"]["capabilities"] == []


def test_no_registry_omits_capabilities_key(tmp_path, monkeypatch):
    """Degraded path byte-parity: no registry → no capabilities key at all."""
    cards = _cards(providers_mod.get_providers())
    assert cards  # sanity
    assert all("capabilities" not in c for c in cards.values())


def test_no_registry_byte_identical_panel(tmp_path, monkeypatch):
    baseline = providers_mod.get_providers()
    _with_registry(monkeypatch, MergeFakeRegistry())  # empty DB
    with_empty_db = providers_mod.get_providers()

    assert [p["id"] for p in baseline["providers"]] == [
        p["id"] for p in with_empty_db["providers"]
    ]


# ── Step 1: set_provider_key() dual-write ───────────────────────────────────


class DualWriteRegistry(MergeFakeRegistry):
    def __init__(self, **kw):
        super().__init__()
        self.ensured = []
        self.upserted = []
        self.deleted = []
        self.base_url_updates = []
        self.fail = kw.get("fail", False)
        self.signal_row = kw.get("signal_row", True)
        self._conn = types.SimpleNamespace(
            execute=lambda sql, *a, **k: types.SimpleNamespace(
                fetchone=lambda: (1,) if self.signal_row else None
            )
        )

    @property
    def _db(self):
        return types.SimpleNamespace(_conn=self._conn)

    def ensure_provider_if_absent(self, provider_id, **metadata):
        self.ensured.append((provider_id, metadata))
        return True

    def update_provider_base_url(self, provider_id, base_url):
        self.base_url_updates.append((provider_id, base_url))
        return True

    def upsert_key(self, provider_id, api_key, label="default"):
        if self.fail:
            raise RuntimeError("pg down")
        self.upserted.append((provider_id, api_key, label))

    def delete_key(self, provider_id, label="default"):
        if self.fail:
            raise RuntimeError("pg down")
        self.deleted.append((provider_id, label))


def _set_registry_mode(monkeypatch, mode="db"):
    """Expose a fake agent.inference_registry.provider_registry_mode."""
    ir_mod = types.ModuleType("agent.inference_registry")
    ir_mod.provider_registry_mode = lambda: mode
    monkeypatch.setitem(sys.modules, "agent.inference_registry", ir_mod)


def test_set_provider_key_dual_writes_canonical(tmp_path, monkeypatch):
    registry = DualWriteRegistry()
    _with_registry(monkeypatch, registry)

    result = providers_mod.set_provider_key("google", "sk-test-google-key")

    assert result["ok"] is True
    assert result["db_synced"] is True
    # .env write still happens under the hardcoded env var name…
    assert "GOOGLE_API_KEY=sk-test-google-key" in (tmp_path / ".env").read_text()
    # …while the DB row uses the canonical slug (P4).
    assert registry.ensured[0][0] == "gemini"
    assert registry.upserted == [("gemini", "sk-test-google-key", "default")]


def test_set_provider_key_removal_deletes_db_key(tmp_path, monkeypatch):
    registry = DualWriteRegistry()
    _with_registry(monkeypatch, registry)

    result = providers_mod.set_provider_key("openai", None)

    assert result["ok"] is True
    assert result["action"] == "removed"
    assert registry.deleted == [("openai", "default")]


def test_dual_write_failure_never_blocks_env_save(tmp_path, monkeypatch):
    registry = DualWriteRegistry(fail=True)
    _with_registry(monkeypatch, registry)

    result = providers_mod.set_provider_key("openai", "sk-test-openai-key")

    assert result["ok"] is True           # .env save succeeded
    assert result["db_synced"] is False   # honest status, no misleading "active"
    assert "OPENAI_API_KEY=sk-test-openai-key" in (tmp_path / ".env").read_text()


def test_set_provider_key_without_registry_unchanged(tmp_path, monkeypatch):
    result = providers_mod.set_provider_key("openai", "sk-test-openai-key")

    assert result["ok"] is True
    assert result["db_synced"] is None
    assert "OPENAI_API_KEY=sk-test-openai-key" in (tmp_path / ".env").read_text()


# ── Step 2: DB-primary write switch (design §6) ─────────────────────────────


def test_set_provider_key_db_primary_writes_db_first(tmp_path, monkeypatch):
    registry = DualWriteRegistry()
    _with_registry(monkeypatch, registry)
    _set_registry_mode(monkeypatch, "db")

    result = providers_mod.set_provider_key("google", "sk-test-google-key")

    assert result["ok"] is True
    assert result["db_primary"] is True
    assert result["db_synced"] is True
    assert result["env_synced"] is True
    # Alias-normalized DB row (P4), then the .env compat export.
    assert registry.ensured[0][0] == "gemini"
    assert registry.upserted == [("gemini", "sk-test-google-key", "default")]
    assert "GOOGLE_API_KEY=sk-test-google-key" in (tmp_path / ".env").read_text()


def test_set_provider_key_db_primary_env_export_failure_tolerated(tmp_path, monkeypatch):
    registry = DualWriteRegistry()
    _with_registry(monkeypatch, registry)
    _set_registry_mode(monkeypatch, "db")

    def boom(env_path, updates):
        raise RuntimeError("disk full")

    monkeypatch.setattr(providers_mod, "_write_env_file", boom)

    result = providers_mod.set_provider_key("openai", "sk-test-openai-key")

    assert result["ok"] is True
    assert result["db_synced"] is True
    assert result["env_synced"] is False
    assert registry.upserted == [("openai", "sk-test-openai-key", "default")]


def test_set_provider_key_db_primary_db_failure_degrades_to_env(tmp_path, monkeypatch):
    """A transient DB failure must NOT fail the save (availability contract
    kept from Step 1): the key degrades to the file store with an honest
    db_synced=false + db_error — hybrid-mode runtime honors the env
    fallback (code-review F4)."""
    registry = DualWriteRegistry(fail=True)
    _with_registry(monkeypatch, registry)
    _set_registry_mode(monkeypatch, "db")

    result = providers_mod.set_provider_key("openai", "sk-test-openai-key")

    assert result["ok"] is True
    assert result["db_primary"] is True
    assert result["db_synced"] is False
    assert "pg down" in result["db_error"]
    # .env still written — the degraded store the hybrid runtime honors.
    assert "OPENAI_API_KEY=sk-test-openai-key" in (tmp_path / ".env").read_text()


def test_set_provider_key_db_primary_removal_db_failure_reports_failure(tmp_path, monkeypatch):
    """Removal with a DB failure: the .env line is still cleared (the file
    must not keep a key the DB rejected deleting) BUT ok must not claim
    'removed' — the key is still live for the Phase 2 runtime (review F6)."""
    registry = DualWriteRegistry(fail=True)
    _with_registry(monkeypatch, registry)
    _set_registry_mode(monkeypatch, "db")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-old\n", encoding="utf-8")

    result = providers_mod.set_provider_key("openai", None)

    assert result["ok"] is False
    assert result["db_synced"] is False
    assert "pg down" in result["db_error"]
    assert "OPENAI_API_KEY" not in (tmp_path / ".env").read_text()


def test_set_provider_key_db_primary_clears_base_url(tmp_path, monkeypatch):
    """Clearing the base_url field (empty string) must clear the DB row too
    — the Phase 2 runtime resolves base_url from the DB (review F5)."""
    registry = DualWriteRegistry()
    _with_registry(monkeypatch, registry)
    _set_registry_mode(monkeypatch, "db")

    result = providers_mod.set_provider_key(
        "openai", "sk-test-openai-key", base_url=""
    )

    assert result["ok"] is True
    assert registry.base_url_updates == [("openai", "")]


def test_set_provider_key_db_primary_removal(tmp_path, monkeypatch):
    registry = DualWriteRegistry()
    _with_registry(monkeypatch, registry)
    _set_registry_mode(monkeypatch, "db")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-old\n", encoding="utf-8")

    result = providers_mod.set_provider_key("openai", None)

    assert result["ok"] is True
    assert result["action"] == "removed"
    assert result["db_primary"] is True
    assert registry.deleted == [("openai", "default")]
    env_text = (tmp_path / ".env").read_text()
    assert "OPENAI_API_KEY" not in env_text


def test_set_provider_key_legacy_mode_keeps_env_primary(tmp_path, monkeypatch):
    registry = DualWriteRegistry()
    _with_registry(monkeypatch, registry)
    _set_registry_mode(monkeypatch, "legacy")

    result = providers_mod.set_provider_key("openai", "sk-test-openai-key")

    assert result["ok"] is True
    assert result["db_primary"] is False
    # Step 1 semantics: env write succeeded, DB mirror follows.
    assert registry.upserted == [("openai", "sk-test-openai-key", "default")]
    assert "OPENAI_API_KEY=sk-test-openai-key" in (tmp_path / ".env").read_text()


def test_set_provider_key_db_primary_without_signal_keeps_env_primary(tmp_path, monkeypatch):
    # Signal row absent → gate stays off even in db mode (contract: the
    # switch gates on the row existing).
    registry = DualWriteRegistry(signal_row=False)
    _with_registry(monkeypatch, registry)
    _set_registry_mode(monkeypatch, "db")

    result = providers_mod.set_provider_key("openai", "sk-test-openai-key")

    assert result["ok"] is True
    assert result["db_primary"] is False
    assert registry.upserted == [("openai", "sk-test-openai-key", "default")]
    assert "OPENAI_API_KEY=sk-test-openai-key" in (tmp_path / ".env").read_text()
