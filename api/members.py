"""WebUI-native members/teams API (embeds intellect-team membership stack).

Routes mirror ``intellect_cli.dashboard_members_api`` but run on the WebUI
``http.server`` handler. OAuth callbacks and member sessions use the same
cookies and ``{INTELLECT_HOME}/.member-sessions`` files as the agent dashboard
— no HTTP proxy to port 9009.
"""

from __future__ import annotations

import http.cookies
import json
import logging
import os
import re
import threading
import time
from types import SimpleNamespace
from typing import Any, Optional

_MIN_PASSWORD_LENGTH = 8
_WEBUI_PLATFORM = "webui"
_ACTIVITY_TOUCH_INTERVAL = 300.0  # seconds between DB presence refreshes
_ACTIVITY_TOUCH_MAX_ENTRIES = 4096  # prune expired entries above this bound
_activity_touch_at: dict[tuple[str, str], float] = {}  # (member_id, external_id) → last touch time
_activity_touch_lock = threading.Lock()


def _webui_worker_count() -> int:
    try:
        from agent.webui_ha import parse_webui_worker_count

        return parse_webui_worker_count()
    except Exception:
        return 1


def _resolve_or_create_member(store, display_name: str) -> str:
    """Find or create a member by display_name (used as login_name).

    Returns the agent-generated hex member_id.
    Raises ValueError if display_name is invalid or member is disabled.
    """
    _validate_display_name(display_name)
    row = store.get_member_by_login(display_name)
    if row:
        if row.get("enabled") != 1:
            raise ValueError(f"Member {display_name!r} is not active")
        return row["id"]
    mid = store.create_member(
        display_name=display_name,
        login_name=display_name,
        platform="webui",
    )
    if not mid:
        raise ValueError("Failed to create member")
    from agent.membership import ensure_member_dirs
    ensure_member_dirs(mid)
    return mid


def _validate_display_name(raw: str) -> str:
    """Validate a display name. Returns normalized name or raises ValueError."""
    if not raw or not isinstance(raw, str):
        raise ValueError("display_name must be a non-empty string")
    v = raw.strip()
    if not v:
        raise ValueError("display_name must not be blank")
    if len(v) > 128:
        raise ValueError("display_name too long (max 128 characters)")
    if not re.match(r'^[\w\s.\-@+\'()ऀ-ॿ฀-๿‘’·一-鿿぀-ゟ゠-ヿ가-힯]{1,128}$', v):
        raise ValueError("display_name contains invalid characters")
    return v
from urllib.parse import parse_qs, urlparse

from api.helpers import MAX_BODY_BYTES, bad, is_http_url, j_with_cookies, login_redirect_location, redirect, read_body
from api.helpers import j as json_response
from api.config import cookie_path, public_path

logger = logging.getLogger(__name__)

_TEAM_HEADER = "X-Intellect-Team"
_PROJECT_HEADER = "X-Intellect-Project"
_TOKEN_PREFIX = "imt_"

# W-5 batch 1: cookie names hardcoded here (canonical definitions live in the
# team package's members_http / member_session; the auth chain no longer
# imports them — see api/gateway_members_client.py).
MEMBER_SESSION_COOKIE_NAME = "intellect_member_session"
MEMBER_COOKIE_NAME = "intellect_member"
TEAM_COOKIE_NAME = "intellect_team"
PROJECT_COOKIE_NAME = "intellect_member_project"

# 网关模式登录签发的成员令牌以保留 provider 键存放在 oauth_tokens，
# 供团队成员身份的远端调用使用；7 天后需重新登录换取。
_TEAM_GATEWAY_PROVIDER_ID = "__intellect_team_gateway__"
_TEAM_GATEWAY_TOKEN_TTL = 7 * 86400

_tls = threading.local()

_MEMBER_PUBLIC_PREFIXES = (
    "/api/members/status",
    "/api/members/oauth/",
    "/api/members/register",
)

_MEMBER_PUBLIC_EXACT = frozenset({
    "/api/members/oauth/providers",
    "/api/members/register/check",
    "/api/members/register/pending",
    "/api/members/register/local",
    "/api/members/register",
    "/api/members/login",
})


class _WebUIRequest:
    """Minimal request adapter for agent.members_oauth callback_base_url()."""

    def __init__(self, handler, parsed) -> None:
        self._handler = handler
        self._parsed = parsed
        self.headers = handler.headers
        self.client = SimpleNamespace(host=(handler.client_address or ("127.0.0.1", 0))[0])
        self.app = SimpleNamespace(state=SimpleNamespace(url_prefix="", bound_host="127.0.0.1"))
        host = (handler.headers.get("Host") or "127.0.0.1:9119").split(",")[0].strip()
        scheme = "https" if handler.headers.get("X-Forwarded-Proto", "").strip().lower() == "https" else "http"
        self.url = SimpleNamespace(scheme=scheme, netloc=host)

    @property
    def query_params(self) -> SimpleNamespace:
        raw = parse_qs(self._parsed.query or "", keep_blank_values=True)

        class _QP:
            def get(self, key: str, default=None):
                vals = raw.get(key)
                if not vals:
                    return default
                return vals[0]

        return _QP()

    @property
    def cookies(self) -> dict[str, str]:
        out: dict[str, str] = {}
        header = self.headers.get("Cookie", "")
        if not header:
            return out
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(header)
        except http.cookies.CookieError:
            return out
        for key in jar:
            out[key] = jar[key].value
        return out


def agent_membership_available() -> bool:
    try:
        from api.config import _INTELLECT_FOUND

        if not _INTELLECT_FOUND:
            return False
        from agent.membership import MembershipStore  # noqa: F401

        return True
    except Exception:
        return False


def load_members_config() -> dict[str, Any]:
    """Public config loader for auth/login integration."""
    return _load_config()


def is_loopback_client(handler) -> bool:
    from api.auth import is_loopback_client as _loopback

    return _loopback(handler)


_CONFIG_CACHE: tuple[float, dict[str, Any]] | None = None
_CONFIG_CACHE_TTL = 30.0
_CONFIG_CACHE_LOCK = threading.Lock()


def _load_config() -> dict[str, Any]:
    """Load members/teams config; fall back to raw INTELLECT_HOME config.yaml.

    W-5 batch 3: the team package's `intellect_cli.config` is the canonical
    loader (merges defaults + deep-merges user YAML).  When the package is
    unavailable (WebUI standalone form — M9/L3 residual goal), fall back to
    parsing `~/.intellect/config.yaml` directly with PyYAML so the SSO
    gateway-login mode (`members.oauth.*`) and feature flags keep working
    from configuration alone.  Result cached briefly (config is static at
    runtime; reload happens on next TTL window).  Access is serialized via
    ``_CONFIG_CACHE_LOCK`` to prevent concurrent threads from double-parsing.
    """
    global _CONFIG_CACHE
    import time as _time

    with _CONFIG_CACHE_LOCK:
        now = _time.monotonic()
        if _CONFIG_CACHE and now - _CONFIG_CACHE[0] < _CONFIG_CACHE_TTL:
            return _CONFIG_CACHE[1]
        try:
            from intellect_cli.config import load_config

            cfg = load_config()
        except Exception:
            cfg = _load_config_fallback()
        _CONFIG_CACHE = (now, cfg)
        return cfg


def _load_config_fallback() -> dict[str, Any]:
    """Parse INTELLECT_HOME/config.yaml directly (no team package)."""
    from api.intellect_home import get_intellect_home

    config_path = get_intellect_home() / "config.yaml"
    try:
        import yaml

        data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ValueError("config.yaml is not a mapping")
    except FileNotFoundError:
        logger.info("config fallback: %s not found — empty config", config_path)
        data = {}
    except Exception:
        logger.warning("config fallback: failed to parse %s", config_path, exc_info=True)
        data = {}
    logger.info("config fallback: team package unavailable, parsed %s directly", config_path)
    return data


def local_registration_requires_approval(config: Optional[dict[str, Any]] = None) -> bool:
    """Whether local self-registration (admin approval) is enabled for this WebUI."""
    from api.config import load_settings

    settings = load_settings()
    if "members_local_requires_approval" in settings:
        return bool(settings.get("members_local_requires_approval"))
    cfg = config if config is not None else _load_config()
    try:
        from agent.membership import get_registration_config
    except ImportError:
        # Team package unavailable (no main wheel — HostCapabilityUnavailable
        # subclasses ImportError). Degrade to the safe default instead of
        # 500-ing GET /register and every register POST path (see #4024 等).
        return True
    return bool(get_registration_config(cfg).get("local_requires_approval", True))


import threading

_store_cache = None
_store_cache_config_fingerprint = None
_store_cache_lock = threading.Lock()


class _NoCloseStore:
    """Delegate MembershipStore operations while preserving the shared cache."""

    def __init__(self, delegate):
        self._delegate = delegate

    def __getattr__(self, name):
        return getattr(self._delegate, name)

    def close(self) -> None:
        return None


def _store():
    """Return a cached MembershipStore, one per thread to avoid cursor
    conflicts under ThreadingHTTPServer.

    Every call used to create a new MembershipStore → SessionDB →
    PGStorageBackend → connection pool → DDL.  With N concurrent requests
    this exhausted the PostgreSQL pool (pool_size=5 + max_overflow=10).

    Now we keep one store per thread, so the pool is shared within the
    thread but isolated across threads — no cursor conflicts.  The returned
    wrapper makes close() a no-op so existing try/finally callers don't
    tear down the thread-local pool.
    """
    global _store_cache, _store_cache_config_fingerprint
    from agent.membership import MembershipStore

    config = _load_config()
    import json
    try:
        fp = json.dumps(config, sort_keys=True, default=str)
    except Exception:
        fp = None

    # Process-level shared Store: SQLAlchemy Engine pool is thread-safe.
    # One Store + one Engine pool serves all request threads — no per-thread
    # caching that leaks connections.
    with _store_cache_lock:
        if _store_cache is None or fp != _store_cache_config_fingerprint:
            if _store_cache is not None:
                try:
                    _store_cache.close()
                except Exception:
                    pass
            _store_cache = MembershipStore(config=config)
            _store_cache_config_fingerprint = fp
        return _NoCloseStore(_store_cache)


def _webui_return_to(path: Optional[str]) -> str:
    from agent.members_oauth import sanitize_return_to

    raw = sanitize_return_to(path)
    if raw in ("/chat", "/members", "/teams"):
        return "/"
    return raw


def _morsel(name: str, value: str, *, max_age: int | None = None) -> str:
    c = http.cookies.SimpleCookie()
    c[name] = value
    # 成员、团队和项目身份 Cookie 只能发送给当前 Intellect 挂载点，避免共享域名
    # 上的应用相互污染身份上下文。
    c[name]["path"] = cookie_path()
    c[name]["httponly"] = True
    c[name]["samesite"] = "Lax"
    if max_age is not None:
        c[name]["max-age"] = str(max_age)
    return c.output(header="").strip()


def _legacy_root_cookie_clear_lines(*names: str) -> list[str]:
    """为从根路径部署迁移而生成历史身份 Cookie 的删除指令。"""
    if cookie_path() == "/":
        return []
    # 历史版本统一使用 Path=/。新旧路径 Cookie 可以在浏览器中同时存在，因此每次
    # 创建或清理身份上下文时都主动删除旧值，保证迁移后的请求头只有一个同名 Cookie。
    return [
        f"{name}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        for name in names
    ]


def _request_bound_host() -> str:
    return "127.0.0.1"


def _request_client_host(handler) -> str:
    return (handler.client_address or ("127.0.0.1", 0))[0]


_OAUTH_CALLBACK_SUFFIX = "/api/members/oauth/callback"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def oauth_canonical_origin(config: dict[str, Any]) -> str | None:
    """Origin from ``callback_base_url`` when it targets loopback (dev OAuth)."""
    # W-5 batch 3: 无包回退 = 仅看 members.oauth.enabled（DB-first 判定需 team 包）
    try:
        from agent.members_oauth import is_oauth_enabled  # type: ignore[import-not-found]

        db_first = True
    except ImportError:
        db_first = False
    oauth_cfg = config.get("members", {}).get("oauth", {}) if isinstance(config, dict) else {}
    if db_first:
        if not is_oauth_enabled(config):
            return None
        oauth = oauth_cfg
    else:
        if not bool(oauth_cfg.get("enabled")):
            return None
        oauth = oauth_cfg
    override = _normalize_callback_base_url(str(oauth.get("callback_base_url") or ""))
    if not override:
        return None
    from urllib.parse import urlparse

    parsed = urlparse(override)
    host = (parsed.hostname or "").lower().strip("[]")
    if host not in _LOOPBACK_HOSTS:
        return None
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme == "https" else 80
    hostport = host if port in (80, 443) else f"{host}:{port}"
    return f"{parsed.scheme}://{hostport}"


def _request_origin(handler) -> str:
    host = (handler.headers.get("Host") or "").split(",")[0].strip()
    if not host:
        return ""
    scheme = (
        "https"
        if handler.headers.get("X-Forwarded-Proto", "").strip().lower() == "https"
        else "http"
    )
    return f"{scheme}://{host}"


def oauth_loopback_host_mismatch(config: dict[str, Any], handler) -> str | None:
    """Return canonical origin when loopback Host differs from OAuth callback_base_url."""
    canon = oauth_canonical_origin(config)
    if not canon:
        return None
    req = _request_origin(handler)
    if not req:
        return None
    from urllib.parse import urlparse

    req_p = urlparse(req)
    canon_p = urlparse(canon)
    req_host = (req_p.hostname or "").lower().strip("[]")
    canon_host = (canon_p.hostname or "").lower().strip("[]")
    if req_host not in _LOOPBACK_HOSTS or canon_host not in _LOOPBACK_HOSTS:
        return None
    req_port = req_p.port or (443 if req_p.scheme == "https" else 80)
    canon_port = canon_p.port or (443 if canon_p.scheme == "https" else 80)
    if req_host == canon_host and req_port == canon_port:
        return None
    return canon


def maybe_redirect_oauth_canonical_host(handler, parsed) -> bool:
    """Redirect GET/HEAD to callback_base_url host (localhost vs 127.0.0.1)."""
    if handler.command not in ("GET", "HEAD"):
        return False
    path = parsed.path or ""
    if path in ("/health", "/api/csp-report", "/api/health/agent"):
        return False
    try:
        config = _load_config()
        canon = oauth_loopback_host_mismatch(config, handler)
        if not canon:
            return False
        # parsed.path 已在 HTTP 入口被剥离成内部路径；跨主机规范化跳转必须重新加回
        # 公开挂载点，否则 OAuth 登录会从 /intellect 逃逸到宿主站点根目录。
        target = canon.rstrip("/") + public_path(path or "/")
        if parsed.query:
            target += "?" + parsed.query
        redirect(handler, target)
        return True
    except Exception:
        logger.debug("OAuth canonical host redirect skipped", exc_info=True)
        return False


def _normalize_callback_base_url(raw: str) -> str:
    """Strip trailing slash and accidental full callback path from config."""
    base = str(raw or "").strip().rstrip("/")
    lower = base.lower()
    # 同时兼容旧配置中的根回调和开启子路径后的完整回调。先匹配更长的公开路径，
    # 防止只删除 /api/... 后把 /intellect 错当成额外的 callback_base_url。
    callback_paths = (public_path(_OAUTH_CALLBACK_SUFFIX), _OAUTH_CALLBACK_SUFFIX)
    for callback_path in dict.fromkeys(callback_paths):
        if lower.endswith(callback_path.lower()):
            base = base[: -len(callback_path)].rstrip("/")
            break
    return base


def _host_port_pair(host_or_url: str) -> tuple[str, int | None]:
    from urllib.parse import urlparse

    raw = str(host_or_url or "").strip()
    if not raw:
        return "", None
    if "://" in raw:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        return host, parsed.port
    if raw.startswith("[") and "]" in raw:
        host = raw[1 : raw.index("]")].lower()
        rest = raw[raw.index("]") + 1 :]
        if rest.startswith(":"):
            port_s = rest[1:].split(",")[0].strip()
            return host, int(port_s) if port_s.isdigit() else None
        return host, None
    if ":" in raw:
        host, port_s = raw.rsplit(":", 1)
        return host.lower(), int(port_s) if port_s.isdigit() else None
    return raw.lower(), None


def _canonical_loopback_netloc(host_header: str) -> str:
    """Normalize loopback Host for OAuth redirect_uri (Gitee treats localhost ≠ 127.0.0.1)."""
    host = (host_header or "localhost:9119").split(",")[0].strip()
    h, port = _host_port_pair(host)
    if h in {"127.0.0.1", "::1"}:
        h = "localhost"
    return f"{h}:{port}" if port else h


def _request_public_base(handler, parsed) -> str:
    req = _WebUIRequest(handler, parsed)
    return f"{req.url.scheme}://{_canonical_loopback_netloc(handler.headers.get('Host') or '')}".rstrip("/")


def _preferred_locale(handler) -> str:
    """Map a request's Accept-Language to a ``name_i18n`` key (zh-Hans default)."""
    raw = ""
    try:
        raw = handler.headers.get("Accept-Language", "") if handler is not None else ""
    except Exception:
        raw = ""
    for part in raw.split(","):
        tag = part.split(";")[0].strip().lower()
        if tag in ("zh", "zh-cn", "zh-hans", "zh-tw", "zh-hant"):
            return "zh-Hans"
        if tag == "en":
            return "en"
    return "zh-Hans"


def _provider_to_member_dict(
    p,
    *,
    is_ready: Optional[bool] = None,
    locale: str = "zh-Hans",
) -> dict[str, Any]:
    """Convert an OAuth provider (engine config or legacy dict) to the member-facing shape."""
    # OAuthEngine OAuthProviderConfig
    if hasattr(p, "id") and hasattr(p, "name"):
        if is_ready is None:
            try:
                from agent.oauth.login_flow import provider_login_ready

                is_ready = provider_login_ready(p)
            except Exception:
                logger.warning(
                    "provider_login_ready failed; provider=%s",
                    getattr(p, "id", "?"),
                    exc_info=True,
                )
                is_ready = False
        name_i18n = getattr(p, "name_i18n", None) or {}
        display_name = name_i18n.get(locale) or name_i18n.get("zh-Hans") or p.name
        return {
            "id": p.id,
            "display_name": display_name,
            "type": p.id,
            "icon": p.id,
            "icon_url": None,
            "auth_flow": p.auth_flow,
            "scopes": p.scopes,
            "logo_svg": p.logo_svg,
            "description": p.description,
            "is_ready": bool(is_ready),
            "is_builtin": bool(getattr(p, "is_builtin", False)),
        }
    if is_ready is None:
        try:
            from agent.members_oauth import provider_oauth_login_ready

            is_ready = provider_oauth_login_ready(p)
        except Exception:
            logger.warning(
                "provider_oauth_login_ready failed; provider=%s",
                p.get("id", "?") if isinstance(p, dict) else getattr(p, "id", "?"),
                exc_info=True,
            )
            is_ready = False
    # Legacy dict from members_oauth
    return {
        "id": p.get("id", ""),
        "display_name": p.get("display_name", p.get("id", "")),
        "type": p.get("id", ""),
        "icon": p.get("id", ""),
        "icon_url": None,
        "auth_flow": p.get("auth_flow", p.get("type", "")),
        "is_ready": bool(is_ready),
        "is_builtin": bool(p.get("is_builtin", False)),
    }


def _oauth_gateway_host_is_internal(host: str) -> bool:
    """Whether a gateway host is loopback/private/cluster-local (HTTP allowed)."""
    import ipaddress

    name = str(host or "").strip().lower()
    if not name:
        return False
    if name == "localhost" or name.endswith(
        (".localhost", ".local", ".svc", ".internal")
    ):
        return True
    if "." not in name:  # bare service name, e.g. intellect-gateway
        return True
    try:
        addr = ipaddress.ip_address(name)
    except ValueError:
        return False
    return addr.is_private or addr.is_loopback


def _oauth_gateway_settings(config: dict[str, Any]) -> dict[str, Any]:
    """网关代理登录模式（v1.5）：WebUI 不再作为 OIDC RP 直接换取令牌。

    - ``mode``：``members.oauth.mode`` 优先，回退 ``INTELLECT_OAUTH_MODE``；
      仅 ``gateway`` 启用，其余一律走旧链路。
    - ``gateway_url``：``members.oauth.gateway_url`` > ``INTELLECT_GATEWAY_URL``
      > ``INTELLECT_REMOTE_AGENT_URL``。
    - ``require_member_token``：网关模式缺少成员令牌时是否拒绝回退服务令牌。
    - ``allow_insecure_gateway``：允许对公网主机使用 http（默认拒绝）。
    """
    # W-5 batch 3: get_oauth_config(config) === config["members"]["oauth"]
    # (trivial extraction) — inlined to keep this path team-package-free.
    oauth = {}
    try:
        candidate = config.get("members", {}).get("oauth", {})
        if isinstance(candidate, dict):
            oauth = candidate
    except Exception:
        oauth = {}
    mode = str(
        oauth.get("mode") or os.environ.get("INTELLECT_OAUTH_MODE") or ""
    ).strip().lower()
    gateway_url = str(
        oauth.get("gateway_url")
        or os.environ.get("INTELLECT_GATEWAY_URL")
        or os.environ.get("INTELLECT_REMOTE_AGENT_URL")
        or ""
    ).strip().rstrip("/")
    allow_insecure = bool(oauth.get("allow_insecure_gateway")) or os.environ.get(
        "INTELLECT_ALLOW_INSECURE_GATEWAY", ""
    ).strip().lower() in ("1", "true", "yes")
    if gateway_url:
        from urllib.parse import urlparse

        parsed = urlparse(gateway_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            logger.warning("invalid gateway_url; gateway login mode disabled")
            gateway_url = ""
        elif (
            parsed.scheme == "http"
            and not allow_insecure
            and not _oauth_gateway_host_is_internal(parsed.hostname or "")
        ):
            logger.warning(
                "insecure gateway_url for public host rejected; use https "
                "or set members.oauth.allow_insecure_gateway"
            )
            gateway_url = ""
    return {
        "mode": "gateway" if mode == "gateway" else "legacy",
        "gateway_url": gateway_url,
        "require_member_token": bool(oauth.get("require_member_token", False)),
    }


def _oauth_slo_settings(config: dict[str, Any]) -> dict[str, Any]:
    """Resolve single-logout settings for gateway-mode deployments (D-07).

    Gateway mode keeps the client secret and IdP discovery at the gateway, so
    WebUI cannot derive `end_session_endpoint` locally; operators configure it
    under ``members.oauth.slo``.
    """
    oauth = config.get("members", {}).get("oauth", {}) if isinstance(config, dict) else {}
    slo = oauth.get("slo") if isinstance(oauth, dict) else None
    if not isinstance(slo, dict):
        slo = {}
    endpoint = str(slo.get("end_session_endpoint") or "").strip()
    client_id = str(slo.get("client_id") or "").strip()
    return {
        "enabled": bool(slo.get("enabled", bool(endpoint))),
        "end_session_endpoint": endpoint,
        "client_id": client_id,
        "post_logout_redirect_uri": str(slo.get("post_logout_redirect_uri") or "").strip(),
        "allow_private_network": bool(slo.get("allow_private_network", False)),
    }


def _build_slo_logout_url(
    endpoint: str,
    client_id: str,
    redirect_uri: str,
    state: str,
) -> str:
    """Build an RP-initiated logout URL without breaking existing query/fragment."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(endpoint)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(
        {
            "client_id": client_id,
            "post_logout_redirect_uri": redirect_uri,
            "state": state,
        }
    )
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )


_GATEWAY_PROVIDERS_CACHE: dict[str, tuple[float, dict[str, bool]]] = {}
_GATEWAY_PROVIDERS_FAILED: dict[str, float] = {}
_GATEWAY_PROVIDERS_CACHE_LOCK = threading.Lock()
_GATEWAY_PROVIDERS_CACHE_TTL = 30.0
_GATEWAY_PROVIDERS_FAILURE_TTL = 15.0

_ALLOWED_PROMPTS = {"login", "none", "consent", "select_account"}


def _sanitize_prompt(raw: str) -> str:
    value = (raw or "").strip()
    return value if value in _ALLOWED_PROMPTS else ""


def _gateway_provider_readiness(config: dict[str, Any]) -> Optional[dict[str, bool]]:
    """Fetch gateway provider readiness (``enabled && has_token``) with 30s cache.

    Returns ``None`` when unavailable/unknown — callers must not auto-redirect
    on unknown readiness.
    """
    gateway = _oauth_gateway_settings(config)
    if gateway["mode"] != "gateway" or not gateway["gateway_url"]:
        return None
    if not is_http_url(gateway["gateway_url"]):
        return None
    url = f"{gateway['gateway_url']}/api/members/oauth/providers"
    now = time.time()
    with _GATEWAY_PROVIDERS_CACHE_LOCK:
        cached = _GATEWAY_PROVIDERS_CACHE.get(url)
        if cached and now - cached[0] <= _GATEWAY_PROVIDERS_CACHE_TTL:
            return cached[1]
        failed_at = _GATEWAY_PROVIDERS_FAILED.get(url)
        if failed_at is not None and now - failed_at <= _GATEWAY_PROVIDERS_FAILURE_TTL:
            return None
    try:
        from urllib.request import Request, urlopen

        req = Request(url, headers={"Accept": "application/json"}, method="GET")
        with urlopen(req, timeout=2) as resp:  # nosec B310
            payload = json.loads(resp.read().decode("utf-8"))
        items = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            return None
        ready: dict[str, bool] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            provider_id = str(item.get("id") or "").strip()
            if not provider_id:
                continue
            enabled = bool(item.get("enabled", True))
            ready[provider_id] = enabled and item.get("has_token") is True
    except Exception as exc:  # network / malformed payload → unknown
        logger.warning("gateway provider readiness fetch failed: %s", exc)
        with _GATEWAY_PROVIDERS_CACHE_LOCK:
            _GATEWAY_PROVIDERS_FAILED[url] = now
        return None
    with _GATEWAY_PROVIDERS_CACHE_LOCK:
        _GATEWAY_PROVIDERS_CACHE[url] = (now, ready)
        _GATEWAY_PROVIDERS_FAILED.pop(url, None)
    return ready


def _gateway_login_providers(config: dict[str, Any], locale: str | None) -> list[dict[str, Any]] | None:
    """W-5 batch 3: gateway /api/members/oauth/providers → 登录页成员字典列表。

    gateway 是 provider 的权威来源（DB+config+builtins 都在网关侧聚合）；
    不可用时返回 None（调用方保留原有降级行为）。
    """
    gateway = _oauth_gateway_settings(config)
    if gateway["mode"] != "gateway" or not gateway["gateway_url"]:
        return None
    if not is_http_url(gateway["gateway_url"]):
        return None
    url = f"{gateway['gateway_url']}/api/members/oauth/providers"
    try:
        from urllib.request import Request, urlopen

        req = Request(url, headers={"Accept": "application/json"}, method="GET")
        with urlopen(req, timeout=3) as resp:  # nosec B310
            payload = json.loads(resp.read().decode("utf-8"))
        items = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            return None
        result = []
        for item in items:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "").strip()
            if not pid:
                continue
            ready = bool(item.get("enabled", True)) and item.get("has_token") is True
            result.append(
                _provider_to_member_dict(
                    {
                        "id": pid,
                        "display_name": str(item.get("display_name") or pid),
                        "type": str(item.get("type") or "oidc"),
                    },
                    is_ready=ready,
                    locale=locale,
                )
            )
        return result
    except Exception:
        return None


def _oauth_provider_ready(config: dict[str, Any], provider: Any, default_ready: bool) -> bool:
    """网关模式下 provider 就绪需要网关已注入凭据（has_token=true）。"""
    if _oauth_gateway_settings(config)["mode"] != "gateway":
        return bool(default_ready)
    if isinstance(provider, dict):
        enabled = bool(provider.get("enabled"))
        provider_id = str(provider.get("id") or "")
    else:
        enabled = bool(getattr(provider, "enabled", False))
        provider_id = str(getattr(provider, "id", "") or "")
    if not enabled:
        return False
    readiness = _gateway_provider_readiness(config)
    if readiness is None:
        # 无法确认就绪：保留原有按钮可用性，但自动跳转（oauth_auto_ready）会拒绝。
        return bool(default_ready)
    return bool(readiness.get(provider_id, False))


def _oauth_auto_redirect_fields(
    config: dict[str, Any], providers: list[dict[str, Any]], *, oauth_on: bool = True
) -> dict[str, Any]:
    """登录页自动跳转决策字段；SLO 不完整或就绪未知时 auto_ready=false。"""
    oauth = {}
    try:
        candidate = config.get("members", {}).get("oauth", {})
        if isinstance(candidate, dict):
            oauth = candidate
    except Exception:
        oauth = {}
    auto_redirect = bool(oauth.get("auto_redirect", False))
    default_provider = str(oauth.get("default_provider") or "").strip()
    if not auto_redirect or not oauth_on:
        # 开关关闭时不查询网关，避免登录页为密码用户引入额外延迟。
        return {
            "oauth_auto_redirect": auto_redirect,
            "oauth_default_provider": default_provider,
            "oauth_auto_ready": False,
        }
    slo = _oauth_slo_settings(config)
    slo_complete = bool(
        slo["enabled"]
        and slo["end_session_endpoint"]
        and slo["client_id"]
        and slo["post_logout_redirect_uri"]
    )
    ready_ids = {
        str(p.get("id"))
        for p in providers
        if isinstance(p, dict) and p.get("is_ready", True)
    }
    chosen = default_provider
    if not chosen and len(ready_ids) == 1:
        chosen = next(iter(ready_ids))
    readiness = _gateway_provider_readiness(config)
    if _oauth_gateway_settings(config)["mode"] == "gateway":
        # 网关模式就绪状态未知 → 不自动跳转（宁可显示本地入口）。
        chosen_ready = (
            False
            if readiness is None
            else bool(chosen) and bool(readiness.get(chosen, False))
        )
    else:
        chosen_ready = bool(chosen) and chosen in ready_ids
    return {
        "oauth_auto_redirect": auto_redirect,
        "oauth_default_provider": default_provider,
        "oauth_auto_ready": bool(auto_redirect and slo_complete and chosen_ready),
    }


def _oauth_gateway_login_url(
    gateway_url: str,
    provider_id: str,
    redirect_uri: str,
    invite: str | None,
    prompt: str = "",
) -> str:
    from urllib.parse import quote, urlencode

    query = {"usage": "login", "redirect_uri": redirect_uri}
    if invite:
        query["invite_code"] = invite
    if prompt:
        query["prompt"] = prompt
    return f"{gateway_url}/api/oauth/login/{quote(provider_id, safe='')}?{urlencode(query)}"


def _oauth_gateway_exchange(
    gateway_url: str,
    code: str,
    state: str,
    service_token: str | None = None,
    provider_id: str = "",
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
    """经网关回调换取成员令牌，返回 ``(tokens, claims, error_code)``。

    gateway 持有 client_secret，WebUI 只把浏览器带回的 ``code/state`` 转发过去；
    同时取回 IdP 令牌用于按用户推理身份（缺失时登录仍成功，仅无按用户身份）。
    ``error_code`` 为空表示成功；失败时用于反馈可诊断的原因。
    """
    from urllib.error import HTTPError
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen

    # 防御异常长参数：避免构造超大 URL（日志/代理层注入面）。
    if not code or not state or len(code) > 4096 or len(state) > 4096:
        return None, None, "token_exchange_failed"
    if not is_http_url(gateway_url):
        return None, None, "token_exchange_failed"
    url = (
        f"{gateway_url}/api/oauth/callback?"
        f"{urlencode({'code': code, 'state': state, 'include_idp_tokens': '1'})}"
    )
    headers = {"Accept": "application/json"}
    if service_token:
        headers["Authorization"] = f"Bearer {service_token}"
    try:
        with urlopen(Request(url, headers=headers, method="GET"), timeout=10) as resp:  # nosec B310
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        error_code = _oauth_gateway_error_code(exc)
        # 只记录状态码/错误码/provider，不记录回调 URL（含 code/state）。
        logger.warning(
            "gateway oauth callback rejected: status=%s code=%s provider=%s",
            getattr(exc, "code", 0),
            error_code,
            provider_id or "-",
        )
        return None, None, error_code
    except Exception as exc:
        # 不记录 exc_info：异常文本可能带 URL/授权码。
        logger.warning(
            "gateway oauth callback exchange failed: %s provider=%s",
            type(exc).__name__,
            provider_id or "-",
        )
        return None, None, "token_exchange_failed"
    if not isinstance(data, dict) or not data.get("ok") or not data.get("member_id"):
        logger.warning(
            "gateway oauth callback returned no member: provider=%s", provider_id or "-"
        )
        return None, None, "token_exchange_failed"
    claims = data.get("claims")
    if not isinstance(claims, dict) or not str(claims.get("sub") or "").strip():
        return None, None, "missing_claims"
    claims = dict(claims)
    groups = _oauth_gateway_groups(data.get("groups") or claims.get("groups"))
    if groups:
        claims["groups"] = groups
    idp = data.get("idp_tokens") if isinstance(data.get("idp_tokens"), dict) else {}
    tokens = {
        "access_token": str(idp.get("access_token") or ""),
        "refresh_token": str(idp.get("refresh_token") or ""),
        "expires_in": int(idp.get("expires_in") or 0),
        "id_token": "",
        # gateway 签发给当前成员的令牌，用于团队成员身份的远端调用。
        "team_token": str(data.get("token") or "").strip(),
    }
    return tokens, claims, ""


def _oauth_gateway_groups(raw: Any) -> list[str]:
    """Normalize gateway ``groups`` (array or comma string) for role mapping."""
    if isinstance(raw, str):
        items: list[Any] = raw.split(",")
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return []
    return [str(item).strip() for item in items if str(item).strip()]


def _oauth_gateway_error_code(exc: Any) -> str:
    """Map a gateway callback HTTP error to a stable UI-facing code."""
    status = int(getattr(exc, "code", 0) or 0)
    message = ""
    try:
        body = exc.read().decode("utf-8", "replace")
        payload = json.loads(body) if body else {}
        err = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(err, dict):
            message = str(err.get("message") or "")
        elif isinstance(err, str):
            message = err
        if not message and isinstance(payload, dict):
            message = str(payload.get("message") or "")
    except Exception:
        message = ""
    low = message.lower()
    if status == 404 or "provider not found" in low:
        return "provider_not_found"
    if "state" in low and ("invalid" in low or "expired" in low):
        return "state_invalid"
    if "missing code" in low or "missing state" in low:
        return "state_invalid"
    return "token_exchange_failed"


def _oauth_gateway_refresh_error(exc: Any) -> str:
    """Classify a gateway refresh failure from status + error body.

    Only an unrecoverable refresh token/provider is permanent; auth-layer
    401s (missing service credential) and throttling stay retryable.
    """
    status = int(getattr(exc, "code", 0) or 0)
    message = ""
    code = ""
    try:
        raw = exc.read().decode("utf-8", "replace")
        payload = json.loads(raw) if raw else {}
        err = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(err, dict):
            code = str(err.get("code") or "")
            message = str(err.get("message") or "")
        elif isinstance(err, str):
            message = err
    except Exception:
        pass
    low = message.lower()
    if code in ("invalid_grant", "provider_not_found") or status == 404:
        return "invalid_grant"
    if "invalid_grant" in low or "provider not found" in low or "provider is disabled" in low:
        return "invalid_grant"
    if status == 400 and not message:
        return "invalid_grant"
    return "token_exchange_failed"


def _oauth_gateway_refresh(
    gateway_url: str,
    provider_id: str,
    refresh_token: str,
    service_token: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Ask the gateway to refresh an IdP token (gateway mode has no secret).

    Returns ``(payload, "")`` on success; ``(None, error_code)`` otherwise.
    ``invalid_grant`` means the refresh token is unusable (re-login required).
    """
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    token = str(refresh_token or "").strip()
    if not provider_id or not token or len(token) > 4096:
        return None, "invalid_grant"
    if not is_http_url(gateway_url):
        return None, "invalid_grant"
    body = json.dumps(
        {"provider_id": provider_id, "refresh_token": token}
    ).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if service_token:
        headers["Authorization"] = f"Bearer {service_token}"
    request = Request(
        f"{gateway_url}/api/oauth/refresh",
        data=body,
        method="POST",
        headers=headers,
    )
    try:
        with urlopen(request, timeout=20) as resp:  # nosec B310
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        status = int(getattr(exc, "code", 0) or 0)
        code = _oauth_gateway_refresh_error(exc)
        logger.warning(
            "gateway oauth refresh rejected: status=%s code=%s provider=%s",
            status,
            code,
            provider_id,
        )
        return None, code
    except Exception as exc:
        logger.warning(
            "gateway oauth refresh failed: %s provider=%s",
            type(exc).__name__,
            provider_id,
        )
        return None, "token_exchange_failed"
    if not isinstance(data, dict) or not data.get("ok"):
        return None, "token_exchange_failed"
    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        return None, "token_exchange_failed"
    return {
        "access_token": access_token,
        "refresh_token": str(data.get("refresh_token") or "") or token,
        "expires_in": int(data.get("expires_in") or 0),
        "id_token": str(data.get("id_token") or ""),
    }, ""


def _save_member_team_token(store, member_id: str, token: str) -> bool:
    """Persist the gateway-issued member token for later remote agent calls."""
    if not member_id or not token:
        return False
    try:
        from agent.oauth.storage import store_oauth_token

        store_oauth_token(
            _TEAM_GATEWAY_PROVIDER_ID,
            token,
            db=store,
            member_id=member_id,
            scope="intellect-team",
            expires_in=_TEAM_GATEWAY_TOKEN_TTL,
            metadata={"source": "webui-gateway-login"},
        )
        return True
    except Exception:
        logger.error(
            "gateway member token persistence failed for member %s",
            member_id,
            exc_info=True,
        )
        return False


def load_member_team_token(store, member_id: str) -> str | None:
    """Return the unexpired gateway member token for ``member_id``, or ``None``."""
    if not member_id:
        return None
    try:
        from agent.oauth.storage import load_member_oauth_token

        row = load_member_oauth_token(_TEAM_GATEWAY_PROVIDER_ID, store, member_id)
    except Exception:
        logger.debug("team gateway token load failed", exc_info=True)
        return None
    if not row:
        return None
    expires_at = row.get("expires_at")
    if expires_at is not None and float(expires_at) <= time.time():
        return None
    return str(row.get("access_token") or "").strip() or None


_OAUTH_ERROR_CODES = frozenset({
    "token_exchange_failed",
    "provider_not_found",
    "state_invalid",
    "missing_claims",
    "bind_failed",
    "missing_client_secret",
    "missing_code",
    "invalid_state",
    "unknown_provider",
    "link_member_not_found",
    "oauth_denied",
})


def _oauth_error_code(message: str) -> str:
    """Map provider/debug text to a short stable oauth_error code for the UI."""
    code = str(message or "").strip()
    if code in _OAUTH_ERROR_CODES:
        return code
    low = code.lower()
    if "access_denied" in low or "denied" in low:
        return "oauth_denied"
    if "missing_client_secret" in low:
        return "missing_client_secret"
    if "invalid_state" in low:
        return "invalid_state"
    if "missing_claims" in low or "missing claims" in low:
        return "missing_claims"
    if "bind_failed" in low:
        return "bind_failed"
    return "token_exchange_failed"


def _oauth_link_return_to(raw: str | None) -> str:
    """Default post-bind landing path when none was supplied."""
    path = _sanitize_return_to(raw)
    if path in ("", "/"):
        return "/?panel=members&membersSection=identities"
    return path


def _sanitize_return_to(raw: str | None) -> str:
    """Sanitize return_to to prevent open redirect."""
    if not raw:
        return "/"
    from urllib.parse import urlparse
    parsed = urlparse(str(raw))
    if parsed.netloc:
        return "/"
    return str(raw) or "/"


def _same_origin_post(handler) -> bool:
    """Reject cross-site POSTs (logout CSRF hardening).

    ``SameSite=Lax`` already blocks cookies on cross-site POST, but older
    clients and same-site subdomains still need an explicit origin check.
    """
    site = (handler.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site and site not in ("same-origin", "none"):
        return False
    origin = (handler.headers.get("Origin") or "").strip()
    if origin:
        hosts = {
            (handler.headers.get("Host") or "").strip(),
            (handler.headers.get("X-Forwarded-Host") or "").strip(),
        }
        hosts.discard("")
        try:
            if urlparse(origin).netloc not in hosts:
                return False
        except Exception:
            return False
    return True


def _oauth_platform(provider_id: str) -> str:
    """Normalize provider_id to a platform key for identity storage."""
    return f"oauth:{provider_id}"


_ROLE_PRIORITY = {"guest": 0, "member": 1, "admin": 2, "owner": 3}


def _apply_oidc_role_mapping(cfg, claims: dict[str, Any], member_id: str, store) -> None:
    """Apply ``tenant_config.role_mapping`` to a member after OIDC login."""
    tenant = getattr(cfg, "tenant_config", None)
    if not isinstance(tenant, dict):
        return
    mapping = tenant.get("role_mapping")
    if not isinstance(mapping, dict) or not mapping.get("enabled"):
        return
    claim_name = str(
        tenant.get("claim_groups") or mapping.get("claim") or "groups"
    ).strip() or "groups"
    groups = claims.get(claim_name)
    if groups is None:
        groups = claims.get("groups")
    if groups is None:
        groups = claims.get("roles")
    if groups is None:
        groups = []
    if isinstance(groups, str):
        groups = [g.strip() for g in groups.split(",") if g.strip()]
    groups = [str(g).strip() for g in groups if str(g).strip()]
    rules = mapping.get("rules") or []
    target = ""
    matched: list[str] = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        group = str(rule.get("group") or "").strip()
        role = str(rule.get("role") or "").strip().lower()
        if not group or role not in _ROLE_PRIORITY:
            continue
        if group in groups:
            matched.append(group)
            if not target or _ROLE_PRIORITY[role] > _ROLE_PRIORITY[target]:
                target = role
    if not target:
        if str(mapping.get("on_missing_groups") or "keep") != "default":
            return
        target = str(mapping.get("default_role") or "member").strip().lower()
    if target not in _ROLE_PRIORITY:
        return
    if target == "owner" and not bool(mapping.get("allow_owner", False)):
        target = "admin"
    store.sync_role_from_idp(
        member_id,
        target,
        actor=f"oidc:{getattr(cfg, 'id', '') or 'unknown'}",
        groups=matched,
        provider_id=str(getattr(cfg, "id", "") or ""),
        lock_manual=bool(mapping.get("lock_manual", True)),
    )


def webui_oauth_callback_uri(config: dict[str, Any], handler, parsed) -> str:
    """OAuth redirect_uri for WebUI (normalizes callback_base_url misconfiguration).

    When ``members.oauth.callback_base_url`` is set, it wins over loopback Host
    canonicalization so authorize + token exchange match Gitee/GitHub registration
    (localhost and 127.0.0.1 are different redirect URIs).
    """
    from agent.members_oauth import get_oauth_config

    from api.auth import is_loopback_client

    oauth = get_oauth_config(config)
    override = _normalize_callback_base_url(str(oauth.get("callback_base_url") or ""))
    callback_path = public_path(_OAUTH_CALLBACK_SUFFIX)
    if override:
        # callback_base_url 既可能只配置 origin，也可能已经包含挂载点。后者仅追加
        # 内部回调后缀，避免生成 /intellect/intellect/api/... 的重复前缀。
        mount_path = public_path("/").rstrip("/")
        override_path = urlparse(override).path.rstrip("/")
        if mount_path and override_path.endswith(mount_path):
            return f"{override.rstrip('/')}{_OAUTH_CALLBACK_SUFFIX}"
        return f"{override.rstrip('/')}{callback_path}"

    if is_loopback_client(handler):
        return f"{_request_public_base(handler, parsed)}{callback_path}"

    req = _WebUIRequest(handler, parsed)
    host = (handler.headers.get("Host") or "localhost").split(",")[0].strip()
    origin = f"{req.url.scheme}://{host}"
    return f"{origin.rstrip('/')}{callback_path}"


def _oauth_status_fields(handler, parsed, config: dict[str, Any]) -> dict[str, Any]:
    try:
        from agent.members_oauth import (
            dashboard_member_login_required,
            get_oauth_config,
            is_oauth_enabled,
            is_trusted_header_enabled,
            oauth_require_for_dashboard,
        )
    except ImportError:
        return {
            "oauth_enabled": False,
            "oauth_required": False,
            "member_login_required": False,
            "allow_picker_on_localhost": False,
            "trusted_header_enabled": False,
            "oauth_providers": [],
        }

    oauth_on = is_oauth_enabled(config)
    oauth_cfg = get_oauth_config(config)
    required = oauth_require_for_dashboard(
        config,
        bound_host=_request_bound_host(),
        client_host=_request_client_host(handler),
    )
    members_on = dashboard_member_login_required(config)
    picker_allowed = (
        bool(oauth_cfg.get("allow_picker_on_localhost", False))
        and not members_on
        and not required
    )
    # W-5 batch 3: providers 来自 gateway（唯一权威来源）；legacy OAuthEngine
    # 枚举已删除。gateway 不可用时 providers 为空（登录页仅剩密码登录）。
    providers = []
    if oauth_on:
        gateway_providers = _gateway_login_providers(config, _preferred_locale(handler))
        if gateway_providers is not None:
            providers = gateway_providers

    fields = {
        "oauth_enabled": oauth_on,
        "oauth_required": required,
        "member_login_required": members_on,
        "allow_picker_on_localhost": picker_allowed,
        "trusted_header_enabled": is_trusted_header_enabled(config),
        "oauth_providers": providers,
    }
    fields.update(_oauth_auto_redirect_fields(config, providers, oauth_on=oauth_on))
    if oauth_on:
        fields["oauth_callback_uri"] = webui_oauth_callback_uri(config, handler, parsed)
        canon = oauth_canonical_origin(config)
        fields["oauth_canonical_origin"] = canon or ""
        fields["oauth_host_mismatch"] = bool(oauth_loopback_host_mismatch(config, handler))
    return fields


def _try_resolve_trusted_header_member(handler, config: dict[str, Any]) -> Optional[str]:
    from agent.members_oauth import (
        OAuthMemberNotLinkedError,
        get_oauth_config,
        is_trusted_header_enabled,
        resolve_trusted_header_member,
    )

    if not is_trusted_header_enabled(config):
        return None
    th_cfg = get_oauth_config(config).get("trusted_header", {})
    # Only allow trusted header from loopback or common Docker bridge networks.
    # Docker reverse proxies on the default bridge appear as 172.17.x.x.
    client_host = _request_client_host(handler)
    if client_host not in ("127.0.0.1", "::1", "localhost") and not client_host.startswith("172.17."):
        return None
    header_name = str(th_cfg.get("header") or "X-Forwarded-User").strip()
    if not header_name:
        return None
    raw = handler.headers.get(header_name, "").strip()
    if not raw:
        return None
    store = _store()
    try:
        return resolve_trusted_header_member(header_value=raw, config=config, db=store)
    except OAuthMemberNotLinkedError:
        return None
    except Exception as exc:
        logger.debug("trusted header auth rejected: %s", exc)
        logger.exception("Unexpected error in trusted header auth")
        return None
    finally:
        store.close()


def resolve_member_id(handler, parsed) -> Optional[str]:
    """W-5 batch 1: identity resolves via the gateway members surface.

    A cookie/bearer carrying a gateway member token (``imt_…``) resolves via
    GET /api/members/me (60 s per-token cache).  Legacy python-issued session
    handles fall back to the package-backed resolver below (SSO flows; batch 2
    deletes the fallback together with the python issuer).
    """
    req = _WebUIRequest(handler, urlparse(handler.path))
    sid = req.cookies.get(MEMBER_SESSION_COOKIE_NAME, "").strip()
    token = sid if sid.startswith(_TOKEN_PREFIX) else ""
    if not token:
        auth = handler.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            raw = auth[7:].strip()
            if raw.startswith(_TOKEN_PREFIX):
                token = raw
    if token:
        from api.gateway_members_client import member_me

        me = member_me(token)
        return str(me["id"]) if me else None
    # legacy python 会话回退已删除（W-5 batch 3）：句柄 cookie 不再被解析
    return None


def _member_authenticated_via_session_cookie(handler, parsed) -> bool:
    """True when this request carries a valid gateway member session cookie."""
    from api.gateway_members_client import member_me

    req = _WebUIRequest(handler, parsed)
    token = req.cookies.get(MEMBER_SESSION_COOKIE_NAME, "").strip()
    if not token.startswith(_TOKEN_PREFIX):
        return False
    return member_me(token) is not None


def _member_password_fields(store, member_id: str) -> dict[str, Any]:

    has_password = store.member_has_password(member_id)
    return {
        "member_has_password": has_password,
        "password_change_required": store.password_change_required(member_id),
        "min_password_length": _MIN_PASSWORD_LENGTH,
    }


def _member_lock_payload(store, member_id: str) -> Optional[dict[str, Any]]:
    """Return a 423 error payload when the member is under login-failure
    lockout, else None.

    verify_member_password() collapses "locked" and "wrong password" into a
    single False, which made a locked account reject the CORRECT new password
    after a change while the API kept claiming invalid credentials. Callers
    check this right after a failed verify so the response tells the user the
    truth (locked, with the remaining seconds) instead of lying.
    """
    try:
        failed, locked_until = store.get_member_lock_status(member_id)
    except Exception:
        return None
    if not failed or not locked_until:
        return None
    remaining = int(locked_until - time.time())
    if remaining <= 0:
        return None
    return {
        "error": (
            "Account temporarily locked after repeated failed logins. "
            f"Try again in {remaining} seconds."
        ),
        "error_code": "account_locked",
        "retry_after_seconds": remaining,
    }


def _password_setup_allowed_path(path: str, method: str) -> bool:
    if path == "/api/members/status" and method == "GET":
        return True
    if path == "/api/members/me/password" and method == "POST":
        return True
    if path == "/api/members/me/identities/link" and method in ("GET", "POST"):
        return True
    if path.startswith("/api/members/oauth/") and method == "GET":
        return True
    if path == "/api/members/session" and method in ("DELETE",):
        return True
    if path == "/api/auth/logout" and method == "POST":
        return True
    if path.startswith("/static/"):
        return True
    if path in ("/", "/index.html", "/health", "/favicon.ico", "/sw.js"):
        return True
    return False


def _member_password_change_blocks_request(handler, parsed, actor: str) -> bool:
    if not _member_authenticated_via_session_cookie(handler, parsed):
        return False
    store = _store()
    try:
        return store.password_change_required(actor)
    finally:
        store.close()


_DEFAULT_TENANT_ID = "00000000000000000000000000000000"


def resolve_request_tenant_id(handler=None) -> str:
    """Resolve the instance tenant for this WebUI request.

    Priority: request ``X-Intellect-Tenant`` header > ``INTELLECT_TENANT_ID``
    env > config ``tenant_id`` / ``tenant.id`` > single-tenant default (nil
    UUID, aligned with gateway DEFAULT_TENANT_ID and Python agents.py).
    """
    if handler is not None:
        try:
            header = handler.headers.get("X-Intellect-Tenant", "").strip()
            if header:
                return header
        except Exception:
            pass
    env_val = os.environ.get("INTELLECT_TENANT_ID", "").strip()
    if env_val:
        return env_val
    try:
        cfg = _load_config()
        v = cfg.get("tenant_id")
        if isinstance(v, str) and v.strip():
            return v.strip()
        tenant_cfg = cfg.get("tenant")
        if isinstance(tenant_cfg, dict):
            v = tenant_cfg.get("id") or tenant_cfg.get("tenant_id")
            if isinstance(v, str) and v.strip():
                return v.strip()
    except Exception:
        pass
    return _DEFAULT_TENANT_ID


def _team_scope_from_request(handler, parsed, member_id: Optional[str]) -> tuple[bool, Optional[str]]:
    """Return ``(explicit_present, valid_team_id_or_None)`` for header/cookie."""
    from intellect_cli.members_http import team_cookie_name
    from agent.membership import validate_team_id

    header = handler.headers.get(_TEAM_HEADER, "").strip()
    raw = header
    if not raw:
        req = _WebUIRequest(handler, parsed)
        raw = req.cookies.get(team_cookie_name(), "").strip()
    if not raw:
        return False, None
    try:
        tid = validate_team_id(raw)
    except ValueError:
        return True, None
    if member_id and not _member_has_team(member_id, tid):
        return True, None
    return True, tid


def resolve_team_id(handler, parsed, *, member_id: Optional[str] = None) -> Optional[str]:
    _present, tid = _team_scope_from_request(handler, parsed, member_id)
    return tid


def _member_has_team(member_id: str, team_id: str) -> bool:
    store = _store()
    try:
        m = store.get_membership(team_id, member_id)
        return bool(m and m.get("status") == "active")
    finally:
        store.close()


def _record_db_member_session(store, member_id: str, external_id: str) -> None:
    """Mirror WebUI login into state.db ``member_sessions`` (best-effort)."""
    if not member_id or not external_id:
        return
    try:
        record = getattr(store, "record_session", None)
        if callable(record):
            record(
                member_id,
                _WEBUI_PLATFORM,
                session_type="login",
                external_id=external_id,
            )
    except Exception:
        logger.debug("record_session failed for member %s", member_id, exc_info=True)


def _end_db_member_session(store, member_id: str, external_id: str = "") -> None:
    """End WebUI DB presence row on logout (best-effort)."""
    if not member_id:
        return
    try:
        end = getattr(store, "end_session", None)
        if callable(end):
            end(member_id, _WEBUI_PLATFORM, external_id=external_id or "")
    except Exception:
        logger.debug("end_session failed for member %s", member_id, exc_info=True)


def _touch_db_member_activity(store, member_id: str, external_id: str = "") -> None:
    """Refresh DB online status while the browser session cookie is valid.

    Throttled per ``(member_id, session cookie)`` for ``_ACTIVITY_TOUCH_INTERVAL``.
    The map is lock-guarded and pruned once it exceeds ``_ACTIVITY_TOUCH_MAX_ENTRIES``
    so session churn cannot grow it without bound.
    """
    if not member_id:
        return
    key = (member_id, external_id or "")
    now = time.time()
    with _activity_touch_lock:
        last = _activity_touch_at.get(key, 0.0)
    if now - last < _ACTIVITY_TOUCH_INTERVAL:
        return
    try:
        touch = getattr(store, "update_activity", None)
        if callable(touch):
            touch(member_id, _WEBUI_PLATFORM, external_id=external_id or "")
            with _activity_touch_lock:
                if len(_activity_touch_at) >= _ACTIVITY_TOUCH_MAX_ENTRIES:
                    cutoff = now - _ACTIVITY_TOUCH_INTERVAL
                    for stale_key in [
                        k for k, ts in _activity_touch_at.items() if ts < cutoff
                    ]:
                        _activity_touch_at.pop(stale_key, None)
                _activity_touch_at[key] = now
    except Exception:
        logger.debug("update_activity failed for member %s", member_id, exc_info=True)


def _request_is_https(handler) -> bool:
    """True when the request reached the WebUI over TLS (direct or proxied)."""
    try:
        if str(getattr(handler, "scheme", "") or "").lower() == "https":
            return True
        proto = (handler.headers.get("X-Forwarded-Proto") or "").strip().lower()
        return proto == "https"
    except Exception:
        return False


def _gateway_token_from_request(handler, parsed=None) -> Optional[str]:
    """Caller's gateway member token from session cookie or Bearer header."""
    req = _WebUIRequest(handler, parsed if parsed is not None else urlparse(handler.path))
    sid = req.cookies.get(MEMBER_SESSION_COOKIE_NAME, "").strip()
    if sid.startswith(_TOKEN_PREFIX):
        return sid
    auth = handler.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        raw = auth[7:].strip()
        if raw.startswith(_TOKEN_PREFIX):
            return raw
    return None


def _gateway_managed_member_path(path: str, method: str) -> bool:
    """Batch-2 management paths servable by the gateway chain (no team package)."""
    seg = path.strip("/").split("/")
    if len(seg) < 2 or seg[0] != "api":
        return False
    if seg[1] == "teams":
        # W-5 轮 2: /api/teams 与 /api/teams/{ref} 的读路径走 gateway 既有面
        if method == "GET" and len(seg) <= 3:
            return True
        return False
    if seg[1] != "members":
        return False
    rest = seg[2:]
    if method == "GET":
        if rest == []:
            return True  # /api/members — full list（轮 1: 含 registration_pending 列）
        if rest == ["register", "check"]:
            return True  # W-5 轮 2: 注册页可用性探测（gateway 公开端点）
        if rest == ["registrations", "pending"]:
            return True  # W-5 C 方案轮 1: pending 列表经成员列表过滤
        if len(rest) == 1 and rest[0] == "tokens":
            return True
        if len(rest) == 2 and rest[1] == "tokens" and rest[0] != "oauth":
            return True
        if rest == ["me", "identities", "link"]:
            return True  # W-5 batch 3: identity-link authorize (browser redirect)
        if rest == ["me", "identities"]:
            return True  # W-5 轮 2: identities 列表（gateway 面无包可用）
        if rest == ["audit"]:
            return True  # W-5 轮 2: 成员管理审计（gateway admin 闸）
        if rest == ["teams"] or (len(rest) == 2 and rest[0] == "teams"):
            return True  # W-5 轮 2: 团队列表/详情（gateway api_server 既有面）
        if rest == ["me", "teams"]:
            return True  # W-5 轮 2: 成员团队列表
        return False
    if method == "POST":
        if rest == ["register"]:
            return True  # batch 3: 邀请码注册经 gateway（网关分支已存在）
        if rest == ["register", "local"]:
            return True  # W-5 轮 2: 本地自注册经 gateway（审批队列）
        if rest == ["invites"]:
            return True  # W-5 C 方案轮 1: invite 创建（owner/admin 网关裁定）
        if len(rest) == 3 and rest[2] in ("approve", "reject") and (
            # gateway 形态 /{id}/registration/approve → rest=[id, registration, v]
            rest[1] == "registration"
            # webui 契约形态 /registrations/{id}/approve → rest=[registrations, id, v]
            or rest[0] == "registrations"
        ):
            # W-5 C 方案轮 1: 注册审批——webui 契约复数（registrations），
            # gateway 路由单数（registration），代理 handler 负责映射。
            return True
        if len(rest) == 2 and rest[1] in (
            "activate",
            "deactivate",
            "set-admin",
            "set-owner",
        ):
            return True
        if rest == ["tokens"]:
            return True  # W-5 C 方案轮 1: 自助建令牌（响应映射+sidecar）
        if rest == ["me", "identities", "link"]:
            return True  # W-5 batch 3: identity-link authorize (JSON)
        return False
    if method == "DELETE":
        if len(rest) == 1 and rest[0] not in ("session",):
            return True
        if len(rest) == 4 and rest[0] == "me" and rest[1] == "identities":
            return True  # W-5 轮 2: identity 解绑 /me/identities/{provider}/{external_id}
        if len(rest) == 2 and (rest[0] == "tokens" or rest[1] == "delete"):
            return True
        if len(rest) == 3 and rest[1] == "tokens":
            return True
        return False
    return False


def _gateway_manage_member_call(handler, client_call, *, error_title: str = "Operation failed") -> bool:
    """Relay a member-management action to the gateway (batch 2).

    Returns True when handled (gateway chain usable); False → python path.
    Gateway authorization (admin gates / self-delete / last-owner) is
    authoritative; responses are relayed as-is to keep the UI contract.
    """
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    if not gateway_chain_usable():
        # 网关链瞬断/不可达：包可用（生产）→ python 路径兜底；
        # 包不可用（本批形态）→ 503，绝不裸崩到 Python（HostCapabilityUnavailable → 500）。
        if not agent_membership_available():
            bad(handler, "Members feature requires intellect-team", status=503)
            return True
        return False
    token = _gateway_token_from_request(handler)
    if not token:
        bad(handler, "Member session required", status=401)
        return True
    try:
        payload = client_call(token)
    except GatewayMembersError as exc:
        json_response(
            handler,
            {"error": exc.message or exc.error, "error_code": exc.error},
            status=exc.status,
        )
        return True
    except Exception:
        logger.warning("gateway member management call failed", exc_info=True)
        bad(handler, error_title, status=502)
        return True
    if payload:
        json_response(handler, payload)
    else:
        json_response(handler, {"ok": True})
    return True


def _session_cookie_lines(
    member_id: str,
    *,
    provider_id: str = "",
    external_id: str = "",
    ttl_hours: float = 168,
) -> list[str]:
    """Issue a local member browser session and return its Set-Cookie lines."""
    from intellect_cli.members_http import member_cookie_name
    from agent.member_session import create_member_session, member_session_cookie_name

    session_id = create_member_session(
        member_id,
        provider_id=provider_id,
        external_id=external_id,
        ttl_hours=ttl_hours,
    )
    try:
        store = _store()
        try:
            _record_db_member_session(store, member_id, session_id)
        finally:
            store.close()
    except Exception:
        logger.debug("DB member session record skipped", exc_info=True)
    max_age = int(max(float(ttl_hours), 0.01) * 3600)
    lines = _legacy_root_cookie_clear_lines(
        member_cookie_name(),
        member_session_cookie_name(),
    )
    lines.extend([
        _morsel(member_cookie_name(), member_id, max_age=60 * 60 * 24 * 365),
        _morsel(member_session_cookie_name(), session_id, max_age=max_age),
    ])
    return lines


def member_session_cookie_lines(member_id: str) -> list[str]:
    """Compat wrapper used by the WebUI login/passkey routes.

    W-5 batch 3 removed this symbol together with the local Python session
    issuer, but api/routes.py still imports it (login + passkey login).
    Re-issued here via the local session helper; the gateway-token path uses
    :func:`_gateway_session_cookie_lines` instead.
    """
    ttl = 168.0
    try:
        from agent.members_oauth import get_oauth_config

        oauth_cfg = get_oauth_config(_load_config())
        ttl = float(oauth_cfg.get("session_ttl_hours") or 168)
    except Exception:
        logger.debug("member_session_cookie_lines: oauth ttl lookup failed", exc_info=True)
    return _session_cookie_lines(member_id, ttl_hours=ttl)


def _gateway_session_cookie_lines(
    token: str,
    member_id: str,
    *,
    ttl_hours: float = 168,
    secure: bool = False,
) -> list[str]:
    """W-5 batch 1: session cookie carries the gateway member token itself.

    No server-side session row is created — validation is `GET /api/members/me`
    (see resolve_member_id).  The member_id cookie stays for readers that only
    need the identity hint.  ``secure`` adds the Secure flag (review D): set
    from the request's TLS state so HTTPS deployments get transport protection
    while plain-HTTP local/dev keeps working.
    """
    max_age = int(max(float(ttl_hours), 0.01) * 3600)
    lines = _legacy_root_cookie_clear_lines(
        MEMBER_COOKIE_NAME,
        MEMBER_SESSION_COOKIE_NAME,
    )
    lines.extend([
        _morsel(MEMBER_COOKIE_NAME, member_id, max_age=60 * 60 * 24 * 365),
        _morsel(MEMBER_SESSION_COOKIE_NAME, token, max_age=max_age),
    ])
    if secure:
        lines = [line + "; Secure" for line in lines]
    return lines


def session_ttl_hours() -> float:
    try:
        from agent.members_oauth import get_oauth_config

        oauth_cfg = get_oauth_config(_load_config())
        return float(oauth_cfg.get("session_ttl_hours") or 168)
    except Exception:
        return 168.0


def _clear_session_cookie_lines(handler) -> list[str]:
    req = _WebUIRequest(handler, urlparse(handler.path))
    sid = req.cookies.get(MEMBER_SESSION_COOKIE_NAME, "").strip()
    member_id = req.cookies.get(MEMBER_COOKIE_NAME, "").strip() or None
    if sid.startswith(_TOKEN_PREFIX):
        # W-5 batch 1: gateway-issued session — revoke the token server-side.
        from api.gateway_members_client import logout_member

        logout_member(sid)
    # W-5 batch 3: legacy python 会话句柄分支已删除——非 imt_ 令牌的 cookie
    # 仅做清除（不再有 python 会话签发方）。
    expired = "Max-Age=0"
    lines = [
        f"{MEMBER_COOKIE_NAME}=; Path={cookie_path()}; HttpOnly; SameSite=Lax; {expired}",
        f"{MEMBER_SESSION_COOKIE_NAME}=; Path={cookie_path()}; HttpOnly; SameSite=Lax; {expired}",
        f"{TEAM_COOKIE_NAME}=; Path={cookie_path()}; HttpOnly; SameSite=Lax; {expired}",
        f"{PROJECT_COOKIE_NAME}=; Path={cookie_path()}; HttpOnly; SameSite=Lax; {expired}",
    ]
    lines.extend(_legacy_root_cookie_clear_lines(
        MEMBER_COOKIE_NAME,
        MEMBER_SESSION_COOKIE_NAME,
        TEAM_COOKIE_NAME,
        PROJECT_COOKIE_NAME,
    ))
    return lines


def _team_cookie_line(team_id: str) -> str:
    from intellect_cli.members_http import team_cookie_name

    return _morsel(team_cookie_name(), team_id, max_age=60 * 60 * 24 * 365)


def _project_scope_from_request(handler, parsed, member_id: Optional[str]) -> tuple[bool, Optional[str]]:
    """Return ``(explicit_present, valid_project_id_or_None)`` for header/cookie."""
    from intellect_cli.members_http import project_cookie_name
    from agent.membership import validate_project_id

    header = handler.headers.get(_PROJECT_HEADER, "").strip()
    raw = header
    if not raw:
        req = _WebUIRequest(handler, parsed)
        raw = req.cookies.get(project_cookie_name(), "").strip()
    if not raw:
        return False, None
    try:
        pid = validate_project_id(raw)
    except ValueError:
        return True, None
    if member_id and not _member_has_project(member_id, pid):
        return True, None
    return True, pid


def resolve_project_id(handler, parsed, *, member_id: Optional[str] = None) -> Optional[str]:
    _present, pid = _project_scope_from_request(handler, parsed, member_id)
    return pid


def _member_has_project(member_id: str, project_id: str) -> bool:
    store = _store()
    try:
        m = store.get_project_membership(project_id, member_id)
        return bool(m and m.get("status") == "active")
    finally:
        store.close()


def _project_cookie_line(project_id: str) -> str:
    from intellect_cli.members_http import project_cookie_name

    return _morsel(project_cookie_name(), project_id, max_age=60 * 60 * 24 * 365)


def _member_is_project_admin_on_any(store, member_id: str) -> bool:
    """检查成员是否在任一项目中担任管理员。

    当前成员存储的生产实现使用 PostgreSQL；因此这里必须使用 psycopg2
    兼容的 ``%s`` 参数占位符，而不能沿用 SQLite 专用的 ``?``。
    """
    row = store.conn.execute(
        "SELECT 1 FROM project_memberships "
        "WHERE member_id=%s AND role='project_admin' AND joined_at IS NOT NULL LIMIT 1",
        (member_id,),
    ).fetchone()
    return row is not None


def _member_is_team_admin_on_any(store, member_id: str) -> bool:
    """检查成员是否在任一团队中担任管理员。

    与项目管理员查询保持同一 PostgreSQL 参数约定，避免仅在某些成员接口
    触发数据库语法错误。
    """
    row = store.conn.execute(
        "SELECT 1 FROM team_memberships "
        "WHERE member_id=%s AND role='admin' AND joined_at IS NOT NULL LIMIT 1",
        (member_id,),
    ).fetchone()
    return row is not None


def _resolve_bound_project_id(
    handler,
    parsed,
    *,
    member_id: str | None,
    team_id: str | None,
    config: dict,
    store,
) -> str | None:
    """Cookie/header project, then agent 8-step resolution (single-project auto-select, etc.)."""
    from agent.membership import is_projects_enabled
    from agent.runtime_context import resolve_project_id as agent_resolve_project_id

    if not member_id or not is_projects_enabled(config):
        return None
    pid = resolve_project_id(handler, parsed, member_id=member_id)
    if pid:
        return pid
    headers = {k: v for k, v in handler.headers.items()}
    return agent_resolve_project_id(
        config=config,
        member_id=member_id,
        team_id=team_id,
        headers=headers,
        db=store,
    )


def build_runtime_context(
    *,
    member_id: str | None,
    team_id: str | None = None,
    project_id: str | None = None,
    config: dict | None = None,
    platform: str = "webui",
) -> Any:
    """Build a full RuntimeContext (cwd + project workspace) for WebUI agent runs."""
    from agent.runtime_context import (
        RuntimeContext,
        resolve_effective_member_id,
        resolve_project_workspace,
        resolve_terminal_cwd,
    )

    if not member_id:
        return None
    config = config or _load_config()
    member_resolved = resolve_effective_member_id(
        config=config, explicit_member_id=member_id,
    )
    base = RuntimeContext(
        member_id=member_resolved,
        team_id=team_id,
        project_id=project_id,
        platform=platform,
    )
    pws = resolve_project_workspace(project_id, config) if project_id else None
    return RuntimeContext(
        member_id=member_resolved,
        team_id=team_id,
        project_id=project_id,
        platform=platform,
        terminal_cwd=resolve_terminal_cwd(base, config=config),
        project_workspace=pws,
    )


_membership_available_cache: tuple[float, bool] | None = None
_MEMBERSHIP_AVAILABLE_CACHE_TTL: float = 60.0

# Per-request member-context cache. The WebUI dispatcher calls
# ``bind_request_member_context`` on EVERY HTTP request (before the route
# handler), and the frontend fires several API calls in a burst when the user
# loads/switches a session (metadata, messages, model resolution, sidebar
# list). Re-resolving member/team/project + session-scope on each of those
# requests is pure overhead that dominates the perceived latency of loading a
# conversation. Resolving the identity once per authenticated browser session
# and reusing it for a short window collapses that burst cost while remaining
# correct: the cache is keyed on the identity cookies/headers themselves (so
# login/logout/switch produce a new key) and expires after a few seconds, so a
# team/project switch is picked up promptly.
_MEMBER_CTX_CACHE: dict[str, tuple[float, str | None, str | None, str | None, object | None, object | None]] = {}
_MEMBER_CTX_CACHE_LOCK = threading.Lock()
_MEMBER_CTX_CACHE_TTL: float = 3.0  # seconds

def _member_ctx_cache_key(handler, parsed) -> str:
    """Stable key for the per-request member-context cache.

    Must capture every identity input the resolution reads so a login/logout,
    profile switch, or team/project change yields a fresh key instead of a
    stale cached context.  Falls back to ``""`` when cookies are unavailable
    so unauthenticated/loopback requests simply bypass the cache.
    """
    try:
        import hashlib

        req = _WebUIRequest(handler, parsed)
        cookies = dict(req.cookies or {})
        # Order-independent cookie fingerprint.
        sorted_items = sorted((str(k), str(v)) for k, v in cookies.items())
        parts = [f"{k}={v}" for k, v in sorted_items]
        fwd = handler.headers.get("X-Forwarded-For", "") if getattr(handler, "headers", None) else ""
        if fwd:
            parts.append(f"fwd={fwd.split(',')[0].strip()}")
        if getattr(handler, "headers", None):
            for h in (_TEAM_HEADER, _PROJECT_HEADER, "X-Intellect-Tenant"):
                hv = (handler.headers.get(h) or "").strip()
                if hv:
                    parts.append(f"{h}={hv}")
        payload = ",".join(parts)
        if not payload:
            return ""
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
    except Exception:
        return ""


def bind_request_member_context(handler, parsed) -> None:
    """Resolve member/team/project for this HTTP request (thread-local).

    Results are cached per browser session (keyed on the identity cookies) for
    a short TTL so the frontend's burst of session-load API calls does not each
    re-pay the cost of resolving member/team/project + session scope (3+ DB
    queries and runtime-context construction).  The thread-local values are
    still installed on every call so existing per-request teardown semantics
    are unchanged; only the expensive *resolution* is skipped on a cache hit.
    """
    _tls.member_id = None
    _tls.team_id = None
    _tls.project_id = None
    _tls.tenant_id = None
    _tls.scope_error = None
    _tls.runtime_context = None
    _tls.session_scope = None
    _tls.members_db_unavailable = False
    _tls.tenant_id = resolve_request_tenant_id(handler)
    
    global _membership_available_cache
    now = time.time()
    if _membership_available_cache and (now - _membership_available_cache[0]) < _MEMBERSHIP_AVAILABLE_CACHE_TTL:
        membership_available = _membership_available_cache[1]
    else:
        membership_available = agent_membership_available()
        _membership_available_cache = (now, membership_available)
    
    if not membership_available:
        return
    
    try:
        from agent.membership import is_members_enabled, is_projects_enabled, is_teams_enabled
        from agent.members_team import TeamRequiredError, resolve_member_team_id
    except ImportError:
        return

    # ── Fast path: reuse a freshly-resolved context for the same browser
    #    session (burst of session-load API calls).  The key uses the identity
    #    cookies themselves, so auth changes naturally invalidate it.
    _cache_key = _member_ctx_cache_key(handler, parsed)
    if _cache_key:
        with _MEMBER_CTX_CACHE_LOCK:
            _cached = _MEMBER_CTX_CACHE.get(_cache_key)
        if _cached is not None and (now - _cached[0]) < _MEMBER_CTX_CACHE_TTL:
            (_ts, _c_mid, _c_tid, _c_pid, _c_ctx, _c_scope) = _cached
            _tls.member_id = _c_mid
            _tls.team_id = _c_tid
            _tls.project_id = _c_pid
            _tls.runtime_context = _c_ctx
            _tls.session_scope = _c_scope
            return

    config = _load_config()
    if not is_members_enabled(config):
        return
    
    mid = resolve_member_id(handler, parsed)
    team_present, explicit_tid = _team_scope_from_request(handler, parsed, mid)
    if team_present and not explicit_tid:
        _tls.scope_error = {
            "status": 403,
            "code": "forbidden_scope",
            "message": "当前成员未加入请求指定的团队，无法在该范围下操作",
        }
        return
    project_present, explicit_pid = _project_scope_from_request(handler, parsed, mid)
    if project_present and not explicit_pid:
        _tls.scope_error = {
            "status": 403,
            "code": "forbidden_scope",
            "message": "当前成员未加入请求指定的项目，无法在该范围下操作",
        }
        return
    tid = explicit_tid
    
    try:
        store = _store()
    except Exception:
        _tls.members_db_unavailable = True
        return
    
    try:
        if tid is None and mid and is_teams_enabled(config):
            try:
                tid = resolve_member_team_id(mid, config, store=store, for_dashboard=True)
            except TeamRequiredError:
                tid = None
        pid = None
        if mid and is_projects_enabled(config):
            if explicit_pid:
                pid = explicit_pid
            else:
                pid = _resolve_bound_project_id(
                    handler, parsed, member_id=mid, team_id=tid, config=config, store=store,
                )
        ctx = build_runtime_context(member_id=mid, team_id=tid, project_id=pid, config=config)
        _tls.member_id = mid
        _tls.team_id = tid
        _tls.project_id = pid
        _tls.runtime_context = ctx
        if mid:
            try:
                from agent.member_session import member_session_cookie_name
                req = _WebUIRequest(handler, parsed)
                sid = req.cookies.get(member_session_cookie_name(), "").strip()
                _touch_db_member_activity(store, mid, sid)
            except Exception:
                logger.debug("DB member activity touch skipped", exc_info=True)
        try:
            from agent.session_visibility import SessionListScope, resolve_session_list_scope
            if mid:
                _tls.session_scope = resolve_session_list_scope(
                    config=config,
                    store=store,
                    actor_member_id=mid,
                    active_team_id=tid,
                )
            else:
                _tls.session_scope = SessionListScope(unrestricted=True)
        except ImportError:
            pass
        # ── Slow path: persist the resolved context for the burst window.
        if _cache_key:
            try:
                with _MEMBER_CTX_CACHE_LOCK:
                    _MEMBER_CTX_CACHE[_cache_key] = (
                        time.time(), mid, tid, pid, ctx, _tls.session_scope,
                    )
            except Exception:
                pass
    finally:
        store.close()


def get_request_session_scope():
    return getattr(_tls, "session_scope", None)


def bind_worker_session_scope(scope) -> None:
    """Install session list scope on the current (worker) thread."""
    _tls.session_scope = scope


def is_members_db_unavailable() -> bool:
    """Return True when members are enabled but the database is unreachable.

    This signals the first-run / onboarding window where the storage backend
    has not been configured yet.  Callers (notably ``check_auth``) can use
    this to allow onboarding paths without authentication instead of
    returning 401 or 500.
    """
    return bool(getattr(_tls, "members_db_unavailable", False))


def clear_request_member_context() -> None:
    _tls.member_id = None
    _tls.team_id = None
    _tls.project_id = None
    _tls.tenant_id = None
    _tls.scope_error = None
    _tls.runtime_context = None
    _tls.session_scope = None
    _tls.members_db_unavailable = False


def get_request_tenant_id():
    """Tenant resolved for the current request/worker thread (if bound)."""
    return getattr(_tls, "tenant_id", None) or resolve_request_tenant_id()


def get_bound_runtime_context():
    return getattr(_tls, "runtime_context", None)


def apply_runtime_context_to_agent(agent, ctx=None) -> None:
    """Attach resolved member/team/project context to an AIAgent instance."""
    if ctx is None:
        ctx = get_bound_runtime_context()
    if ctx and getattr(ctx, "member_id", None):
        agent.runtime_context = ctx


def _resolve_member_role(member_id: str | None) -> str | None:
    if not member_id:
        return None
    store = _store()
    try:
        return _actor_role(store, member_id)
    except Exception:
        return None
    finally:
        store.close()


def push_member_runtime_env(ctx=None) -> dict[str, Optional[str]]:
    """Apply member/team/project + scoped WIKI_* env for agent runs; return prior snapshot."""
    if ctx is None:
        ctx = get_bound_runtime_context()
    old: dict[str, Optional[str]] = {
        "INTELLECT_MEMBER_ID": os.environ.get("INTELLECT_MEMBER_ID"),
        "INTELLECT_TEAM": os.environ.get("INTELLECT_TEAM"),
        "INTELLECT_PROJECT": os.environ.get("INTELLECT_PROJECT"),
    }
    try:
        from agent.runtime_context import inject_wiki_runtime_env, snapshot_wiki_runtime_env

        old.update(snapshot_wiki_runtime_env())
    except Exception:
        pass
    if not ctx or not ctx.member_id:
        return old
    os.environ["INTELLECT_MEMBER_ID"] = str(ctx.member_id)
    if ctx.team_id:
        os.environ["INTELLECT_TEAM"] = str(ctx.team_id)
    else:
        os.environ.pop("INTELLECT_TEAM", None)
    if ctx.project_id:
        os.environ["INTELLECT_PROJECT"] = str(ctx.project_id)
    else:
        os.environ.pop("INTELLECT_PROJECT", None)
    try:
        from agent.runtime_context import inject_wiki_runtime_env

        config = _load_config()
        role = _resolve_member_role(ctx.member_id)
        inject_wiki_runtime_env(ctx, config, actor_role=role)
    except Exception:
        logger.debug("inject_wiki_runtime_env failed", exc_info=True)
    return old


def pop_member_runtime_env(snapshot: dict[str, Optional[str]]) -> None:
    for key in ("INTELLECT_MEMBER_ID", "INTELLECT_TEAM", "INTELLECT_PROJECT"):
        val = snapshot.get(key)
        if val is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = val
    try:
        from agent.runtime_context import restore_wiki_runtime_env

        restore_wiki_runtime_env(snapshot)
    except Exception:
        for key in (
            "WIKI_PATH", "WIKI_SCOPE", "WIKI_SCOPE_ID",
            "WIKI_WRITE_MODE", "WIKI_SKILL_VERSION", "WIKI_TARGET_SCOPE",
        ):
            val = snapshot.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val


def _member_public_path(path: str, method: str) -> bool:
    if path in _MEMBER_PUBLIC_EXACT:
        return True
    if method == "GET" and path.startswith("/api/members/oauth/"):
        return True
    if path == "/api/members/status":
        return True
    if path == "/api/members/redeem" and method == "POST":
        return True
    if path == "/api/members/login" and method == "POST":
        return True
    if path.startswith("/api/members/register"):
        return True
    if path == "/api/members/session" and method == "DELETE":
        return True
    return False


def member_access_required(handler, parsed) -> bool:
    """True when an authenticated member must be present for this request."""
    if not agent_membership_available():
        return False
    try:
        from agent.membership import is_members_enabled
        from agent.members_oauth import oauth_require_for_dashboard
    except ImportError:
        return False

    config = _load_config()
    if not is_members_enabled(config):
        return False
    if _member_public_path(parsed.path, handler.command):
        return False
    if (
        parsed.path.startswith("/api/members")
        or parsed.path.startswith("/api/teams")
        or parsed.path.startswith("/api/member-projects")
    ):
        return parsed.path not in ("/api/members/status",) and not parsed.path.startswith(
            "/api/members/oauth/"
        )
    if not oauth_require_for_dashboard(
        config,
        bound_host=_request_bound_host(),
        client_host=_request_client_host(handler),
    ):
        return False
    if parsed.path.startswith("/static/") or parsed.path.startswith("/session/static/"):
        return False
    if parsed.path in ("/", "/index.html", "/login", "/register", "/health", "/favicon.ico", "/sw.js"):
        return False
    if parsed.path.startswith("/session/") and handler.command == "GET":
        return False
    if parsed.path.startswith("/api/auth/"):
        return False
    if parsed.path.startswith("/api/onboarding/"):
        return False
    if parsed.path.startswith("/api/user/"):
        return False
    if not parsed.path.startswith("/api/"):
        return False
    return True


def _is_session_deeplink_path(path: str) -> bool:
    """True for GET /session/<session_id> app-shell routes (not static/manifest)."""
    if not path or not path.startswith("/session/"):
        return False
    tail = path[len("/session/") :].split("?", 1)[0].strip("/")
    if not tail:
        return False
    if tail in ("login", "manifest.json", "manifest.webmanifest"):
        return False
    if tail.startswith("static/"):
        return False
    return "/" not in tail


def check_member_access(handler, parsed) -> bool:
    """Gate API when member OAuth is required. Returns False if response sent."""
    _scope_err = getattr(_tls, "scope_error", None)
    if _scope_err:
        json_response(
            handler,
            {"error": {"code": _scope_err.get("code", "forbidden_scope"),
                       "message": _scope_err.get("message", "作用域校验失败")}},
            status=int(_scope_err.get("status", 403) or 403),
        )
        return False
    if (
        handler.command == "GET"
        and _is_session_deeplink_path(parsed.path or "")
        and agent_membership_available()
    ):
        from agent.membership import is_members_enabled

        if is_members_enabled(_load_config()) and not resolve_member_id(handler, parsed):
            redirect(handler, login_redirect_location(parsed))
            return False

    if not member_access_required(handler, parsed):
        return True
    actor = resolve_member_id(handler, parsed)
    if actor:
        if _member_password_change_blocks_request(handler, parsed, actor):
            if not _password_setup_allowed_path(parsed.path or "", handler.command):
                json_response(
                    handler,
                    {
                        "error": "Password change required",
                        "error_code": "password_change_required",
                    },
                    status=403,
                )
                return False
        return True
    if parsed.path.startswith("/api/"):
        json_response(handler, {"error": "Member login required"}, status=401)
    else:
        redirect(handler, login_redirect_location(parsed))
    return False


def _actor_role(store, actor: str | None) -> str:
    if not actor:
        return "member"
    row = store.get_member(actor)
    return str(row.get("role") or "member") if row else "member"


def _member_authorize(
    store,
    actor: str | None,
    action,
    *,
    resource=None,
    config: dict[str, Any] | None = None,
) -> bool:
    """Scoped authorize() wrapper — supports v1 role matrix and v2 custom roles."""
    from agent.membership import authorize

    if action is None or not actor:
        return False
    cfg = config if config is not None else _load_config()
    role = _actor_role(store, actor)
    try:
        return authorize(
            role,
            action,
            store=store,
            actor_member_id=actor,
            resource=resource,
            config=cfg,
        )
    except (TypeError, ValueError):
        return False


def _actor_capabilities(store, member_id: str) -> dict[str, bool]:
    from agent.membership import (
        Action,
        Resource,
        can_create_invites,
        can_manage_registrations,
        can_view_member_audit,
    )

    config = _load_config()
    row = store.get_member(member_id) if member_id else None
    role = str(row.get("role") or "member") if row else "member"
    reg = can_manage_registrations(store, member_id, config)
    inv = can_create_invites(store, member_id, config)
    is_owner = role == "owner"
    project_manage = False
    try:
        project_manage = (
            _member_authorize(store, member_id, getattr(Action, "PROJECT_MANAGE", None))
            or _member_authorize(store, member_id, getattr(Action, "PROJECT_APPROVE_JOIN", None))
            or (
                bool(member_id)
                and _member_is_project_admin_on_any(store, member_id)
            )
        )
    except Exception:
        project_manage = False
    member_resource = Resource.for_scope("member", member_id) if member_id else None
    return {
        "can_invite": inv,
        "can_approve_registrations": reg,
        "can_view_audit": can_view_member_audit(store, member_id, config),
        "can_create_team": _member_authorize(store, member_id, getattr(Action, "TEAM_CREATE", None)),
        "can_archive_team": _member_authorize(store, member_id, getattr(Action, "TEAM_ARCHIVE", None)),
        "can_manage_team_memberships": (
            _member_authorize(store, member_id, getattr(Action, "TEAM_MEMBER_ADD", None))
            or _member_authorize(store, member_id, getattr(Action, "TEAM_MANAGE", None))
            or (
                bool(member_id)
                and _member_is_team_admin_on_any(store, member_id)
            )
        ),
        "can_create_project": _member_authorize(store, member_id, getattr(Action, "PROJECT_CREATE", None)),
        "can_archive_project": _member_authorize(store, member_id, getattr(Action, "PROJECT_ARCHIVE", None)),
        "can_manage_project_memberships": project_manage,
        "can_manage_tokens": _member_authorize(
            store,
            member_id,
            getattr(Action, "API_TOKEN_MANAGE", None),
            resource=member_resource,
        ),
        "can_grant_admin": _member_authorize(store, member_id, getattr(Action, "ADMIN", None)),
        "can_grant_owner": _member_authorize(store, member_id, getattr(Action, "ADMIN", None)),
        "can_delete_members": _member_authorize(store, member_id, getattr(Action, "ADMIN", None)),
        "can_lifecycle_manage_owners": is_owner,
    }


def _lifecycle_manage_guard(
    store, actor: str, raw_target: str,
) -> tuple[str | None, str | None, str | None, int | None]:
    """Return (actor_role, target_id, error_message, http_status) or (role, id, None, None)."""
    from agent.membership import (
        Action,
        actor_may_lifecycle_manage_target,
    )

    actor_row = store.get_member(actor) if actor else None
    actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
    if not _member_authorize(store, actor, Action.MEMBER_INVITE):
        return None, None, "Forbidden", 403
    target_id = _resolve_member_target(store, raw_target)
    if not target_id:
        return None, None, "Member not found", 404
    target = store.get_member(target_id)
    if not target:
        return None, None, "Member not found", 404
    target_role = str(target.get("role") or "member")
    if not actor_may_lifecycle_manage_target(actor_role, target_role):
        return None, None, "Admins cannot modify owner accounts", 403
    return actor_role, target_id, None, None


def _resolve_actor_display_name(actor: str) -> str:
    """Look up the display_name for a member_id."""
    try:
        store = _store()
        try:
            row = store.get_member(actor)
            if row:
                return str(row.get("display_name") or row.get("login_name") or actor)
        finally:
            store.close()
    except Exception:
        pass
    return actor


def _check_member_auth(store, actor, action) -> bool:
    """Check if *actor* has permission for *action* using scoped authorize()."""
    return _member_authorize(store, actor, action)


def _resolve_member_target(store, raw: str) -> str | None:
    """Resolve path/login to member id for mutations on existing rows."""
    from agent.membership import validate_member_id_existing

    key = (raw or "").strip().strip("/")
    if not key:
        return None
    try:
        mid = validate_member_id_existing(key)
    except ValueError:
        return None
    if store.get_member(mid):
        return mid
    row = store.get_member_by_login(key)
    return str(row["id"]) if row else None


def _get_members(handler, parsed, actor: str) -> None:
    from api import gateway_members_client as _gmc

    if _gateway_manage_member_call(handler, lambda tk: _gmc.list_members(tk)):
        return
    from agent.membership import can_create_invites

    config = _load_config()
    store = _store()
    try:
        if not can_create_invites(store, actor, config):
            return bad(handler, "Forbidden", status=403)
        members = store.list_members(enabled_only=False)
        result = []
        for m in members:
            # Get teams
            teams = []
            projects = []
            try:
                tms = store.list_member_team_memberships(m["id"])
                for tm in tms:
                    if tm.get("status") == "active":
                        teams.append({
                            "id": tm.get("slug") or tm.get("team_id") or "",
                            "role": tm.get("role") or "member",
                        })
            except Exception:
                pass
            try:
                pms = store.list_member_project_memberships(m["id"])
                for pm in pms:
                    if pm.get("status") == "active":
                        projects.append({
                            "id": pm.get("slug") or pm.get("project_id") or "",
                            "role": pm.get("role") or "member",
                        })
            except Exception:
                pass
            result.append({
                "id": m["id"],
                "display_name": m.get("display_name") or "",
                "login_name": m.get("login_name") or "",
                "role": m.get("role") or "member",
                "enabled": bool(m.get("enabled")),
                "created_at": m.get("created_at"),
                "online_status": m.get("online_status") or "offline",
                "last_active_at": m.get("last_active_at"),
                "last_active_platform": m.get("last_active_platform"),
                "teams": teams,
                "projects": projects,
            })
        json_response(handler, {"members": result})
    finally:
        store.close()


def _member_activate(handler, parsed, actor: str, member_id: str) -> None:
    from api import gateway_members_client as _gmc

    if _gateway_manage_member_call(handler, lambda tk: _gmc.activate_member(tk, member_id)):
        return
    store = _store()
    try:
        actor_role, target_id, err, status = _lifecycle_manage_guard(store, actor, member_id)
        if err:
            return bad(handler, err, status=status or 403)
        if not store.activate_member(target_id, actor_role=actor_role):
            return bad(handler, "Member not found", status=404)
        json_response(handler, {"ok": True, "member_id": target_id, "status": "active"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _member_deactivate(handler, parsed, actor: str, member_id: str) -> None:
    from api import gateway_members_client as _gmc

    if _gateway_manage_member_call(handler, lambda tk: _gmc.deactivate_member(tk, member_id)):
        return
    store = _store()
    try:
        actor_role, target_id, err, status = _lifecycle_manage_guard(store, actor, member_id)
        if err:
            return bad(handler, err, status=status or 403)
        if actor == target_id:
            return bad(handler, "Cannot deactivate your own account", status=403)
        if not store.deactivate_member(target_id, actor_role=actor_role):
            return bad(handler, "Member not found", status=404)
        json_response(handler, {"ok": True, "member_id": target_id, "status": "deactivated"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _member_reset_password(handler, parsed, actor: str, member_id: str) -> None:
    import secrets

    store = _store()
    try:
        actor_role, target_id, err, status = _lifecycle_manage_guard(store, actor, member_id)
        if err:
            return bad(handler, err, status=status or 403)
        if actor == target_id:
            return bad(handler, "Cannot reset your own password via admin action", status=403)
        temp_password = secrets.token_hex(6)
        store.set_member_password(target_id, temp_password)
        store.force_password_reset(target_id)
        json_response(handler, {
            "ok": True,
            "member_id": target_id,
            "temp_password": temp_password,
        })
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _member_delete(handler, parsed, actor: str, member_id: str) -> None:
    from api import gateway_members_client as _gmc

    if _gateway_manage_member_call(handler, lambda tk: _gmc.delete_member(tk, member_id)):
        return
    from agent.membership import Action

    if actor == (member_id or "").strip().strip("/"):
        return bad(handler, "Cannot delete your own account", status=403)
    store = _store()
    try:
        target_id = _resolve_member_target(store, member_id)
        if not target_id:
            return bad(handler, "Member not found", status=404)
        member_id = target_id
        if actor == member_id:
            return bad(handler, "Cannot delete your own account", status=403)
        role = _actor_role(store, actor)
        if not _member_authorize(store, actor, Action.ADMIN):
            return bad(handler, "Only the profile owner can delete members", status=403)
        target = store.get_member(member_id)
        if not target:
            return bad(handler, "Member not found", status=404)
        # Prevent deleting the last owner — profile would be unmanageable.
        if str(target.get("role") or "member") == "owner":
            all_members = store.list_members(enabled_only=False)
            owner_count = sum(1 for m in all_members if str(m.get("role") or "") == "owner")
            if owner_count <= 1:
                return bad(handler, "Cannot delete the last owner of the profile", status=403)
        if not store.delete_member(
            member_id, actor_role=role, deleted_by=actor, source="webui",
        ):
            return bad(handler, "Member not found", status=404)
        # 成员删除后其网关令牌不可再用于任何远端调用。
        _purge_member_oauth_tokens(_TEAM_GATEWAY_PROVIDER_ID, store, member_id)
        json_response(handler, {"ok": True, "member_id": member_id, "status": "deleted"})
        # Invalidate the auth first-run owner cache so deleting the last
        # owner immediately re-opens the onboarding window.  Without this,
        # the 300 s TTL keeps the window closed for up to 5 minutes (#1507).
        try:
            from api.auth import _invalidate_owner_cache
            _invalidate_owner_cache()
        except Exception:
            pass
        try:
            from api.onboarding import (
                _invalidate_owner_provisioned_cache,
                _invalidate_owner_status_cache,
            )
            _invalidate_owner_status_cache()
            _invalidate_owner_provisioned_cache()
        except Exception:
            pass
    except ValueError as exc:
        bad(handler, str(exc))
    except Exception as exc:
        bad(
            handler,
            f"Cannot delete member: database constraint ({exc}). "
            "Remove project ownership or active sessions and retry.",
            status=409,
        )
    finally:
        store.close()


def _member_set_admin(handler, parsed, actor: str, member_id: str) -> None:
    from api import gateway_members_client as _gmc

    if _gateway_manage_member_call(handler, lambda tk: _gmc.set_member_role(tk, member_id, "admin")):
        return
    from agent.membership import Action
    if actor == member_id:
        return bad(handler, "Cannot change your own role", status=403)
    store = _store()
    try:
        role = _actor_role(store, actor)
        if not _member_authorize(store, actor, Action.ADMIN):
            return bad(handler, "Only the profile owner can grant admin role", status=403)
        target = store.get_member(member_id)
        if not target:
            return bad(handler, "Member not found", status=404)
        if target.get("enabled") != 1:
            return bad(handler, "Cannot change role of a disabled member", status=400)
        target_role = str(target.get("role") or "member")
        if target_role in ("owner", "admin"):
            return bad(handler, "Member is already an owner or admin", status=409)
        store.set_member_role(member_id, "admin", role)
        json_response(handler, {"ok": True, "member_id": member_id, "role": "admin"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _member_set_owner(handler, parsed, actor: str, member_id: str) -> None:
    from api import gateway_members_client as _gmc

    if _gateway_manage_member_call(handler, lambda tk: _gmc.set_member_role(tk, member_id, "owner")):
        return
    from agent.membership import Action
    if actor == member_id:
        return bad(handler, "Cannot change your own role", status=403)
    store = _store()
    try:
        role = _actor_role(store, actor)
        if not _member_authorize(store, actor, Action.ADMIN):
            return bad(handler, "Only the profile owner can transfer ownership", status=403)
        target = store.get_member(member_id)
        if not target:
            return bad(handler, "Member not found", status=404)
        if target.get("enabled") != 1:
            return bad(handler, "Cannot change role of a disabled member", status=400)
        target_role = str(target.get("role") or "member")
        if target_role == "owner":
            return bad(handler, "Member is already the owner", status=409)
        store.set_member_role(member_id, "owner", role)
        json_response(handler, {"ok": True, "member_id": member_id, "role": "owner"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _membership_project_public(row: dict[str, Any], *, actor: str, store) -> dict[str, Any]:
    from agent.membership import Action, Resource, validate_project_id

    slug = str(row.get("slug") or row.get("project_slug") or "").strip()
    pid = validate_project_id(slug) if slug else validate_project_id(str(row.get("project_id") or ""))
    role = str(row.get("role") or "member")
    status = str(row.get("membership_status") or row.get("status") or "active")
    project_resource = Resource.for_scope("project", pid)
    is_project_admin = (
        role == "project_admin"
        or _member_authorize(store, actor, Action.PROJECT_MANAGE, resource=project_resource)
        or _member_authorize(store, actor, Action.PROJECT_APPROVE_JOIN, resource=project_resource)
    )
    display = row.get("project_display_name") or row.get("display_name")
    return {
        "id": pid,
        "display_name": display,
        "project_status": row.get("project_status"),
        "role": role,
        "status": status,
        "is_project_admin": is_project_admin,
    }


def _membership_team_public(row: dict[str, Any], *, actor: str, store) -> dict[str, Any]:
    from agent.membership import Action, Resource, validate_team_id

    slug = str(row.get("slug") or row.get("team_slug") or "").strip()
    tid = validate_team_id(slug) if slug else validate_team_id(str(row.get("team_id") or ""))
    role = str(row.get("role") or "member")
    status = str(row.get("membership_status") or row.get("status") or "active")
    is_team_admin = (
        role == "admin"
        or _member_authorize(
            store,
            actor,
            Action.TEAM_MEMBER_ADD,
            resource=Resource.for_scope("team", tid),
        )
    )
    return {
        "id": tid,
        "display_name": row.get("display_name"),
        "team_status": row.get("team_status"),
        "role": role,
        "status": status,
        "is_team_admin": is_team_admin,
    }


def get_status(handler, parsed) -> dict[str, Any]:
    # W-5 batch 1: gateway auth chain takes precedence when the team package
    # is not importable — mode/actor come from the gateway chain; teams/
    # projects/oauth/bootstrap surfaces stay batch-2 (defaults below).
    from api.gateway_members_client import gateway_chain_usable

    if gateway_chain_usable() and not agent_membership_available():
        actor = resolve_member_id(handler, parsed)
        display_name = None
        if actor:
            sid = _WebUIRequest(handler, parsed).cookies.get(MEMBER_SESSION_COOKIE_NAME, "").strip()
            if sid.startswith(_TOKEN_PREFIX):
                from api.gateway_members_client import member_me

                display_name = (member_me(sid) or {}).get("display_name")
        from api.auth import is_auth_enabled

        return {
            "enabled": True,
            "teams_enabled": False,
            "projects_enabled": False,
            "mode": "multi_user" if actor else "local",
            "actor_member_id": actor,
            "actor_display_name": display_name,
            "actor_has_avatar": False,
            "actor_avatar_url": None,
            "active_team_id": None,
            "active_project_id": None,
            "agent_available": True,
            "webui_auth_enabled": is_auth_enabled(),
            "bootstrap_complete": True,
            "owner_provisioned": True,
        }
    try:
        from agent.members_team import member_requires_team_selection
    except ImportError:
        member_requires_team_selection = None  # type: ignore[assignment]
    from agent.membership import is_members_enabled, is_teams_enabled, is_projects_enabled, members_mode

    config = _load_config()
    enabled = is_members_enabled(config)
    teams = is_teams_enabled(config)
    actor = resolve_member_id(handler, parsed) if enabled else None
    from api.auth import is_auth_enabled

    payload: dict[str, Any] = {
        "enabled": enabled,
        "teams_enabled": teams,
        "projects_enabled": is_projects_enabled(config),
        "mode": members_mode(config),
        "actor_member_id": actor,
        "actor_display_name": None,
        "actor_has_avatar": False,
        "actor_avatar_url": None,
        "active_team_id": resolve_team_id(handler, parsed, member_id=actor) if actor else None,
        "active_project_id": resolve_project_id(handler, parsed, member_id=actor) if actor else None,
        "agent_available": agent_membership_available(),
        "webui_auth_enabled": is_auth_enabled(),
    }
    if enabled:
        try:
            store = _store()
        except Exception:
            logger.debug("Cannot open member store (DB unreachable?)", exc_info=True)
            store = None
        if store is not None:
            try:
                members_list = store.list_members(enabled_only=True)
                payload["bootstrap_complete"] = len(members_list) > 0
                # Check if the first owner has been provisioned (has a password).
                # The automatic bootstrap owner has no password — the onboarding
                # wizard must still run to set credentials, so the frontend
                # suppresses the login redirect during the first-run window.
                payload["owner_provisioned"] = any(
                    m.get("role") == "owner" and m.get("password_hash")
                    for m in (store.list_members(enabled_only=False) or [])
                )
            finally:
                store.close()
        else:
            payload["bootstrap_complete"] = False
            payload["owner_provisioned"] = False
    else:
        payload["bootstrap_complete"] = False
    if enabled:
        try:
            payload.update(_oauth_status_fields(handler, parsed, config))
            payload["local_registration_requires_approval"] = local_registration_requires_approval(config)
        except Exception:
            logger.debug("OAuth/registration status probe failed (DB unreachable?)", exc_info=True)
            payload["local_registration_requires_approval"] = True
    if actor:
        from api.user_profile import _find_avatar_path, _sanitize_profile_key

        store = _store()
        try:
            actor_row = store.get_member(actor)
            if actor_row:
                payload["actor_display_name"] = str(
                    actor_row.get("display_name")
                    or actor_row.get("login_name")
                    or actor
                )
            else:
                payload["actor_display_name"] = actor
            profile_key = _sanitize_profile_key(actor)
            avatar_path = _find_avatar_path(profile_key)
            payload["actor_has_avatar"] = avatar_path is not None
            if avatar_path:
                payload["actor_avatar_url"] = (
                    f"/api/user/profile/avatar?k={profile_key}"
                )
            payload["actor_role"] = (
                str(actor_row.get("role") or "member") if actor_row else "member"
            )
            payload["capabilities"] = _actor_capabilities(store, actor)
            payload.update(_member_password_fields(store, actor))
            if payload.get("local_registration_requires_approval") and payload["capabilities"].get(
                "can_approve_registrations"
            ):
                payload["pending_registrations_count"] = len(store.list_pending_registrations())
            if teams:
                if member_requires_team_selection is not None:
                    payload["requires_team_selection"] = member_requires_team_selection(
                        actor, config, store=store
                    )
                else:
                    payload["requires_team_selection"] = False
                explicit_tid = resolve_team_id(handler, parsed, member_id=actor)
                if payload["requires_team_selection"] and not explicit_tid:
                    payload["active_team_id"] = None
        finally:
            store.close()
    elif teams:
        payload["requires_team_selection"] = False
    from agent.membership import is_projects_enabled

    projects = is_projects_enabled(config)
    if actor and projects:
        store = _store()
        try:
            list_mships = getattr(store, "list_member_project_memberships", None)
            if callable(list_mships):
                rows = list_mships(actor)
                active = [
                    r for r in rows
                    if r.get("status") == "active" and not r.get("archived")
                ]
                explicit_pid = resolve_project_id(handler, parsed, member_id=actor)
                payload["requires_project_selection"] = len(active) > 1 and not explicit_pid
                if payload.get("requires_project_selection"):
                    payload["active_project_id"] = None
                elif not explicit_pid and len(active) == 1:
                    slug = str(active[0].get("slug") or "").strip()
                    if slug:
                        payload["active_project_id"] = slug
        except Exception:
            payload["requires_project_selection"] = False
        finally:
            store.close()
    else:
        payload["requires_project_selection"] = False
    return payload


def handle_get(handler, parsed) -> bool:
    if (
        not parsed.path.startswith("/api/members")
        and not parsed.path.startswith("/api/teams")
        and not parsed.path.startswith("/api/member-projects")
    ):
        return False
    if not agent_membership_available():
        # W-5: the gateway auth/management chain serves a subset of GET paths
        # (status / list / tokens) without the team package.
        from api.gateway_members_client import gateway_chain_usable

        gateway_serves = (
            parsed.path == "/api/members/status"
            or _gateway_managed_member_path(parsed.path, "GET")
        )
        if not (gateway_chain_usable() and gateway_serves):
            if parsed.path == "/api/members/status":
                from api.auth import is_auth_enabled
                json_response(
                    handler,
                    {
                        "enabled": False,
                        "teams_enabled": False,
                        "projects_enabled": False,
                        "mode": "legacy",
                        "actor_member_id": None,
                        "active_team_id": None,
                        "agent_available": False,
                        "bootstrap_complete": False,
                        "webui_auth_enabled": is_auth_enabled(),
                    },
                )
                return True
            return bad(handler, "Members feature requires intellect-team", status=503)

    path = parsed.path

    if path == "/api/members/status":
        json_response(handler, get_status(handler, parsed))
        return True

    if path == "/api/members/oauth/providers":
        from agent.membership import is_members_enabled

        config = _load_config()
        if not is_members_enabled(config):
            return bad(handler, "Members feature is disabled", status=404)
        # W-5 batch 3: providers 来自 gateway（唯一权威来源）
        gateway_providers = _gateway_login_providers(config, _preferred_locale(handler))
        providers = gateway_providers if gateway_providers is not None else []
        json_response(handler, {"providers": providers})
        return True

    if path == "/api/members/oauth/inference":
        return _get_member_inference_status(handler, parsed)

    if path == "/api/members":
        return _require_actor(handler, parsed, _get_members)

    if path == "/api/members/register/check":
        return _get_register_check(handler, parsed)

    if path == "/api/members/registrations/pending":
        return _require_actor(handler, parsed, _get_pending_registrations)

    if path == "/api/members/audit":
        return _require_actor(handler, parsed, _get_member_audit)

    if path == "/api/members/me/identities":
        return _require_actor(handler, parsed, _get_identities)

    if path == "/api/members/me/identities/link":
        return _require_actor(
            handler,
            parsed,
            lambda h, p, a: _identity_link(h, p, a, {}),
        )

    if path == "/api/members/tokens":
        return _require_actor(handler, parsed, _get_tokens)

    if path == "/api/members/me/teams":
        return _require_actor(handler, parsed, _get_me_teams)

    if path == "/api/members/me/projects":
        return _require_actor(handler, parsed, _get_me_projects)

    if path.startswith("/api/member-projects/") and path.count("/") >= 3:
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "member-projects" and parts[3] == "soul":
            return _require_actor(
                handler, parsed, lambda h, p, a: _get_project_soul(h, p, a, parts[2])
            )
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "member-projects":
            return _require_actor(
                handler, parsed, lambda h, p, a: _get_project_detail(h, p, a, parts[2])
            )

    if path == "/api/member-projects":
        return _require_actor(handler, parsed, _get_projects_list)

    if path.startswith("/api/teams/") and path.count("/") >= 3:
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "teams":
            return _require_actor(handler, parsed, lambda h, p, a: _get_team_detail(h, p, a, parts[2]))
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "teams" and parts[3] == "soul":
            return _require_actor(handler, parsed, lambda h, p, a: _get_team_soul(h, p, a, parts[2]))

    if path == "/api/teams":
        return _require_actor(handler, parsed, _get_teams_list)

    return False


def handle_post(handler, parsed) -> bool:
    if (
        not parsed.path.startswith("/api/members")
        and not parsed.path.startswith("/api/teams")
        and not parsed.path.startswith("/api/member-projects")
    ):
        return False
    if not agent_membership_available():
        # W-5 batch 1: the gateway auth chain works without the team package —
        # let the password-login path through when the gateway members BFF
        # answers; everything else stays gated (batch 2 migrates the rest).
        from api.gateway_members_client import gateway_chain_usable

        chain_allowed = (
            parsed.path == "/api/members/login"
            or parsed.path == "/api/members/oauth/logout"
            or _gateway_managed_member_path(parsed.path, "POST")
        )
        if not (gateway_chain_usable() and chain_allowed):
            return bad(handler, "Members feature requires intellect-team", status=503)

    path = parsed.path
    body = _read_members_post_body(handler, path)

    if path == "/api/members/oauth/logout":
        return _post_oauth_logout(handler, parsed)
    if path == "/api/members/invites":
        return _require_actor(handler, parsed, lambda h, p, a: _post_invite(h, p, a, body))
    if path == "/api/members/redeem":
        return bad(
            handler,
            "Invite redemption moved to POST /api/members/register",
            status=410,
        )
    if path == "/api/members/login":
        return _post_member_login(handler, body)
    if path == "/api/members/register/pending":
        return _post_register_pending(handler, body)
    if path == "/api/members/register/local":
        return _post_register_local(handler, body)
    if path == "/api/members/register":
        return _post_register(handler, body)
    if path == "/api/members/tokens":
        return _require_actor(handler, parsed, lambda h, p, a: _post_token(h, p, a, body))
    if path == "/api/members/me/identities/link":
        return _require_actor(handler, parsed, lambda h, p, a: _identity_link(h, p, a, body))
    if path == "/api/members/me/password":
        return _require_actor(handler, parsed, lambda h, p, a: _post_member_password(h, p, a, body))
    if path == "/api/members/active-team":
        return _require_actor(handler, parsed, lambda h, p, a: _post_active_team(h, p, a, body))
    if path == "/api/members/active-project":
        return _require_actor(handler, parsed, lambda h, p, a: _post_active_project(h, p, a, body))
    if path == "/api/teams":
        return _require_actor(handler, parsed, lambda h, p, a: _post_team_create(h, p, a, body))
    if path == "/api/member-projects":
        return _require_actor(handler, parsed, lambda h, p, a: _post_project_create(h, p, a, body))

    if path.startswith("/api/member-projects/"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[3] == "join":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_join(h, p, a, parts[2])
            )
        if len(parts) == 4 and parts[3] == "approve":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_approve(h, p, a, parts[2], body)
            )
        if len(parts) == 4 and parts[3] == "reject":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_reject(h, p, a, parts[2], body)
            )
        if len(parts) == 4 and parts[3] == "leave":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_leave(h, p, a, parts[2])
            )
        if len(parts) == 4 and parts[3] == "archive":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_archive(h, p, a, parts[2])
            )
        if len(parts) == 4 and parts[3] == "admin":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_admin(h, p, a, parts[2], body)
            )
        if len(parts) == 4 and parts[3] == "remove":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_remove(h, p, a, parts[2], body)
            )
        if len(parts) == 4 and parts[3] == "link-team":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_link_team(h, p, a, parts[2], body)
            )
        if len(parts) == 4 and parts[3] == "unlink-team":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_unlink_team(h, p, a, parts[2], body)
            )
        if len(parts) == 4 and parts[3] == "soul":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_project_soul(h, p, a, parts[2], body)
            )

    if path.startswith("/api/teams/"):
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[3] == "join":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_team_join(h, p, a, parts[2])
            )
        if len(parts) == 4 and parts[3] == "approve":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_team_approve(h, p, a, parts[2], body)
            )
        if len(parts) == 4 and parts[3] == "reject":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_team_reject(h, p, a, parts[2], body)
            )
        if len(parts) == 4 and parts[3] == "leave":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_team_leave(h, p, a, parts[2])
            )
        if len(parts) == 4 and parts[3] == "archive":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_team_archive(h, p, a, parts[2])
            )
        if len(parts) == 4 and parts[3] == "admin":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_team_admin(h, p, a, parts[2], body)
            )
        if len(parts) == 4 and parts[3] == "remove":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_team_remove(h, p, a, parts[2], body)
            )
        if len(parts) == 5 and parts[3] == "soul" and parts[4] == "refresh":
            return _require_actor(
                handler, parsed, lambda h, p, a: _post_team_soul_refresh(h, p, a, parts[2])
            )

    if path.startswith("/api/members/registrations/") and path.endswith("/approve"):
        member_id = path[len("/api/members/registrations/") : -len("/approve")].strip("/")
        if member_id:
            return _require_actor(
                handler,
                parsed,
                lambda h, p, a: _post_registration_approve(h, p, a, member_id),
            )

    if path.startswith("/api/members/registrations/") and path.endswith("/reject"):
        member_id = path[len("/api/members/registrations/") : -len("/reject")].strip("/")
        if member_id:
            return _require_actor(
                handler,
                parsed,
                lambda h, p, a: _post_registration_reject(h, p, a, member_id),
            )

    # Member management: activate / deactivate / reset-password / set-admin / set-owner
    if path.startswith("/api/members/") and (
        path.endswith("/activate") or path.endswith("/deactivate") or path.endswith("/reset-password")
        or path.endswith("/set-admin") or path.endswith("/set-owner")
    ):
        member_id = path[len("/api/members/"):]
        if member_id.endswith("/activate"):
            return _require_actor(handler, parsed, lambda h, p, a: _member_activate(h, p, a, member_id[:-len("/activate")]))
        elif member_id.endswith("/deactivate"):
            return _require_actor(handler, parsed, lambda h, p, a: _member_deactivate(h, p, a, member_id[:-len("/deactivate")]))
        elif member_id.endswith("/reset-password"):
            return _require_actor(handler, parsed, lambda h, p, a: _member_reset_password(h, p, a, member_id[:-len("/reset-password")]))
        elif member_id.endswith("/set-admin"):
            return _require_actor(handler, parsed, lambda h, p, a: _member_set_admin(h, p, a, member_id[:-len("/set-admin")]))
        elif member_id.endswith("/set-owner"):
            return _require_actor(handler, parsed, lambda h, p, a: _member_set_owner(h, p, a, member_id[:-len("/set-owner")]))

    if path == "/api/members/bootstrap":
        from api.auth import is_loopback_client
        if not is_loopback_client(handler):
            return bad(handler, "Bootstrap requires localhost access", 403)
        admin_login = str(body.get("admin_login") or "").strip()
        password = str(body.get("password") or "")
        if not admin_login:
            return bad(handler, "admin_login is required", 400)
        try:
            _validate_display_name(admin_login)
        except ValueError as exc:
            return bad(handler, str(exc), 400)
        if len(password) < 8:
            return bad(handler, "Password must be at least 8 characters", 400)
        # Enable members so create_member() works, revert on any failure
        from intellect_cli.config import set_config_value
        set_config_value("members.enabled", "true")
        from api.config import reload_config
        reload_config()
        store = _store()
        try:
            if store.get_member_by_login(admin_login):
                raise ValueError(f"Member {admin_login!r} already exists")
            mid = store.create_member(
                display_name=admin_login,
                login_name=admin_login,
                platform="webui",
            )
            if not mid:
                raise RuntimeError("Failed to create member")
            store.set_member_role(mid, "owner")
            store.set_member_password(mid, password)
            from agent.membership import ensure_member_dirs
            ensure_member_dirs(mid)
            if body.get("teams_enabled"):
                set_config_value("members.teams.enabled", "true")
            if body.get("projects_enabled"):
                set_config_value("members.projects.enabled", "true")
            reload_config()
        except Exception as exc:
            # Rollback on any failure — keep the system consistent
            set_config_value("members.enabled", "false")
            reload_config()
            return bad(handler, str(exc), 400 if isinstance(exc, ValueError) else 500)
        finally:
            store.close()
        # Bootstrap complete — clear all sessions so the operator logs in
        # as the new member through the normal login flow
        from api.auth import clear_auth_cookie, parse_cookie, invalidate_session
        cookie_val = parse_cookie(handler)
        if cookie_val:
            invalidate_session(cookie_val)
        clear_auth_cookie(handler)
        cleared = _clear_session_cookie_lines(handler)
        return j_with_cookies(
            handler,
            {"ok": True, "member_id": mid, "display_name": admin_login, "redirect": "login"},
            cookies=cleared,
        )

    return False


def handle_delete(handler, parsed) -> bool:
    if not parsed.path.startswith("/api/members"):
        return False
    if not agent_membership_available():
        # W-5 batch 1: session logout (DELETE /api/members/session) works
        # without the team package when the gateway members BFF answers.
        from api.gateway_members_client import gateway_chain_usable

        chain_allowed = parsed.path == "/api/members/session" or _gateway_managed_member_path(
            parsed.path, "DELETE"
        )
        if not (gateway_chain_usable() and chain_allowed):
            return bad(handler, "Members feature requires intellect-team", status=503)

    path = parsed.path

    if path == "/api/members/session":
        j_with_cookies(handler, {"ok": True}, cookies=_clear_session_cookie_lines(handler))
        return True

    if path == "/api/members/active-team":
        from intellect_cli.members_http import team_cookie_name
        from agent.membership import is_teams_enabled

        config = _load_config()
        if not is_teams_enabled(config):
            return bad(handler, "Teams feature is disabled", status=404)
        actor = resolve_member_id(handler, parsed)
        if not actor:
            return bad(handler, "Member login required", status=401)
        expired = f"{team_cookie_name()}=; Path={cookie_path()}; HttpOnly; SameSite=Lax; Max-Age=0"
        cookies = [expired]
        cookies.extend(_legacy_root_cookie_clear_lines(team_cookie_name()))
        j_with_cookies(handler, {"ok": True}, cookies=cookies)
        return True

    if path == "/api/members/active-project":
        from intellect_cli.members_http import project_cookie_name
        from agent.membership import is_projects_enabled

        config = _load_config()
        if not is_projects_enabled(config):
            return bad(handler, "Projects feature is disabled", status=404)
        actor = resolve_member_id(handler, parsed)
        if not actor:
            return bad(handler, "Member login required", status=401)
        expired = f"{project_cookie_name()}=; Path={cookie_path()}; HttpOnly; SameSite=Lax; Max-Age=0"
        cookies = [expired]
        cookies.extend(_legacy_root_cookie_clear_lines(project_cookie_name()))
        j_with_cookies(handler, {"ok": True}, cookies=cookies)
        return True

    if path.startswith("/api/members/me/identities/"):
        parts = path[len("/api/members/me/identities/") :].strip("/").split("/", 1)
        if len(parts) == 2:
            return _require_actor(
                handler,
                parsed,
                lambda h, p, a: _delete_identity(h, p, a, parts[0], parts[1]),
            )

    if path.startswith("/api/members/tokens/"):
        token_id = path[len("/api/members/tokens/") :].strip("/")
        if token_id:
            return _require_actor(
                handler, parsed, lambda h, p, a: _delete_token(h, p, a, token_id)
            )

    # Member management actions
    if path.startswith("/api/members/") and path.endswith("/delete"):
        member_id = path[len("/api/members/") : -len("/delete")].strip("/")
        if member_id:
            return _require_actor(
                handler, parsed, lambda h, p, a: _member_delete(h, p, a, member_id)
            )



def _read_json(handler) -> dict[str, Any]:
    try:
        data = read_body(handler)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, ValueError):
        return {}


def _parse_urlencoded_form(raw: bytes) -> dict[str, Any]:
    qs = parse_qs(raw.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {k: (v[0] if v else "") for k, v in qs.items()}


def _read_members_post_body(handler, path: str) -> dict[str, Any]:
    """JSON body, or form fields for identity-link HTML form posts."""
    is_link = path == "/api/members/me/identities/link"
    length = int(handler.headers.get("Content-Length", 0) or 0)
    if length > MAX_BODY_BYTES:
        raise ValueError(f"Request body too large ({length} bytes)")
    if getattr(handler, "_body_drained", False):
        return {}

    raw = handler.rfile.read(length) if length else b""
    handler._body_drained = True
    if not raw:
        return {}

    ct = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if is_link and ct in ("application/x-www-form-urlencoded", "multipart/form-data"):
        return _parse_urlencoded_form(raw)
    if is_link and ct in ("", "text/plain") and b"=" in raw:
        return _parse_urlencoded_form(raw)

    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, ValueError):
        if is_link and b"=" in raw:
            return _parse_urlencoded_form(raw)
        return {}


def _require_actor(handler, parsed, fn) -> bool:
    actor = resolve_member_id(handler, parsed)
    if not actor:
        return bad(handler, "Member login required", status=401)
    fn(handler, parsed, actor)
    return True


def _member_login_provider_id(store, member_id: str) -> str:
    """Return the ``oauth:<provider>`` id of the member's latest active session.

    D-AM-05（2026-12-17）：member_sessions.platform 写值恒为 ``webui``（SSO
    登录同样写 webui，见 build_runtime_context 默认值），按 ``oauth:`` 前缀
    查会话永远为空 → 推理身份注入（B4/B5）永不生效。改从持久 identity 绑定
    反查（SSO 登录即 bind_identity(oauth:<provider>)），会话查询保留兜底。
    """
    if not member_id:
        return ""
    try:
        for row in store.list_identities(member_id) or []:
            pid = str(getattr(row, "platform", "") or "")
            if pid.startswith("oauth:"):
                return pid[len("oauth:"):]
    except Exception:
        logger.debug("member identity provider lookup failed", exc_info=True)
    try:
        row = store._conn.execute(
            "SELECT platform FROM member_sessions "
            "WHERE member_id = ? AND status = 'active' "
            "ORDER BY last_active_at DESC LIMIT 1",
            (member_id,),
        ).fetchone()
    except Exception:
        logger.debug("member login provider lookup failed", exc_info=True)
        return ""
    platform = str(row["platform"] if row else "")
    return platform[len("oauth:"):] if platform.startswith("oauth:") else ""


# ── Per-user inference identity (B4 refresh / B5 injection) ─────────────────
# 设计：docs/plans/2026-11-25-webui-inference-identity-design.md
_INFERENCE_DEFAULT_SCOPE = "inference:invoke"
# Fallback lifetime when a refresh response omits expires_in (D3-A: 1h).
_INFERENCE_DEFAULT_EXPIRES_IN = 3600
_INFERENCE_REFRESH_SKEW_SECONDS = 60.0
_inference_refresh_locks: dict[str, threading.Lock] = {}
_inference_refresh_guard = threading.Lock()


def _inference_settings(config: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Read ``members.inference`` with the design defaults (mode=off)."""
    cfg = config if isinstance(config, dict) else _load_config()
    members = cfg.get("members") if isinstance(cfg.get("members"), dict) else {}
    raw = members.get("inference") if isinstance(members.get("inference"), dict) else {}
    mode = str(raw.get("identity_mode") or "off").strip().lower()
    if mode not in ("off", "token", "require"):
        mode = "off"
    model = cfg.get("model") if isinstance(cfg.get("model"), dict) else {}
    base_url = str(raw.get("base_url") or model.get("base_url") or "").strip()
    include = {
        str(m).strip() for m in (raw.get("include_member_ids") or []) if str(m).strip()
    }
    return {
        "mode": mode,
        "base_url": base_url,
        "required_scope": str(raw.get("required_scope") or _INFERENCE_DEFAULT_SCOPE).strip(),
        "include_member_ids": include,
    }


def _scope_has(scope: Any, required: str) -> bool:
    """True when ``required`` is present in a space/comma separated scope list."""
    if not required:
        return True
    text = " ".join(scope) if isinstance(scope, (list, tuple)) else str(scope or "")
    return required in text.replace(",", " ").split()


def _refresh_lock(member_id: str) -> threading.Lock:
    with _inference_refresh_guard:
        lock = _inference_refresh_locks.get(member_id)
        if lock is None:
            lock = threading.Lock()
            _inference_refresh_locks[member_id] = lock
        return lock


def _refresh_member_inference_token(
    provider_id: str,
    member_id: str,
    refresh_token: str,
    store,
) -> dict[str, Any]:
    """Refresh one member's access token under a per-member lock.

    Single-flight: a second concurrent turn re-reads the row after the first
    one writes it back and reuses the fresh token instead of refreshing again.
    Distinguishes ``invalid_grant`` (re-login required, row deleted) from
    transport errors (one retry).
    """
    with _refresh_lock(member_id):
        from agent.oauth import storage as oauth_storage

        read_failed = False
        try:
            row = oauth_storage.load_member_oauth_token(provider_id, store, member_id)
        except Exception:
            logger.warning(
                "member inference token read failed for %s", member_id, exc_info=True
            )
            row = None
            read_failed = True
        now = time.time()
        if row:
            expires_at = float(row.get("expires_at") or 0.0)
            if expires_at and expires_at - _INFERENCE_REFRESH_SKEW_SECONDS > now:
                return {
                    "ok": True,
                    "access_token": row["access_token"],
                    "expires_in": int(expires_at - now),
                }
            refresh_token = str(row.get("refresh_token") or "") or refresh_token
        elif not read_failed:
            # Logout deletes the row; refreshing after that would resurrect a
            # credential the user just revoked (in-flight turn vs logout race).
            return {"ok": False, "permanent": False, "reason": "token_removed"}

        from agent.members_oauth import is_permanent_refresh_error
        from agent.oauth.login_flow import refresh_login_token

        config = _load_config()
        gateway = _oauth_gateway_settings(config)
        # 网关模式 WebUI 不持有 client_secret，刷新必须由网关代理完成。
        # W-5 batch 3: legacy engine 刷新路径已删除——gateway 是唯一刷新通道
        # （网关请求可能已触达 IdP；超时后重试会拿旧令牌撞击轮换，故不重试）。
        from api.config import remote_agent_token

        payload, last_error = _oauth_gateway_refresh(
            gateway["gateway_url"],
            provider_id,
            refresh_token,
            remote_agent_token(),
        )

        if not payload:
            if is_permanent_refresh_error(last_error):
                try:
                    oauth_storage.delete_member_oauth_token(provider_id, store, member_id)
                except Exception:
                    logger.warning(
                        "stale member token cleanup failed for %s",
                        member_id,
                        exc_info=True,
                    )
                return {"ok": False, "permanent": True, "reason": last_error}
            return {"ok": False, "permanent": False, "reason": last_error}

        access_token = str(payload.get("access_token") or "")
        # RFC 6749 §5.1: scope/expires_in are optional when unchanged. Never
        # wipe the stored scope (would trip scope_missing next turn) and never
        # store expires_in=0 (would refresh every single turn).
        scope_value = str(payload.get("scope") or "") or str((row or {}).get("scope") or "")
        expires_in = int(payload.get("expires_in") or 0)
        if expires_in <= 0:
            expires_in = _INFERENCE_DEFAULT_EXPIRES_IN
        if row is None:
            # Read failed; persisting blind could corrupt the pair. The fresh
            # token is still good for this turn.
            logger.warning(
                "skipped persisting refreshed token for %s (row unavailable)",
                member_id,
            )
        else:
            try:
                oauth_storage.store_oauth_token(
                    provider_id,
                    access_token,
                    db=store,
                    member_id=member_id,
                    refresh_token=str(payload.get("refresh_token") or "") or refresh_token,
                    scope=scope_value,
                    expires_in=expires_in,
                    metadata={"source": "webui-token-refresh"},
                )
            except Exception:
                # The fresh token still works for this turn; only persistence failed.
                logger.warning(
                    "refreshed inference token persistence failed for %s",
                    member_id,
                    exc_info=True,
                )
        return {"ok": True, "access_token": access_token, "expires_in": expires_in}


def resolve_member_inference_credentials(
    member_id: Optional[str],
    *,
    config: Optional[dict[str, Any]] = None,
    store=None,
    allow_refresh: bool = True,
) -> dict[str, Any]:
    """Resolve the member's IdP token for per-user aistack inference.

    Never raises. Returns ``mode``/``status``/``reason``/``use_token`` plus
    ``access_token``/``base_url`` when usable; callers decide whether to fall
    back (mode=token) or fail (mode=require).
    """
    settings = _inference_settings(config)
    result: dict[str, Any] = {
        "mode": settings["mode"],
        "status": "disabled",
        "reason": "",
        "use_token": False,
        "access_token": "",
        "base_url": settings["base_url"],
    }
    if settings["mode"] == "off":
        return result
    member_id = str(member_id or "").strip()
    if not member_id:
        result.update(status="missing_member")
        return result
    include = settings["include_member_ids"]
    # The allowlist is a gray-release aid for ``token`` only. Applying it in
    # ``require`` would hard-fail every unlisted member if a stale list is
    # left behind — a config foot-gun, not a security control.
    if settings["mode"] == "token" and include and member_id not in include:
        result.update(status="not_included")
        return result
    if not settings["base_url"]:
        result.update(status="missing_base_url")
        return result

    own_store = store is None
    try:
        store = _store() if own_store else store
        provider_id = _member_login_provider_id(store, member_id)
        if not provider_id:
            result.update(status="no_login_provider")
            return result
        from agent.oauth import storage as oauth_storage

        row = oauth_storage.load_member_oauth_token(provider_id, store, member_id)
        if not row:
            result.update(status="missing_token", reason="no stored token")
            return result
        if not _scope_has(row.get("scope"), settings["required_scope"]):
            result.update(
                status="scope_missing",
                reason=f"token scope lacks {settings['required_scope']}",
            )
            return result

        now = time.time()
        expires_at = float(row.get("expires_at") or 0.0)
        if not expires_at or expires_at - _INFERENCE_REFRESH_SKEW_SECONDS > now:
            result.update(
                use_token=True, status="ready", access_token=row["access_token"]
            )
            return result
        refresh_token = str(row.get("refresh_token") or "")
        if not allow_refresh:
            result.update(status="expired", reason="expired; refresh deferred")
            return result
        if not refresh_token:
            result.update(status="expired", reason="no refresh token")
            return result

        refreshed = _refresh_member_inference_token(
            provider_id, member_id, refresh_token, store
        )
        if refreshed.get("ok"):
            result.update(
                use_token=True,
                status="refreshed",
                access_token=refreshed["access_token"],
            )
            return result
        result.update(
            status="reauth_required" if refreshed.get("permanent") else "refresh_failed",
            reason=str(refreshed.get("reason") or ""),
        )
        return result
    except Exception as exc:  # never break the chat path
        logger.warning(
            "member inference credential resolution failed for %s: %s", member_id, exc
        )
        # Do not echo exception text to the client (may contain DSN/host detail).
        result.update(status="error", reason="resolution failed")
        return result
    finally:
        if own_store and store is not None:
            try:
                store.close()
            except Exception:
                pass


def _get_member_inference_status(handler, parsed) -> bool:
    """Report whether the current member can be identified at aistack (no secrets)."""
    from agent.membership import is_members_enabled

    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Members feature is disabled", status=404)
    member_id = resolve_member_id(handler, parsed)
    result = resolve_member_inference_credentials(
        member_id, config=config, allow_refresh=False
    )
    # Only config-shaped reasons are safe to echo; refresh/transport errors can
    # carry internal detail and stay in the server log.
    safe_reason_statuses = ("not_included", "scope_missing", "missing_base_url")
    json_response(
        handler,
        {
            "mode": result["mode"],
            "status": result["status"],
            "reason": result["reason"] if result["status"] in safe_reason_statuses else "",
            "ready": bool(result["use_token"]),
        },
    )
    return True


def _purge_member_oauth_tokens(provider_id: str, store, member_id: str) -> None:
    """Best-effort removal of a member's stored IdP token pair."""
    if not provider_id or not member_id:
        return
    try:
        from agent.oauth.storage import delete_member_oauth_token

        delete_member_oauth_token(provider_id, store, member_id)
    except Exception:
        logger.warning(
            "OIDC token cleanup failed for member %s", member_id, exc_info=True
        )


def _slo_url_allowed(url: str, *, allow_private_network: bool = False) -> tuple[bool, str]:
    """Mirror team `is_url_allowed` (D7): https（http 仅 loopback）、无凭据/片段、
    内网/链路本地/保留地址默认拒绝（allow_private_network 放行）。"""
    from urllib.parse import urlsplit

    raw = str(url or "").strip()
    if not raw:
        return False, "empty_url"
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https"):
        return False, "scheme_not_allowed"
    if parts.username or parts.password:
        return False, "credentials_in_url"
    if parts.fragment:
        return False, "fragment_in_url"
    host = (parts.hostname or "").lower()
    if not host:
        return False, "missing_host"
    import ipaddress

    is_loopback = host == "localhost" or host.endswith(".localhost")
    if not is_loopback:
        try:
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
    if parts.scheme == "http" and not is_loopback:
        return False, "http_requires_loopback"
    if allow_private_network:
        return True, ""
    if is_loopback:
        return True, ""
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None and (
        addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return False, "private_network_blocked"
    return True, ""


def _post_oauth_logout(handler, parsed=None) -> bool:
    if not _same_origin_post(handler):
        return bad(handler, "cross-origin logout rejected", status=403)
    """Clear local session and, when configured, build the IdP SLO logout URL."""
    import secrets
    from urllib.parse import urlencode

    config = _load_config()
    logout_url = ""
    logout_state = ""
    member_id = resolve_member_id(handler, parsed) if parsed is not None else None
    if member_id:
        # W-5 batch 3: 网关链形态无 team 包——_store() 不可用，令牌吊销已由
        # _clear_session_cookie_lines → gateway logout 完成；有包时保留本地清除。
        try:
            store = _store()
            try:
                # 登出同时撤销网关签发的团队成员令牌，避免会话结束后仍可远端调用。
                _purge_member_oauth_tokens(_TEAM_GATEWAY_PROVIDER_ID, store, member_id)
            finally:
                store.close()
        except Exception:
            logger.debug("team gateway token purge skipped (no store)", exc_info=True)
        # 配置式 SLO（网关模式 D-07）：WebUI 无 IdP 发现端点，直接使用运维配置。
        # legacy discovery 推导分支已删除（W-5 batch 3：SSO 仅经 gateway）。
        slo = _oauth_slo_settings(config)
        if slo["enabled"] and slo["end_session_endpoint"] and slo["client_id"]:
            ok, reason = _slo_url_allowed(
                slo["end_session_endpoint"],
                allow_private_network=slo["allow_private_network"],
            )
            if not ok:
                logger.warning(
                    "Refusing unsafe configured end_session_endpoint: %s", reason
                )
            else:
                logout_state = secrets.token_urlsafe(16)
                redirect_uri = slo["post_logout_redirect_uri"] or (
                    f"{_request_public_base(handler, parsed).rstrip('/')}"
                    f"{public_path('/login')}?signed_out=1"
                )
                logout_url = _build_slo_logout_url(
                    slo["end_session_endpoint"],
                    slo["client_id"],
                    redirect_uri,
                    logout_state,
                )
    cookies = _clear_session_cookie_lines(handler)
    payload = {"ok": True}
    if logout_url:
        payload["logout_url"] = logout_url
        payload["state"] = logout_state
    j_with_cookies(handler, payload, cookies=cookies)
    return True


def _parse_registration_fields(
    body: dict[str, Any],
    *,
    require_code: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    if str(body.get("member_id") or "").strip():
        return None, "member_id is assigned automatically; omit it from the request"
    display_name = str(body.get("display_name") or "").strip()
    password = str(body.get("password") or "")
    password_confirm = str(body.get("password_confirm") or password)
    try:
        dn = _validate_display_name(display_name)
    except ValueError as exc:
        return None, str(exc)
    if len(password) < _MIN_PASSWORD_LENGTH:
        return None, f"Password must be at least {_MIN_PASSWORD_LENGTH} characters"
    if password != password_confirm:
        return None, "Passwords do not match"
    code = str(body.get("code") or "").strip()
    if require_code and not code:
        return None, "Missing invite code"
    payload = {"display_name": dn, "password": password}
    if require_code:
        payload["code"] = code
    return payload, None


def _get_register_check(handler, parsed) -> bool:
    # W-5 轮 2: 可用性探测经 gateway（公开端点，无 team 包可用）。
    # 格式校验仍在本侧（_validate_display_name 纯 webui 实现）；
    # DB 唯一性由 gateway register/check 回答。
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    qs = parse_qs(parsed.query or "", keep_blank_values=True)
    display_name = (qs.get("display_name") or [""])[0].strip()
    if gateway_chain_usable():
        out: dict[str, Any] = {"member_id_auto_assigned": True}
        if display_name:
            try:
                dn = _validate_display_name(display_name)
            except ValueError as exc:
                out["display_name_available"] = False
                out["display_name_error"] = str(exc)
            else:
                try:
                    data = _gmc.check_display_name(dn)
                    out["display_name_available"] = bool(
                        data.get("display_name_available")
                    )
                    if data.get("display_name_error"):
                        out["display_name_error"] = data["display_name_error"]
                except GatewayMembersError as exc:
                    out["display_name_available"] = False
                    out["display_name_error"] = exc.message or exc.error
        json_response(handler, out)
        return True

    from agent.membership import is_members_enabled

    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Members feature is disabled", status=404)
    store = _store()
    try:
        out = {"member_id_auto_assigned": True}
        if display_name:
            try:
                dn = _validate_display_name(display_name)
                out["display_name_available"] = not store.display_name_taken(dn)
            except ValueError as exc:
                out["display_name_available"] = False
                out["display_name_error"] = str(exc)
        json_response(handler, out)
        return True
    finally:
        store.close()


def _post_register_pending(handler, body: dict[str, Any]) -> bool:
    from agent.membership import hash_password, is_members_enabled

    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Members feature is disabled", status=404)
    fields, err = _parse_registration_fields(body)
    if err or not fields:
        return bad(handler, err or "Invalid registration fields")
    store = _store()
    try:
        pw_hash, pw_salt = hash_password(fields["password"])
        token = store.create_registration_pending(
            display_name=fields["display_name"],
            password_hash=pw_hash,
        )
    except ValueError as exc:
        return bad(handler, str(exc))
    finally:
        store.close()
    json_response(handler, {"ok": True, "registration_token": token})
    return True


def _post_register(handler, body: dict[str, Any]) -> bool:
    # W-5 batch 3: gateway invite register — 邀请码注册经 gateway（无 team 包可用）
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    if gateway_chain_usable():
        req = _WebUIRequest(handler, urlparse(handler.path))
        token = _gateway_token_from_request(handler)
        display_name = str(body.get("display_name") or "").strip()
        password = str(body.get("password") or "")
        code = str(body.get("code") or "").strip()
        if not token:
            bad(handler, "Admin session required for invite registration", status=401)
            return
        if not display_name or not password or not code:
            bad(handler, "display_name, password and code are required", status=400)
            return
        try:
            payload = _gmc.register_with_invite(token, display_name, password, code)
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        mid = str(payload.get("member_id") or "")
        json_response(handler, {"ok": True, "member_id": mid, "display_name": display_name})
        return

    from agent.membership import is_members_enabled

    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Members feature is disabled", status=404)
    fields, err = _parse_registration_fields(body, require_code=True)
    if err or not fields:
        return bad(handler, err or "Invalid registration fields")
    store = _store()
    try:
        mid = store.register_from_invite(
            fields["code"],
            display_name=fields["display_name"],
            password=fields["password"],
        )
    except ValueError as exc:
        return bad(handler, str(exc))
    finally:
        store.close()
    from agent.members_oauth import get_oauth_config

    oauth_cfg = get_oauth_config(config)
    ttl = float(oauth_cfg.get("session_ttl_hours") or 168)
    j_with_cookies(
        handler,
        {"ok": True, "member_id": mid},
    )
    return True


def _post_register_local(handler, body: dict[str, Any]) -> bool:
    # W-5 轮 2: 本地自注册经 gateway（无 team 包可用）——公开端点（匿名注册，
    # 不带 Bearer）；pending 行由 gateway 创建，审批复用轮 1 的 approve 路由。
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    if gateway_chain_usable():
        fields, err = _parse_registration_fields(body)
        if err or not fields:
            return bad(handler, err or "Invalid registration fields")
        try:
            payload = _gmc.register_local(
                fields["display_name"], fields["password"]
            )
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        json_response(handler, payload)
        return

    from agent.membership import is_members_enabled

    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Members feature is disabled", status=404)
    if not local_registration_requires_approval(config):
        return bad(handler, "Local self-registration is disabled", status=404)
    fields, err = _parse_registration_fields(body)
    if err or not fields:
        return bad(handler, err or "Invalid registration fields")
    from agent.membership import hash_password

    store = _store()
    try:
        pw_hash, pw_salt = hash_password(fields["password"])
        mid = store.register_local_pending(
            display_name=fields["display_name"],
            password_hash=pw_hash,
            password_salt=pw_salt,
        )
    except ValueError as exc:
        return bad(handler, str(exc))
    finally:
        store.close()
    json_response(
        handler,
        {
            "ok": True,
            "member_id": mid,
            "status": "invited",
            "pending_approval": True,
        },
    )
    return True


def _get_pending_registrations(handler, parsed, actor: str) -> None:
    # W-5 C 方案轮 1: pending 列表经 gateway 成员列表过滤
    # (enabled=false && registration_pending)——无 team 包可用。
    # 本地审批开关闸只约束 python 路径（gateway 数据本身权威：未开审批
    # 时不存在 pending 行）。
    from api import gateway_members_client as _gmc

    def _pending_from_members(tk: str) -> dict[str, Any]:
        data = _gmc.list_members(tk)
        rows = [
            {
                "id": m.get("id"),
                "display_name": m.get("display_name"),
                "created_at": m.get("created_at"),
            }
            for m in data.get("members", [])
            if not m.get("enabled") and m.get("registration_pending")
        ]
        return {"registrations": rows}

    if _gateway_manage_member_call(
        handler, _pending_from_members, error_title="Cannot list registrations"
    ):
        return
    from agent.membership import Action, authorize, is_members_enabled

    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Members feature is disabled", status=404)
    if not local_registration_requires_approval(config):
        json_response(handler, {"registrations": []})
        return
    store = _store()
    try:
        row = store.get_member(actor) if actor else None
        role = str(row.get("role") or "member") if row else "member"
        from agent.membership import can_manage_registrations

        if not can_manage_registrations(store, actor, config):
            return bad(handler, "Forbidden", status=403)
        rows = store.list_pending_registrations()
        json_response(
            handler,
            {
                "registrations": [
                    {
                        "id": row["id"],
                        "display_name": row.get("display_name"),
                        "created_at": row.get("created_at"),
                    }
                    for row in rows
                ]
            },
        )
    finally:
        store.close()


def _post_registration_approve(handler, parsed, actor: str, member_id: str) -> None:
    # W-5 C 方案轮 1: 审批经 gateway（pending → active，授权/守卫网关裁定），
    # 响应 {ok, member_id, status:"active"} 与 python 契约同形。
    from api import gateway_members_client as _gmc

    if _gateway_manage_member_call(
        handler, lambda tk: _gmc.approve_registration(tk, member_id),
        error_title="Approval failed",
    ):
        return
    from agent.membership import can_manage_registrations, is_members_enabled

    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Members feature is disabled", status=404)
    if not local_registration_requires_approval(config):
        return bad(handler, "Local registration approval is disabled", status=404)
    store = _store()
    try:
        if not can_manage_registrations(store, actor, config):
            return bad(handler, "Forbidden", status=403)
        target_id = _resolve_member_target(store, member_id)
        if not target_id:
            return bad(handler, "Pending registration not found", status=404)
        if not store.approve_registration(
            target_id, approved_by=actor, source="webui",
        ):
            return bad(handler, "Pending registration not found", status=404)
    except ValueError as exc:
        return bad(handler, str(exc))
    finally:
        store.close()
    json_response(handler, {"ok": True, "member_id": target_id, "status": "active"})
    return


def _post_registration_reject(handler, parsed, actor: str, member_id: str) -> None:
    # W-5 C 方案轮 1: 驳回经 gateway（pending → deleted），契约同形中继。
    from api import gateway_members_client as _gmc

    if _gateway_manage_member_call(
        handler, lambda tk: _gmc.reject_registration(tk, member_id),
        error_title="Rejection failed",
    ):
        return
    from agent.membership import can_manage_registrations, is_members_enabled

    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Members feature is disabled", status=404)
    if not local_registration_requires_approval(config):
        return bad(handler, "Local registration approval is disabled", status=404)
    store = _store()
    try:
        if not can_manage_registrations(store, actor, config):
            return bad(handler, "Forbidden", status=403)
        target_id = _resolve_member_target(store, member_id)
        if not target_id:
            return bad(handler, "Pending registration not found", status=404)
        if not store.reject_registration(
            target_id, rejected_by=actor, source="webui",
        ):
            return bad(handler, "Pending registration not found", status=404)
    except ValueError as exc:
        return bad(handler, str(exc))
    finally:
        store.close()
    json_response(handler, {"ok": True, "member_id": target_id, "status": "deleted"})
    return


def _get_member_audit(handler, parsed, actor: str) -> None:
    # W-5 轮 2: audit 查询经 gateway（GET /api/members/audit，admin 闸）。
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    from urllib.parse import parse_qs as _parse_qs

    if gateway_chain_usable():
        token = _gateway_token_from_request(handler)
        if not token:
            bad(handler, "Member session required", status=401)
            return
        qs = _parse_qs(parsed.query or "", keep_blank_values=True)
        from urllib.parse import urlencode as _urlencode

        clean = {
            k: v
            for k, v in {
                "limit": (qs.get("limit") or ["50"])[0],
                "before_id": (qs.get("before_id") or [None])[0],
                "action": (qs.get("action") or [None])[0],
                "target": (qs.get("target") or [None])[0],
            }.items()
            if v is not None and v != ""
        }
        suffix = ("?" + _urlencode(clean)) if clean else ""
        try:
            payload = _gmc._request(
                "GET", "/api/members/audit" + suffix, token=token
            )[1]
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        entries = (payload or {}).get("audit") or []
        json_response(handler, {"entries": entries})
        return
    from agent.membership import can_view_member_audit, is_members_enabled
    from urllib.parse import parse_qs

    config = _load_config()
    if not is_members_enabled(config):
        return bad(handler, "Members feature is disabled", status=404)
    qs = parse_qs(parsed.query or "", keep_blank_values=True)
    limit = int((qs.get("limit") or ["50"])[0])
    before_id = (qs.get("before_id") or [None])[0]
    before_id_int = int(before_id) if before_id else None
    action = (qs.get("action") or [None])[0]
    target = (qs.get("target") or [None])[0]
    store = _store()
    try:
        if not can_view_member_audit(store, actor, config):
            return bad(handler, "Forbidden", status=403)
        rows = store.list_member_admin_audit(
            target_member_id=target,
            action=action,
            limit=limit,
            before_id=before_id_int,
        )
        entries = []
        for row in rows:
            actor_row = store.get_member(row.get("actor_member_id") or "")
            target_row = (
                store.get_member(row["target_member_id"])
                if row.get("target_member_id")
                else None
            )
            entries.append({
                "id": row.get("id"),
                "timestamp": row.get("timestamp"),
                "action": row.get("action"),
                "source": row.get("source"),
                "actor_member_id": row.get("actor_member_id"),
                "actor_display_name": (
                    (actor_row or {}).get("display_name")
                    or (actor_row or {}).get("login_name")
                ),
                "target_member_id": row.get("target_member_id"),
                "target_display_name": (
                    (target_row or {}).get("display_name")
                    or (target_row or {}).get("login_name")
                ),
                "detail": row.get("detail"),
            })
        json_response(handler, {"entries": entries})
    finally:
        store.close()


def _post_member_login(handler, body: dict[str, Any]) -> bool:
    """W-5 batch 1: password login delegates to the gateway members BFF.

    POST /api/members/login (gateway) verifies credentials, tracks brute-force
    lockout and issues the member token; the WebUI only relays the outcome and
    sets its session cookie (value = gateway token).
    """
    from api.auth import _check_login_rate, _record_login_attempt
    from api.gateway_members_client import (
        GatewayMembersError,
        GatewayMembersUnavailable,
        gateway_members_enabled,
        login_member,
        session_ttl_hours,
    )

    if not gateway_members_enabled():
        return bad(handler, "Members feature is disabled", status=404)
    member_id_raw = str(body.get("member_id") or "").strip()
    password = str(body.get("password") or "")
    if not member_id_raw:
        return bad(handler, "Missing member id")
    if not password:
        return bad(handler, "Missing password")
    # N2/P1-4: proxy-aware IP — raw client_address collapses every member
    # behind an ingress into one 5/60s bucket (whole-office lockout).
    from api.auth import client_ip_for_rate_limit as _rl_ip
    client_ip = _rl_ip(handler)
    if not _check_login_rate(client_ip):
        return bad(handler, "Too many attempts. Try again in a minute.", status=429)
    try:
        result = login_member(member_id_raw, password)
    except GatewayMembersUnavailable:
        logger.warning("gateway members login unavailable", exc_info=True)
        return bad(handler, "Login service unavailable", status=502)
    except GatewayMembersError as exc:
        # 按 gateway 错误码精确映射——不得把网关故障伪装成「密码错误」
        if exc.error == "too_many_attempts" or exc.status == 429:
            json_response(
                handler,
                {
                    "error": "Too many failed attempts. Try again later.",
                    "error_code": "too_many_attempts",
                },
                status=423,
            )
            return True
        if exc.status == 403 or exc.error == "account_disabled":
            # gateway: 403=成员功能关闭(不应出现在 login,防御)；account_disabled=停用/待审批
            # webui 历史语义：停用账号返回 403 pending_approval
            json_response(
                handler,
                {
                    "error": "Account pending admin approval",
                    "error_code": "pending_approval",
                },
                status=403,
            )
            return True
        if exc.error == "forbidden" or exc.status in (404, 501):
            return bad(handler, "Members feature is disabled", status=404)
        if exc.status >= 500:
            logger.warning("gateway members login failed: %s %s", exc.status, exc.error)
            return bad(handler, "Login service unavailable", status=502)
        _record_login_attempt(client_ip)
        # 统一文案：登录名不存在与密码错误不可区分（防枚举，与 gateway 一致）
        return bad(handler, "Invalid member id or password", status=401)
    mid = str((result.get("member") or {}).get("id") or "")
    token = str(result.get("token") or "")
    if not mid or not token:
        return bad(handler, "Login failed", status=502)
    j_with_cookies(
        handler,
        {
            "ok": True,
            "member_id": mid,
            "password_change_required": False,
            "member_has_password": True,
        },
        cookies=_gateway_session_cookie_lines(
            token, mid, ttl_hours=session_ttl_hours(), secure=_request_is_https(handler)
        ),
    )
    return True


def _post_member_password(handler, parsed, actor: str, body: dict[str, Any]) -> None:
    from api.auth import _check_login_rate, _record_login_attempt

    new_password = str(body.get("new_password") or body.get("password") or "")
    new_confirm = str(
        body.get("new_password_confirm") or body.get("password_confirm") or new_password
    )
    current_password = str(body.get("current_password") or "")

    if len(new_password) < _MIN_PASSWORD_LENGTH:
        bad(handler, f"Password must be at least {_MIN_PASSWORD_LENGTH} characters")
        return
    if new_password != new_confirm:
        bad(handler, "Passwords do not match")
        return

    store = _store()
    try:
        row = store.get_member(actor)
        # members 表没有 status 列 —— 用 enabled 字段判断账号是否启用
        # (与登录接口 _post_member_login 的 enabled != 1 检查保持一致)
        if not row or row.get("enabled") != 1:
            bad(handler, "Member account is not active", status=403)
            return
        has_password = store.member_has_password(actor)
        if has_password:
            if not current_password:
                bad(handler, "Current password is required")
                return
            # Authenticated endpoint (P1-4): key the attempt limiter on the
            # member id — correct behind proxies/NAT and cannot be rotated
            # by spoofing X-Forwarded-For (the session already proves who).
            client_ip = f"member:{actor}"
            if not _check_login_rate(client_ip):
                bad(handler, "Too many attempts. Try again in a minute.", status=429)
                return
            if not store.verify_member_password(actor, current_password):
                _record_login_attempt(client_ip)
                # A failed current-password attempt also counts toward the
                # login-failure lockout — surface the lock instead of
                # "Current password is incorrect" so the user stops retrying
                # (each retry extends the lock).
                lock = _member_lock_payload(store, actor)
                if lock:
                    json_response(handler, lock, status=423)
                    return
                bad(handler, "Current password is incorrect", status=401)
                return
        # change_member_password(member_id, new_password) 不接受 current_password
        # （当前密码已在上方 verify_member_password 校验过）
        store.change_member_password(actor, new_password=new_password)
    except ValueError as exc:
        bad(handler, str(exc))
        return
    finally:
        store.close()

    json_response(
        handler,
        {
            "ok": True,
            "member_has_password": True,
            "password_change_required": False,
        },
    )


def _post_invite(handler, parsed, actor: str, body: dict[str, Any]) -> None:
    # W-5 C 方案轮 1: gateway invite CRUD — owner/admin 授权由 gateway 裁定，
    # 响应 {code, expires_in_hours} 与 python 契约同形，原样中继。
    # reserved member_id 的 hex 校验由 gateway 执行（无包模式下本地无
    # agent.membership 可用）；python 路径保留本地校验。
    from api import gateway_members_client as _gmc

    reserved_raw = body.get("member_id")
    reserved = str(reserved_raw).strip() if reserved_raw is not None and str(reserved_raw).strip() else None
    # 评审 P2⑥：ttl 解析失败返回 400 而非裸 500（无包形态不裸崩原则；
    # 网关侧会再做上界校验）。
    ttl_raw = body.get("ttl_hours")
    if ttl_raw is None:
        ttl_hours = 168.0
    else:
        try:
            ttl_hours = float(ttl_raw)
        except (TypeError, ValueError):
            return bad(handler, "ttl_hours must be a number", status=400)
    if _gateway_manage_member_call(
        handler,
        lambda tk: _gmc.create_invite(
            tk, reserved_member_id=reserved, ttl_hours=ttl_hours
        ),
        error_title="Invite creation failed",
    ):
        return
    from agent.membership import can_create_invites

    config = _load_config()
    store = _store()
    try:
        if not can_create_invites(store, actor, config):
            bad(handler, "Owner or admin required", status=403)
            return
        if reserved is not None:
            from agent.membership import validate_hex_member_id

            reserved = validate_hex_member_id(reserved)
        code = store.create_invite(
            actor,
            reserved_member_id=reserved,
            ttl_hours=ttl_hours,
        )
        json_response(
            handler,
            {"code": code, "expires_in_hours": ttl_hours},
        )
    finally:
        store.close()


def _get_identities(handler, parsed, actor: str) -> None:
    # W-5 轮 2: identities 列表经 gateway（provider 值为 rust 原生形态，
    # 补 oauth: 前缀镜像 python format_member_identities 契约）。
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    if gateway_chain_usable():
        token = _gateway_token_from_request(handler)
        if not token:
            bad(handler, "Member session required", status=401)
            return
        try:
            payload = _gmc._request("GET", "/api/members/me/identities", token=token)[1]
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        identities = []
        for i in (payload or {}).get("identities") or []:
            i = dict(i)
            prov = str(i.get("provider") or "")
            if prov and not prov.startswith("oauth:"):
                i["provider"] = f"oauth:{prov}"
            identities.append(i)
        json_response(handler, {"identities": identities})
        return
    from agent.members_oauth import format_member_identities

    store = _store()
    try:
        json_response(handler, {"identities": format_member_identities(store, actor)})
    finally:
        store.close()


def _identity_link(handler, parsed, actor: str, body: dict[str, Any]) -> None:
    # W-5 batch 3: gateway link flow — the gateway BFF builds the IdP authorize
    # URL and its callback binds the identity to the CALLING member. The
    # legacy python RP path below only runs when the gateway chain is unusable
    # and the team package is present.
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    if gateway_chain_usable():
        req = _WebUIRequest(handler, parsed)
        provider_raw = str(
            body.get("provider") or req.query_params.get("provider") or ""
        ).strip()
        return_to_raw = str(
            body.get("return_to") or req.query_params.get("return_to") or "/"
        )
        token = _gateway_token_from_request(handler)
        if not token:
            bad(handler, "Member session required", status=401)
            return
        if not provider_raw:
            bad(handler, "Missing provider", status=400)
            return
        try:
            payload = _gmc.link_authorize(token, provider_raw, return_to_raw)
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        authorize_url = str(payload.get("authorize_url") or "")
        if not authorize_url:
            bad(handler, "Link authorize failed", status=502)
            return
        accept = (handler.headers.get("Accept") or "").lower()
        ct = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if "application/json" in accept and ct != "application/x-www-form-urlencoded":
            json_response(handler, payload)
        else:
            redirect(handler, authorize_url)
        return
    # legacy python RP 已删除（W-5 batch 3）：SSO/身份链接仅经 gateway 模式；
    # 网关链不可用且无 team 包时到达此处 → 明确 503。
    bad(handler, "Members feature requires gateway members surface", status=503)
    return True



def _delete_identity(handler, parsed, actor: str, provider_id: str, external_id: str) -> None:
    # W-5 轮 2: 解绑经 gateway（DELETE /api/members/me/identities?provider=…，
    # 末身份守卫已网关化→409）。provider_id 的 oauth: 前缀剥除镜像 rust 语义。
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    if gateway_chain_usable():
        provider = str(provider_id or "")
        if provider.startswith("oauth:"):
            provider = provider[len("oauth:"):]
        token = _gateway_token_from_request(handler)
        if not token:
            bad(handler, "Member session required", status=401)
            return
        try:
            _gmc._request(
                "DELETE",
                "/api/members/me/identities",
                token=token,
                query={"provider": provider},
            )
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        json_response(handler, {"ok": True})
        return
    config = _load_config()
    platform = _oauth_platform(provider_id)
    store = _store()
    try:
        # Guard: prevent unlinking the last identity if member has no password
        identities = store.list_identities(actor)
        has_password = store.member_has_password(actor)
        if len(identities) <= 1 and not has_password:
            bad(handler, "Cannot unlink your only identity without a password set", status=403)
            return
        if not store.unbind_identity(platform, external_id, member_id=actor):
            bad(handler, "Identity not found", status=404)
            return
        json_response(handler, {"ok": True})
    except Exception as exc:
        logger.exception("Identity unlink failed")
        bad(handler, str(exc))
    finally:
        store.close()


# ── API-token plaintext sidecar ─────────────────────────────────────────────
# MembershipStore keeps only the SHA-256 hash of an API token, so a bearer is
# normally unshowable once creation returns. The WebUI keeps a sidecar map
# (token_id → raw bearer) under the state dir so the owner can view and copy
# the token again from the tokens list. Entries are removed on revoke.


def _api_token_plain_path():
    from pathlib import Path

    from api.intellect_home import get_state_dir

    return Path(get_state_dir()) / "api_tokens.json"


def _load_api_token_plain() -> dict:
    try:
        return json.loads(_api_token_plain_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception:
        logger.exception("Failed reading API token sidecar")
        return {}


def _save_api_token_plain(mapping: dict) -> None:
    path = _api_token_plain_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _remember_api_token_plain(token_id: str, bearer: str) -> None:
    mapping = _load_api_token_plain()
    mapping[token_id] = bearer
    _save_api_token_plain(mapping)


def _forget_api_token_plain(token_id: str) -> None:
    mapping = _load_api_token_plain()
    if mapping.pop(token_id, None) is not None:
        _save_api_token_plain(mapping)


def _api_token_preview(raw: str) -> str:
    """Head/tail view like ``imt_1a2b3c4d…wxyz`` so owners can recognise a token."""
    if len(raw) <= 14:
        return raw
    return raw[:12] + "…" + raw[-4:]


def _get_tokens(handler, parsed, actor: str) -> None:
    from api import gateway_members_client as _gmc

    if _gateway_manage_member_call(
        handler, lambda tk: _gmc.list_member_tokens(tk, actor),
        error_title="Cannot list tokens",
    ):
        return
    store = _store()
    try:
        tokens = store.list_api_tokens(actor)
        plain = _load_api_token_plain()
        json_response(
            handler,
            {
                "tokens": [
                    {
                        "id": t["id"],
                        "label": t.get("name") or t.get("label"),
                        "created_at": t.get("created_at"),
                        "expires_at": t.get("expires_at"),
                        "last_used_at": t.get("last_used_at"),
                        "token_preview": (
                            _api_token_preview(plain[t["id"]])
                            if plain.get(t["id"])
                            else None
                        ),
                        "token": plain.get(t["id"]),
                        "status": "active",
                    }
                    for t in tokens
                ]
            },
        )
    finally:
        store.close()


def _post_token(handler, parsed, actor: str, body: dict[str, Any]) -> None:
    # W-5 C 方案轮 1: 建令牌经 gateway（POST /api/members/{actor}/token）。
    # 响应映射 {token, token_id} → {token_id, bearer}（webui 前端契约）。
    # 评审 P1③：不写 sidecar——_get_tokens 的 gateway 分支原样中继网关列表
    # （不合并 sidecar），写入的明文 bearer 永不可读，纯增落盘攻击面；
    # 网关语义本就是「响应里出示一次」。python 兜底路径保留 sidecar（有消费）。
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import (
        GatewayMembersError,
        GatewayMembersUnavailable,
        gateway_chain_usable,
    )

    if gateway_chain_usable():
        gw_token = _gateway_token_from_request(handler)
        if not gw_token:
            bad(handler, "Member session required", status=401)
            return
        try:
            payload = _gmc.create_member_token(
                gw_token, actor, body.get("label") or None
            )
        except GatewayMembersUnavailable:
            if not agent_membership_available():
                bad(handler, "Members feature requires gateway members surface", status=503)
                return
            payload = None  # 网关瞬断：包可用 → python 路径兜底
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        if payload is not None:
            token_id = str(payload.get("token_id") or "")
            bearer = str(payload.get("token") or "")
            json_response(handler, {"token_id": token_id, "bearer": bearer})
            return
    from agent.membership import Action, Resource, authorize

    store = _store()
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.API_TOKEN_MANAGE,
            resource=Resource.for_scope("member", actor),
        ):
            bad(handler, "Not authorized", status=403)
            return
        token_id, raw = store.create_api_token(actor, label=body.get("label") or None)
        _remember_api_token_plain(token_id, raw)
        json_response(handler, {"token_id": token_id, "bearer": raw})
    finally:
        store.close()


def _delete_token(handler, parsed, actor: str, token_id: str) -> None:
    # W-5 C 方案轮 1: 吊销经 gateway（DELETE /api/members/{actor}/tokens/{id}，
    # self-or-admin 网关裁定）；成功后清理本地 sidecar。
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import (
        GatewayMembersError,
        GatewayMembersUnavailable,
        gateway_chain_usable,
    )

    if gateway_chain_usable():
        gw_token = _gateway_token_from_request(handler)
        if not gw_token:
            bad(handler, "Member session required", status=401)
            return
        try:
            payload = _gmc.revoke_member_token(gw_token, actor, token_id)
        except GatewayMembersUnavailable:
            if not agent_membership_available():
                bad(handler, "Members feature requires gateway members surface", status=503)
                return
            payload = None  # 网关瞬断：包可用 → python 路径兜底
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        if payload is not None:
            _forget_api_token_plain(token_id)
            json_response(handler, payload or {"ok": True})
            return
    from agent.membership import Action, Resource, authorize

    store = _store()
    try:
        row = store.get_api_token(token_id)
        if not row:
            bad(handler, "Token not found", status=404)
            return
        owner = row.get("member_id")
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.API_TOKEN_MANAGE,
            resource=Resource.for_scope("member", owner or actor),
        ):
            bad(handler, "Not authorized", status=403)
            return
        if not store.revoke_api_token(token_id):
            bad(handler, "Token already revoked", status=400)
            return
        _forget_api_token_plain(token_id)
        json_response(handler, {"ok": True})
    finally:
        store.close()


def _get_me_teams(handler, parsed, actor: str) -> None:
    # W-5 轮 2: 成员团队列表经 gateway（GET /api/members/me/teams）；
    # active_team_id/requires_team_selection 由本侧按 config 兜底合成。
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    if gateway_chain_usable():
        token = _gateway_token_from_request(handler)
        if not token:
            bad(handler, "Member session required", status=401)
            return
        try:
            payload = _gmc._request("GET", "/api/members/me/teams", token=token)[1]
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        teams = (payload or {}).get("teams") or []
        # resolve_team_id 内部依赖 intellect_cli.members_http（宿主能力）——
        # 无包形态降级为「唯一 active 团队自动选中」。
        try:
            active_team_id = resolve_team_id(handler, parsed, member_id=actor)
        except Exception:
            active_team_id = None
        if not active_team_id:
            active = [t for t in teams if t.get("status") == "active"]
            if len(active) == 1:
                active_team_id = str(active[0]["id"])
        json_response(
            handler,
            {
                "teams": teams,
                "active_team_id": active_team_id,
                "requires_team_selection": False,
            },
        )
        return
    try:
        from agent.members_team import member_requires_team_selection
    except ImportError:
        member_requires_team_selection = None  # type: ignore[assignment]
    from agent.membership import is_teams_enabled

    config = _load_config()
    if not is_teams_enabled(config):
        bad(handler, "Teams feature is disabled", status=404)
        return
    store = _store()
    try:
        rows = store.list_member_team_memberships(actor)
        teams = [_membership_team_public(r, actor=actor, store=store) for r in rows]
        active_team_id = resolve_team_id(handler, parsed, member_id=actor)
        requires = (
            member_requires_team_selection(actor, config, store=store)
            if member_requires_team_selection is not None
            else False
        )
        if requires and not active_team_id:
            active_team_id = None
        elif not active_team_id:
            active = [t for t in teams if t.get("status") == "active"]
            if len(active) == 1:
                active_team_id = str(active[0]["id"])
        json_response(
            handler,
            {
                "teams": teams,
                "active_team_id": active_team_id,
                "requires_team_selection": requires,
            },
        )
    finally:
        store.close()


def _post_active_team(handler, parsed, actor: str, body: dict[str, Any]) -> None:
    from agent.membership import is_teams_enabled, validate_team_id

    config = _load_config()
    if not is_teams_enabled(config):
        bad(handler, "Teams feature is disabled", status=404)
        return
    tid = validate_team_id(str(body.get("team_id") or ""))
    store = _store()
    try:
        m = store.get_membership(tid, actor)
        if not m or m.get("status") != "active":
            bad(handler, f"You are not an active member of team {tid!r}", status=403)
            return
    finally:
        store.close()
    from intellect_cli.members_http import team_cookie_name

    cookies = _legacy_root_cookie_clear_lines(team_cookie_name())
    cookies.append(_team_cookie_line(tid))
    j_with_cookies(handler, {"ok": True, "team_id": tid}, cookies=cookies)
    from api.session_events import publish_session_list_changed
    publish_session_list_changed("active_team_changed")


def _get_teams_list(handler, parsed, actor: str) -> None:
    from agent.membership import Action, authorize, is_teams_enabled

    # ── T3: remote mode — proxy to Gateway ──────────────────────────────
    from api.config import is_remote_mode_safe
    if is_remote_mode_safe():
        from api.config import get_remote_client
        rc = get_remote_client()
        if rc is not None:
            try:
                teams = rc.get_teams()
                json_response(handler, {"teams": teams})
                return
            except Exception:
                # Gateway unreachable or returned an error (401/403 without
                # member token, 500, etc.) — fall through to local store
                # so single-user mode still works without a member token.
                logger.debug("Gateway get_teams failed, falling back to local store", exc_info=True)
        # Remote client not configured or Gateway failed — fall through

    config = _load_config()
    if not is_teams_enabled(config):
        bad(handler, "Teams feature is disabled", status=404)
        return
    scope = parse_qs(parsed.query or "").get("scope", [""])[0].strip().lower()
    store = _store()
    try:
        if scope == "all":
            if not _check_member_auth(store, actor, Action.MEMBER_INVITE):
                bad(handler, "Owner or admin required", status=403)
                return
            teams = store.list_teams_brief()
        elif scope in {"", "mine"}:
            teams = store.list_teams_brief(actor)
        else:
            bad(handler, f"Unknown scope {scope!r}")
            return
        json_response(handler, {"teams": teams})
    finally:
        store.close()


def _get_team_detail(handler, parsed, actor: str, team_id: str) -> None:
    # W-5 轮 2: 团队详情经 gateway（GET /api/teams/{ref}，api_server 既有面）。
    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError, gateway_chain_usable

    if gateway_chain_usable():
        token = _gateway_token_from_request(handler)
        if not token:
            bad(handler, "Member session required", status=401)
            return
        try:
            payload = _gmc._request("GET", f"/api/teams/{team_id}", token=token)[1]
        except GatewayMembersError as exc:
            json_response(
                handler,
                {"error": exc.message or exc.error, "error_code": exc.error},
                status=exc.status,
            )
            return
        json_response(handler, payload)
        return
    from agent.membership import Action, Resource, authorize, is_teams_enabled, validate_team_id
    from agent.members_teams_webui import team_row_for_api

    config = _load_config()
    if not is_teams_enabled(config):
        bad(handler, "Teams feature is disabled", status=404)
        return
    tid = validate_team_id(team_id)
    store = _store()
    try:
        team = store.get_team_by_ref(tid)
        if not team:
            bad(handler, "Team not found", status=404)
            return
        is_admin = authorize(
            store=store,
            actor_member_id=actor,
            action=Action.TEAM_APPROVE_JOIN,
            resource=Resource.for_scope("team", tid),
        )
        m = store.get_membership(tid, actor)
        if not is_admin and (not m or m.get("status") != "active"):
            bad(handler, "Not a member of this team", status=403)
            return
        memberships = store.list_team_memberships(tid)
        pending = [x for x in memberships if x.get("status") == "pending"]
        if not is_admin:
            memberships = [x for x in memberships if x.get("member_id") == actor]
            pending = []
        json_response(
            handler,
            {
                "team": team_row_for_api(team),
                "memberships": memberships,
                "pending": pending,
                "can_approve": is_admin,
            },
        )
    finally:
        store.close()


def _post_team_create(handler, parsed, actor: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, is_teams_enabled, validate_team_id

    config = _load_config()
    if not is_teams_enabled(config):
        bad(handler, "Teams feature is disabled", status=404)
        return
    tid = validate_team_id(str(body.get("team_id") or ""))
    name = (body.get("display_name") or "").strip() or tid
    store = _store()
    try:
        if not _check_member_auth(store, actor, Action.TEAM_CREATE):
            bad(handler, "Owner or admin required", status=403)
            return
        if store.get_team_by_ref(tid):
            bad(handler, f"Team {tid!r} already exists")
            return
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        team = store.create_team_for_webui(
            tid, name, actor, actor_role=actor_role,
        )
        if not team:
            bad(handler, "Could not create team", status=500)
            return
        json_response(handler, {"ok": True, "team": team})
    finally:
        store.close()


def _post_team_join(handler, parsed, actor: str, team_id: str) -> None:
    from agent.membership import validate_team_id

    tid = validate_team_id(team_id)
    store = _store()
    try:
        store.request_team_join(tid, actor)
        json_response(handler, {"ok": True, "status": "pending"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_team_approve(handler, parsed, actor: str, team_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, validate_team_id

    tid = validate_team_id(team_id)
    store = _store()
    target = _resolve_member_target(store, str(body.get("member_id") or ""))
    if not target:
        bad(handler, "member_id required", status=400)
        return
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.TEAM_APPROVE_JOIN,
            resource=Resource.for_scope("team", tid),
        ):
            bad(handler, "Team admin required", status=403)
            return
        store.approve_team_join(tid, target, approved_by=actor)
        json_response(handler, {"ok": True, "member_id": target, "status": "active"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_team_reject(handler, parsed, actor: str, team_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, validate_team_id

    tid = validate_team_id(team_id)
    store = _store()
    target = _resolve_member_target(store, str(body.get("member_id") or ""))
    if not target:
        bad(handler, "member_id required", status=400)
        return
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.TEAM_APPROVE_JOIN,
            resource=Resource.for_scope("team", tid),
        ):
            bad(handler, "Team admin required", status=403)
            return
        store.reject_team_join(tid, target, rejected_by=actor)
        json_response(handler, {"ok": True, "member_id": target, "status": "rejected"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_team_leave(handler, parsed, actor: str, team_id: str) -> None:
    from agent.membership import validate_team_id

    tid = validate_team_id(team_id)
    store = _store()
    try:
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        store.leave_team(tid, actor, actor_role=actor_role, actor_member_id=actor)
        json_response(handler, {"ok": True, "team_id": tid})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_team_archive(handler, parsed, actor: str, team_id: str) -> None:
    from agent.membership import Action, is_teams_enabled, validate_team_id

    config = _load_config()
    if not is_teams_enabled(config):
        bad(handler, "Teams feature is disabled", status=404)
        return
    tid = validate_team_id(team_id)
    store = _store()
    try:
        if not _check_member_auth(store, actor, Action.TEAM_ARCHIVE):
            bad(handler, "Owner required", status=403)
            return
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        store.archive_team_by_ref(tid, actor_role=actor_role)
        json_response(handler, {"ok": True, "team_id": tid})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_team_admin(handler, parsed, actor: str, team_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, validate_team_id

    tid = validate_team_id(team_id)
    store = _store()
    target = _resolve_member_target(store, str(body.get("member_id") or ""))
    if not target:
        bad(handler, "member_id required", status=400)
        return
    op = str(body.get("action") or "add").strip().lower()
    promote = op in {"add", "promote"}
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.TEAM_MEMBER_ADD,
            resource=Resource.for_scope("team", tid),
        ):
            bad(handler, "Team admin required", status=403)
            return
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        store.set_team_admin(
            tid, target, promote=promote, actor_role=actor_role, actor_member_id=actor,
        )
        json_response(handler, {"ok": True, "member_id": target, "role": "admin" if promote else "member"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_team_remove(handler, parsed, actor: str, team_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, validate_team_id

    tid = validate_team_id(team_id)
    store = _store()
    target = _resolve_member_target(store, str(body.get("member_id") or ""))
    if not target:
        bad(handler, "member_id required", status=400)
        return
    if target == actor:
        bad(handler, "Cannot remove yourself; use leave", status=400)
        return
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.TEAM_MEMBER_REMOVE,
            resource=Resource.for_scope("team", tid),
        ):
            bad(handler, "Team admin required", status=403)
            return
        internal = store.resolve_team_internal_id(tid)
        if not internal:
            bad(handler, f"Team {tid!r} not found", status=404)
            return
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        store.remove_team_member(
            internal, target, actor_role=actor_role, actor_member_id=actor,
        )
        json_response(handler, {"ok": True, "member_id": target, "team_id": tid})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _get_team_soul(handler, parsed, actor: str, team_id: str) -> None:
    from agent.membership import is_teams_enabled, validate_team_id
    from intellect_constants import get_intellect_home

    config = _load_config()
    if not is_teams_enabled(config):
        bad(handler, "Teams feature is disabled", status=404)
        return
    tid = validate_team_id(team_id)
    store = _store()
    try:
        m = store.get_membership(tid, actor)
        if not m or m.get("status") != "active":
            bad(handler, "Not a member of this team", status=403)
            return
        path = get_intellect_home() / "teams" / tid / "SOUL.md"
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        json_response(handler, {"team_id": tid, "path": str(path), "content": text})
    finally:
        store.close()


def _post_team_soul_refresh(handler, parsed, actor: str, team_id: str) -> None:
    from agent.membership import Action, Resource, authorize, is_teams_enabled, validate_team_id
    from agent.team_soul import synthesize_team_soul

    config = _load_config()
    if not is_teams_enabled(config):
        bad(handler, "Teams feature is disabled", status=404)
        return
    tid = validate_team_id(team_id)
    store = _store()
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.TEAM_MANAGE,
            resource=Resource.for_scope("team", tid),
        ) and not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.TEAM_APPROVE_JOIN,
            resource=Resource.for_scope("team", tid),
        ):
            bad(handler, "Team admin required", status=403)
            return
        ok, msg = synthesize_team_soul(tid, config=config)
        if not ok:
            bad(handler, msg or "SOUL refresh failed", status=500)
            return
        json_response(handler, {"ok": True, "team_id": tid, "message": msg})
    finally:
        store.close()


def _get_me_projects(handler, parsed, actor: str) -> None:
    from agent.membership import is_projects_enabled

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    store = _store()
    try:
        rows = store.list_member_project_memberships(actor)
        projects = [_membership_project_public(r, actor=actor, store=store) for r in rows]
        active_project_id = resolve_project_id(handler, parsed, member_id=actor)
        active_rows = [
            p for p in projects if p.get("status") == "active" and p.get("project_status") != "archived"
        ]
        requires = len(active_rows) > 1 and not active_project_id
        if requires:
            active_project_id = None
        elif not active_project_id and len(active_rows) == 1:
            active_project_id = str(active_rows[0]["id"])
        json_response(
            handler,
            {
                "projects": projects,
                "active_project_id": active_project_id,
                "requires_project_selection": requires,
            },
        )
    finally:
        store.close()


def _post_active_project(handler, parsed, actor: str, body: dict[str, Any]) -> None:
    from agent.membership import is_projects_enabled, validate_project_id

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    pid = validate_project_id(str(body.get("project_id") or ""))
    store = _store()
    try:
        m = store.get_project_membership(pid, actor)
        if not m or m.get("status") != "active":
            bad(handler, f"You are not an active member of project {pid!r}", status=403)
            return
    finally:
        store.close()
    from intellect_cli.members_http import project_cookie_name

    cookies = _legacy_root_cookie_clear_lines(project_cookie_name())
    cookies.append(_project_cookie_line(pid))
    j_with_cookies(handler, {"ok": True, "project_id": pid}, cookies=cookies)
    from api.session_events import publish_session_list_changed
    publish_session_list_changed("active_project_changed")


def _get_projects_list(handler, parsed, actor: str) -> None:
    from agent.membership import Action, is_projects_enabled

    # ── T3: remote mode — proxy to Gateway ──────────────────────────────
    from api.config import is_remote_mode_safe
    if is_remote_mode_safe():
        from api.config import get_remote_client
        rc = get_remote_client()
        if rc is not None:
            try:
                # Extract optional team_id filter from query params
                qs = parse_qs(parsed.query or "")
                team_id = qs.get("team_id", [None])[0]
                projects = rc.get_projects(team_id=team_id)
                json_response(handler, {"projects": projects})
                return
            except Exception:
                # Gateway unreachable or auth error — fall through to local store
                logger.debug("Gateway get_projects failed, falling back to local store", exc_info=True)
        # Remote client not configured or Gateway failed — fall through

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    scope = parse_qs(parsed.query or "").get("scope", [""])[0].strip().lower()
    store = _store()
    try:
        if scope == "all":
            if not _check_member_auth(store, actor, Action.PROJECT_MANAGE):
                bad(handler, "Owner or admin required", status=403)
                return
            projects = store.list_projects_brief()
        elif scope in {"", "mine"}:
            projects = store.list_projects_brief(actor)
        else:
            bad(handler, f"Unknown scope {scope!r}")
            return
        json_response(handler, {"projects": projects})
    finally:
        store.close()


def _get_project_detail(handler, parsed, actor: str, project_id: str) -> None:
    from agent.membership import Action, Resource, authorize, is_projects_enabled, validate_project_id
    from agent.members_projects_webui import project_row_for_api

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    pid = validate_project_id(project_id)
    store = _store()
    try:
        project = store.get_project_by_ref(pid)
        if not project:
            bad(handler, "Project not found", status=404)
            return
        is_admin = authorize(
            store=store,
            actor_member_id=actor,
            action=Action.PROJECT_APPROVE_JOIN,
            resource=Resource.for_scope("project", pid),
        )
        m = store.get_project_membership(pid, actor)
        if not is_admin and (not m or m.get("status") != "active"):
            bad(handler, "Not a member of this project", status=403)
            return
        memberships = store.list_project_memberships(pid)
        pending = [x for x in memberships if x.get("status") == "pending"]
        if not is_admin:
            memberships = [x for x in memberships if x.get("member_id") == actor]
            pending = []
        linked_teams = []
        if is_admin or (m and m.get("status") == "active"):
            try:
                for row in store.get_project_teams(project["id"]):
                    linked_teams.append({
                        "id": row.get("slug") or row.get("id") or "",
                        "display_name": row.get("display_name") or "",
                        "role": row.get("role") or "member",
                    })
            except Exception:
                pass
        json_response(
            handler,
            {
                "project": project_row_for_api(project),
                "memberships": memberships,
                "pending": pending,
                "linked_teams": linked_teams,
                "can_approve": is_admin,
            },
        )
    finally:
        store.close()


def _post_project_create(handler, parsed, actor: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, is_projects_enabled, validate_project_id

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    pid = validate_project_id(str(body.get("project_id") or body.get("slug") or ""))
    name = (body.get("display_name") or "").strip() or pid
    store = _store()
    try:
        if not _check_member_auth(store, actor, Action.PROJECT_CREATE):
            bad(handler, "Owner or admin required", status=403)
            return
        if store.get_project_by_ref(pid):
            bad(handler, f"Project {pid!r} already exists")
            return
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        team_id = str(body.get("team_id") or "").strip() or None
        repo_url = str(body.get("repo_url") or "").strip() or None
        project = store.create_project_for_webui(
            pid, name, actor, actor_role=actor_role, team_id=team_id, repo_url=repo_url,
        )
        if not project:
            bad(handler, "Could not create project", status=500)
            return
        json_response(handler, {"ok": True, "project": project})
    finally:
        store.close()


def _post_project_join(handler, parsed, actor: str, project_id: str) -> None:
    from agent.membership import validate_project_id

    pid = validate_project_id(project_id)
    store = _store()
    try:
        store.request_project_join(pid, actor)
        json_response(handler, {"ok": True, "status": "pending"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_project_approve(handler, parsed, actor: str, project_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, validate_project_id

    pid = validate_project_id(project_id)
    store = _store()
    target = _resolve_member_target(store, str(body.get("member_id") or ""))
    if not target:
        bad(handler, "member_id required", status=400)
        return
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.PROJECT_APPROVE_JOIN,
            resource=Resource.for_scope("project", pid),
        ):
            bad(handler, "Project admin required", status=403)
            return
        store.approve_project_join(pid, target, approved_by=actor)
        json_response(handler, {"ok": True, "member_id": target, "status": "active"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_project_reject(handler, parsed, actor: str, project_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, validate_project_id

    pid = validate_project_id(project_id)
    store = _store()
    target = _resolve_member_target(store, str(body.get("member_id") or ""))
    if not target:
        bad(handler, "member_id required", status=400)
        return
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.PROJECT_APPROVE_JOIN,
            resource=Resource.for_scope("project", pid),
        ):
            bad(handler, "Project admin required", status=403)
            return
        store.reject_project_join(pid, target, rejected_by=actor)
        json_response(handler, {"ok": True, "member_id": target, "status": "rejected"})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_project_leave(handler, parsed, actor: str, project_id: str) -> None:
    from agent.membership import validate_project_id

    pid = validate_project_id(project_id)
    store = _store()
    try:
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        store.leave_project(pid, actor, actor_role=actor_role, actor_member_id=actor)
        json_response(handler, {"ok": True, "project_id": pid})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_project_archive(handler, parsed, actor: str, project_id: str) -> None:
    from agent.membership import Action, is_projects_enabled, validate_project_id

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    pid = validate_project_id(project_id)
    store = _store()
    try:
        if not _check_member_auth(store, actor, Action.PROJECT_ARCHIVE):
            bad(handler, "Owner required", status=403)
            return
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        store.archive_project_by_ref(pid, actor_role=actor_role)
        json_response(handler, {"ok": True, "project_id": pid})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_project_admin(handler, parsed, actor: str, project_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, validate_project_id

    pid = validate_project_id(project_id)
    store = _store()
    target = _resolve_member_target(store, str(body.get("member_id") or ""))
    if not target:
        bad(handler, "member_id required", status=400)
        return
    op = str(body.get("action") or "add").strip().lower()
    promote = op in {"add", "promote"}
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.PROJECT_MANAGE,
            resource=Resource.for_scope("project", pid),
        ) and not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.PROJECT_APPROVE_JOIN,
            resource=Resource.for_scope("project", pid),
        ):
            bad(handler, "Project admin required", status=403)
            return
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        store.set_project_admin(
            pid, target, promote=promote, actor_role=actor_role, actor_member_id=actor,
        )
        role = "project_admin" if promote else "member"
        json_response(handler, {"ok": True, "member_id": target, "role": role})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _post_project_remove(handler, parsed, actor: str, project_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, validate_project_id

    pid = validate_project_id(project_id)
    store = _store()
    target = _resolve_member_target(store, str(body.get("member_id") or ""))
    if not target:
        bad(handler, "member_id required", status=400)
        return
    if target == actor:
        bad(handler, "Cannot remove yourself; use leave", status=400)
        return
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.PROJECT_MANAGE,
            resource=Resource.for_scope("project", pid),
        ):
            bad(handler, "Project admin required", status=403)
            return
        internal = store.resolve_project_internal_id(pid)
        if not internal:
            bad(handler, f"Project {pid!r} not found", status=404)
            return
        actor_row = store.get_member(actor)
        actor_role = str(actor_row.get("role") or "member") if actor_row else "member"
        store.remove_project_member(
            internal, target, actor_role=actor_role, actor_member_id=actor,
        )
        json_response(handler, {"ok": True, "member_id": target, "project_id": pid})
    except ValueError as exc:
        bad(handler, str(exc))
    finally:
        store.close()


def _get_project_soul(handler, parsed, actor: str, project_id: str) -> None:
    from agent.membership import is_projects_enabled, validate_project_id
    from agent.project_env import read_project_soul
    from agent.projects import get_project_dir

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    pid = validate_project_id(project_id)
    store = _store()
    try:
        m = store.get_project_membership(pid, actor)
        if not m or m.get("status") != "active":
            bad(handler, "Not a member of this project", status=403)
            return
        path = get_project_dir(pid, config) / "SOUL.md"
        text = read_project_soul(pid, config) or ""
        json_response(handler, {"project_id": pid, "path": str(path), "content": text})
    finally:
        store.close()


def _post_project_soul(handler, parsed, actor: str, project_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, is_projects_enabled, validate_project_id
    from agent.project_env import write_project_soul

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    pid = validate_project_id(project_id)
    content = str(body.get("content") or "")
    store = _store()
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.PROJECT_MANAGE,
            resource=Resource.for_scope("project", pid),
        ):
            bad(handler, "Project admin required", status=403)
            return
        write_project_soul(pid, content, config=config)
        json_response(handler, {"ok": True, "project_id": pid})
    finally:
        store.close()


def _post_project_link_team(handler, parsed, actor: str, project_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, is_projects_enabled, validate_project_id, validate_team_id

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    pid = validate_project_id(project_id)
    team_slug = validate_team_id(str(body.get("team_id") or ""))
    store = _store()
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.PROJECT_MANAGE,
            resource=Resource.for_scope("project", pid),
        ):
            bad(handler, "Project admin required", status=403)
            return
        project = store.get_project_by_ref(pid)
        team = store.get_team_by_ref(team_slug)
        if not project or not team:
            bad(handler, "Project or team not found", status=404)
            return
        store.link_project_team(project["id"], team["id"])
        json_response(handler, {"ok": True, "project_id": pid, "team_id": team_slug})
    finally:
        store.close()


def _post_project_unlink_team(handler, parsed, actor: str, project_id: str, body: dict[str, Any]) -> None:
    from agent.membership import Action, Resource, authorize, is_projects_enabled, validate_project_id, validate_team_id

    config = _load_config()
    if not is_projects_enabled(config):
        bad(handler, "Projects feature is disabled", status=404)
        return
    pid = validate_project_id(project_id)
    team_slug = validate_team_id(str(body.get("team_id") or ""))
    store = _store()
    try:
        if not authorize(
            store=store,
            actor_member_id=actor,
            action=Action.PROJECT_MANAGE,
            resource=Resource.for_scope("project", pid),
        ):
            bad(handler, "Project admin required", status=403)
            return
        project = store.get_project_by_ref(pid)
        team = store.get_team_by_ref(team_slug)
        if not project or not team:
            bad(handler, "Project or team not found", status=404)
            return
        store.unlink_project_team(project["id"], team["id"])
        json_response(handler, {"ok": True, "project_id": pid, "team_id": team_slug})
    finally:
        store.close()
