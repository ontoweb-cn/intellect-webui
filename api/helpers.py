"""
Intellect Web UI -- HTTP helper functions.
"""
import json as _json
import logging
import os
import re as _re
import ssl
from pathlib import Path
from urllib.parse import urlsplit
from api.config import IMAGE_EXTS, MD_EXTS, cookie_path

# Treat stalled/closed HTTP clients as normal disconnects.  Long-lived SSE
# connections often end this way when a browser tab sleeps, a phone switches
# networks, or Tailscale leaves the socket half-closed.  ssl.SSLError specifically
# catches SSL-level disconnects without swallowing unrelated OSError subtypes.
_CLIENT_DISCONNECT_ERRORS = (
    BrokenPipeError,
    ConnectionResetError,
    ConnectionAbortedError,
    TimeoutError,
    ssl.SSLError,
)


def require(body: dict, *fields) -> None:
    """Phase D: Validate required fields. Raises ValueError with clean message."""
    missing = [f for f in fields if not body.get(f) and body.get(f) != 0]
    if missing:
        raise ValueError(f"Missing required field(s): {', '.join(missing)}")


def is_http_url(url: str) -> bool:
    """Return True when *url* is an absolute http(s) URL with a hostname.

    Outbound ``urlopen`` targets (gateway URLs, OIDC endpoints) are config- or
    discovery-provided; rejecting non-http(s) schemes keeps ``file:``/custom
    handlers out of the request path.
    """
    try:
        parsed = urlsplit(str(url or ""))
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def bad(handler, msg, status: int=400, *, code: str | None = None):
    """Return a clean JSON error response.

    Error text is a *terminal* payload — clients never write it back — so it is
    safe to credential-redact here (remediation P1-1b).  Read-modify-write
    payloads must NOT be redacted; see the red line in :func:`j`.

    When *code* is provided, emit the unified envelope
    ``{"error":{"code","message"}}``; otherwise keep the legacy flat shape.
    """
    message = _redact_text(str(msg))
    if code:
        return j(handler, {'error': {'code': code, 'message': message}}, status=status)
    return j(handler, {'error': message}, status=status)


def _sanitize_error(e: Exception) -> str:
    """Strip filesystem paths and credentials from exception text.

    Exception messages routinely embed URLs/headers (P1-1b); path-stripping
    alone missed those, so the credential pass runs too.  Safe for terminal
    error payloads — never applied to read-modify-write bodies.
    """
    import re
    msg = str(e)
    # Remove absolute paths (Unix and Windows)
    msg = re.sub(r'(?:(?:/[a-zA-Z0-9_.-]+)+|(?:[A-Z]:\\[^\s]+))', '<path>', msg)
    return _redact_text(msg)


def safe_resolve(root: Path, requested: str) -> Path:
    """Resolve a relative path inside root, raising ValueError on traversal."""
    resolved = (root / requested).resolve()
    resolved.relative_to(root.resolve())  # raises ValueError if outside root
    return resolved


def _security_headers(handler):
    """Add security headers to every response."""
    from api.csp import build_app_csp

    handler.send_header('X-Content-Type-Options', 'nosniff')
    handler.send_header('X-Frame-Options', 'DENY')
    handler.send_header('Referrer-Policy', 'same-origin')
    handler.send_header('Content-Security-Policy', build_app_csp())
    handler.send_header(
        'Permissions-Policy',
        'camera=(), microphone=(self), geolocation=(), clipboard-write=(self)'
    )


def _accepts_gzip(handler) -> bool:
    """Check if the client accepts gzip encoding."""
    headers = getattr(handler, 'headers', None)
    if not headers:
        return False
    ae = headers.get('Accept-Encoding', '')
    return 'gzip' in ae


def _safe_write(handler, body: bytes) -> None:
    """Write response body, ignoring expected client disconnect errors.

    Logs disconnects at debug level so they are observable without
    polluting stdout/stderr during normal operation (SSE reconnects,
    tab closes, mobile network switches, etc.).
    """
    try:
        handler.end_headers()
        handler.wfile.write(body)
    except _CLIENT_DISCONNECT_ERRORS as exc:
        import logging
        logging.getLogger("intellect.webui").debug(
            "Client disconnected mid-response (%s): %s",
            type(exc).__name__,
            getattr(handler, "path", "?"),
        )


def j(handler, payload, status: int=200, extra_headers: dict=None) -> None:
    """Send a JSON response.

    *extra_headers*: optional dict of additional headers to include
    (e.g., {'Set-Cookie': '...'}).  Headers are sent before end_headers().

    SECURITY RED LINE (remediation review P1-1c): do **not** add blanket
    credential redaction to this function.  Many payloads are read-modify-write
    round trips — ``GET /api/file`` → ``/api/file/save``, settings GET→POST,
    ``tenant_config`` edits — and redacting them would corrupt workspace files
    and tenant config on the next write-back (data loss, not protection).
    Terminal surfaces (``bad()``/``_sanitize_error``, log records) redact at
    their own exit; display-only fields redact at their field level.
    """
    body = _json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')
    handler.send_response(status)
    handler.send_header('Content-Type', 'application/json; charset=utf-8')

    # Gzip-compress responses over 1KB when the client accepts it.
    # Typical JSON API responses compress 70-80%, giving a big speedup
    # for large payloads (session history, message lists).
    if _accepts_gzip(handler) and len(body) > 1024:
        import gzip
        body = gzip.compress(body, compresslevel=4)
        handler.send_header('Content-Encoding', 'gzip')

    handler.send_header('Content-Length', str(len(body)))
    handler.send_header('Cache-Control', 'no-store')
    _security_headers(handler)
    if extra_headers:
        for k, v in extra_headers.items():
            handler.send_header(k, v)
    _safe_write(handler, body)


def login_redirect_location(parsed) -> str:
    """Build a Location header value for redirect-to-login (subpath-safe).

    Relative ``login?next=`` from ``/session/<id>`` resolves to ``/session/login``
    per RFC 3986 (same-directory relative URL), which re-enters the session shell
    and causes a redirect loop. Use ``../login`` when leaving a session deep-link.
    """
    import urllib.parse as _urlparse

    from api.members import _is_session_deeplink_path

    path = parsed.path or "/"
    path_with_query = path
    if parsed.query:
        path_with_query += "?" + parsed.query
    next_q = _urlparse.quote(path_with_query, safe="/")
    prefix = "../login" if _is_session_deeplink_path(path) else "login"
    return f"{prefix}?next={next_q}"


def redirect(handler, location: str, status: int = 302, cookies: list[str] | None = None) -> None:
    """Send an HTTP redirect with optional Set-Cookie headers."""
    handler.send_response(status)
    handler.send_header('Location', location)
    handler.send_header('Cache-Control', 'no-store')
    _security_headers(handler)
    if cookies:
        for line in cookies:
            handler.send_header('Set-Cookie', line)
    handler.end_headers()


def j_with_cookies(handler, payload, status: int = 200, cookies: list[str] | None = None) -> None:
    """JSON response with multiple Set-Cookie lines (dict extra_headers cannot)."""
    body = _json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')
    handler.send_response(status)
    handler.send_header('Content-Type', 'application/json; charset=utf-8')
    handler.send_header('Content-Length', str(len(body)))
    handler.send_header('Cache-Control', 'no-store')
    _security_headers(handler)
    if cookies:
        for line in cookies:
            handler.send_header('Set-Cookie', line)
    handler.end_headers()
    handler.wfile.write(body)


def t(handler, payload, status: int=200, content_type: str='text/plain; charset=utf-8') -> None:
    """Send a plain text or HTML response."""
    body = payload if isinstance(payload, bytes) else str(payload).encode('utf-8')
    handler.send_response(status)
    handler.send_header('Content-Type', content_type)
    handler.send_header('Content-Length', str(len(body)))
    handler.send_header('Cache-Control', 'no-store')
    _security_headers(handler)
    handler.end_headers()
    handler.wfile.write(body)


MAX_BODY_BYTES = 20 * 1024 * 1024  # 20MB limit for non-upload POST bodies


# ── Credential redaction ──────────────────────────────────────────────────────

def _build_redact_fn():
    """Return a redactor backed by intellect-team plus local fallback patterns."""
    # Fallback mirrors the agent's known credential prefixes so WebUI API
    # responses remain a hard redaction boundary even without intellect-team.
    # Keep this active even when intellect-team is importable so API responses do
    # not regress if the agent redactor misses a token shape.
    _CRED_RE = _re.compile(
        r"(?<![A-Za-z0-9_-])("
        r"sk-[A-Za-z0-9_-]{10,}"          # OpenAI / Anthropic / OpenRouter
        r"|ghp_[A-Za-z0-9]{10,}"          # GitHub PAT (classic)
        r"|github_pat_[A-Za-z0-9_]{10,}"  # GitHub PAT (fine-grained)
        r"|gho_[A-Za-z0-9]{10,}"          # GitHub OAuth token
        r"|ghu_[A-Za-z0-9]{10,}"          # GitHub user-to-server token
        r"|ghs_[A-Za-z0-9]{10,}"          # GitHub server-to-server token
        r"|ghr_[A-Za-z0-9]{10,}"          # GitHub refresh token
        r"|xox[baprs]-[A-Za-z0-9-]{10,}"  # Slack tokens
        r"|AIza[A-Za-z0-9_-]{30,}"        # Google API keys
        r"|pplx-[A-Za-z0-9]{10,}"         # Perplexity
        r"|fal_[A-Za-z0-9_-]{10,}"        # Fal.ai
        r"|fc-[A-Za-z0-9]{10,}"           # Firecrawl
        r"|bb_live_[A-Za-z0-9_-]{10,}"    # BrowserBase
        r"|gAAAA[A-Za-z0-9_=-]{20,}"      # Codex encrypted tokens
        r"|AKIA[A-Z0-9]{16}"              # AWS Access Key ID
        r"|sk_live_[A-Za-z0-9]{10,}"      # Stripe secret key (live)
        r"|sk_test_[A-Za-z0-9]{10,}"      # Stripe secret key (test)
        r"|rk_live_[A-Za-z0-9]{10,}"      # Stripe restricted key
        r"|SG\.[A-Za-z0-9_-]{10,}"        # SendGrid API key
        r"|hf_[A-Za-z0-9]{10,}"           # HuggingFace token
        r"|r8_[A-Za-z0-9]{10,}"           # Replicate API token
        r"|npm_[A-Za-z0-9]{10,}"          # npm access token
        r"|pypi-[A-Za-z0-9_-]{10,}"       # PyPI API token
        r"|dop_v1_[A-Za-z0-9]{10,}"       # DigitalOcean PAT
        r"|doo_v1_[A-Za-z0-9]{10,}"       # DigitalOcean OAuth
        r"|am_[A-Za-z0-9_-]{10,}"         # AgentMail API key
        r"|sk_[A-Za-z0-9_]{10,}"          # ElevenLabs TTS key
        r"|tvly-[A-Za-z0-9]{10,}"         # Tavily search API key
        r"|exa_[A-Za-z0-9]{10,}"          # Exa search API key
        r"|gsk_[A-Za-z0-9]{10,}"          # Groq Cloud API key
        r"|syt_[A-Za-z0-9]{10,}"          # Matrix access token
        r"|retaindb_[A-Za-z0-9]{10,}"     # RetainDB API key
        r"|hsk-[A-Za-z0-9]{10,}"          # Hindsight API key
        r"|mem0_[A-Za-z0-9]{10,}"         # Mem0 Platform API key
        r"|brv_[A-Za-z0-9]{10,}"          # ByteRover API key
        # Telegram bot token as it appears inside a request URL
        # (https://api.telegram.org/bot<id>:<secret>/...) — the P1-1b leak
        # path.  The leading lookbehind excludes tokens attached to a word
        # (e.g. `foo12345678:...`), so allow the `bot` URL prefix explicitly.
        r"|bot\d{8,}:[A-Za-z0-9_-]{30,}"
        r"|\d{8,}:[A-Za-z0-9_-]{30,}"
        r")(?![A-Za-z0-9_-])"
    )
    _AUTH_HDR_RE = _re.compile(r"(Authorization:\s*Bearer\s+)(\S+)", _re.IGNORECASE)
    _ENV_RE = _re.compile(
        r"([A-Z0-9_]{0,50}(?:API_?KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)[A-Z0-9_]{0,50})"
        r"\s*=\s*(['\"]?)(\S+)\2"
    )
    _PRIVKEY_RE = _re.compile(
        r"-----BEGIN[A-Z ]*PRIVATE KEY-----[\s\S]*?-----END[A-Z ]*PRIVATE KEY-----"
    )

    def _mask(token: str) -> str:
        return f"{token[:6]}...{token[-4:]}" if len(token) >= 18 else "***"

    def _fallback_redact(text: str) -> str:
        if not isinstance(text, str) or not text:
            return text
        text = _CRED_RE.sub(lambda m: _mask(m.group(1)), text)
        text = _AUTH_HDR_RE.sub(lambda m: m.group(1) + _mask(m.group(2)), text)
        text = _ENV_RE.sub(
            lambda m: f"{m.group(1)}={m.group(2)}{_mask(m.group(3))}{m.group(2)}", text
        )
        text = _PRIVKEY_RE.sub("[REDACTED PRIVATE KEY]", text)
        return text

    try:
        from agent.redact import redact_sensitive_text
    except ImportError:
        return _fallback_redact

    def _combined_redact(text: str) -> str:
        if not isinstance(text, str) or not text:
            return text
        # WebUI API responses are a hard safety boundary — pass force=True so the
        # agent's broader patterns (Stripe sk_live_, Google AIza…, JWT eyJ…, DB
        # connection strings, Telegram bot tokens) run regardless of the user's
        # INTELLECT_REDACT_SECRETS opt-in. The local fallback then handles the
        # common short-prefix shapes the agent omits (ghp_, sk-, hf_, AKIA).
        try:
            agent_redacted = redact_sensitive_text(text, force=True)
        except TypeError:
            # Older intellect-team builds that predate the force kwarg.
            agent_redacted = redact_sensitive_text(text)
        return _fallback_redact(agent_redacted)

    return _combined_redact


_redact_fn_cached = _build_redact_fn()


_SENSITIVE_CASE_MARKERS = (
    "sk-",
    "ghp_",
    "github_pat_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "AKIA",
    "xoxb-",
    "xoxa-",
    "xoxp-",
    "xoxr-",
    "xoxs-",
    "AIza",
    "pplx-",
    "fal_",
    "fc-",
    "bb_live_",
    "gAAAA",
    "sk_live_",
    "sk_test_",
    "rk_live_",
    "SG.",
    "hf_",
    "r8_",
    "npm_",
    "pypi-",
    "dop_v1_",
    "doo_v1_",
    "am_",
    "sk_",
    "tvly-",
    "exa_",
    "gsk_",
    "syt_",
    "retaindb_",
    "hsk-",
    "mem0_",
    "brv_",
    "eyJ",
    "-----BEGIN",
)
_SENSITIVE_LOWER_MARKERS = (
    "authorization: bearer ",
    "private key",
    "postgres://",
    "postgresql://",
    "mysql://",
    "mongodb://",
    "redis://",
    "amqp://",
    "://",  # stage-348 Opus SHOULD-FIX: catch http(s)/ws(s)/ftp URL userinfo + sensitive query params (#2171 follow-up)
    "access_token",
    "refresh_token",
    "id_token",
    "api_key",
    "apikey",
    "client_secret",
    "auth_token",
    "raw_secret",
    "secret_input",
    "key_material",
    "x-amz-signature",
    "token=",
    "secret=",
    "password=",
    "authorization=",
    "key=",
    '"token"',
    '"secret"',
    '"password"',
    '"bearer"',
)
_SENSITIVE_TELEGRAM_MARKER_RE = _re.compile(r"(?:bot)?\d{8,}:[-A-Za-z0-9_]{30,}")
_SENSITIVE_DISCORD_MARKER_RE = _re.compile(r"<@!?\d{17,20}>")
_SENSITIVE_PHONE_MARKER_RE = _re.compile(r"(?<![A-Za-z0-9])\+[1-9]\d{6,14}(?![A-Za-z0-9])")


def _might_contain_sensitive_text(text: str) -> bool:
    """Cheap prefilter before the full agent+fallback redaction pass."""
    if not isinstance(text, str) or not text:
        return False
    if any(marker in text for marker in _SENSITIVE_CASE_MARKERS):
        return True
    lower = text.lower()
    if any(marker in lower for marker in _SENSITIVE_LOWER_MARKERS):
        return True
    if ":" in text and _SENSITIVE_TELEGRAM_MARKER_RE.search(text):
        return True
    if "<@" in text and _SENSITIVE_DISCORD_MARKER_RE.search(text):
        return True
    if "+" in text and _SENSITIVE_PHONE_MARKER_RE.search(text):
        return True
    return False


def _redact_text(text: str, *, _enabled: bool | None = None) -> str:
    """Redact sensitive text from API responses. Respects api_redact_enabled setting.

    The ``_enabled`` parameter is an internal optimization for callers that
    redact many strings in a single response — `redact_session_data()` reads
    the setting once and threads it through ``_redact_value`` so we avoid
    re-loading settings.json from disk per string. (Opus pre-release perf fix.)
    """
    if not isinstance(text, str) or not text:
        return text
    if _enabled is None:
        from api.config import load_settings
        _enabled = bool(load_settings().get("api_redact_enabled", True))
    if not _enabled:
        return text
    if not _might_contain_sensitive_text(text):
        return text
    return _redact_fn_cached(text)


def _redact_value(v, *, _enabled: bool | None = None):
    """Recursively redact credentials from strings, dicts, and lists.

    ``_enabled`` is threaded through so a single response-level redact pass
    only reads settings.json once. (Opus pre-release perf fix.)
    """
    if isinstance(v, str):
        return _redact_text(v, _enabled=_enabled)
    if isinstance(v, dict):
        return {k: _redact_value(val, _enabled=_enabled) for k, val in v.items()}
    if isinstance(v, list):
        return [_redact_value(item, _enabled=_enabled) for item in v]
    return v


def redact_session_data(session_dict: dict) -> dict:
    """Redact credentials from message content and tool_call data before API response.

    Applies to: messages[], tool_calls[], and title.
    The underlying session file is not modified; redaction is response-layer only.

    Reads the ``api_redact_enabled`` setting ONCE for the entire response and
    threads it through to avoid hundreds of settings.json reads per session
    payload (a 50-message session has hundreds of nested strings). When the
    setting is disabled this is also a fast path: the recursion still walks
    but every string returns early.
    """
    from api.config import load_settings
    _enabled = bool(load_settings().get("api_redact_enabled", True))
    result = dict(session_dict)
    if isinstance(result.get('title'), str):
        result['title'] = _redact_text(result['title'], _enabled=_enabled)
    if 'messages' in result:
        result['messages'] = _redact_value(result['messages'], _enabled=_enabled)
    if 'tool_calls' in result:
        result['tool_calls'] = _redact_value(result['tool_calls'], _enabled=_enabled)
    return result


# ── P1-1a: log-side credential redaction ──────────────────────────────────────
# The OSS "clear-text-logging" class (58 error-level findings) is a *logging*
# problem, not an API-response problem.  This filter scrubs every log record
# in the WebUI process at the sink, so no call site has to remember to redact.
# It is deliberately independent of the ``api_redact_enabled`` toggle: log
# files are a hard boundary (the setting governs API response display).

_LOG_REDACTION_INSTALLED = False


class CredentialRedactionFilter(logging.Filter):
    """Redact credentials from log record messages and formatted exceptions.

    Runs at the *handler* sink (attached to root handlers + lastResort), so
    records from every logger in the process are covered — a filter on a
    parent logger would miss records logged by descendant loggers.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            if _might_contain_sensitive_text(msg):
                record.msg = _redact_fn_cached(msg)
                record.args = None
            # Exception tracebacks embed the original exception message (e.g.
            # a URL with a bot token). Pre-format so the formatter reuses our
            # redacted text instead of re-deriving it from exc_info.
            if record.exc_info and not record.exc_text:
                import traceback
                text = "".join(traceback.format_exception(*record.exc_info))
                if _might_contain_sensitive_text(text):
                    record.exc_text = _redact_fn_cached(text)
                    record.exc_info = None
        except Exception:
            # Redaction must never break logging.
            pass
        return True


def install_log_redaction() -> None:
    """Attach CredentialRedactionFilter to every root log sink (idempotent).

    Called at server/mcp entry points; safe to call repeatedly (e.g. after a
    later ``basicConfig`` adds handlers — re-calling picks up new handlers).
    """
    global _LOG_REDACTION_INSTALLED
    root = logging.getLogger()
    handlers = list(root.handlers)
    if logging.lastResort is not None and logging.lastResort not in handlers:
        handlers.append(logging.lastResort)
    for h in handlers:
        if not any(isinstance(f, CredentialRedactionFilter) for f in h.filters):
            h.addFilter(CredentialRedactionFilter())
    _LOG_REDACTION_INSTALLED = True


def drain_body(handler) -> None:
    """Consume request body bytes so keep-alive does not corrupt the next request.

    Idempotent: sets ``handler._body_drained`` so repeated calls are no-ops.
    ``_body_drained`` is only set to True when the body was actually consumed.
    """
    if getattr(handler, '_body_drained', False):
        return
    try:
        length = int(handler.headers.get("Content-Length", "0"))
    except (ValueError, TypeError, AttributeError):
        length = 0
    if length > 0:
        if length <= 20 * 1024 * 1024:
            try:
                handler.rfile.read(length)
            except Exception:
                return
        else:
            return
    handler._body_drained = True


def read_body(handler) -> dict:
    """Read and JSON-parse a POST request body (capped at 20MB).

    Caches the parsed body on the handler so repeated calls (e.g. routes.py
    pre-reads body for dispatch, then plugins_manage._handle_put_config calls
    read_body again) don't block on an already-drained rfile — which was the
    root cause of the 30s save-config timeout (T096).
    """
    # T096: return cached body if already read — rfile is exhausted after the
    # first read, so a second read_body() would block until socket timeout.
    cached = getattr(handler, '_body_cache', None)
    if cached is not None:
        return cached
    handler._body_drained = True
    length_hdr = handler.headers.get('Content-Length')
    try:
        length = int(length_hdr or 0)
    except (TypeError, ValueError):
        length = 0
    if length > MAX_BODY_BYTES:
        raise ValueError(f'Request body too large ({length} bytes, max {MAX_BODY_BYTES})')
    raw = handler.rfile.read(length) if length else b'{}'
    try:
        parsed = _json.loads(raw)
    except Exception:
        parsed = {}
    handler._body_cache = parsed
    return parsed


# ── Profile cookie helpers (issue #798) ─────────────────────────────────────

PROFILE_COOKIE_NAME = 'intellect_profile'


def get_profile_cookie_name() -> str:
    """Return the cookie name used to persist the active WebUI profile."""
    return os.getenv('WEBUI_PROFILE_COOKIE_NAME', PROFILE_COOKIE_NAME)


def get_profile_cookie(handler) -> str | None:
    """Extract the active-profile cookie value from the request, or None."""
    cookie_header = handler.headers.get('Cookie', '')
    if not cookie_header:
        return None
    import http.cookies as _hc
    cookie = _hc.SimpleCookie()
    try:
        cookie.load(cookie_header)
    except _hc.CookieError:
        return None
    cookie_name = get_profile_cookie_name()
    morsel = cookie.get(cookie_name)
    if morsel and morsel.value:
        # Validate against profile-name pattern before trusting
        from api.profiles import _PROFILE_ID_RE
        val = morsel.value
        if val == 'default' or _PROFILE_ID_RE.fullmatch(val):
            return val
    return None


def build_profile_cookie(name: str) -> str:
    """Build a Set-Cookie header value for the active-profile cookie.

    Always persist the selected profile in the cookie, including 'default'.
    Clearing the cookie causes the backend to fall back to process-global
    _active_profile, which can unexpectedly switch clients back to another
    profile.

    Set HttpOnly because the UI reads the active profile from
    /api/profile/active JSON and does not need to access this cookie via
    document.cookie.
    """
    import http.cookies as _hc
    cookie = _hc.SimpleCookie()
    cookie_name = get_profile_cookie_name()
    cookie[cookie_name] = name
    # Profile Cookie 与认证 Cookie 必须使用相同的公开路径作用域；否则同一域名下
    # 的其他应用可能收到 Intellect 状态，子路径页面也可能命中旧的根路径 Cookie。
    cookie[cookie_name]['path'] = cookie_path()
    cookie[cookie_name]['httponly'] = True
    cookie[cookie_name]['samesite'] = 'Lax'
    return cookie[cookie_name].OutputString()


def build_profile_cookie_lines(name: str) -> list[str]:
    """返回 Profile 切换响应需要发送的全部 Set-Cookie 行。

    从根路径迁移到子路径后，浏览器可能同时保存 ``Path=/`` 与
    ``Path=/intellect`` 的同名 Cookie。HTTP Cookie 请求头不保证服务端优先
    读取更具体路径，因此写入新 Cookie 前先让历史根路径 Cookie 过期。
    """
    lines: list[str] = []
    if cookie_path() != '/':
        import http.cookies as _hc

        legacy = _hc.SimpleCookie()
        cookie_name = get_profile_cookie_name()
        legacy[cookie_name] = ''
        legacy[cookie_name]['path'] = '/'
        legacy[cookie_name]['httponly'] = True
        legacy[cookie_name]['samesite'] = 'Lax'
        legacy[cookie_name]['max-age'] = '0'
        lines.append(legacy[cookie_name].OutputString())
    lines.append(build_profile_cookie(name))
    return lines
