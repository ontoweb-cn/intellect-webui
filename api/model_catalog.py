"""Remote model catalog fetcher (WebUI side).

The docs site publishes ``model-catalog.json`` (built by
``intellect-team/scripts/build_model_catalog.py``) with every direct provider's
model list.  This module fetches, validates and caches that manifest so the
WebUI picks up provider model updates without a release — the generated
``api/model_catalog_generated.py`` remains the offline fallback.

Priority chain in ``api.config.get_available_models``::

    user allowlist > live probe > this manifest > generated/static table > hand table

Every failure path is silent (return ``{}``) — the picker must keep working
offline.  ``INTELLECT_WEBUI_MODEL_CATALOG=0`` disables the manifest entirely.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)

SUPPORTED_SCHEMA_VERSION = 1
DEFAULT_TTL_SECONDS = 3600.0
DEFAULT_FETCH_TIMEOUT = 8.0

#: Same dual-URL strategy as the agent's ``intellect_cli.model_catalog``: the
#: docs site is fronted by a CDN that intermittently bot-challenges non-browser
#: clients, so the raw GitHub copy is the fallback.
DEFAULT_CATALOG_URLS: tuple[str, ...] = (
    "https://ai.wust.edu.cn/docs/api/model-catalog.json",
    "https://raw.githubusercontent.com/ontoweb-cn/intellect-team/main/website/static/api/model-catalog.json",
)

_DISABLED_VALUES = frozenset({"0", "false", "off", "no", "disabled"})

_cache_lock = threading.Lock()
_catalog_cache: dict[str, dict] | None = None
_catalog_cache_source_mtime = 0.0
#: Content hash of the manifest the in-process cache was built from.  Consumers
#: (the ``/api/models`` 24h cache) key their own caches on this so a republished
#: manifest invalidates them instead of waiting out their TTL.
_catalog_cache_id: str = ""
#: Normalized view of ``_catalog_cache`` (built once per catalog load).
_provider_models_cache: dict[str, list[dict]] | None = None
#: Failure backoff — a dead/unreachable manifest must not be retried per call.
_failure_backoff_seconds = 300.0
_last_failure_ts = 0.0


def enabled() -> bool:
    """Return ``False`` when the operator switched the manifest off."""
    raw = os.environ.get("INTELLECT_WEBUI_MODEL_CATALOG", "").strip().lower()
    return raw not in _DISABLED_VALUES


def _catalog_urls() -> tuple[str, ...]:
    override = os.environ.get("INTELLECT_WEBUI_MODEL_CATALOG_URL", "").strip()
    if override:
        return (override, *DEFAULT_CATALOG_URLS)
    return DEFAULT_CATALOG_URLS


def _cache_path() -> Path:
    """Disk cache location — next to the other WebUI state files."""
    from api.config import STATE_DIR

    return Path(STATE_DIR) / "model_catalog_cache.json"


def _validate_manifest(data: object) -> bool:
    """Minimum shape check; unknown/missing optional fields are fine."""
    if not isinstance(data, dict):
        return False
    version = data.get("version")
    if not isinstance(version, int) or version > SUPPORTED_SCHEMA_VERSION:
        logger.info("model catalog: unsupported manifest version %r", version)
        return False
    providers = data.get("providers")
    if not isinstance(providers, dict):
        return False
    for pid, block in providers.items():
        if not isinstance(pid, str) or not isinstance(block, dict):
            return False
        models = block.get("models")
        if not isinstance(models, list):
            return False
        for entry in models:
            if not isinstance(entry, dict):
                return False
            if not isinstance(entry.get("id"), str) or not entry["id"].strip():
                return False
    return True


def _read_disk_cache() -> tuple[dict[str, dict] | None, str, float]:
    try:
        path = _cache_path()
        mtime = path.stat().st_mtime
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ImportError):
        return None, "", 0.0
    if not _validate_manifest(data):
        return None, "", 0.0
    return data.get("providers", {}), str(data.get("catalog_id") or ""), mtime


def _write_disk_cache(providers: dict[str, dict], catalog_id: str = "") -> None:
    try:
        path = _cache_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "version": SUPPORTED_SCHEMA_VERSION,
                    "catalog_id": catalog_id,
                    "providers": providers,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except (OSError, ImportError) as exc:
        logger.debug("model catalog cache write failed: %s", exc)


def _fetch_manifest(timeout: float = DEFAULT_FETCH_TIMEOUT) -> dict | None:
    """Return the whole manifest (``providers`` + ``catalog_id``), or ``None``."""
    for url in _catalog_urls():
        try:
            req = urllib.request.Request(
                url, headers={"Accept": "application/json", "User-Agent": "intellect-webui"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
                data = json.loads(resp.read().decode())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            logger.info("model catalog fetch failed (%s): %s", url, exc)
            continue
        if not _validate_manifest(data):
            logger.info("model catalog at %s failed schema validation", url)
            continue
        return data
    return None


def _disk_cache_mtime() -> float:
    """`stat()` only — the memory-cache fast path must not re-read the file."""
    try:
        return _cache_path().stat().st_mtime
    except (OSError, ImportError):
        return 0.0


def get_catalog(*, force_refresh: bool = False) -> dict[str, dict]:
    """Return raw ``{provider_id: block}`` from the manifest, or ``{}``."""
    global _catalog_cache, _catalog_cache_source_mtime, _provider_models_cache
    global _catalog_cache_id, _last_failure_ts

    if not enabled():
        return {}

    with _cache_lock:
        if _catalog_cache is not None and not force_refresh:
            # Fast path: a stat() is enough to prove the on-disk copy is the
            # one we already hold — no file read / JSON parse per call.
            mtime = _disk_cache_mtime()
            if (
                mtime
                and mtime == _catalog_cache_source_mtime
                and (time.time() - mtime) < DEFAULT_TTL_SECONDS
            ):
                return _catalog_cache

        disk, disk_id, mtime = _read_disk_cache()
        now = time.time()
        fresh = disk is not None and (now - mtime) < DEFAULT_TTL_SECONDS
        if not force_refresh and fresh and disk is not None:
            _catalog_cache, _catalog_cache_source_mtime = disk, mtime
            _catalog_cache_id = disk_id
            _provider_models_cache = _normalize(disk)
            return disk

        if not force_refresh and (now - _last_failure_ts) < _failure_backoff_seconds:
            fetched = None
        else:
            fetched = _fetch_manifest()
            if fetched is None:
                _last_failure_ts = now

        if fetched is not None:
            providers = fetched.get("providers", {})
            catalog_id = str(fetched.get("catalog_id") or "")
            _write_disk_cache(providers, catalog_id)
            _last_failure_ts = 0.0
            _, new_id, new_mtime = _read_disk_cache()
            _catalog_cache = providers
            _catalog_cache_source_mtime = new_mtime or now
            _catalog_cache_id = new_id or catalog_id
            _provider_models_cache = _normalize(providers)
            return providers

        if disk is not None:  # stale copy beats nothing
            _catalog_cache, _catalog_cache_source_mtime = disk, mtime
            _catalog_cache_id = disk_id
            _provider_models_cache = _normalize(disk)
            return disk
        return {}


def _normalize(providers: dict[str, dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for pid, block in providers.items():
        entries: list[dict] = []
        for raw in block.get("models", []):
            mid = str(raw.get("id") or "").strip()
            if not mid:
                continue
            entry: dict = {"id": mid}
            label = raw.get("label")
            if isinstance(label, str) and label.strip():
                entry["label"] = label.strip()
            if raw.get("legacy"):
                entry["legacy"] = True
            entries.append(entry)
        if entries:
            out[pid] = entries
    return out


def get_provider_models(*, force_refresh: bool = False) -> dict[str, list[dict]]:
    """Return ``{provider_id: [{"id", "label"?, "legacy"?}, ...]}``."""
    if not force_refresh and _provider_models_cache is not None and _catalog_cache is not None:
        return _provider_models_cache
    return _normalize(get_catalog(force_refresh=force_refresh))


def get_provider_default(provider_id: str) -> str:
    """Return the manifest's preferred model for *provider_id*, or ``""``."""
    block = get_catalog().get(provider_id)
    if not isinstance(block, dict):
        return ""
    return str(block.get("default_model") or "").strip()


def get_catalog_id() -> str:
    """Return the manifest's content hash (``""`` when unavailable/disabled).

    Cache layers downstream of the manifest key on this: the ``/api/models``
    24h cache would otherwise keep serving a superseded catalog until its TTL
    expired, because a manifest republish changes no local file it fingerprints.
    """
    global _catalog_cache_id
    if not enabled():
        return ""
    get_catalog()
    with _cache_lock:
        return _catalog_cache_id


def reset_cache() -> None:
    """Clear the in-process cache (tests / explicit refresh)."""
    global _catalog_cache, _catalog_cache_source_mtime, _provider_models_cache
    global _last_failure_ts, _catalog_cache_id
    with _cache_lock:
        _catalog_cache = None
        _provider_models_cache = None
        _catalog_cache_source_mtime = 0.0
        _catalog_cache_id = ""
        _last_failure_ts = 0.0
