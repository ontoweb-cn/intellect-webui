"""Tests for api/provider_store.py — the WebUI's single entry point to the
shared inference registry DB (design doc §8 first-run import, §4.4 rules).

Team modules (agent.*, intellect_cli.*) are faked via sys.modules injection,
mirroring tests/test_rag_settings_panel_wiring.py — no real PostgreSQL.
"""

import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import api.config
import api.intellect_home
import api.provider_store as store


@pytest.fixture(autouse=True)
def _reset_store_cache():
    store.reset_registry_cache()
    yield
    store.reset_registry_cache()


class FakeRegistry:
    """Records facade calls; controllable key/binding state."""

    def __init__(self, env_bindings=None, existing_keys=()):
        self._env_bindings = list(env_bindings or [])
        self._keys = set(existing_keys)  # {(provider_id, label)}
        self.providers_ensured = []
        self.keys_inserted = []
        self.seed_calls = []
        self.bindings_added = []
        self.writes = []  # _execute_write SQL
        self.verify_updates = []  # (provider_id, label, status, error)

    # facade surface used by provider_store ------------------------------
    def seed_providers_if_absent(self, providers, *, force_metadata=False):
        self.seed_calls.append({"providers": providers, "force_metadata": force_metadata})
        return {"inserted": len(providers), "skipped": 0,
                "metadata_updated": 0, "models_inserted": 0}

    def add_env_binding_if_absent(self, provider_id, env_var, kind="api_key"):
        self.bindings_added.append((provider_id, env_var, kind))
        return True

    def list_env_bindings(self, provider_id=None):
        return list(self._env_bindings)

    def ensure_provider_if_absent(self, provider_id, **metadata):
        self.providers_ensured.append((provider_id, metadata))
        return True

    def insert_key_if_absent(self, provider_id, api_key, label="default"):
        if (provider_id, label) in self._keys:
            return False
        self._keys.add((provider_id, label))
        self.keys_inserted.append(provider_id)
        return True

    def update_verify_status(self, provider_id, label, status, error=""):
        self.verify_updates.append((provider_id, label, status, error))

    class _Db:
        def __init__(self, outer):
            self._outer = outer

        def _execute_write(self, fn):
            conn = MagicMock()
            fn(conn)
            self._outer.writes.append(conn)

    @property
    def _db(self):
        return FakeRegistry._Db(self)


def _fake_team_modules(monkeypatch, catalog=None, master_key="ok"):
    """Inject fake agent.inference_registry / intellect_cli.secret_crypto."""
    ir_mod = types.ModuleType("agent.inference_registry")
    ir_mod.InferenceRegistry = MagicMock()
    ir_mod.load_builtin_model_catalog = lambda: catalog or _MINI_CATALOG
    sc_mod = types.ModuleType("intellect_cli.secret_crypto")
    sc_mod.master_key_status = lambda: master_key
    agent_mod = sys.modules.get("agent") or types.ModuleType("agent")
    agent_mod.__path__ = []
    cli_mod = sys.modules.get("intellect_cli") or types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "agent", agent_mod)
    monkeypatch.setitem(sys.modules, "agent.inference_registry", ir_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.secret_crypto", sc_mod)
    return ir_mod


_MINI_CATALOG = {
    "catalog_id": "0.0.1-test",
    "schema_version": 1,
    "providers": [
        {"id": "gemini", "display_name": "Google Gemini", "api_mode": "chat_completions",
         "auth_type": "api_key", "base_url": "https://generativelanguage.googleapis.com/v1beta",
         "aliases": ["google"], "env_vars": ["GEMINI_API_KEY", "GEMINI_BASE_URL"],
         "default_model": "gemini-2.5-pro", "priority": 0,
         "models": [{"id": "gemini:gemini-2.5-pro", "display_name": "Gemini 2.5 Pro"}]},
    ],
}


# ── seed_catalog (§8 Step 1) ────────────────────────────────────────────────


def test_seed_catalog_fresh_writes_marker_and_metadata(tmp_path, monkeypatch):
    _fake_team_modules(monkeypatch)
    monkeypatch.setattr(api.config, "STATE_DIR", tmp_path)
    registry = FakeRegistry()

    result = store.seed_catalog(registry)

    assert result["catalog_id"] == "0.0.1-test"
    assert result["force_metadata"] is False
    assert result["inserted"] == 1
    # is_builtin rides in metadata (v3.1 decision — no dedicated column).
    seeded = registry.seed_calls[0]["providers"][0]
    assert seeded["metadata"]["is_builtin"] is True
    assert seeded["metadata"]["source"] == "catalog"
    # env bindings: api_key vs base_url classification.
    assert ("gemini", "GEMINI_API_KEY", "api_key") in registry.bindings_added
    assert ("gemini", "GEMINI_BASE_URL", "base_url") in registry.bindings_added
    assert (tmp_path / ".provider_catalog_marker").read_text().startswith("0.0.1-test")


def test_seed_catalog_matching_marker_skips(tmp_path, monkeypatch):
    _fake_team_modules(monkeypatch)
    monkeypatch.setattr(api.config, "STATE_DIR", tmp_path)
    (tmp_path / ".provider_catalog_marker").write_text("0.0.1-test\n123\n")
    registry = FakeRegistry()

    result = store.seed_catalog(registry)

    assert result == {"skipped": True, "catalog_id": "0.0.1-test"}
    assert registry.seed_calls == []


def test_seed_catalog_version_change_forces_metadata_only(tmp_path, monkeypatch):
    _fake_team_modules(monkeypatch)
    monkeypatch.setattr(api.config, "STATE_DIR", tmp_path)
    (tmp_path / ".provider_catalog_marker").write_text("0.0.0-old\n123\n")
    registry = FakeRegistry()

    result = store.seed_catalog(registry)

    assert result["force_metadata"] is True
    assert registry.seed_calls[0]["force_metadata"] is True


def test_seed_catalog_unavailable_registry_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "get_registry", lambda: None)
    assert store.seed_catalog() is None


# ── import_env_keys (§8 Step 3) ─────────────────────────────────────────────


def _env_test_bed(tmp_path, monkeypatch, dotenv_lines, registry):
    monkeypatch.setattr(
        api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path
    )
    (tmp_path / ".env").write_text(dotenv_lines)
    # Scrub EVERY mappable env var from the process environment — the dev
    # machine may legitimately have other *_API_KEY vars exported.
    from api.providers import _PROVIDER_ENV_VAR, _PROVIDER_ENV_VAR_ALIASES

    names = set(_PROVIDER_ENV_VAR.values())
    for aliases in _PROVIDER_ENV_VAR_ALIASES.values():
        names.update(aliases)
    names.update(b["env_var"] for b in registry._env_bindings)
    for name in names:
        monkeypatch.delenv(name, raising=False)
    return registry


def test_import_env_keys_normalizes_alias_and_creates_rows(tmp_path, monkeypatch):
    registry = _env_test_bed(
        tmp_path, monkeypatch,
        "GOOGLE_API_KEY=sk-gem\nOPENAI_API_KEY=sk-oai\n",
        FakeRegistry(env_bindings=[
            {"env_var": "GEMINI_API_KEY", "provider_id": "gemini", "kind": "api_key"},
        ]),
    )

    stats = store.import_env_keys(registry)

    assert stats["inserted"] == 2
    # GOOGLE_API_KEY (hardcoded fallback for "google") normalizes to gemini;
    # openai has no env binding and no catalog row — the fallback table maps
    # it and the provider row is created if-absent (§4.6 FK prerequisite).
    ensured = {pid for pid, _ in registry.providers_ensured}
    assert "gemini" in ensured and "openai" in ensured
    assert set(registry.keys_inserted) == {"gemini", "openai"}


def test_import_env_keys_db_wins(tmp_path, monkeypatch):
    registry = _env_test_bed(
        tmp_path, monkeypatch,
        "OPENAI_API_KEY=sk-new\n",
        FakeRegistry(existing_keys={("openai", "default")}),
    )

    stats = store.import_env_keys(registry)

    assert stats["inserted"] == 0
    assert stats["kept_existing"] == 1


def test_import_env_keys_reads_legacy_env_aliases(tmp_path, monkeypatch):
    # LMSTUDIO_API_KEY is the pre-#1500 alias of lmstudio's LM_API_KEY.
    registry = _env_test_bed(
        tmp_path, monkeypatch, "LMSTUDIO_API_KEY=sk-lm\n", FakeRegistry()
    )

    stats = store.import_env_keys(registry)

    assert stats["inserted"] == 1
    assert registry.keys_inserted == ["lmstudio"]


# ── import_user_config (§8 Step 2) ──────────────────────────────────────────


def test_import_user_config_calls_nondestructive(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("model:\n  provider: openai\n")
    monkeypatch.setattr(
        api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path
    )
    calls = {}

    mr_mod = types.ModuleType("agent.model_registry")

    def fake_migrate(home, **kwargs):
        calls["home"] = home
        calls.update(kwargs)
        return MagicMock(ok=True, errors=[], warnings=[], backup_path="",
                         providers_migrated=1, models_migrated=2, checksum="abc")

    mr_mod.migrate_yaml_to_db = fake_migrate
    agent_mod = sys.modules.get("agent") or types.ModuleType("agent")
    agent_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "agent", agent_mod)
    monkeypatch.setitem(sys.modules, "agent.model_registry", mr_mod)

    result = store.import_user_config(FakeRegistry())

    assert result["ok"] is True
    assert calls["destructive"] is False  # never clears config.yaml sections
    assert Path(calls["home"]) == tmp_path


def test_import_user_config_reports_result_errors(tmp_path, monkeypatch):
    (tmp_path / "config.yaml").write_text("model: {}\n")
    monkeypatch.setattr(
        api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path
    )
    mr_mod = types.ModuleType("agent.model_registry")
    mr_mod.migrate_yaml_to_db = lambda home, **kw: MagicMock(
        ok=False, errors=["boom"], warnings=[], backup_path="",
        providers_migrated=0, models_migrated=0, checksum="",
    )
    agent_mod = sys.modules.get("agent") or types.ModuleType("agent")
    agent_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "agent", agent_mod)
    monkeypatch.setitem(sys.modules, "agent.model_registry", mr_mod)

    result = store.import_user_config(FakeRegistry())

    assert result["ok"] is False
    assert result["errors"] == ["boom"]


def test_import_user_config_skips_without_config_yaml(tmp_path, monkeypatch):
    monkeypatch.setattr(
        api.intellect_home, "resolve_active_intellect_home", lambda: tmp_path
    )
    mr_mod = types.ModuleType("agent.model_registry")
    mr_mod.migrate_yaml_to_db = lambda home, **kw: None
    agent_mod = sys.modules.get("agent") or types.ModuleType("agent")
    agent_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "agent", agent_mod)
    monkeypatch.setitem(sys.modules, "agent.model_registry", mr_mod)

    assert store.import_user_config(FakeRegistry())["skipped"] is True


# ── get_registry availability gating (§4.4) ─────────────────────────────────


def _fake_config_module(monkeypatch, config):
    cfg_mod = types.ModuleType("intellect_cli.config")
    cfg_mod.load_config = lambda: config
    cli_mod = sys.modules.get("intellect_cli") or types.ModuleType("intellect_cli")
    cli_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "intellect_cli", cli_mod)
    monkeypatch.setitem(sys.modules, "intellect_cli.config", cfg_mod)


def test_get_registry_none_without_postgresql(monkeypatch):
    _fake_config_module(monkeypatch, {"storage": {"backend": "sqlite"}})
    assert store.get_registry() is None


def test_get_registry_none_without_team_package(monkeypatch):
    _fake_config_module(monkeypatch, {"storage": {"backend": "postgresql"}})
    # No agent.* modules injected AND real ones shadowed → ImportError path.
    monkeypatch.setitem(sys.modules, "agent.inference_registry", None)
    monkeypatch.setitem(sys.modules, "agent.membership", None)
    assert store.get_registry() is None


def test_get_registry_none_when_tables_absent(monkeypatch):
    _fake_config_module(monkeypatch, {"storage": {"backend": "postgresql"}})

    class NoTablesConn:
        def execute(self, sql, params=()):
            return MagicMock(fetchone=lambda: None)

    mem_mod = types.ModuleType("agent.membership")
    mem_mod.MembershipStore = lambda config=None: MagicMock(
        _conn=NoTablesConn(), close=lambda: None
    )
    ir_mod = types.ModuleType("agent.inference_registry")
    ir_mod.InferenceRegistry = MagicMock()
    agent_mod = sys.modules.get("agent") or types.ModuleType("agent")
    agent_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "agent", agent_mod)
    monkeypatch.setitem(sys.modules, "agent.membership", mem_mod)
    monkeypatch.setitem(sys.modules, "agent.inference_registry", ir_mod)

    assert store.get_registry() is None  # tables absent → degrade, never DDL


def test_get_registry_caches_per_config(monkeypatch):
    config = {"storage": {"backend": "postgresql"}}
    _fake_config_module(monkeypatch, config)

    class HasTablesConn:
        def execute(self, sql, params=()):
            # count(*) over the 3 required inference_* tables (gate query).
            return MagicMock(fetchone=lambda: (3,))

    sentinel_db = MagicMock(_conn=HasTablesConn(), close=lambda: None)
    mem_mod = types.ModuleType("agent.membership")
    mem_mod.MembershipStore = lambda config=None: sentinel_db
    ir_mod = types.ModuleType("agent.inference_registry")
    ir_mod.InferenceRegistry = MagicMock(side_effect=lambda db: ("registry", db))
    agent_mod = sys.modules.get("agent") or types.ModuleType("agent")
    agent_mod.__path__ = []
    monkeypatch.setitem(sys.modules, "agent", agent_mod)
    monkeypatch.setitem(sys.modules, "agent.membership", mem_mod)
    monkeypatch.setitem(sys.modules, "agent.inference_registry", ir_mod)

    first = store.get_registry()
    second = store.get_registry()
    assert first == ("registry", sentinel_db)
    assert second is first  # process-level cache — no second pool


# ── run_first_run_import orchestration (§8 Step 4) ──────────────────────────


def test_first_run_import_success_writes_state(tmp_path, monkeypatch):
    _fake_team_modules(monkeypatch)
    monkeypatch.setattr(api.config, "STATE_DIR", tmp_path)
    registry = FakeRegistry()
    monkeypatch.setattr(store, "get_registry", lambda: registry)
    monkeypatch.setattr(store, "import_user_config",
                        lambda registry=None: {"ok": True, "backup_path": ""})
    monkeypatch.setattr(store, "import_env_keys",
                        lambda registry=None: {"inserted": 1})

    outcome = store.run_first_run_import()

    assert outcome["ok"] is True
    assert outcome["seed"]["catalog_id"] == "0.0.1-test"
    # Terminal state row written through the facade's write path.
    assert registry.writes, "expected inference_migration_state write"
    sql = registry.writes[0].execute.call_args[0][0]
    assert "webui_provider_import_v1" in sql
    assert not (tmp_path / ".provider_import_failed").exists()


def test_first_run_import_failure_marks_and_degrades(tmp_path, monkeypatch):
    monkeypatch.setattr(api.config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(store, "get_registry", lambda: FakeRegistry())
    monkeypatch.setattr(store, "seed_catalog",
                        lambda registry=None: (_ for _ in ()).throw(RuntimeError("pg down")))

    outcome = store.run_first_run_import()

    assert outcome["ok"] is False
    assert "pg down" in outcome["error"]
    assert (tmp_path / ".provider_import_failed").exists()


def test_first_run_import_noop_without_registry(monkeypatch):
    monkeypatch.setattr(store, "get_registry", lambda: None)
    outcome = store.run_first_run_import()
    assert outcome == {"attempted": False, "reason": "registry unavailable"}


# ── startup warnings (§4.4) ─────────────────────────────────────────────────


def test_startup_warnings_plaintext_key(monkeypatch):
    _fake_team_modules(monkeypatch, master_key="unset")
    monkeypatch.setattr(store, "get_registry", lambda: None)
    warnings = store.startup_warnings()
    assert any("PLAINTEXT" in w for w in warnings)


def test_startup_warnings_key_ok(monkeypatch):
    _fake_team_modules(monkeypatch, master_key="ok")
    monkeypatch.setattr(store, "get_registry", lambda: None)
    assert store.startup_warnings() == []


# ── capability surfaces (Step 3, design §7.4) ────────────────────────────


class _CapFakeRegistry:
    def __init__(self, caps=(), models=None):
        self._caps = list(caps)
        self._models = dict(models or {})

    def list_provider_capabilities(self, provider_id=None):
        return list(self._caps)

    def list_models_by_capability(self, capability, enabled_only=True):
        return list(self._models.get(capability, []))


def test_provider_capabilities_groups_sorts_and_hides_disabled(monkeypatch):
    monkeypatch.setattr(store, "get_registry", lambda: _CapFakeRegistry(caps=[
        {"provider_id": "gemini", "capability": "vlm", "enabled": 1},
        {"provider_id": "gemini", "capability": "chat", "enabled": 1},
        {"provider_id": "newprov", "capability": "asr", "enabled": 0},
    ]))
    assert store.provider_capabilities() == {"gemini": ["chat", "vlm"]}


def test_provider_capabilities_empty_without_registry(monkeypatch):
    monkeypatch.setattr(store, "get_registry", lambda: None)
    assert store.provider_capabilities() == {}


def test_capability_field_suggestions_bare_values(monkeypatch):
    monkeypatch.setattr(store, "get_registry", lambda: _CapFakeRegistry(models={
        "embedding": [
            {"id": "openai:text-embedding-3-large", "provider_id": "openai"},
            {"id": "jina:jina-embeddings-v3", "provider_id": "jina"},
            # Same bare name from a second provider — deduped by value.
            {"id": "other:text-embedding-3-large", "provider_id": "other"},
        ],
        # No rerank models registered — the field key must be omitted.
        "rerank": [],
    }))
    out = store.capability_field_suggestions()
    assert list(out) == ["llm.embedding_model"]
    values = [s["value"] for s in out["llm.embedding_model"]]
    assert values == ["text-embedding-3-large", "jina-embeddings-v3"]
    assert out["llm.embedding_model"][0]["label"].endswith("openai")


def test_capability_field_suggestions_empty_without_registry(monkeypatch):
    monkeypatch.setattr(store, "get_registry", lambda: None)
    assert store.capability_field_suggestions() == {}


# ── key verification (Step 1, design §6-S7) ─────────────────────────────────


def test_verify_probe_ok_writes_ok(monkeypatch):
    reg = FakeRegistry()
    monkeypatch.setattr(
        store, "_provider_base_url",
        lambda pid: "http://localhost:11434/v1",
    )

    def _probe(provider, base_url, api_key=None, timeout=5.0):
        assert api_key == "sk-test-123"
        return {"ok": True, "models": [{"id": "qwen3:32b"}]}

    monkeypatch.setattr("api.onboarding.probe_provider_endpoint", _probe)

    status = store.probe_and_update_verify_status(reg, "ollama", "sk-test-123")

    assert status == "ok"
    assert reg.verify_updates == [("ollama", "default", "ok", "")]


def test_verify_probe_http_error_writes_auth_error(monkeypatch):
    reg = FakeRegistry()
    monkeypatch.setattr(
        store, "_provider_base_url",
        lambda pid: "https://api.openai.com/v1",
    )
    monkeypatch.setattr(
        "api.onboarding.probe_provider_endpoint",
        lambda *a, **k: {
            "ok": False, "error": "http_4xx",
            "detail": "HTTP 401: invalid api key",
        },
    )

    status = store.probe_and_update_verify_status(reg, "openai", "sk-bad")

    assert status == "auth_error"
    assert reg.verify_updates == [
        ("openai", "default", "auth_error", "HTTP 401: invalid api key")
    ]


def test_verify_probe_network_error_writes_unknown(monkeypatch):
    reg = FakeRegistry()
    monkeypatch.setattr(
        store, "_provider_base_url",
        lambda pid: "http://localhost:9999/v1",
    )
    monkeypatch.setattr(
        "api.onboarding.probe_provider_endpoint",
        lambda *a, **k: {"ok": False, "error": "timeout", "detail": "timed out"},
    )

    status = store.probe_and_update_verify_status(reg, "lmstudio", "sk-test-123")

    assert status == "unknown"
    assert reg.verify_updates[0][2] == "unknown"
    assert reg.verify_updates[0][3] == "timed out"


def test_verify_probe_skipped_without_base_url(monkeypatch):
    reg = FakeRegistry()
    monkeypatch.setattr(store, "_provider_base_url", lambda pid: None)

    status = store.probe_and_update_verify_status(reg, "openrouter", "sk-test-123")

    assert status is None
    assert reg.verify_updates == []


def test_verify_probe_explicit_base_url_wins(monkeypatch):
    reg = FakeRegistry()
    monkeypatch.setattr(
        store, "_provider_base_url",
        lambda pid: pytest.fail("explicit base_url must bypass the resolver"),
    )
    monkeypatch.setattr(
        "api.onboarding.probe_provider_endpoint",
        lambda *a, **k: {"ok": True},
    )

    status = store.probe_and_update_verify_status(
        reg, "custom", "sk-test-123", base_url="http://localhost:8000/v1"
    )

    assert status == "ok"


def test_verify_probe_exception_no_crash(monkeypatch):
    reg = FakeRegistry()
    monkeypatch.setattr(store, "_provider_base_url", lambda pid: "http://x/v1")
    monkeypatch.setattr(
        "api.onboarding.probe_provider_endpoint",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
    )

    status = store.probe_and_update_verify_status(reg, "openai", "sk-test-123")

    assert status == "unknown"
    assert reg.verify_updates[0][2] == "unknown"


def test_verify_probe_writeback_failure_no_raise(monkeypatch):
    reg = FakeRegistry()
    monkeypatch.setattr(store, "_provider_base_url", lambda pid: "http://x/v1")
    monkeypatch.setattr(
        "api.onboarding.probe_provider_endpoint",
        lambda *a, **k: {"ok": True},
    )

    def boom(provider_id, label, status, error=""):
        raise RuntimeError("db down")

    reg.update_verify_status = boom

    status = store.probe_and_update_verify_status(reg, "openai", "sk-test-123")

    assert status is None


def test_provider_base_url_from_env(monkeypatch):
    monkeypatch.setenv("XIAOMI_BASE_URL", "http://env-host/v1")
    assert store._provider_base_url("xiaomi") == "http://env-host/v1"
    monkeypatch.delenv("XIAOMI_BASE_URL", raising=False)
    assert store._provider_base_url("xiaomi") is None


# ── Step 2 gate probe (design §6) ───────────────────────────────────────────


def test_phase2_signal_detected_when_contract_method_true(monkeypatch):
    reg = FakeRegistry()

    def runtime_resolution_ready():
        return True

    reg.runtime_resolution_ready = runtime_resolution_ready
    monkeypatch.setattr(store, "get_registry", lambda: reg)

    assert store.phase2_signal() == "detected"


def test_phase2_signal_not_detected_when_method_false(monkeypatch):
    reg = FakeRegistry()
    reg.runtime_resolution_ready = lambda: False
    monkeypatch.setattr(store, "get_registry", lambda: reg)

    assert store.phase2_signal() == "not_detected"


def test_phase2_signal_not_detected_without_contract_method(monkeypatch):
    reg = FakeRegistry()  # no runtime_resolution_ready attribute
    monkeypatch.setattr(store, "get_registry", lambda: reg)

    assert store.phase2_signal() == "not_detected"


def test_phase2_signal_unavailable_without_registry(monkeypatch):
    monkeypatch.setattr(store, "get_registry", lambda: None)

    assert store.phase2_signal() == "unavailable"


def test_phase2_signal_probe_exception_degrades(monkeypatch):
    reg = FakeRegistry()

    def boom():
        raise RuntimeError("nope")

    reg.runtime_resolution_ready = boom
    monkeypatch.setattr(store, "get_registry", lambda: reg)

    assert store.phase2_signal() == "not_detected"


def test_registry_status_includes_phase2(monkeypatch):
    reg = FakeRegistry()
    monkeypatch.setattr(store, "get_registry", lambda: reg)

    status = store.registry_status()

    assert status["phase2"] == "not_detected"
