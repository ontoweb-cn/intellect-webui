"""WebUI Plugin Manager API routes.

Implements the read/write endpoints under ``/api/plugins/manage/*`` that
back the Plugins panel (spec: ``spec/webui-plugin-manager.md``).

The read endpoints (``/list``, ``/<key>``, ``/<key>/config``,
``/<key>/logs``, ``/<key>/schema``, ``/market``) are available to any
authenticated browser session. The mutating endpoints (``/install``,
``/<key>/uninstall``, ``/<key>/enable``, ``/<key>/disable``,
``/<key>/reload``, ``PUT /<key>/config``) require the admin role.

Responses follow the project convention: success returns the payload
object directly (e.g. ``{"plugins": [...]}``), errors return
``{"error": "<message>", "code": "<CODE>"}`` with the appropriate HTTP
status.
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, unquote

from api.helpers import bad, j, read_body

logger = logging.getLogger(__name__)

_SUBSYSTEM_MANAGED_KINDS = {"exclusive", "model-provider", "rag"}


def _uses_remote_agent_runtime() -> bool:
    return bool(os.environ.get("INTELLECT_REMOTE_AGENT_URL", "").strip())


def _get_active_memory_provider() -> str:
    """Return the configured ``memory.provider`` name ('' = built-in only).

    Memory providers are exclusive plugins: they are activated by this
    config key instead of ``plugins.enabled``, so the general plugin manager
    only records their manifest for introspection.
    """
    try:
        from intellect_cli.config import load_config
        config = load_config() or {}
    except Exception:
        return ""
    try:
        memory = config.get("memory") or {}
    except Exception:
        return ""
    return str(memory.get("provider", "") or "")


def _plugin_management_fields(plugin: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(plugin.get("kind") or "standalone")
    if kind in _SUBSYSTEM_MANAGED_KINDS:
        if kind == "exclusive":
            active_provider = _get_active_memory_provider()
            # Only the provider actually selected in memory.provider is active.
            # Other installed memory plugins (kind="exclusive") must not show
            # the "active provider" badge just because *some* provider is set.
            plugin_key = str(plugin.get("key") or "").strip()
            plugin_name = str(plugin.get("name") or "").strip()
            provider_matches = bool(active_provider) and active_provider in {
                plugin_key,
                plugin_name,
            }
            return {
                "toggleable": False,
                "management_scope": "subsystem",
                "provider_active": provider_matches,
                "provider_name": active_provider,
                "management_reason": (
                    f"Active memory provider: '{active_provider}'. It is managed "
                    "by the memory subsystem, not by the general plugin switch."
                    if provider_matches
                    else (
                        "Not selected as the active memory provider. Activate it "
                        "via Settings → Memory Provider (memory.provider in "
                        "config.yaml); it is managed by the memory subsystem, "
                        "not by the general plugin switch."
                    )
                ),
            }
        return {
            "toggleable": False,
            "management_scope": "subsystem",
            "management_reason": (
                "This plugin is managed by its provider configuration, "
                "not by the general plugin switch."
            ),
        }
    if _uses_remote_agent_runtime():
        return {
            "toggleable": False,
            "management_scope": "remote",
            "management_reason": (
                "Remote mode runs plugins in the Gateway. The current Gateway "
                "does not expose a plugin-management API for live toggles."
            ),
        }
    return {
        "toggleable": True,
        "management_scope": "webui",
        "management_reason": "",
    }


def _exclusive_display_state(plugin: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize exclusive-plugin display state for the WebUI manager.

    The general loader intentionally records exclusive plugins with
    ``status="skipped_exclusive"`` and a static explanatory ``error`` string.
    That raw string is not an error and would mislead users in the manager
    panel, so we replace it with a friendly display state derived from the
    active ``memory.provider`` config.
    """
    if str(plugin.get("kind") or "") != "exclusive":
        return plugin
    provider_active = bool(plugin.get("provider_active"))
    plugin["error"] = ""
    plugin["status"] = "exclusive_active" if provider_active else "skipped_exclusive"
    plugin["activation"] = "exclusive"
    # ``enabled`` mirrors whether the provider is currently selected so older
    # WebUI clients that key off ``enabled`` don't render an active provider
    # as "disabled". New clients should prefer ``provider_active``.
    plugin["enabled"] = provider_active
    return plugin


def _reject_unmanageable_plugin(handler, manager, key: str) -> bool:
    detail = manager.get_plugin_detail(key)
    management = _plugin_management_fields(detail)
    if management["toggleable"]:
        return False
    return _error(
        handler,
        "PLUGIN_TOGGLE_UNAVAILABLE",
        management["management_reason"],
        status=409,
        details={"key": key, **management},
    )


# ── RBAC ────────────────────────────────────────────────────────────────────

# Mutating endpoints require the admin role. Read endpoints require only
# an authenticated session. The actual role check is delegated to the
# shared WebUI auth layer (api.auth) so we don't duplicate the logic.


def _is_admin(handler) -> bool:
    """Return True if the current session has admin privileges.

    Falls back to True when no auth is configured (first-run / dev mode)
    so the panel is usable out of the box.
    """
    try:
        from api import auth as _auth  # type: ignore
    except Exception:
        # No auth module → assume open mode.
        return True
    for fn_name in ("is_admin_session", "is_admin"):
        fn = getattr(_auth, fn_name, None)
        if callable(fn):
            try:
                return bool(fn(handler))
            except Exception:
                logger.debug("admin check %s failed", fn_name, exc_info=True)
                continue
    # Member mode: resolve member_id from session cookie and check role.
    try:
        from urllib.parse import urlparse  # type: ignore
        from api.members import resolve_member_id, _resolve_member_role  # type: ignore
        # parsed path is not available here; pass a dummy (cookies are read
        # from handler.headers, parsed.query is only used by query_params
        # which resolve_member_id does not invoke).
        mid = resolve_member_id(handler, urlparse(""))
        if mid:
            role = _resolve_member_role(mid)
            if role in ("owner", "admin"):
                return True
            return False
    except Exception:
        logger.debug("member admin check failed", exc_info=True)
    # Last resort: if auth is enabled but we can't determine the role,
    # fail closed for safety.
    try:
        if getattr(_auth, "is_auth_enabled", lambda: False)():
            return False
    except Exception:
        pass
    return True


def _require_admin(handler):
    """Return None if the session is admin, else a JSON 403 response."""
    if _is_admin(handler):
        return None
    return _error(handler, "FORBIDDEN", "Admin privileges required", status=403)


# ── Response helpers ────────────────────────────────────────────────────────


def _ok(handler, result: Any, status: int = 200) -> bool:
    """Return a success response.

    Matches the project convention: the payload is returned directly
    (e.g. ``{"plugins": [...]}``) rather than wrapped in an envelope.
    Returns True so the routes dispatcher knows the request was handled.
    """
    j(handler, result, status=status)
    return True


def _error(
    handler,
    code: str,
    message: str,
    *,
    status: int = 400,
    details: Optional[Dict[str, Any]] = None,
) -> bool:
    """Return an error response in the project convention ``{error, code}``.

    Returns True so the routes dispatcher stops matching.
    """
    payload: Dict[str, Any] = {"error": message, "code": code}
    if details:
        payload["details"] = details
    j(handler, payload, status=status)
    return True


# ── PluginManager access ────────────────────────────────────────────────────


# 503 业务文案：宿主没有 intellect_cli.plugins（仅 toolkit 部署 / 远程 gateway 模式）
_PLUGIN_HOST_UNAVAILABLE_MSG = (
    "插件宿主不可用：当前运行环境未提供 intellect_cli.plugins（仅 toolkit 部署或远程网关模式）。"
    "插件的启停/安装/配置需要在主程序宿主中执行。"
)

def _host_plugins_available() -> bool:
    """True when the host-provided plugin manager can be imported.

    ``intellect_cli.plugins`` is a main-program capability — toolkit-only
    deploys (dev no-package) raise HostCapabilityUnavailable (an
    ImportError subclass) from find_spec.
    """
    try:
        import importlib.util as _iu

        return _iu.find_spec("intellect_cli.plugins") is not None
    except Exception:
        return False


def _get_manager():
    """Return the global PluginManager singleton (lazy)."""
    from intellect_cli.plugins import get_plugin_manager

    return get_plugin_manager()


# ── Agent cache invalidation ─────────────────────────────────────────────────
#
# Plugin enable/disable/reload/config changes must take effect immediately.
# Existing sessions hold cached AIAgent instances with the OLD tool list, so
# we evict all cached agents.  The next message in any session creates a new
# agent that re-reads the config and gets the updated toolset.  Memory work
# is committed before each agent is dropped (via _evict_session_agent) to
# avoid data loss.  The _tool_defs_cache is also cleared so tool schemas are
# recomputed on the next request.


def _invalidate_agent_cache() -> None:
    """Evict all cached session agents so plugin changes take effect now.

    Safely commits pending memory work before dropping each agent handle.
    Also clears the tool-definitions memoization cache.
    """
    try:
        from api.config import (
            SESSION_AGENT_CACHE,
            SESSION_AGENT_CACHE_LOCK,
            _evict_session_agent,
        )
    except Exception:
        logger.debug("agent cache invalidation skipped — module not available", exc_info=True)
        return

    # Snapshot unique session IDs under the lock, then evict each outside
    # the lock to avoid holding it during (potentially slow) memory commits.
    with SESSION_AGENT_CACHE_LOCK:
        sids = list({k.rsplit(":", 1)[-1] for k in SESSION_AGENT_CACHE})

    for sid in sids:
        try:
            _evict_session_agent(sid)
        except Exception:
            logger.debug("agent eviction failed for %s", sid, exc_info=True)

    # Clear the tool-definitions memoization cache so the next agent gets
    # freshly-computed schemas reflecting the new plugin state.
    try:
        from model_tools import _clear_tool_defs_cache
        _clear_tool_defs_cache()
    except Exception:
        logger.debug("tool defs cache clear skipped", exc_info=True)


# ── Exception → error code mapping ──────────────────────────────────────────


def _map_plugin_error(handler, exc: Exception) -> bool:
    """Map a PluginManager exception to a JSON error response."""
    # Host-capability probe: in toolkit-only deploys this import itself
    # raises HostCapabilityUnavailable, which used to escape _map_plugin_error
    # and turn an already-handled failure into a raw 500.
    try:
        from intellect_cli.plugins import (
            InstallUrlInvalidError,
            PluginAlreadyInstalledError,
            PluginBundledError,
            PluginConfigInvalidError,
            PluginInstallFailedError,
            PluginNotFoundError,
        )
    except ImportError:
        if isinstance(exc, ImportError):
            return _error(
                handler,
                "PLUGIN_HOST_UNAVAILABLE",
                _PLUGIN_HOST_UNAVAILABLE_MSG,
                status=503,
            )
        logger.warning("plugin manage error: %s", exc, exc_info=True)
        return _error(handler, "INTERNAL", "Internal error", status=500)

    if isinstance(exc, PluginNotFoundError):
        return _error(handler, "PLUGIN_NOT_FOUND", str(exc), status=404)
    if isinstance(exc, PluginBundledError):
        return _error(handler, "PLUGIN_BUNDLED", str(exc), status=400)
    if isinstance(exc, PluginAlreadyInstalledError):
        return _error(handler, "PLUGIN_ALREADY_INSTALLED", str(exc), status=409)
    if isinstance(exc, PluginInstallFailedError):
        return _error(handler, "INSTALL_FAILED", str(exc), status=500)
    if isinstance(exc, InstallUrlInvalidError):
        return _error(handler, "INVALID_URL", str(exc), status=400)
    if isinstance(exc, PluginConfigInvalidError):
        return _error(handler, "CONFIG_INVALID", str(exc), status=400)
    logger.warning("plugin manage error: %s", exc, exc_info=True)
    return _error(handler, "INTERNAL", "Internal error", status=500)


# ── Async install task tracking ─────────────────────────────────────────────
#
# Install can take a while (git clone, pip install). We track running
# installs in-memory so the UI can poll status. The dict is keyed by a
# generated task_id.

_INSTALL_TASKS: Dict[str, Dict[str, Any]] = {}
_INSTALL_LOCK = threading.Lock()


def _new_task_id(prefix: str = "install") -> str:
    import uuid

    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _track_task(task_id: str, status: str, message: str = "", **extra: Any) -> None:
    with _INSTALL_LOCK:
        task = _INSTALL_TASKS.setdefault(task_id, {})
        task["status"] = status
        task["message"] = message
        task.update(extra)


# ── Path parsing ────────────────────────────────────────────────────────────

_PREFIX = "/api/plugins/manage/"


def _split_path(path: str):
    """Split a plugin-manage path into (key, action) or (None, action).

    Examples:
        /api/plugins/manage/list                 → (None, "list")
        /api/plugins/manage/market               → (None, "market")
        /api/plugins/manage/install              → (None, "install")
        /api/plugins/manage/<key>                → ("<key>", "detail")
        /api/plugins/manage/<key>/config         → ("<key>", "config")
        /api/plugins/manage/<key>/logs           → ("<key>", "logs")
        /api/plugins/manage/<key>/schema         → ("<key>", "schema")
        /api/plugins/manage/<key>/enable         → ("<key>", "enable")
        /api/plugins/manage/<key>/disable        → ("<key>", "disable")
        /api/plugins/manage/<key>/reload         → ("<key>", "reload")
        /api/plugins/manage/<key>/uninstall      → ("<key>", "uninstall")
        /api/plugins/manage/market/install       → (None, "market/install")
        /api/plugins/manage/bulk                 → (None, "bulk")

    Keys may contain slashes (e.g. ``rag/lightrag``); we match known action
    suffixes from the end of the path so the key can be multi-segment.
    """
    if not path.startswith(_PREFIX):
        return None, None
    rest = path[len(_PREFIX):]
    # Special top-level actions (no key)
    if rest in {"list", "market", "install", "bulk"}:
        return None, rest
    if rest == "market/install":
        return None, "market/install"
    # Known key-scoped action suffixes. Match from the end so that keys
    # containing "/" (e.g. "rag/lightrag") are preserved.
    known_actions = {"config", "logs", "schema", "enable", "disable",
                     "reload", "uninstall", "upload-rules-file"}
    parts = rest.split("/")
    if len(parts) == 1:
        # /<key> with no action → detail
        return unquote(parts[0]), "detail"
    if parts[-1] in known_actions:
        # /<key>/<action> — key may contain "/"
        key = "/".join(parts[:-1])
        return unquote(key), unquote(parts[-1])
    # Unknown trailing segment → treat whole thing as key (detail)
    return unquote(rest), "detail"


# ── GET handlers ────────────────────────────────────────────────────────────


def handle_get(handler, parsed) -> bool:
    """Dispatch GET /api/plugins/manage/* routes."""
    if not _host_plugins_available():
        return _error(
            handler,
            "PLUGIN_HOST_UNAVAILABLE",
            _PLUGIN_HOST_UNAVAILABLE_MSG,
            status=503,
        )
    key, action = _split_path(parsed.path)
    try:
        if action == "list" and key is None:
            return _handle_list(handler, parsed)
        if action == "market" and key is None:
            return _handle_market(handler, parsed)
        if action == "detail" and key:
            return _handle_detail(handler, key)
        if action == "config" and key:
            return _handle_get_config(handler, key)
        if action == "schema" and key:
            return _handle_get_schema(handler, key)
        if action == "logs" and key:
            return _handle_get_logs(handler, key, parsed)
        return _error(handler, "NOT_FOUND", f"Unknown path: {parsed.path}", status=404)
    except Exception as exc:
        return _map_plugin_error(handler, exc)


# ── POST handlers ───────────────────────────────────────────────────────────


def handle_post(handler, parsed) -> bool:
    """Dispatch POST /api/plugins/manage/* routes."""
    if not _host_plugins_available():
        return _error(
            handler,
            "PLUGIN_HOST_UNAVAILABLE",
            "插件管理需要 Intellect 主程序包（当前为独立工具层环境）",
            status=503,
        )
    key, action = _split_path(parsed.path)
    try:
        if action == "install" and key is None:
            return _handle_install(handler, parsed)
        if action == "market/install" and key is None:
            return _handle_market_install(handler, parsed)
        if action == "bulk" and key is None:
            denied = _require_admin(handler)
            if denied:
                return denied
            return _handle_bulk(handler, parsed)
        if action in {"enable", "disable", "reload", "uninstall"} and key:
            # All mutating key-scoped actions require admin.
            denied = _require_admin(handler)
            if denied:
                return denied
            if action == "enable":
                return _handle_enable(handler, key)
            if action == "disable":
                return _handle_disable(handler, key)
            if action == "reload":
                return _handle_reload(handler, key)
            if action == "uninstall":
                return _handle_uninstall(handler, key, parsed)
        # PUT-style config update is sent as POST here (WebUI standard).
        if action == "config" and key:
            denied = _require_admin(handler)
            if denied:
                return denied
            return _handle_put_config(handler, key, parsed)
        # Upload a custom reasoning rules file (.pie / .ttl) for the KG
        # plugin's GraphDB backend.  Multipart POST; validated server-side.
        if action == "upload-rules-file" and key:
            denied = _require_admin(handler)
            if denied:
                return denied
            return _handle_upload_rules_file(handler, key, parsed)
        return _error(handler, "NOT_FOUND", f"Unknown path: {parsed.path}", status=404)
    except Exception as exc:
        return _map_plugin_error(handler, exc)


# ── Route implementations ───────────────────────────────────────────────────


def _handle_list(handler, parsed) -> bool:
    """GET /api/plugins/manage/list — list all plugins."""
    mgr = _get_manager()
    mgr.discover_and_load(force=False)
    plugins = mgr.list_plugins()
    # Enrich with stats and source_path.
    enriched = []
    enabled_count = 0
    for p in plugins:
        p = {**p, **_plugin_management_fields(p)}
        p = _exclusive_display_state(p)
        if p.get("enabled"):
            enabled_count += 1
        enriched.append(p)
    total = len(enriched)
    return _ok(handler, {
        "plugins": enriched,
        "total": total,
        "enabled_count": enabled_count,
        "disabled_count": total - enabled_count,
    })


def _handle_detail(handler, key: str) -> bool:
    """GET /api/plugins/manage/<key> — single plugin detail."""
    mgr = _get_manager()
    mgr.discover_and_load(force=False)
    detail = mgr.get_plugin_detail(key)
    detail = {**detail, **_plugin_management_fields(detail)}
    detail = _exclusive_display_state(detail)
    return _ok(handler, detail)


def _handle_get_config(handler, key: str) -> bool:
    """GET /api/plugins/manage/<key>/config — read plugin config."""
    mgr = _get_manager()
    mgr.discover_and_load(force=False)
    result = mgr.get_plugin_config(key)
    return _ok(handler, result)


def _handle_get_schema(handler, key: str) -> bool:
    """GET /api/plugins/manage/<key>/schema — read plugin config schema."""
    mgr = _get_manager()
    mgr.discover_and_load(force=False)
    detail = mgr.get_plugin_detail(key)
    return _ok(handler, {
        "key": detail["key"],
        "schema": detail.get("config_schema", {"type": "object", "properties": {}}),
    })


def _handle_get_logs(handler, key: str, parsed) -> bool:
    """GET /api/plugins/manage/<key>/logs — read plugin logs."""
    query = parse_qs(parsed.query)
    limit_raw = (query.get("limit", ["100"])[0] or "100").strip()
    level = (query.get("level", [""])[0] or "").strip() or None
    try:
        limit = max(1, min(int(limit_raw), 1000))
    except (ValueError, TypeError):
        limit = 100
    mgr = _get_manager()
    mgr.discover_and_load(force=False)
    result = mgr.get_plugin_logs(key, limit=limit, level=level)
    return _ok(handler, result)


def _handle_market(handler, parsed) -> bool:
    """GET /api/plugins/manage/market — browse plugin market (stub).

    The market catalog is not yet implemented; return an empty list so
    the UI can render the empty state gracefully.
    """
    return _ok(handler, {
        "plugins": [],
        "total": 0,
        "market_available": False,
        "message": "Plugin market is not configured.",
    })


def _handle_market_install(handler, parsed) -> bool:
    """POST /api/plugins/manage/market/install — install from market (stub)."""
    return _error(
        handler,
        "MARKET_UNAVAILABLE",
        "Plugin market is not configured.",
        status=501,
    )


def _handle_enable(handler, key: str) -> bool:
    """POST /api/plugins/manage/<key>/enable — enable a plugin."""
    mgr = _get_manager()
    if _reject_unmanageable_plugin(handler, mgr, key):
        return True
    result = mgr.enable_plugin(key)
    # A config-level enable "succeeds" even when the general loader cannot
    # activate the plugin (e.g. a register()-less plugin loaded by its own
    # subsystem — status "skipped_no_register"). Only a hard load failure
    # (status "failed") should be surfaced as an error; the plugin was still
    # written to plugins.enabled and its skills/config are active.
    if result.get("status") == "failed":
        return _error(
            handler,
            "PLUGIN_NOT_LOADED",
            result.get("error") or f"Plugin '{key}' could not be loaded",
            status=409,
            details=result,
        )
    # Only invalidate the agent cache when the toolset actually changed.
    _invalidate_agent_cache()
    return _ok(handler, result)


def _handle_disable(handler, key: str) -> bool:
    """POST /api/plugins/manage/<key>/disable — disable a plugin."""
    mgr = _get_manager()
    if _reject_unmanageable_plugin(handler, mgr, key):
        return True
    result = mgr.disable_plugin(key)
    _invalidate_agent_cache()
    return _ok(handler, result)


def _handle_reload(handler, key: str) -> bool:
    """POST /api/plugins/manage/<key>/reload — reload a plugin."""
    mgr = _get_manager()
    result = mgr.reload_plugin(key)
    _invalidate_agent_cache()
    return _ok(handler, result)


def _handle_bulk(handler, parsed) -> bool:
    """POST /api/plugins/manage/bulk — batch enable/disable plugins.

    Body: ``{"keys": ["<key>", ...], "action": "enable"|"disable"}``.

    Updates ``plugins.enabled``/``plugins.disabled`` in config.yaml in one
    write, then triggers a single ``discover_and_load(force=True)``. This
    avoids N×30s socket timeouts when toggling many plugins one-by-one
    (each toggle previously triggered its own force reload).

    Keys not currently discovered, and keys whose plugin is not toggleable
    (subsystem-managed kinds or remote mode), are skipped (reported in
    ``skipped``) — not treated as errors, so the bulk operation stays
    idempotent for the rest of the set and cannot bypass the per-plugin gate.
    """
    body = read_body(handler)
    keys = body.get("keys") or []
    action = body.get("action")
    if action not in {"enable", "disable"}:
        return _error(
            handler,
            "BAD_REQUEST",
            "Field 'action' must be 'enable' or 'disable'",
            status=400,
        )
    if not isinstance(keys, list) or not keys:
        return _error(
            handler,
            "BAD_REQUEST",
            "Field 'keys' must be a non-empty list of plugin keys",
            status=400,
        )

    from intellect_cli import plugins_cmd

    mgr = _get_manager()
    enabled_set = plugins_cmd._get_enabled_set()
    disabled_set = plugins_cmd._get_disabled_set()

    applied: list[str] = []
    skipped: list[dict] = []
    for key in keys:
        loaded = mgr._find_loaded(key)
        if loaded is None:
            skipped.append({"key": key, "reason": "not_found"})
            continue
        # Respect the same non-toggleable gate as the single-key endpoints:
        # subsystem-managed kinds (exclusive/model-provider/rag) and any
        # plugin under a remote agent runtime must not be toggled here either,
        # otherwise the bulk path silently bypasses the per-plugin protection.
        if not _plugin_management_fields({
            "kind": loaded.manifest.kind,
            "key": loaded.manifest.key or loaded.manifest.name,
            "name": loaded.manifest.name,
        })["toggleable"]:
            skipped.append({"key": key, "reason": "not_toggleable"})
            continue
        reg_key = mgr._config_plugin_key(loaded.manifest)
        if action == "enable":
            enabled_set.add(reg_key)
            disabled_set.discard(reg_key)
        else:
            enabled_set.discard(reg_key)
            disabled_set.add(reg_key)
        applied.append(reg_key)

    # Persist both sets in two writes, then a single force reload.
    plugins_cmd._save_enabled_set(enabled_set)
    plugins_cmd._save_disabled_set(disabled_set)
    mgr.discover_and_load(force=True)
    _invalidate_agent_cache()

    return _ok(handler, {
        "action": action,
        "applied": applied,
        "skipped": skipped,
        "count": len(applied),
    })


def _handle_uninstall(handler, key: str, parsed) -> bool:
    """POST /api/plugins/manage/<key>/uninstall — uninstall a plugin."""
    body = read_body(handler)
    confirm = bool(body.get("confirm", False))
    purge_config = bool(body.get("purge_config", False))
    if not confirm:
        return _error(
            handler,
            "CONFIRM_REQUIRED",
            "Uninstall requires confirm=true in the request body.",
            status=400,
        )
    mgr = _get_manager()
    result = mgr.uninstall_plugin(key, confirm=True, purge_config=purge_config)
    _invalidate_agent_cache()
    return _ok(handler, result)


def _handle_put_config(handler, key: str, parsed) -> bool:
    """POST /api/plugins/manage/<key>/config — update plugin config."""
    body = read_body(handler)
    # Accept both {"config": {...}} and a bare {...} body for convenience.
    config_value = body.get("config", body) if isinstance(body, dict) else None
    if not isinstance(config_value, dict):
        return _error(
            handler,
            "CONFIG_INVALID",
            "Request body must be a JSON object (or {\"config\": {...}}).",
            status=400,
        )
    reload_flag = bool(body.get("reload", True)) if isinstance(body, dict) else True
    mgr = _get_manager()
    result = mgr.set_plugin_config(key, config_value, reload=reload_flag)
    _invalidate_agent_cache()
    return _ok(handler, result)


def _handle_upload_rules_file(handler, key: str, parsed) -> bool:
    """POST /api/plugins/manage/<key>/upload-rules-file

    Upload a custom reasoning rules file (``.pie`` or ``.ttl``) for the
    KG plugin's GraphDB backend.  The file is validated server-side for:

      * extension (``.pie`` / ``.ttl`` only)
      * size (≤ 5 MB)
      * UTF-8 decodability
      * format (Turtle parse for ``.ttl``; structural check for ``.pie``)

    On success the file is saved to
    ``$INTELLECT_HOME/plugins/<key>/rules/<filename>`` and the saved
    path is returned.  The caller then sets ``custom_rules_file`` in the
    plugin config to this path.
    """
    import os
    import time

    # Only the knowledge-graph plugin supports custom rules files.
    if key != "knowledge-graph":
        return _error(
            handler,
            "UNSUPPORTED_PLUGIN",
            "Custom reasoning rules files are only supported by the "
            "knowledge-graph plugin.",
            status=400,
        )

    # Parse multipart upload
    content_type = handler.headers.get("Content-Type", "")
    if "multipart/form-data" not in content_type:
        return _error(
            handler,
            "BAD_CONTENT_TYPE",
            "Expected multipart/form-data upload.",
            status=400,
        )
    try:
        from api.upload import parse_multipart
        content_length = int(handler.headers.get("Content-Length", 0))
        _fields, files = parse_multipart(handler.rfile, content_type, content_length)
    except Exception as exc:
        logger.warning("upload-rules-file: multipart parse failed: %s", exc)
        return _error(handler, "PARSE_FAILED", str(exc), status=400)

    if not files:
        return _error(handler, "NO_FILE", "No file uploaded.", status=400)

    # parse_multipart returns files as {field_name: (filename, body_bytes)}
    # We accept the file under the "file" field, but fall back to the
    # first available file entry for robustness.
    if "file" in files:
        filename, file_data = files["file"]
    else:
        filename, file_data = next(iter(files.values()))
    if not filename:
        return _error(handler, "NO_FILENAME", "No filename in upload.", status=400)

    # ── Server-side validation ────────────────────────────────────────
    # 1. Extension check
    fname_lower = filename.lower()
    ext = os.path.splitext(fname_lower)[1]
    if ext not in (".pie", ".ttl"):
        return _error(
            handler,
            "BAD_FILE_TYPE",
            f"Unsupported file type '{ext or '(none)'}'. Only .pie and .ttl "
            "are accepted.",
            status=400,
        )
    # 2. Size check (5 MB)
    max_size = 5 * 1024 * 1024
    if len(file_data) > max_size:
        return _error(
            handler,
            "FILE_TOO_LARGE",
            f"File too large ({len(file_data)} bytes); max 5 MB.",
            status=400,
        )
    if not file_data:
        return _error(handler, "EMPTY_FILE", "Uploaded file is empty.", status=400)
    # 3. UTF-8 decode
    try:
        content = file_data.decode("utf-8")
    except UnicodeDecodeError:
        return _error(
            handler,
            "BAD_ENCODING",
            "File is not valid UTF-8 text.",
            status=400,
        )
    # 4. Format validation
    if ext == ".ttl":
        try:
            from rdflib import Graph
            g = Graph()
            g.parse(data=content, format="turtle")
        except Exception as exc:
            return _error(
                handler,
                "BAD_FORMAT",
                f"File failed to parse as Turtle: {exc}",
                status=400,
            )
    else:  # .pie
        if "Rules:" not in content and "Axioms:" not in content:
            if not any(ln.lstrip().startswith(("r:", "[", "Rule"))
                       for ln in content.splitlines()):
                return _error(
                    handler,
                    "BAD_FORMAT",
                    "PIE file has no 'Rules:' section or rule definitions.",
                    status=400,
                )

    # ── Save to $INTELLECT_HOME/plugins/<key>/rules/ ──────────────────
    try:
        from intellect_constants import get_intellect_home
        dest_dir = get_intellect_home() / "plugins" / key / "rules"
    except Exception:
        # Fallback: ~/.intellect/plugins/<key>/rules/
        from pathlib import Path
        dest_dir = Path.home() / ".intellect" / "plugins" / key / "rules"
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return _error(handler, "SAVE_FAILED", str(exc), status=500)

    # Sanitize filename (no path traversal, no weird chars)
    safe_name = os.path.basename(filename)
    # Avoid clobbering existing files with the same name by appending a
    # timestamp suffix when a collision occurs.
    dest_path = dest_dir / safe_name
    if dest_path.exists():
        stem, suffix = os.path.splitext(safe_name)
        dest_path = dest_dir / f"{stem}.{int(time.time())}{suffix}"

    try:
        with open(dest_path, "wb") as f:
            f.write(file_data)
    except Exception as exc:
        return _error(handler, "SAVE_FAILED", str(exc), status=500)

    logger.info(
        "Uploaded custom rules file for plugin '%s': %s (%d bytes, type=%s)",
        key, dest_path, len(file_data), ext,
    )

    return _ok(handler, {
        "ok": True,
        "path": str(dest_path),
        "filename": safe_name,
        "size": len(file_data),
        "type": ext,
        "message": f"推理文件上传成功：{safe_name}",
    })


def _handle_install(handler, parsed) -> bool:
    """POST /api/plugins/manage/install — install a plugin.

    The install runs synchronously for now (git clone / pip install are
    usually fast enough). The response includes a task_id so the UI can
    poll for status if we later move to async.
    """
    body = read_body(handler)
    source = (body.get("source") or "").strip().lower()
    url = (body.get("url") or "").strip() or None
    package = (body.get("package") or "").strip() or None
    enable_after = bool(body.get("enable_after", True))
    install_deps = bool(body.get("install_deps", True))

    if source not in {"git", "path", "pip"}:
        return _error(
            handler,
            "INVALID_SOURCE",
            "source must be one of: git, path, pip",
            status=400,
        )

    task_id = _new_task_id("install")
    _track_task(task_id, "running", f"Installing plugin from {source}...")

    mgr = _get_manager()
    try:
        result = mgr.install_plugin(
            source=source,
            url=url,
            package=package,
            enable=enable_after,
            install_deps=install_deps,
        )
        _track_task(
            task_id,
            "done",
            "Install complete",
            result=result,
        )
        _invalidate_agent_cache()
        return _ok(handler, {
            "task_id": task_id,
            "status": "done",
            "result": result,
        })
    except Exception as exc:
        _track_task(task_id, "error", str(exc))
        raise
