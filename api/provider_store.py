"""WebUI-side access to the shared inference registry DB.

Design: ``docs/plans/webui-llm-provider-db-backend.md`` (DB as the contract).

This module is the **single entry point** for all ``inference_*`` /
``provider_api_keys`` table access from the WebUI.  Rules it enforces:

- All reads/writes go through the team facade
  ``agent.inference_registry.InferenceRegistry`` — no raw SQL elsewhere in
  the WebUI (§3).
- **No DDL, ever** (§4.4): the Python-side ``ensure_inference_schema``
  creates ``REAL`` timestamp columns where the Rust migrations use
  ``DOUBLE PRECISION``.  Availability is probed read-only via
  ``information_schema``; when the tables are absent the registry is simply
  unavailable and every caller degrades to today's file-based behavior.
- The registry is cached per process with a config fingerprint (the
  ``api/members.py`` lesson: every fresh ``MembershipStore()`` builds a new
  connection pool and exhausts PostgreSQL under concurrent requests).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Retry an unavailable registry at most once per this interval, so a
# deployment whose migrations are applied *after* the WebUI started picks
# them up without a restart — without paying the MembershipStore
# construction cost on every request.
_RETRY_UNAVAILABLE_AFTER_S = 60.0

_lock = threading.Lock()
_cache: dict[str, Any] = {"registry": None, "fingerprint": None, "ts": 0.0}


def _config_fingerprint() -> tuple[Any, Optional[str]]:
    try:
        from intellect_cli.config import load_config

        config = load_config()
        return config, json.dumps(config, sort_keys=True, default=str)
    except Exception:
        return None, None


def _inference_tables_exist(conn: Any) -> bool:
    """Read-only schema gate (§4.4 — never CREATE).

    Requires the full table set the facade writes to, including the §7.2
    capability tables (migration 20260815000001) — deployments whose team
    migrations predate it degrade to file-based config until applied
    ("gate waits naturally", same as R2).

    Row shape: the SessionDB ``PGConnectionAdapter`` returns plain ``dict``
    rows (``row[0]`` raises KeyError — the gate silently read False on real
    PG and kept the DB backend off despite applied migrations); the SQLite
    test shim returns sequences.  Both are tolerated."""
    try:
        row = conn.execute(
            "SELECT count(*) AS n FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name IN "
            "('inference_providers', 'inference_model_capabilities', "
            " 'inference_provider_capabilities')"
        ).fetchone()
        if row is None:
            return False
        n = row.get("n") if isinstance(row, dict) else row[0]
        return int(n) == 3
    except Exception:
        return False


def _build_registry(config: Any):
    """Construct a registry or return None (all failure paths degrade)."""
    if not isinstance(config, dict):
        return None
    storage = config.get("storage") or {}
    if not isinstance(storage, dict) or storage.get("backend") != "postgresql":
        return None
    try:
        from agent.inference_registry import InferenceRegistry
        from agent.membership import MembershipStore
    except ImportError:
        return None
    store = None
    try:
        store = MembershipStore(config=config)
        if not _inference_tables_exist(store._conn):
            logger.info(
                "inference_* tables absent (migrations not applied yet) — "
                "provider DB backend disabled, using file-based config"
            )
            store.close()
            return None
        return InferenceRegistry(store)
    except Exception as exc:  # includes RuntimeError for unapplied migrations
        logger.info("provider registry unavailable: %s", exc)
        if store is not None:
            try:
                store.close()
            except Exception:
                pass
        return None


def get_registry():
    """Return the shared ``InferenceRegistry``, or None when unavailable.

    None means: team package not importable, storage backend is not
    PostgreSQL, migrations not applied yet, or the inference_* tables are
    absent.  Callers MUST treat None as "fall back to file-based behavior".
    """
    with _lock:
        config, fp = _config_fingerprint()
        if fp is None:
            return None
        cached = _cache
        if cached["fingerprint"] == fp:
            if cached["registry"] is not None:
                return cached["registry"]
            if time.time() - cached["ts"] < _RETRY_UNAVAILABLE_AFTER_S:
                return None
        registry = _build_registry(config)
        _cache.update(registry=registry, fingerprint=fp, ts=time.time())
        return registry


def reset_registry_cache() -> None:
    """Drop the cached registry (tests, profile switches)."""
    with _lock:
        registry = _cache["registry"]
        _cache.update(registry=None, fingerprint=None, ts=0.0)
    if registry is not None:
        try:
            registry._db.close()
        except Exception:
            pass


def _marker_path():
    # Canonical marker shared with the team CLI/gateway seed path
    # (agent.inference_registry.seed_builtin_catalog_if_absent) — always the
    # BASE intellect home, not the profile-aware home, so both sides agree
    # even under profile switching (review G2).
    from api.intellect_home import get_intellect_home

    return get_intellect_home() / ".provider_catalog_marker"


def _legacy_marker_path():
    """Pre-T2 marker location (<STATE_DIR>/.provider_catalog_marker)."""
    from api.config import STATE_DIR

    return STATE_DIR / ".provider_catalog_marker"


def _read_marker() -> str:
    for path in (_marker_path(), _legacy_marker_path()):
        try:
            value = path.read_text(encoding="utf-8").splitlines()[0].strip()
            if value:
                return value
        except Exception:
            continue
    return ""


def seed_catalog(registry=None) -> Optional[dict]:
    """§8 Step 1: seed the builtin provider catalog into the DB (idempotent).

    Mirrors the OAuth builtin-catalog mechanism: a marker file records the
    seeded ``catalog_id``; a matching marker short-circuits, a *changed*
    catalog id re-seeds with ``force_metadata=True`` (descriptive fields
    only — user-owned enabled/base_url/default_model are never touched).
    Env var bindings from the catalog are seeded if-absent (F5).

    Returns the seed stats, or None when the registry is unavailable.
    """
    if registry is None:
        registry = get_registry()
    if registry is None:
        return None

    from agent.inference_registry import load_builtin_model_catalog

    catalog = load_builtin_model_catalog()
    catalog_id = catalog["catalog_id"]
    previous = _read_marker()
    if previous == catalog_id:
        return {"skipped": True, "catalog_id": catalog_id}

    force_metadata = bool(previous)  # upgrade: refresh descriptive fields

    providers = []
    for p in catalog["providers"]:
        entry = dict(p)
        meta = dict(p.get("metadata") or {})
        # is_builtin lives in metadata (no dedicated column — v3.1 decision).
        meta.setdefault("is_builtin", True)
        meta.setdefault("source", "catalog")
        entry["metadata"] = meta
        providers.append(entry)

    stats = registry.seed_providers_if_absent(providers, force_metadata=force_metadata)

    bindings_added = 0
    for p in catalog["providers"]:
        for env_var in p.get("env_vars") or []:
            kind = (
                "api_key" if env_var.endswith("_API_KEY")
                else "base_url" if "BASE_URL" in env_var
                else "config"
            )
            if registry.add_env_binding_if_absent(p["id"], env_var, kind):
                bindings_added += 1

    marker = _marker_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(f"{catalog_id}\n{time.time()}\n", encoding="utf-8")

    # Phase 2 signal row (review F2): the team writes
    # ``provider_runtime_db_first_v1`` from ITS seed
    # (seed_builtin_catalog_if_absent); a webui-only deployment never runs
    # that path, so without this the Step 2 gate could never open.  Same
    # idempotent INSERT (ON CONFLICT DO NOTHING) — whichever side seeds
    # first wins.
    try:
        import time as _time

        _now = _time.time()

        def _signal(conn):
            conn.execute(
                "INSERT INTO inference_migration_state "
                "(key, source_checksum, migrated_at, rollback_snapshot_path) "
                "VALUES ('provider_runtime_db_first_v1', %s, %s, NULL) "
                "ON CONFLICT (key) DO NOTHING",
                (f"catalog:{catalog_id}", _now),
            )

        registry._db._execute_write(_signal)
    except Exception as exc:
        logger.warning(
            "provider catalog seeded but Phase 2 signal row write failed: %s",
            exc,
        )

    logger.info(
        "provider catalog seeded: catalog_id=%s force_metadata=%s stats=%s env_bindings_added=%d",
        catalog_id, force_metadata, stats, bindings_added,
    )
    return {
        "catalog_id": catalog_id,
        "force_metadata": force_metadata,
        "env_bindings_added": bindings_added,
        **stats,
    }


def phase2_signal(registry=None) -> str:
    """Step 2 gate probe (design §6): is team Phase 2 runtime DB-first live?

    Signal (2026-08-15, revised after team Phase 2 landed as team 760dce8):
    the team ships the signal row ``provider_runtime_db_first_v1`` in
    ``inference_migration_state``, written by
    ``seed_builtin_catalog_if_absent`` when the CLI/gateway seeds the
    catalog.  Per the team docstring, WebUI Step 2 gates its DB-primary
    write switch on this row existing — its presence proves the Phase 2
    runtime package is deployed and the schema gate passed.

    Returns ``"detected"`` | ``"not_detected"`` | ``"unavailable"``.  Never
    raises.  ``registry`` may be passed in to avoid a second registry probe.
    """
    if registry is None:
        registry = get_registry()
    if registry is None:
        return "unavailable"
    try:
        row = registry._db._conn.execute(
            "SELECT 1 FROM inference_migration_state "
            "WHERE key = 'provider_runtime_db_first_v1' LIMIT 1"
        ).fetchone()
        if row is not None:
            return "detected"
    except Exception as exc:
        logger.debug("phase2 signal probe failed: %s", exc)
    return "not_detected"


def db_primary_active(registry=None, phase2: str | None = None) -> bool:
    """Step 2 gate (design §6): is the DB-primary write switch live?

    Requires BOTH the Phase 2 signal row (``provider_runtime_db_first_v1``
    — proves the team runtime package that consumes the DB is deployed) AND
    a runtime registry mode that consumes the DB (``hybrid`` or ``db``).
    In ``legacy`` mode the Phase 2 runtime never reads the DB, so the WebUI
    must stay env-primary — a DB-only key would be silently inert.  Never
    raises: any failure returns False (env-primary behavior stays).

    *phase2* may be passed in when already probed (registry_status) so the
    signal SELECT runs once per status call, not twice.
    """
    if registry is None:
        registry = get_registry()
    if registry is None:
        return False
    if phase2 is None:
        phase2 = phase2_signal(registry)
    if phase2 != "detected":
        return False
    try:
        from agent.inference_registry import provider_registry_mode

        return provider_registry_mode() in ("hybrid", "db")
    except Exception:
        return False


def registry_status() -> dict:
    """Status surface for the settings UI / diagnostics (§4.4, Step 1)."""
    registry = get_registry()
    phase2 = phase2_signal(registry)
    status: dict[str, Any] = {
        "available": registry is not None,
        "encryption": "unavailable",
        "catalog_id": _read_marker() or None,
        "phase2": phase2,
    }
    status["db_primary"] = db_primary_active(registry, phase2=phase2)
    try:
        from agent.inference_registry import provider_registry_mode

        status["provider_registry_mode"] = provider_registry_mode()
    except Exception:
        status["provider_registry_mode"] = None
    try:
        from intellect_cli.secret_crypto import master_key_status

        status["encryption"] = {
            "ok": "aes-256-gcm",
            "unset": "plaintext",
            "invalid": "plaintext",
        }.get(master_key_status(), "plaintext")
    except Exception:
        pass
    if registry is not None:
        try:
            row = registry._db._conn.execute(
                "SELECT count(*) AS n, max(updated_at) AS m FROM inference_providers"
            ).fetchone()
            status["fingerprint"] = {
                "providers": int(row["n"] if isinstance(row, dict) else row[0]),
                "max_updated_at": float(
                    (row["m"] if isinstance(row, dict) else row[1]) or 0.0
                ),
            }
        except Exception as exc:
            logger.debug("registry fingerprint failed: %s", exc)
    # First-run import state (review G4): a failed run leaves a marker file;
    # completion is the webui_provider_import_v1 row.  Both feed the
    # Settings retry card (T5) without requiring log access.
    status["import"] = {"failed": False, "completed": False, "error": ""}
    try:
        from api.config import STATE_DIR

        failed_path = STATE_DIR / ".provider_import_failed"
        if failed_path.exists():
            status["import"]["failed"] = True
            status["import"]["error"] = failed_path.read_text(
                encoding="utf-8", errors="replace"
            )[:500]
    except Exception:
        pass
    if registry is not None:
        try:
            status["import"]["completed"] = bool(_import_completed(registry))
        except Exception:
            pass
    return status


# ── Capability surfaces (Step 3, design §7.4) ────────────────────────────

# Free-text model fields in plugin config schemas that map to a registry
# capability.  The RAG panel renders these as comboboxes (native datalist —
# free text stays legal) when the DB has models carrying the capability.
_FIELD_CAPABILITY = {
    "llm.embedding_model": "embedding",
    "search.rerank_id": "rerank",
}

# Capability fields whose selection is mirrored into
# ``inference_auxiliary_bindings`` (design §7.2(c)): the gateway resolves
# these task keys at runtime when a request carries no explicit model.  The
# plugin config stays authoritative for the RAG service itself; the binding
# connects the panel selection to the registry resolution chain.
_FIELD_TASK_KEY = {
    "llm.embedding_model": "rag.embedding",
    "search.rerank_id": "rag.rerank",
}


def provider_capabilities() -> dict[str, list[str]]:
    """{provider_id: [capability, ...]} from the registry, one query.

    Empty dict when the registry is unavailable — callers omit the
    ``capabilities`` key entirely on the degraded path (C1 byte-parity)."""
    registry = get_registry()
    if registry is None:
        return {}
    caps: dict[str, list[str]] = {}
    try:
        for row in registry.list_provider_capabilities():
            if row.get("enabled", 1):
                pid = str(row.get("provider_id") or "")
                cap = str(row.get("capability") or "")
                if pid and cap:
                    caps.setdefault(pid, []).append(cap)
    except Exception:
        logger.debug("provider capability listing failed", exc_info=True)
        return {}
    return {pid: sorted(set(c)) for pid, c in caps.items()}


def sync_auxiliary_bindings(fields: dict, registry=None, only_fields=None) -> dict:
    """Mirror RAG capability field selections into the registry (§7.2(c)).

    For every known capability field present in *fields* (restricted to
    *only_fields* when given — the routes layer passes the fields that
    actually CHANGED, review F12): a bare model name resolving to exactly
    ONE registry model upserts the task-key binding (``rag.embedding`` /
    ``rag.rerank``); an empty value DELETES it (explicit clearing intent,
    review F8 — performed even when the capability domain is empty); an
    unknown or ambiguous value (several providers share the bare name)
    DELETES it too — a stale binding must never override the plugin's
    explicit config.  A non-empty value in a capability domain that has NO
    registered models leaves the binding untouched (the mirror can never
    manage it — destructive deletion of model_migrate-created bindings).

    Best-effort and non-blocking — never raises, never fails the save.
    Returns per-field outcomes; ``{"skipped": ...}`` when the registry is
    unavailable.
    """
    if registry is None:
        registry = get_registry()
    if registry is None:
        return {"skipped": True, "reason": "registry unavailable"}

    only = set(only_fields) if only_fields is not None else None
    out: dict[str, dict] = {}
    for field_key, task_key in _FIELD_TASK_KEY.items():
        if field_key not in fields:
            continue
        if only is not None and field_key not in only:
            continue
        value = str(fields[field_key] or "").strip()
        capability = _FIELD_CAPABILITY[field_key]

        def _drop(reason: str) -> None:
            try:
                registry.delete_auxiliary_binding(task_key)
            except Exception as exc:
                logger.warning(
                    "auxiliary binding delete failed for %s: %s", task_key, exc
                )
                out[field_key] = {"task_key": task_key, "action": "error",
                                  "error": str(exc)}
                return
            out[field_key] = {"task_key": task_key, "action": "deleted",
                              "reason": reason}

        # Clearing a capability field is explicit intent to remove the
        # binding — runs before the domain gate (review F8).  Callers pass
        # only_fields=changed, so autosave no-ops never reach this branch.
        if not value:
            _drop("empty")
            continue

        try:
            models = registry.list_models_by_capability(
                capability, enabled_only=True
            )
        except Exception as exc:
            logger.debug("capability listing failed for %s: %s", capability, exc)
            out[field_key] = {"task_key": task_key, "action": "error",
                              "error": str(exc)}
            continue

        # The mirror is meaningful only inside the registry's capability
        # domain.  Production currently seeds NO embedding/rerank capability
        # rows, so without this gate every intellect-rag save would DELETE
        # the rag.embedding/rag.rerank bindings model_migrate created from
        # config.yaml — destructive where the mirror can never upsert.
        if not models:
            out[field_key] = {"task_key": task_key, "action": "skipped",
                              "reason": "no_registered_models"}
            continue

        matches: list[tuple[str, str]] = []
        for m in models:
            mid = str(m.get("id") or "")
            bare = mid.split(":", 1)[1] if ":" in mid else mid
            if bare == value or mid == value:
                pid = str(m.get("provider_id") or "")
                if pid and mid:
                    matches.append((pid, mid))

        if len(matches) == 1:
            pid, mid = matches[0]
            try:
                registry.upsert_auxiliary_binding(task_key, pid, mid)
            except Exception as exc:
                logger.warning(
                    "auxiliary binding upsert failed for %s: %s", task_key, exc
                )
                out[field_key] = {"task_key": task_key, "action": "error",
                                  "error": str(exc)}
                continue
            out[field_key] = {"task_key": task_key, "provider_id": pid,
                              "model_id": mid, "action": "upserted"}
            continue

        _drop("unknown_or_ambiguous")
    return out


def capability_field_suggestions() -> dict[str, list[dict[str, str]]]:
    """{field_key: [{value, label}, ...]} for §7.4 combobox rendering.

    Values are the BARE model name (registry ids are ``provider:model``
    namespaced; today's embedding/rerank runtime resolves bare names — the
    provider goes in the label).  Fields whose capability has no registered
    models are omitted, so the panel falls back to plain free text."""
    registry = get_registry()
    if registry is None:
        return {}
    out: dict[str, list[dict[str, str]]] = {}
    for field_key, capability in _FIELD_CAPABILITY.items():
        try:
            models = registry.list_models_by_capability(
                capability, enabled_only=True
            )
        except Exception:
            logger.debug("capability listing failed for %s", capability,
                         exc_info=True)
            continue
        # Group by bare name; a bare name shared by several providers is
        # ambiguous and is NOT offered — sync_auxiliary_bindings DELETES
        # the binding for exactly those values, so offering them would
        # self-destruct the mirror the combobox exists to create.
        by_bare: dict[str, list[tuple[str, str]]] = {}
        for m in models:
            mid = str(m.get("id") or "")
            bare = mid.split(":", 1)[1] if ":" in mid else mid
            pid = str(m.get("provider_id") or "")
            if not bare or not pid:
                continue
            by_bare.setdefault(bare, []).append((pid, mid))
        suggestions: list[dict[str, str]] = []
        for bare, pairs in sorted(by_bare.items()):
            if len(pairs) != 1:
                continue
            pid, _mid = pairs[0]
            suggestions.append({
                "value": bare,
                "label": f"{bare} — {pid}".rstrip(" —"),
            })
        if suggestions:
            out[field_key] = suggestions
    return out


# ── Key verification (Step 1, design §6-S7) ─────────────────────────────────

# Per-provider monotonic generation counters: each key save bumps the
# generation; a probe writes back only if its generation is still current,
# so a slow probe can never overwrite the verify state of a NEWER save
# (the row is keyed by (provider_id, label) and the writeback is an
# unversioned UPDATE).
_VERIFY_LOCKS: dict[str, int] = {}
_VERIFY_STATE_LOCK = threading.Lock()

# Bound the number of concurrent probe threads — a retrying/scripted client
# must not pile up one daemon thread per save.
_VERIFY_MAX_PROBES = 8
_VERIFY_SEM = threading.BoundedSemaphore(_VERIFY_MAX_PROBES)


def _bump_verify_generation(provider_id: str) -> int:
    with _VERIFY_STATE_LOCK:
        gen = _VERIFY_LOCKS.get(provider_id, 0) + 1
        _VERIFY_LOCKS[provider_id] = gen
        return gen


def _verify_generation_is_current(provider_id: str, generation: int) -> bool:
    with _VERIFY_STATE_LOCK:
        return _VERIFY_LOCKS.get(provider_id, 0) == generation


def start_key_verify(
    registry: Any,
    provider_id: str,
    api_key: str,
    base_url: str | None = None,
) -> bool:
    """Spawn a bounded background probe for a freshly saved key (§6-S7).

    The probe runs ONLY against *base_url* supplied in the same request —
    never against a URL resolved from config.yaml/env.  Any authenticated
    user can persist an arbitrary ``providers.<id>.base_url`` (or a
    ``*_BASE_URL`` env var) via ``set_provider_key``, so resolving the probe
    URL from those stores would transmit a later-saved REAL key to the
    planted host (review finding).  Saving without an explicit base_url
    simply leaves the row's verify state at ``unknown``.

    Returns False when the probe slot budget is exhausted (state stays
    ``unknown`` — honest), True when a probe thread was started.
    """
    if not base_url:
        return False
    generation = _bump_verify_generation(provider_id)
    if not _VERIFY_SEM.acquire(blocking=False):
        return False

    def _run() -> None:
        try:
            probe_and_update_verify_status(
                registry, provider_id, api_key, base_url, generation=generation
            )
        except Exception:
            logger.debug("provider key background verify failed for %s", provider_id, exc_info=True)
        finally:
            _VERIFY_SEM.release()

    try:
        threading.Thread(
            target=_run,
            daemon=True,
            name=f"key-verify-{provider_id}",
        ).start()
    except Exception:
        _VERIFY_SEM.release()
        return False
    return True


def probe_and_update_verify_status(
    registry: Any,
    provider_id: str,
    api_key: str,
    base_url: str | None = None,
    label: str = "default",
    generation: int | None = None,
) -> str | None:
    """Best-effort key verification after a dual-write (§6 Step 1 / S7).

    Probes ``<base_url>/models`` with the freshly saved key and writes the
    result back via ``facade.update_verify_status`` — mirroring the gateway
    verify endpoint's status vocabulary: ``ok`` | ``auth_error`` |
    ``unknown`` (admin_api.rs).

    Only an EXPLICIT *base_url* (same request) is ever probed — see
    ``start_key_verify`` for the security rationale.  ``None`` skips the
    probe and the row keeps its ``unknown`` status (design §6 explicitly
    allows "显示 unknown").

    Status mapping (tighter than the gateway's blanket "non-2xx →
    auth_error"): ``ok`` requires a parsed model catalog (2xx alone proves
    nothing on auth-ignoring servers like Ollama/LM Studio); ``auth_error``
    only for 401/403 — 404/405/429/5xx/network are ``unknown`` (endpoint or
    server problem, NOT a bad key).

    Never raises: probe/network failures degrade to a ``unknown``
    writeback, and writeback failures are logged and dropped.  A stale
    *generation* (a newer save happened meanwhile) skips the writeback.
    """
    if not base_url:
        return None
    try:
        # Lazy import — api.onboarding imports api.providers at module level,
        # and providers.py imports this module, so a top-level import here
        # would form a cycle.
        from api.onboarding import probe_provider_endpoint

        result = probe_provider_endpoint(provider_id, base_url, api_key=api_key)
    except Exception as exc:
        logger.warning("provider key verify probe failed for %s: %s", provider_id, exc)
        status, error = "unknown", str(exc)[:300]
    else:
        if result.get("ok") and result.get("models"):
            # 2xx + parsed catalog — the endpoint accepted the credentials
            # AND serves a model list.  (Auth-ignoring local servers still
            # pass; the status verifies reachability on such endpoints.)
            status, error = "ok", ""
        elif result.get("error") == "http_4xx" and int(result.get("status") or 0) in (401, 403):
            status, error = "auth_error", str(result.get("detail") or "")
        else:
            # 2xx without catalog, other 4xx (404/405/429), 5xx, dns /
            # connect_refused / timeout / unreachable / parse / invalid_url
            status, error = "unknown", str(result.get("detail") or "")
    if generation is not None and not _verify_generation_is_current(provider_id, generation):
        logger.debug("verify writeback skipped for %s — stale generation", provider_id)
        return None
    try:
        registry.update_verify_status(provider_id, label, status, error)
    except Exception as exc:
        logger.warning("verify status writeback failed for %s: %s", provider_id, exc)
        return None
    return status


# ── First-run import (§8): user config (Step 2) + keys (Step 3) + orchestration ──


def import_user_config(registry=None) -> Optional[dict]:
    """§8 Step 2: migrate config.yaml model/provider sections into the DB.

    Uses the team's ``migrate_yaml_to_db`` in **non-destructive** mode
    (A4): existing DB rows win, and config.yaml keeps its six migrated
    sections because the runtime still reads them until team Phase 2.
    Idempotent via the team's ``yaml_to_db_v1`` checksum state (F6).
    """
    if registry is None:
        registry = get_registry()
    if registry is None:
        return None
    try:
        from agent.model_registry import migrate_yaml_to_db
        from api.intellect_home import (
            reset_intellect_home_override,
            resolve_active_intellect_home,
            set_intellect_home_override,
        )
    except ImportError:
        return None

    home = resolve_active_intellect_home()
    if not (home / "config.yaml").exists():
        return {"skipped": True, "reason": "no config.yaml"}

    # Align the team-side home resolution with the WebUI's active home (P1).
    token = set_intellect_home_override(home)
    try:
        result = migrate_yaml_to_db(home, destructive=False)
    except Exception as exc:
        logger.warning("user config import raised: %s", exc)
        return {"ok": False, "errors": [str(exc)]}
    finally:
        reset_intellect_home_override(token)

    if not result.ok:
        logger.warning("user config import failed: %s", result.errors)
    return {
        "ok": result.ok,
        "errors": list(result.errors),
        "warnings": list(result.warnings),
        "backup_path": result.backup_path,
        "providers_migrated": result.providers_migrated,
        "models_migrated": result.models_migrated,
        "checksum": result.checksum,
    }


def import_env_keys(registry=None) -> Optional[dict]:
    """§8 Step 3: import API keys from ~/.intellect/.env ∪ process env into
    ``provider_api_keys`` (encrypted, label='default').

    - env_var → provider mapping: DB env bindings first (catalog-seeded),
      then the hardcoded ``_PROVIDER_ENV_VAR`` fallback (P4 — covers
      webui-only providers); all slugs normalized via
      ``_resolve_provider_alias``;
    - missing provider rows are created if-absent (§4.6 FK prerequisite),
      so webui-only providers (openai, lmstudio, …) actually land in the DB;
    - DB wins: an existing key is never overwritten (§8.3);
    - .env is never modified (Step 1 prefill only).
    """
    if registry is None:
        registry = get_registry()
    if registry is None:
        return None

    import os

    from api.config import _PROVIDER_DISPLAY
    from api.intellect_home import resolve_active_intellect_home
    from api.providers import _load_env_file

    env_to_provider = _env_to_provider_map(registry)

    dotenv = _load_env_file(resolve_active_intellect_home() / ".env")
    stats: dict[str, Any] = {
        "inserted": 0, "kept_existing": 0, "providers_created": 0, "warnings": [],
    }
    # Preferred-first iteration (review F4): for providers with multiple
    # env vars (gemini → GOOGLE_API_KEY + GEMINI_API_KEY), the preferred
    # var is read FIRST so the canonical value wins the DB insert — plain
    # sorted() lets a stale sibling (GEMINI_API_KEY sorts before
    # GOOGLE_API_KEY) win, and export would then write that stale value
    # over the user's fresher key.
    provider_to_env = _provider_to_env(env_to_provider)
    by_pid: dict[str, list[str]] = {}
    for env_var, pid in env_to_provider.items():
        by_pid.setdefault(pid, []).append(env_var)
    ordered: list[tuple[str, str]] = []
    for pid in sorted(by_pid):
        vars_ = by_pid[pid]
        preferred = provider_to_env.get(pid)
        if preferred in vars_:
            vars_ = [preferred] + [v for v in vars_ if v != preferred]
        ordered.extend((v, pid) for v in vars_)
    for env_var, pid in ordered:
        value = os.environ.get(env_var) or dotenv.get(env_var)
        if not value or not pid:
            continue
        try:
            if registry.ensure_provider_if_absent(
                pid,
                display_name=_PROVIDER_DISPLAY.get(pid, pid),
                source="webui_import",
            ):
                stats["providers_created"] += 1
            if registry.insert_key_if_absent(pid, value):
                stats["inserted"] += 1
            else:
                stats["kept_existing"] += 1
        except Exception as exc:
            logger.warning("key import failed for %s (%s): %s", pid, env_var, exc)
            stats["warnings"].append(f"{pid}: {exc}")
    return stats


def _env_to_provider_map(registry) -> dict[str, str]:
    """env_var → canonical provider id (DB bindings first, hardcoded
    ``_PROVIDER_ENV_VAR`` + aliases fallback).

    Shared by import_env_keys (file → DB) and export_env_from_db (DB →
    file) so the two directions always agree on the mapping — hand-synced
    copies drift silently (the LMSTUDIO_API_KEY → LM_API_KEY rename shows
    how easily).  Deterministic: bindings are iterated in list order and
    hardcoded entries use ``setdefault``, so the first writer wins in both
    directions.  Binding provider ids are canonicalized (a raw alias slug
    like ``google`` would otherwise create a phantom provider key in the
    export map).

    Does NOT swallow binding-listing failures (review F14): import_env_keys
    relies on them reaching run_first_run_import's outer guard (import
    failure marker + startup warning); export wraps its own call.
    """
    from api.config import _resolve_provider_alias
    from api.providers import _PROVIDER_ENV_VAR, _PROVIDER_ENV_VAR_ALIASES

    env_to_provider: dict[str, str] = {}
    for binding in registry.list_env_bindings():
        env_var = binding.get("env_var")
        if binding.get("kind") == "api_key" and env_var:
            env_to_provider.setdefault(
                env_var, _resolve_provider_alias(str(binding["provider_id"]))
            )
    for pid, env_var in _PROVIDER_ENV_VAR.items():
        canonical = _resolve_provider_alias(pid)
        env_to_provider.setdefault(env_var, canonical)
        for alias in _PROVIDER_ENV_VAR_ALIASES.get(pid, ()) or ():
            env_to_provider.setdefault(alias, canonical)
    return env_to_provider


def _provider_to_env(env_to_provider: dict[str, str]) -> dict[str, str]:
    """Deterministic provider → export env var (export direction only).

    For each provider, prefer the hardcoded env var of the FIRST hardcoded
    id that normalizes to it (dict insertion order — the same order the
    runtime reads, e.g. GOOGLE_API_KEY before GEMINI_API_KEY for gemini);
    otherwise the first binding var in stable sorted order.  A stable pick
    keeps export aligned with the panel's write target and the runtime's
    read order (a nondeterministic pick shadowed fresh keys with stale
    values).  The override only applies when the preferred var actually
    maps back to the same provider (review F11)."""
    from api.config import _resolve_provider_alias
    from api.providers import _PROVIDER_ENV_VAR

    preferred: dict[str, str] = {}
    for pid, env_var in _PROVIDER_ENV_VAR.items():
        preferred.setdefault(_resolve_provider_alias(pid), env_var)

    provider_to_env: dict[str, str] = {}
    for env_var, pid in sorted(env_to_provider.items()):
        provider_to_env.setdefault(pid, env_var)
    for pid in list(provider_to_env):
        wanted = preferred.get(pid)
        if wanted and env_to_provider.get(wanted) == pid:
            provider_to_env[pid] = wanted
    return provider_to_env


def _import_completed(registry) -> bool:
    """True when the webui first-run import has completed at least once
    (``webui_provider_import_v1`` row in ``inference_migration_state``).

    Gates tombstone removal in ``export_env_from_db``: before the file has
    been copied into the DB once, ``.env`` keys are SOURCE data for a fresh
    DB and must never be deleted; afterwards, an ``.env`` key whose DB row
    is absent is a stale export of a deleted row (review F3/F7)."""
    try:
        row = registry._db._conn.execute(
            "SELECT 1 FROM inference_migration_state "
            "WHERE key = 'webui_provider_import_v1' LIMIT 1"
        ).fetchone()
        return row is not None
    except Exception:
        return False


def export_env_from_db(registry=None) -> dict:
    """Step 2 (§8.4 reverse): sync DB keys into ~/.intellect/.env.

    Runs ONLY when the DB-primary switch is active (signal row + mode) —
    the DB is the runtime source of truth and the file is a compatibility
    export for legacy consumers that still read ``.env`` directly.  For
    every key row with a known env-var mapping, if the file's value differs
    from the DB's, the DB value is written (DB wins — it is the truth).

    Revocation propagation (F2/F3): once the first-run import has completed
    (``webui_provider_import_v1`` marker), an ``.env`` key whose provider
    has NO DB row is REMOVED (all of the provider's mapped vars) — a key
    deleted outside the panel must not keep living in .env where hybrid
    mode would fall back to it.  Before the marker exists the file is
    treated as source data and nothing is removed.  Row EXISTENCE, not
    decryption, is the source of truth: a rotated INTELLECT_SECRET_KEY
    (every decrypt fails) can never mass-delete .env entries.

    Keys whose provider has no env-var mapping can't be exported — warned
    and the export is reported NOT up to date.  Never raises; returns
    stats.  A registry param may be passed to avoid a second probe.
    """
    if registry is None:
        registry = get_registry()
    if registry is None or not db_primary_active(registry):
        return {"skipped": True, "reason": "db_primary inactive"}

    from api.intellect_home import resolve_active_intellect_home
    from api.providers import _load_env_file, _write_env_file

    try:
        env_to_provider = _env_to_provider_map(registry)
    except Exception as exc:
        logger.warning("provider env export: binding map unavailable: %s", exc)
        return {"skipped": True, "reason": f"binding map unavailable: {exc}"}
    provider_to_env = _provider_to_env(env_to_provider)

    # ONE list_keys() call serves row existence for both the tombstone loop
    # and the no-mapping warning (review F15 — no per-provider has_key
    # SELECTs on the startup path).
    try:
        key_rows = {str(k.get("provider_id")) for k in registry.list_keys()}
    except Exception as exc:
        logger.warning("provider env export: key listing failed: %s", exc)
        return {"skipped": True, "reason": f"key listing failed: {exc}"}

    by_pid: dict[str, list[str]] = {}
    for env_var, pid in env_to_provider.items():
        by_pid.setdefault(pid, []).append(env_var)

    home = resolve_active_intellect_home()
    env_path = home / ".env"
    dotenv = _load_env_file(env_path)

    updates: dict[str, str | None] = {}
    warnings: list[str] = []
    exported = 0
    undecryptable = 0
    for pid, env_var in sorted(provider_to_env.items()):
        try:
            key = registry.get_decrypted_key(pid)
        except Exception as exc:
            warnings.append(f"{pid}: {exc}")
            continue
        if not key:
            if pid in key_rows:
                # Row exists but cannot be decrypted (rotated master key).
                # NOT "no key": leave .env alone and say so (review F10).
                warnings.append(
                    f"{pid}: key row exists but cannot be decrypted "
                    f"(master key rotated or invalid?)"
                )
                undecryptable += 1
            continue
        if dotenv.get(env_var) == key:
            continue  # already in sync
        updates[env_var] = key
        exported += 1

    # Revocation propagation — ONLY after the first-run import completed
    # (see _import_completed): removes EVERY mapped var of a provider whose
    # DB rows are gone, so a sibling alias var cannot keep the revoked
    # value live (review F3).
    removed = 0
    if _import_completed(registry):
        for pid in sorted(by_pid):
            if pid in key_rows:
                continue
            for env_var in by_pid[pid]:
                if env_var in dotenv:
                    updates[env_var] = None  # _write_env_file: None removes
                    removed += 1

    write_failed = False
    if updates:
        try:
            _write_env_file(env_path, updates)
        except Exception as exc:
            warnings.append(f".env write failed: {exc}")
            write_failed = True
            exported = 0
            removed = 0

    # Keys whose provider has no env-var mapping can't be exported — surface
    # them so an operator knows the export is incomplete (and the file does
    # NOT fully match the DB — review F13).
    no_map = False
    known = set(provider_to_env)
    unmapped = sorted(p for p in key_rows if p and p not in known)
    if unmapped:
        no_map = True
        for pid in unmapped:
            warnings.append(f"no env-var mapping for DB key: {pid}")

    for w in warnings:
        logger.warning("provider env export: %s", w)
    return {
        "skipped": False,
        "exported": exported,
        "removed": removed,
        "undecryptable": undecryptable,
        # The file matches the DB when every pending diff was applied and
        # nothing is known-incomplete or undecryptable.
        "up_to_date": not (write_failed or undecryptable or no_map),
        "warnings": warnings,
    }


def run_first_run_import() -> dict:
    """§8 first-run import orchestration (Steps 1→2→3 + marker, Step 4).

    Invoked once at startup after the PG schema check.  Every step is
    independently idempotent; any failure leaves a ``.provider_import_failed``
    marker and a startup warning, and never changes file-based behavior.
    """
    outcome: dict[str, Any] = {"attempted": False}

    registry = get_registry()
    if registry is None:
        outcome["reason"] = "registry unavailable"
        return outcome
    outcome["attempted"] = True

    from api.config import STATE_DIR

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = STATE_DIR / ".provider_import.lock"
    failed_marker = STATE_DIR / ".provider_import_failed"

    try:
        import fcntl
    except ImportError:  # Windows — best-effort without a lock
        fcntl = None

    lock_fd = open(str(lock_path), "w")
    if fcntl is not None:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        except Exception:
            logger.warning("provider import: could not acquire lock, proceeding")

    try:
        seed = seed_catalog(registry)
        user = import_user_config(registry)
        keys = import_env_keys(registry)
        outcome.update(seed=seed, user_config=user, keys=keys)

        # §8.2 Step 4: only a fully successful import writes the terminal
        # state.  import_user_config returns {"ok": False, "errors": [...]}
        # without raising, so an explicit result check is required — an
        # incomplete import must not be marked done (review G1).
        errors: list[str] = []
        if not seed:
            errors.append("catalog seed unavailable")
        if not (user and user.get("ok")):
            detail = " ".join(((user or {}).get("errors") or []))
            errors.append(f"user config import failed: {detail}".rstrip())
        if keys is None:
            errors.append("env key import unavailable")
        if errors:
            failed_marker.write_text("\n".join(errors) + "\n", encoding="utf-8")
            outcome["ok"] = False
            outcome["error"] = "; ".join(errors)
            return outcome

        # Step 4: terminal orchestration marker in the DB.
        import time as _time

        catalog_id = (seed or {}).get("catalog_id", "")
        backup_path = (user or {}).get("backup_path") or None
        now = _time.time()

        def _mark(conn):
            conn.execute(
                "INSERT INTO inference_migration_state "
                "(key, source_checksum, migrated_at, rollback_snapshot_path) "
                "VALUES ('webui_provider_import_v1', %s, %s, %s) "
                "ON CONFLICT (key) DO UPDATE SET "
                "source_checksum = EXCLUDED.source_checksum, "
                "migrated_at = EXCLUDED.migrated_at, "
                "rollback_snapshot_path = EXCLUDED.rollback_snapshot_path",
                (f"catalog:{catalog_id}", now, backup_path),
            )

        registry._db._execute_write(_mark)
        failed_marker.unlink(missing_ok=True)
        outcome["ok"] = True
    except Exception as exc:
        logger.exception("provider first-run import failed")
        try:
            failed_marker.write_text(f"{exc}\n", encoding="utf-8")
        except Exception:
            pass
        outcome["ok"] = False
        outcome["error"] = str(exc)
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except Exception:
                pass
        lock_fd.close()
    return outcome


def startup_warnings() -> list[str]:
    """§4.4 startup diagnostics: secret-key state + DSN fingerprint."""
    warnings: list[str] = []
    try:
        from intellect_cli.secret_crypto import master_key_status

        status = master_key_status()
        if status == "unset":
            warnings.append(
                "INTELLECT_SECRET_KEY not configured — provider API keys "
                "imported into the DB will be stored in PLAINTEXT. "
                "Generate with: openssl rand -base64 32"
            )
        elif status == "invalid":
            warnings.append(
                "INTELLECT_SECRET_KEY is set but invalid (need 32-byte "
                "base64) — DB key writes fall back to plain:v1: prefix."
            )
    except Exception:
        pass

    registry = get_registry()
    if registry is not None:
        status = registry_status()
        fp = status.get("fingerprint")
        if fp:
            logger.info(
                "inference registry fingerprint: providers=%d max_updated_at=%.0f "
                "(cross-check against the Rust side's DSN view — §4.4)",
                fp["providers"], fp["max_updated_at"],
            )
        # Step 2 gate state — surfaced at boot so a broken probe or a
        # never-flipping signal is noticed before the switch is built on it.
        if status.get("phase2") == "detected":
            logger.info(
                "Step 2 gate: Phase 2 runtime DB-first signal present — "
                "DB-primary write switch %s (mode=%s)",
                "ON" if status.get("db_primary") else "OFF (legacy mode)",
                status.get("provider_registry_mode"),
            )
        elif status.get("phase2") == "unavailable":
            logger.info("Step 2 gate: inference registry unavailable")
        else:
            logger.info(
                "Step 2 gate: Phase 2 signal not detected yet — "
                "DB-primary write switch stays off (mode=%s)",
                status.get("provider_registry_mode"),
            )
    return warnings
