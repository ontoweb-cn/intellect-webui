"""SEC-2: unified Content-Security-Policy builder.

All CSP responses (app security headers, report-only policy, sandboxed inline
previews) are constructed here so the img-src allowlist cannot drift between
call sites.

Image policy:
* Default: same-origin, ``data:`` and ``blob:`` only — arbitrary remote HTTPS
  images are rejected (they could leak session presence via referrer/pixel).
* ``INTELLECT_WEBUI_CSP_IMG_EXTRA`` may add explicit, validated origins
  (whitespace-separated, e.g. ``https://cdn.example.com https://*.img.example``).
  Any invalid token rejects the whole env value with a warning (no partial or
  directive injection).
* Rollback switch: ``INTELLECT_WEBUI_CSP_IMG_ALLOW_HTTPS=1`` restores the
  legacy ``https:`` allowance for deployments that depend on arbitrary remote
  images.
"""

from __future__ import annotations

import logging
import os
import re

logger = logging.getLogger(__name__)

CSP_CONNECT_BASE = (
    "'self' http://127.0.0.1:* http://localhost:* "
    "ws://127.0.0.1:* ws://localhost:*"
)
CSP_IMG_BASE = "'self' data: blob:"

_CONNECT_EXTRA_RE = re.compile(
    r"^(?:https?|wss?)://(?:\*\.)?[A-Za-z0-9._~-]+(?::(?P<port>\d{1,5}|\*))?$"
)
_IMG_EXTRA_RE = re.compile(
    r"^https?://(?:\*\.)?[A-Za-z0-9._~-]+(?::(?P<port>\d{1,5}|\*))?$"
)


def _valid_extra_source(source: str, pattern: re.Pattern[str]) -> bool:
    match = pattern.fullmatch(source)
    if not match:
        return False
    port = match.group("port")
    if not port or port == "*":
        return True
    try:
        return 1 <= int(port) <= 65535
    except ValueError:
        return False


def _extra_sources_from_env(env_name: str, pattern: re.Pattern[str]) -> list[str]:
    raw = os.getenv(env_name, "").strip()
    if not raw:
        return []
    sources = raw.split()
    if not sources or any(not _valid_extra_source(src, pattern) for src in sources):
        logger.warning("Ignoring invalid %s value", env_name)
        return []
    return sources


def csp_connect_extra_sources() -> list[str]:
    return _extra_sources_from_env(
        "INTELLECT_WEBUI_CSP_CONNECT_EXTRA", _CONNECT_EXTRA_RE
    )


def csp_img_extra_sources() -> list[str]:
    return _extra_sources_from_env("INTELLECT_WEBUI_CSP_IMG_EXTRA", _IMG_EXTRA_RE)


def _img_allow_https_enabled() -> bool:
    raw = os.getenv("INTELLECT_WEBUI_CSP_IMG_ALLOW_HTTPS", "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def build_img_src() -> str:
    parts = [CSP_IMG_BASE]
    if _img_allow_https_enabled():
        parts.append("https:")
    parts.extend(csp_img_extra_sources())
    return " ".join(parts)


def build_connect_src() -> str:
    parts = [CSP_CONNECT_BASE, *csp_connect_extra_sources()]
    return " ".join(parts)


def build_app_csp() -> str:
    """CSP sent on normal WebUI / API responses via ``_security_headers``."""
    return (
        "default-src 'self' https://*.cloudflareaccess.com; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://static.cloudflareinsights.com; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
        f"img-src {build_img_src()}; "
        "font-src 'self' data: https://fonts.gstatic.com https://cdn.jsdelivr.net; "
        "connect-src 'self' https://cdn.jsdelivr.net; "
        "manifest-src 'self' https://*.cloudflareaccess.com; "
        "base-uri 'self'; form-action 'self'"
    )


def build_report_only_policy() -> str:
    """Report-only CSP (and the policy the frontend is audited against)."""
    return (
        "default-src 'self'; "
        "base-uri 'self'; "
        "object-src 'none'; "
        "frame-ancestors 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
        f"img-src {build_img_src()}; "
        "font-src 'self' data: https://fonts.gstatic.com https://cdn.jsdelivr.net; "
        "media-src 'self' data: blob:; "
        f"connect-src {build_connect_src()}; "
        "report-uri /api/csp-report; report-to csp-endpoint"
    )


def build_sandbox_csp(*, allow_popups: bool = False) -> str:
    """CSP for sandboxed inline HTML previews."""
    policy = "sandbox allow-scripts"
    if allow_popups:
        policy += " allow-popups allow-popups-to-escape-sandbox"
    return policy
