"""WebUI Plugin Manager API routes — pure Gateway proxy (C1-Rust).

All plugin-management business lives in the Rust Gateway
(``/v1/intellect/plugins*``). This module keeps only:

- RBAC helpers (``_is_admin`` / ``_require_admin`` — also imported by
  ``api/routes.py`` and ``api/ontology.py``)
- response helpers (``_ok`` / ``_error``)
- HTTP forwarding to the Gateway with the caller's member token (or the
  single-user Profile token when WebUI auth is disabled)
- Gateway error-shape → WebUI ``{error, code, details?}`` normalisation

No ``intellect_cli.plugins`` / in-process ``PluginManager`` code remains here.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from api.helpers import j, read_body

logger = logging.getLogger(__name__)

_PREFIX = "/api/plugins/manage/"
_GATEWAY_PREFIX = "/v1/intellect/plugins"
_MAX_MULTIPART_BYTES = 6 * 1024 * 1024
# Gateway installs are synchronous: git clone (120s) + pip deps (180s) or
# pip install (180s). Give install POSTs enough headroom so a slow legitimate
# install is not reported as a Gateway outage while it is still running.
_INSTALL_TIMEOUT_SECONDS = 360.0
_DEFAULT_POST_TIMEOUT_SECONDS = 60.0
_DEFAULT_GET_TIMEOUT_SECONDS = 30.0

# 503 业务文案：未配置远程 Gateway（不再回退 WebUI 进程内 Python 业务）
_PLUGIN_HOST_UNAVAILABLE_MSG = (
    "插件管理需要 Gateway 远程后端（当前未配置 INTELLECT_REMOTE_AGENT_URL）。"
    "请通过 Gateway 提供插件管理服务。"
)

# Gateway is an internal service — never route through env/system HTTP proxies.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _uses_remote_agent_runtime() -> bool:
    return bool(os.environ.get("INTELLECT_REMOTE_AGENT_URL", "").strip())


class _GatewayHTTPError(Exception):
    def __init__(self, status: int, payload: Any):
        super().__init__(f"gateway http {status}")
        self.status = status
        self.payload = payload


class _GatewayUnavailable(Exception):
    pass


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
        from api.members import resolve_member_id, _resolve_member_role  # type: ignore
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
    """Return a success response (payload directly, project convention)."""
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
    """Return an error response in the project convention ``{error, code}``."""
    payload: Dict[str, Any] = {"error": message, "code": code}
    if details:
        payload["details"] = details
    j(handler, payload, status=status)
    return True


# ── Gateway proxy ───────────────────────────────────────────────────────────


def _gateway_base_url() -> Optional[str]:
    try:
        from api.config import remote_agent_url

        return remote_agent_url()
    except Exception:
        raw = os.environ.get("INTELLECT_REMOTE_AGENT_URL", "").strip()
        return raw.rstrip("/") if raw else None


def _resolve_gateway_token(handler, parsed) -> Optional[str]:
    """Caller's member token, or the single-user Profile token in dev."""
    try:
        from api.members import _gateway_token_from_request

        token = _gateway_token_from_request(handler, parsed)
        if token:
            return token
    except Exception:
        logger.debug("member gateway token lookup failed", exc_info=True)

    # Single-user/dev fallback only when WebUI auth is not enabled.
    try:
        from api import auth as _auth

        is_enabled = getattr(_auth, "is_auth_enabled", None)
        auth_enabled = bool(is_enabled()) if callable(is_enabled) else False
    except Exception:
        auth_enabled = False
    if not auth_enabled:
        try:
            from api.config import remote_agent_token

            return remote_agent_token()
        except Exception:
            return None
    return None


def _gateway_path(parsed) -> str:
    rest = parsed.path[len(_PREFIX):]
    if rest == "list":
        path = _GATEWAY_PREFIX
    else:
        path = f"{_GATEWAY_PREFIX}/{rest}"
    query = getattr(parsed, "query", "") or ""
    if query:
        path = f"{path}?{query}"
    return path


def _proxy_request(
    method: str,
    path: str,
    *,
    token: Optional[str],
    body: Any = None,
    raw_body: Optional[bytes] = None,
    content_type: Optional[str] = None,
    timeout: float = 30.0,
):
    base = _gateway_base_url()
    if not base:
        raise _GatewayUnavailable("INTELLECT_REMOTE_AGENT_URL not configured")
    url = base.rstrip("/") + path
    if raw_body is not None:
        data = raw_body
    elif body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    else:
        data = None
    req = urllib.request.Request(url, data=data, method=method)
    if raw_body is not None and content_type:
        req.add_header("Content-Type", content_type)
    else:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read()
            payload = json.loads(raw) if raw else {}
            return resp.status, payload
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {"error": raw.decode("utf-8", "replace")[:300]}
        raise _GatewayHTTPError(exc.code, payload) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise _GatewayUnavailable(str(exc)) from None


def _normalise_gateway_error(payload: Any) -> tuple[str, str, Optional[Dict[str, Any]]]:
    code = "GATEWAY_ERROR"
    message = "Gateway request failed"
    details: Optional[Dict[str, Any]] = None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or code)
            message = str(err.get("message") or payload.get("message") or message)
            raw_details = err.get("details")
            if isinstance(raw_details, dict):
                details = raw_details
        elif isinstance(err, str) and err:
            code = err
            message = str(payload.get("message") or err)
        elif isinstance(payload.get("message"), str) and payload["message"]:
            message = payload["message"]
    return code, message, details


def _proxy_timeout(method: str, path: str) -> float:
    """Pick a socket timeout matching the Gateway operation's expected duration."""
    if method == "POST":
        clean_path = path.split("?", 1)[0].rstrip("/")
        if clean_path.endswith("/install"):
            return _INSTALL_TIMEOUT_SECONDS
        return _DEFAULT_POST_TIMEOUT_SECONDS
    return _DEFAULT_GET_TIMEOUT_SECONDS


def _forward(
    handler,
    method: str,
    parsed,
    *,
    body: Any = None,
    raw_body: Optional[bytes] = None,
    content_type: Optional[str] = None,
) -> bool:
    if not _uses_remote_agent_runtime():
        return _error(
            handler,
            "PLUGIN_HOST_UNAVAILABLE",
            _PLUGIN_HOST_UNAVAILABLE_MSG,
            status=503,
        )
    token = _resolve_gateway_token(handler, parsed)
    if not token:
        return _error(handler, "AUTH_REQUIRED", "Authentication required", status=401)
    path = _gateway_path(parsed)
    try:
        status, payload = _proxy_request(
            method,
            path,
            token=token,
            body=body,
            raw_body=raw_body,
            content_type=content_type,
            timeout=_proxy_timeout(method, path),
        )
        return _ok(handler, payload, status=status)
    except _GatewayHTTPError as exc:
        code, message, details = _normalise_gateway_error(exc.payload)
        return _error(handler, code, message, status=exc.status, details=details)
    except _GatewayUnavailable as exc:
        logger.warning("plugin manage gateway unavailable: %s", exc)
        return _error(
            handler,
            "PLUGIN_GATEWAY_UNAVAILABLE",
            "插件管理服务不可用：Gateway 不可达或超时",
            status=503,
        )


# ── Route dispatch ──────────────────────────────────────────────────────────


def handle_get(handler, parsed) -> bool:
    """Dispatch GET /api/plugins/manage/* as a pure Gateway proxy."""
    if not parsed.path.startswith(_PREFIX):
        return False
    return _forward(handler, "GET", parsed)


def handle_post(handler, parsed) -> bool:
    """Dispatch POST /api/plugins/manage/* as a pure Gateway proxy."""
    if not parsed.path.startswith(_PREFIX):
        return False
    if not _uses_remote_agent_runtime():
        return _error(
            handler,
            "PLUGIN_HOST_UNAVAILABLE",
            _PLUGIN_HOST_UNAVAILABLE_MSG,
            status=503,
        )
    # UX-layer admin check; Gateway enforces authoritatively.
    if _require_admin(handler):
        return True
    content_type = handler.headers.get("Content-Type", "") or ""
    if "multipart/form-data" in content_type:
        try:
            length = int(handler.headers.get("Content-Length", "0") or 0)
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            return _error(handler, "NO_FILE", "No file uploaded.", status=400)
        if length > _MAX_MULTIPART_BYTES:
            return _error(
                handler,
                "FILE_TOO_LARGE",
                f"Multipart body too large ({length} bytes)",
                status=413,
            )
        raw = handler.rfile.read(length)
        return _forward(
            handler,
            "POST",
            parsed,
            raw_body=raw,
            content_type=content_type,
        )
    try:
        body = read_body(handler)
    except Exception as exc:
        return _error(handler, "BAD_REQUEST", f"Invalid request body: {exc}", status=400)
    return _forward(handler, "POST", parsed, body=body)
