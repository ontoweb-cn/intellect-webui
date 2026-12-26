"""Unified KB endpoint resolver for WebUI direct RAG paths (v3 A3/C3).

Thin wrapper around ``plugins.shared.kb_endpoint`` when the team repo is on
``sys.path``; otherwise a self-contained env-only fallback implementing the
same D1 contract:

* no ``INTELLECT_KB_URL`` → legacy direct config;
* ``GET {KB_URL}/kb/_meta`` 200 → KB mode (``{KB_URL}/kb/rag``);
* 404 → legacy fallback (``kb_endpoint_fallback``);
* 5xx / timeout → unavailable (no fallback; callers return 503).

Secrets are never logged.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)

ENV_KB_URL = "INTELLECT_KB_URL"
ENV_KB_KEY = "INTELLECT_KB_KEY"
ENV_KB_TENANT = "INTELLECT_KB_TENANT"

MODE_KB = "kb"
MODE_LEGACY = "legacy"
MODE_DISABLED = "disabled"
MODE_UNAVAILABLE = "unavailable"

_PROBE_TTL_OK = 30.0
_PROBE_TTL_ERR = 5.0
_PROBE_TIMEOUT = 2.0
_cache: dict[str, tuple[float, str]] = {}
_lock = threading.Lock()


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _env(name: str) -> str:
    value = str(os.environ.get(name) or "").strip()
    if value:
        return value
    try:
        from pathlib import Path

        home = os.environ.get("INTELLECT_HOME") or str(Path.home() / ".intellect")
        env_path = Path(home) / ".env"
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith(f"{name}="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def normalize_base_url(raw: str) -> str:
    url = str(raw or "").strip().rstrip("/")
    if not url:
        return ""
    if url.endswith("/api/v1"):
        url = url[: -len("/api/v1")].rstrip("/")
    for svc in ("rag", "mem", "dsl", "mcp"):
        suffix = f"/kb/{svc}"
        if url.endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
            break
    return url


def _probe_status(kb_url: str, *, force_refresh: bool = False) -> str:
    root = normalize_base_url(kb_url)
    if not root:
        return "absent"
    now = time.monotonic()
    if not force_refresh:
        with _lock:
            hit = _cache.get(root)
        if hit is not None:
            ttl = _PROBE_TTL_ERR if hit[1] == "error" else _PROBE_TTL_OK
            if now - hit[0] < ttl:
                return hit[1]
    req = urllib.request.Request(
        f"{root}/kb/_meta", headers={"Accept": "application/json"}, method="GET"
    )
    try:
        with urllib.request.urlopen(req, timeout=_PROBE_TIMEOUT) as resp:  # nosec B310
            code = int(getattr(resp, "status", 200) or 200)
            status = "ok" if code == 200 else "error"
    except urllib.error.HTTPError as exc:
        status = "absent" if exc.code == 404 else "error"
    except Exception:
        status = "error"
    with _lock:
        _cache[root] = (now, status)
    return status


def _team_resolve(
    service: str,
    legacy_base_url: str,
    legacy_api_key: str,
    force_refresh: bool,
) -> dict[str, Any] | None:
    """Delegate to the team shared resolver when importable."""
    try:
        from plugins.shared import kb_endpoint as team  # type: ignore

        res = team.resolve_kb(
            service,
            legacy_base_url=legacy_base_url,
            legacy_api_key=legacy_api_key,
            force_refresh=force_refresh,
        )
        return {
            "mode": res.mode,
            "base_url": res.base_url,
            "api_key": res.api_key,
            "tenant": res.kb_tenant,
            "kb_url": res.kb_url,
            "reason": res.reason,
        }
    except Exception:
        return None


def resolve(
    service: str = "rag",
    legacy_base_url: str = "",
    legacy_api_key: str = "",
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Resolve ``{mode, base_url, api_key, tenant, kb_url, reason}``.

    Prefers the team shared resolver when importable so WebUI and plugins
    cannot drift; falls back to the env-only implementation above.
    """
    delegated = _team_resolve(service, legacy_base_url, legacy_api_key, force_refresh)
    if delegated is not None:
        return delegated

    kb_url = _env(ENV_KB_URL)
    kb_key = _env(ENV_KB_KEY)
    kb_tenant = _env(ENV_KB_TENANT)
    if not kb_url:
        return {
            "mode": MODE_DISABLED,
            "base_url": legacy_base_url,
            "api_key": legacy_api_key,
            "tenant": "",
            "kb_url": "",
            "reason": "kb_not_configured",
        }
    root = normalize_base_url(kb_url)
    status = _probe_status(root, force_refresh=force_refresh)
    if status == "ok":
        return {
            "mode": MODE_KB,
            "base_url": f"{root}/kb/{service}",
            "api_key": kb_key,
            "tenant": kb_tenant,
            "kb_url": root,
            "reason": "",
        }
    if status == "absent":
        logger.warning(
            "kb_endpoint_fallback: %s/kb/_meta returned 404 — falling back to legacy direct config",
            root,
        )
        return {
            "mode": MODE_LEGACY,
            "base_url": legacy_base_url,
            "api_key": legacy_api_key,
            "tenant": kb_tenant,
            "kb_url": root,
            "reason": "kb_endpoint_fallback",
        }
    logger.warning(
        "kb_door_unavailable: KB facade at %s is unavailable — refusing to fall back",
        root,
    )
    return {
        "mode": MODE_UNAVAILABLE,
        "base_url": "",
        "api_key": "",
        "tenant": kb_tenant,
        "kb_url": root,
        "reason": "kb_door_unavailable",
    }


def kb_headers(resolution: dict[str, Any], *, user: str = "") -> dict[str, str]:
    """Headers for KB-mode requests (never X-Intellect-*)."""
    if resolution.get("mode") != MODE_KB:
        return {}
    headers: dict[str, str] = {}
    key = str(resolution.get("api_key") or "")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    tenant = str(resolution.get("tenant") or "")
    if tenant:
        headers["X-KB-Tenant"] = tenant
    if user:
        headers["X-KB-User"] = user
    return headers
