"""
Intellect Web UI -- Optional password authentication.
Off by default. Enable by setting INTELLECT_WEBUI_PASSWORD env var
or configuring a password in the Settings panel.
"""
import hashlib
import hmac
import ipaddress
import http.cookies
import json
import logging
import os
import secrets
import tempfile
import threading
import time

from api.config import STATE_DIR, cookie_path, load_settings, public_path

logger = logging.getLogger(__name__)


# Default session TTL — 30 days. Kept as a module-level constant for backwards
# compatibility with downstream code and regression tests that import it.
# At runtime, prefer ``_resolve_session_ttl()`` which honours the env var and
# settings.json overrides; this constant is the floor / fallback.
SESSION_TTL = 86400 * 30  # 30 days


def _resolve_session_ttl() -> int:
    """Resolve session TTL from env > settings > default.

    Priority mirrors get_password_hash(): INTELLECT_WEBUI_SESSION_TTL env var
    first, then settings.json, falling back to ``SESSION_TTL`` (30 days).
    Clamped to [60s, 1 year] to prevent runaway cookies or self-lockout.
    """
    env_v = os.getenv('INTELLECT_WEBUI_SESSION_TTL', '').strip()
    if env_v.isdigit():
        val = int(env_v)
        if 60 <= val <= 86400 * 365:
            return val
    s = load_settings()
    v = s.get('session_ttl_seconds')
    if isinstance(v, int) and 60 <= v <= 86400 * 365:
        return v
    return SESSION_TTL


# ── Public paths (no auth required) ─────────────────────────────────────────
PUBLIC_PATHS = frozenset({
    '/login', '/register', '/health', '/favicon.ico', '/sw.js',
    '/api/auth/login', '/api/auth/logout', '/api/auth/status', '/api/auth/login-context',
    '/api/auth/passkey/options', '/api/auth/passkey/login',
    '/api/auth/register-context',
    '/api/members/status',
    '/api/members/oauth/providers',
    '/api/members/register/check',
    '/api/members/register/pending',
    '/api/members/register/local',
    '/api/members/register',
    '/api/members/login',
    '/manifest.json', '/manifest.webmanifest',
    '/session/manifest.json', '/session/manifest.webmanifest',
})

# Onboarding endpoints that are accessible without auth during the first-run
# window (multi-user enabled but no owner exists yet).  Once an owner is
# created the window closes and normal auth is required.
_ONBOARDING_PATHS = frozenset({
    '/api/onboarding/status',
    '/api/onboarding/database/test',
    '/api/onboarding/database/init',
    '/api/onboarding/create-owner',
    '/api/onboarding/probe',
    '/api/onboarding/setup',
    '/api/onboarding/complete',
    '/api/onboarding/oauth/start',
    '/api/onboarding/oauth/poll',
    '/api/onboarding/oauth/cancel',
    '/api/settings',
})

# Read-only API paths the frontend needs during the boot sequence.
# Used by check_auth() when the database is unreachable or during the
# first-run onboarding window — these are safe to serve without auth
# because they return no sensitive data (empty lists / defaults) when
# there is no authenticated session.
_READ_ONLY_API_PATHS = frozenset({
    '/api/settings',
    '/api/sessions',
    '/api/models',
    '/api/profile/active',
    '/api/members/status',
    '/api/health',
    '/api/onboarding/status',
    # Boot sequence needs these during the first-run window (#1507).
    # Without them, the browser gets a 302 → /login → 302 → / redirect
    # loop because /login bounces to / when no owner exists yet.
    '/api/workspaces',
    '/api/projects',
    '/api/user/profile',
    '/api/updates/check',
    # Live model list for the active provider.  Boot's model-dropdown hydration
    # calls this via raw fetch() + _redirectIfUnauth() (static/ui.js) — a path
    # that has no first-run guard and can fire before the onboarding status
    # resolves.  If it 401s here the browser bounces / → /login → / (check_auth
    # 302s /login during the first-run window), the flashing loop.  The endpoint
    # only returns read-only model IDs, so it is safe without a session.
    '/api/models/live',
})

COOKIE_NAME = 'intellect_session'
CSRF_HEADER_NAME = 'X-Intellect-CSRF-Token'

_SESSIONS_FILE = STATE_DIR / '.sessions.json'


def _load_sessions() -> dict[str, float]:
    """Load persisted sessions from STATE_DIR, pruning expired entries.

    Returns an empty dict on any read or parse error so startup is never
    blocked by a corrupt or missing sessions file.
    """
    try:
        if _SESSIONS_FILE.exists():
            data = json.loads(_SESSIONS_FILE.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                raise ValueError('malformed sessions file — expected dict')
            now = time.time()
            return {t: exp for t, exp in data.items()
                    if isinstance(t, str) and isinstance(exp, (int, float)) and exp > now}
    except Exception as e:
        logger.debug("Failed to load sessions file, starting fresh: %s", e)
    return {}


def _save_sessions(sessions: dict[str, float]) -> None:
    """Atomically persist sessions to STATE_DIR/.sessions.json (0600).

    Uses a temp file + os.replace() so a crash mid-write never leaves a
    truncated file.  Mirrors the same pattern as .signing_key persistence.
    """
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=STATE_DIR, suffix='.sessions.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(sessions, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, _SESSIONS_FILE)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except Exception as e:
        logger.debug("Failed to persist sessions: %s", e)


# Active sessions: token -> expiry timestamp (persisted across restarts via STATE_DIR)
_sessions = _load_sessions()

# ── Login rate limiter ──────────────────────────────────────────────────────
_LOGIN_ATTEMPTS_FILE = STATE_DIR / '.login_attempts.json'
_LOGIN_MAX_ATTEMPTS = 5
_LOGIN_WINDOW = 60  # seconds


def _load_login_attempts() -> dict[str, list[float]]:
    """Load persisted login attempts from STATE_DIR, pruning expired entries."""
    try:
        if _LOGIN_ATTEMPTS_FILE.exists():
            data = json.loads(_LOGIN_ATTEMPTS_FILE.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                raise ValueError('malformed login-attempts file — expected dict')
            now = time.time()
            attempts: dict[str, list[float]] = {}
            for ip, raw_times in data.items():
                if not isinstance(ip, str) or not isinstance(raw_times, list):
                    continue
                fresh = [
                    float(t)
                    for t in raw_times
                    if isinstance(t, (int, float)) and now - float(t) < _LOGIN_WINDOW
                ]
                if fresh:
                    attempts[ip] = fresh
            return attempts
    except Exception as e:
        logger.debug("Failed to load login attempts file, starting fresh: %s", e)
    return {}


def _save_login_attempts(attempts: dict[str, list[float]]) -> None:
    """Atomically persist login attempts to STATE_DIR/.login_attempts.json (0600)."""
    try:
        _LOGIN_ATTEMPTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=_LOGIN_ATTEMPTS_FILE.parent, suffix='.login_attempts.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(attempts, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, _LOGIN_ATTEMPTS_FILE)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except Exception as e:
        logger.debug("Failed to persist login attempts: %s", e)


_login_attempts = _load_login_attempts()  # ip -> [timestamp, ...]
_LOGIN_ATTEMPTS_LOCK = threading.Lock()


def _check_login_rate(ip: str) -> bool:
    """Return True if the IP is allowed to attempt login (thread-safe)."""
    with _LOGIN_ATTEMPTS_LOCK:
        now = time.time()
        attempts = _login_attempts.get(ip, [])
        # Prune old attempts
        attempts = [t for t in attempts if now - t < _LOGIN_WINDOW]
        if attempts:
            _login_attempts[ip] = attempts
        else:
            _login_attempts.pop(ip, None)
        _save_login_attempts(_login_attempts)
        return len(attempts) < _LOGIN_MAX_ATTEMPTS


def _record_login_attempt(ip: str) -> None:
    """Record a login attempt for rate limiting (thread-safe)."""
    with _LOGIN_ATTEMPTS_LOCK:
        now = time.time()
        attempts = _login_attempts.get(ip, [])
        attempts.append(now)
        _login_attempts[ip] = attempts
        _save_login_attempts(_login_attempts)


# ── P1-4 / N2 (remediation review): proxy-aware client IP + loose pre-auth ──
# Rate limits keyed on the raw socket address collapse every member behind a
# reverse proxy into ONE bucket (one member's 5 failed logins lock the whole
# office for 60s). Derive the key from X-Forwarded-For only when the direct
# peer is a trusted reverse proxy, and take the LAST hop — the entry our own
# proxy appended — which the original client cannot spoof.

_TRUSTED_PROXIES: tuple = ()


def _trusted_proxy_env() -> tuple:
    """Parse INTELLECT_WEBUI_TRUSTED_PROXIES (comma IPs/CIDRs); () = default."""
    global _TRUSTED_PROXIES
    raw = os.getenv("INTELLECT_WEBUI_TRUSTED_PROXIES", "")
    if not raw:
        return ()
    if _TRUSTED_PROXIES and getattr(_trusted_proxy_env, "_raw", None) == raw:
        return _TRUSTED_PROXIES
    nets = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            logger.warning("Ignoring invalid trusted proxy entry: %r", part)
    _trusted_proxy_env._raw = raw  # type: ignore[attr-defined]
    _TRUSTED_PROXIES = tuple(nets)  # type: ignore[misc]
    return _TRUSTED_PROXIES


def _is_trusted_proxy_peer(peer: str) -> bool:
    """True when *peer* may set X-Forwarded-For for us.

    Default (no env configured): loopback + RFC1918 + link-local + ULA —
    the classic nginx/Caddy-on-same-host, docker-bridge and K8s-ingress
    shapes. Deliberately NOT ``is_private``: since CPython 3.12.4 that also
    matches CGNAT (100.64/10) and documentation ranges, and a client behind
    carrier-grade NAT could then rotate XFF entries to roam between
    rate-limit buckets. Set INTELLECT_WEBUI_TRUSTED_PROXIES to an explicit
    IP/CIDR list to tighten further or extend beyond these ranges.
    """
    if not peer:
        return False
    configured = _trusted_proxy_env()
    try:
        addr = ipaddress.ip_address(peer.strip())
    except ValueError:
        return False
    if configured:
        return any(addr in net for net in configured)
    return any(addr in net for net in _DEFAULT_TRUSTED_PROXY_NETS)


_DEFAULT_TRUSTED_PROXY_NETS = tuple(
    ipaddress.ip_network(n) for n in (
        "127.0.0.0/8", "::1/128",
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",   # RFC1918
        "169.254.0.0/16", "fe80::/10",                     # link-local
        "fc00::/7",                                        # IPv6 ULA
    )
)


def client_ip_for_rate_limit(handler) -> str:
    """Rate-limit key for *handler*: real client IP behind a trusted proxy.

    - Direct (untrusted) peer: the socket address — XFF from the public
      internet is ignored, so a remote attacker cannot rotate keys to
      exhaust or bypass the limiter.
    - Trusted proxy peer: the LAST X-Forwarded-For hop (what our proxy saw),
      falling back to X-Real-IP then the peer. Using the last hop instead of
      the first means the pre-proxy client cannot spoof a fresh bucket.
    """
    try:
        peer = str((handler.client_address or ("", 0))[0])
    except Exception:
        return "unknown"
    if not _is_trusted_proxy_peer(peer):
        return peer or "unknown"
    # Defensive: test doubles and exotic handlers may lack .headers.
    headers = getattr(handler, "headers", None)
    get = headers.get if headers is not None else lambda *_a, **_k: None
    xff = (get("X-Forwarded-For") or "").strip()
    if xff:
        last = xff.split(",")[-1].strip()
        if last:
            return last
    xri = (get("X-Real-IP") or "").strip()
    return xri or peer or "unknown"


_PREAUTH_LIMITS: dict = {}
_PREAUTH_LIMITS_LOCK = threading.Lock()


def preauth_rate_limited(handler, bucket: str, limit: int = 30,
                         window: float = 60.0, now: float | None = None) -> bool:
    """Loose sliding-window limiter for unauthenticated endpoints, keyed on
    (proxy-aware client IP, bucket).

    Deliberately generous (default 30/min per IP per endpoint): team members
    behind one office NAT must not trip each other, while scripted
    enumeration/brute-force still hits the ceiling. Login endpoints keep the
    stricter dedicated 5/60s attempt limiter above.
    """
    key = f"{bucket}|{client_ip_for_rate_limit(handler)}"
    now = time.time() if now is None else now
    with _PREAUTH_LIMITS_LOCK:
        stamps = [t for t in _PREAUTH_LIMITS.get(key, []) if now - t < window]
        if len(stamps) >= limit:
            _PREAUTH_LIMITS[key] = stamps
            return True
        stamps.append(now)
        _PREAUTH_LIMITS[key] = stamps
        # Bound memory: opportunistically drop expired buckets when large.
        if len(_PREAUTH_LIMITS) > 4096:
            cutoff = now - window
            for k in [k for k, v in _PREAUTH_LIMITS.items() if v and v[-1] < cutoff]:
                _PREAUTH_LIMITS.pop(k, None)
        return False


def _load_key(filename: str) -> bytes:
    """Load a 32-byte key from STATE_DIR, generating and persisting one if missing."""
    key_file = STATE_DIR / filename
    try:
        if key_file.exists():
            raw = key_file.read_bytes()
            if len(raw) >= 32:
                return raw[:32]
    except OSError:
        logger.debug("Failed to read key %s", filename)
    key = secrets.token_bytes(32)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        key_file.write_bytes(key)
        key_file.chmod(0o600)
    except OSError:
        logger.debug("Failed to persist key %s", filename)
    return key


_PBKDF2_KEY_CACHE: bytes | None = None
_SIGNING_KEY_CACHE: bytes | None = None


def _pbkdf2_key() -> bytes:
    global _PBKDF2_KEY_CACHE
    if _PBKDF2_KEY_CACHE is None:
        _PBKDF2_KEY_CACHE = _load_key('.pbkdf2_key')
    return _PBKDF2_KEY_CACHE


def _signing_key() -> bytes:
    global _SIGNING_KEY_CACHE
    if _SIGNING_KEY_CACHE is None:
        _SIGNING_KEY_CACHE = _load_key('.signing_key')
    return _SIGNING_KEY_CACHE


def _hash_password(password, *, salt: bytes | None = None) -> str:
    """PBKDF2-SHA256 with 600k iterations (OWASP recommendation).
    Salt is the persisted PBKDF2 key, which is secret and unique per
    installation. This keeps the stored hash format a plain hex string
    (no format change to settings.json) while replacing the predictable
    STATE_DIR-derived salt from the original implementation.

    The *salt* parameter exists solely to support transparent migration
    of password hashes that were computed with a different key (e.g. the
    old `.signing_key`). Normal callers should never pass it.
    """
    if salt is None:
        salt = _pbkdf2_key()
    dk = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600_000)
    return dk.hex()


_AUTH_HASH_LOCK = threading.Lock()
_AUTH_HASH_COMPUTED: bool = False
_AUTH_HASH_CACHE: str | None = None


def _invalidate_password_hash_cache() -> None:
    """Invalidate the in-process password hash cache so the next call to
    get_password_hash() re-reads from settings.json or the env var."""
    global _AUTH_HASH_COMPUTED, _AUTH_HASH_CACHE, _auth_enabled_cache
    with _AUTH_HASH_LOCK:
        _AUTH_HASH_COMPUTED = False
        _AUTH_HASH_CACHE = None
    # Auth-state depends on the password hash; if the password changes
    # (set/removed via Settings), the cached is_auth_enabled() result
    # must be cleared so the next check_auth() reflects reality.
    _auth_enabled_cache = None


def get_password_hash() -> str | None:
    """Return the active password hash, or None if auth is disabled.
    Priority: env var > settings.json.

    The hash is computed once and cached for the lifetime of the process.
    PBKDF2-600k takes ~1 s and is called on nearly every HTTP request via
    check_auth → is_auth_enabled, so caching avoids wasting a full second
    of CPU per request after the first one.

    Thread-safe: double-checked locking ensures that under a burst of
    concurrent requests only one thread computes PBKDF2, while the fast
    path (after initialisation) requires zero locks.
    """
    global _AUTH_HASH_COMPUTED, _AUTH_HASH_CACHE

    # Fast path — no lock needed once cache is populated.
    if _AUTH_HASH_COMPUTED:
        return _AUTH_HASH_CACHE

    with _AUTH_HASH_LOCK:
        # Re-check inside lock — another thread may have populated while
        # we were waiting to acquire.
        if _AUTH_HASH_COMPUTED:
            return _AUTH_HASH_CACHE

        env_pw = os.getenv('INTELLECT_WEBUI_PASSWORD', '').strip()
        if env_pw:
            result = _hash_password(env_pw)
        else:
            result = load_settings().get('password_hash') or None

        _AUTH_HASH_CACHE = result
        _AUTH_HASH_COMPUTED = True
        return result


def is_password_auth_enabled() -> bool:
    """True if a password is configured (env var or settings)."""
    return get_password_hash() is not None


def _passkey_feature_flag_enabled() -> bool:
    """Return True if the passkey/WebAuthn surface is enabled for this deployment.

    Passkey support is opt-in default-off behind a feature flag so deployments
    that don't want the WebAuthn surface (or whose RP-ID setup isn't ready for
    non-localhost hosts) can disable it entirely with no UI surface, no
    endpoints, no credential storage. To enable:

      - Set ``INTELLECT_WEBUI_PASSKEY=1`` in the environment, OR
      - Set ``webui_passkey_enabled: true`` in the per-profile config.yaml

    With the flag off, ``are_passkeys_enabled()`` always returns False even if
    credentials were registered in the past, and ``/login`` shows password-only.
    """
    env_value = os.getenv("INTELLECT_WEBUI_PASSKEY", "")
    if env_value:
        return env_value.strip().lower() in {"1", "true", "yes", "on"}
    try:
        from api.config import get_config

        cfg = get_config()
        if isinstance(cfg, dict):
            raw = cfg.get("webui_passkey_enabled")
            if isinstance(raw, bool):
                return raw
            if isinstance(raw, str):
                return raw.strip().lower() in {"1", "true", "yes", "on"}
    except Exception:
        pass
    return False


def are_passkeys_enabled() -> bool:
    """True if the passkey feature flag is on AND at least one local passkey credential is registered."""
    if not _passkey_feature_flag_enabled():
        return False
    try:
        from api.passkeys import passkeys_available

        return passkeys_available()
    except Exception as exc:
        logger.debug("Failed to inspect passkey availability: %s", exc)
        return False


_auth_enabled_cache: tuple[float, bool, tuple[str, int | None, int | None] | None] | None = None
_AUTH_ENABLED_CACHE_TTL: float = 60.0


def _auth_config_fingerprint() -> tuple[str, int | None, int | None] | None:
    """配置路径 + (mtime_ns, size)，让 auth 缓存感知 profile 切换与配置内容变更。"""
    try:
        from api.config import _get_config_path

        path = _get_config_path()
        try:
            st = path.stat()
        except OSError:
            return (str(path), None, None)
        return (str(path), st.st_mtime_ns, st.st_size)
    except Exception:
        logger.debug("Failed to compute auth config fingerprint", exc_info=True)
        return None


def is_auth_enabled() -> bool:
    """True if password auth, passkey-only auth, or multi-user member login is configured.

    For multi-user members, only considers auth "enabled" when the storage backend
    is actually configured.  When members.enabled=True but no DB is set up,
    returning True would cause login redirects that loop back because there's
    no authentication infrastructure to handle them.
    """
    global _auth_enabled_cache
    now = time.time()
    # Snapshot the global to avoid a TOCTOU race with invalidation:
    # if another thread sets _auth_enabled_cache = None between the
    # truthiness check and the subscript, we'd get a TypeError on None[0].
    config_fp = _auth_config_fingerprint()
    cache = _auth_enabled_cache
    if cache and (now - cache[0]) < _AUTH_ENABLED_CACHE_TTL and cache[2] == config_fp:
        return cache[1]
    result = False
    if is_password_auth_enabled() or are_passkeys_enabled():
        result = True
    elif _multi_user_members_enabled() and _storage_is_configured():
        result = True
    _auth_enabled_cache = (now, result, config_fp)
    return result


def verify_password(plain: str) -> bool:
    """Verify a plaintext password against the stored hash.

    Supports transparent migration of password hashes that were computed
    with the old `.signing_key` salt.  When the two keys differ and the
    legacy-salted hash matches, the password is transparently re-hashed
    with the current `.pbkdf2_key` and persisted to settings.json.
    """
    expected = get_password_hash()
    if not expected:
        return False
    # save_settings() strips whitespace when hashing (_set_password) — strip
    # here too, or a password set/pasted with leading/trailing whitespace can
    # never be typed back the way it was stored.
    if isinstance(plain, str):
        plain = plain.strip()
    # Fast path: current PBKDF2 key
    if hmac.compare_digest(_hash_password(plain), expected):
        return True
    # Migration: some hashes were computed with `.signing_key` before the
    # PBKDF2 key was separated.  Try the legacy salt; if it matches,
    # transparently upgrade so the next login uses the fast path.
    legacy_salt = _signing_key()
    current_salt = _pbkdf2_key()
    if legacy_salt != current_salt:
        if hmac.compare_digest(_hash_password(plain, salt=legacy_salt), expected):
            from api.config import save_settings

            save_settings({'_set_password': plain})
            # Password re-hashed and persisted to disk using the current salt.
            # Cache invalidation is handled by fix 2/3 (#2192) which adds the
            # _invalidate_password_hash_cache() call inside save_settings().
            return True
    return False


def create_session() -> str:
    """Create a new auth session. Returns signed cookie value."""
    token = secrets.token_hex(32)
    _sessions[token] = time.time() + _resolve_session_ttl()
    _save_sessions(_sessions)
    sig = hmac.new(_signing_key(), token.encode(), hashlib.sha256).hexdigest()
    return f"{token}.{sig}"


def _prune_expired_sessions():
    """Remove all expired session entries to prevent unbounded memory growth."""
    now = time.time()
    expired = [t for t, exp in _sessions.items() if now > exp]
    if expired:
        for token in expired:
            _sessions.pop(token, None)
        _save_sessions(_sessions)


def verify_session(cookie_value: str) -> bool:
    """Verify a signed session cookie. Returns True if valid and not expired."""
    if not cookie_value or '.' not in cookie_value:
        return False
    _prune_expired_sessions()  # lazy cleanup on every verification attempt
    token, sig = cookie_value.rsplit('.', 1)
    full_sig = hmac.new(_signing_key(), token.encode(), hashlib.sha256).hexdigest()
    # Accept both new (64-char) and legacy (32-char truncated) signatures so
    # existing sessions survive the upgrade without a forced global logout.
    # The legacy branch can be removed once session TTLs have expired (~30 days).
    valid = hmac.compare_digest(sig, full_sig) or (
        len(sig) == 32 and hmac.compare_digest(sig, full_sig[:32])
    )
    if not valid:
        return False
    expiry = _sessions.get(token)
    if not expiry or time.time() > expiry:
        _sessions.pop(token, None)
        return False
    return True


def _session_token_from_cookie_value(cookie_value: str) -> str | None:
    """Return the raw server-side session token from a signed cookie value."""
    if not cookie_value or '.' not in cookie_value:
        return None
    token, _sig = cookie_value.rsplit('.', 1)
    return token or None


def csrf_token_for_session(cookie_value: str) -> str | None:
    """Return the CSRF token bound to an authenticated WebUI session.

    The browser can read this token from the authenticated shell and echoes it
    in ``X-Intellect-CSRF-Token`` on unsafe API requests. The token is derived
    from the HttpOnly session cookie's server-side token, so it automatically
    rotates on login and is invalidated when the auth session expires or logs
    out. Callers must still verify the auth session before trusting it.
    """
    token = _session_token_from_cookie_value(cookie_value)
    if not token:
        return None
    return hmac.new(_signing_key(), f"csrf:{token}".encode(), hashlib.sha256).hexdigest()


def verify_csrf_token(cookie_value: str, csrf_token: str) -> bool:
    """Verify a submitted CSRF token against the authenticated session."""
    session_valid = bool(cookie_value) and verify_session(cookie_value)
    if not cookie_value or not csrf_token or not session_valid:
        logger.debug("verify_csrf_token early fail has_cookie=%s has_token=%s session_valid=%s",
                     bool(cookie_value), bool(csrf_token), session_valid)
        return False
    expected = csrf_token_for_session(cookie_value)
    ok = bool(expected and hmac.compare_digest(str(csrf_token), expected))
    if not ok:
        logger.debug("verify_csrf_token HMAC mismatch expected_len=%s submitted_len=%s",
                     len(expected or ''), len(str(csrf_token)))
    return ok


def invalidate_session(cookie_value) -> None:
    """Remove a session token."""
    if cookie_value and '.' in cookie_value:
        token = cookie_value.rsplit('.', 1)[0]
        if token in _sessions:
            _sessions.pop(token, None)
            _save_sessions(_sessions)


def is_loopback_host(host: str) -> bool:
    """True when host is localhost / loopback (member dev login)."""
    raw = (host or "").strip().lower()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    if ":" in raw and not raw.startswith("::"):
        raw = raw.rsplit(":", 1)[0]
    return raw in {"127.0.0.1", "localhost", "::1"}


def is_loopback_client(handler) -> bool:
    return is_loopback_host((handler.client_address or ("127.0.0.1", 0))[0])


def _normalize_client_host(host: str) -> str:
    """Return a quad-dotted IPv4 or bracketed/plain IPv6 host, stripped of port."""
    raw = (host or "").strip().lower()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    if ":" in raw and not raw.startswith("::"):
        raw = raw.rsplit(":", 1)[0]
    return raw


def is_private_host(host: str) -> bool:
    """True when host is a private (RFC1918/link-local/site-local) address.

    Used to permit *local area network* member logins while still rejecting
    arbitrary public/internet clients.
    """
    raw = _normalize_client_host(host)
    if raw in {"localhost", "::1"}:
        return True
    if not raw or raw.startswith("::ffff:"):
        raw = raw.removeprefix("::ffff:")
    try:
        addr = ipaddress.ip_address(raw)
    except (ValueError, ipaddress.AddressValueError):
        return False
    try:
        return addr.is_private or addr.is_link_local or addr.is_loopback
    except Exception:
        return addr.is_private or addr.is_loopback


def is_private_client(handler) -> bool:
    return is_private_host((handler.client_address or ("127.0.0.1", 0))[0])


def _multi_user_members_enabled() -> bool:
    """W-5 batch 1: multi-user mode = gateway members surface usable.

    Replaces the team-package import chain with a single gateway predicate,
    so the auth chain no longer depends on the team wheel being installed.
    """
    try:
        from api.gateway_members_client import gateway_chain_usable

        return gateway_chain_usable()
    except Exception:
        return False


_storage_config_cache: tuple[float, bool] | None = None
_STORAGE_CONFIG_CACHE_TTL: float = 10.0


def _invalidate_storage_config_cache() -> None:
    """Clear the cached storage-config check (call after config changes)."""
    global _storage_config_cache
    _storage_config_cache = None


def _storage_is_configured() -> bool:
    """Return True when storage.backend and storage.postgresql.dsn are configured.

    When members.enabled=True but no storage backend is set up, the system
    cannot query the member database.  Callers use this to distinguish
    "first-run: DB not yet set up" from "DB configured but unreachable".

    Result is cached for ``_STORAGE_CONFIG_CACHE_TTL`` seconds to avoid
    re-reading the config file from disk on every request.
    """
    global _storage_config_cache
    now = time.time()
    if _storage_config_cache and (now - _storage_config_cache[0]) < _STORAGE_CONFIG_CACHE_TTL:
        return _storage_config_cache[1]
    try:
        from intellect_cli.config import load_config

        cfg = load_config()
        storage = cfg.get("storage") if isinstance(cfg.get("storage"), dict) else {}
        backend = str(storage.get("backend") or "").strip().lower()
        if backend != "postgresql":
            _storage_config_cache = (now, False)
            return False
        pg = storage.get("postgresql") if isinstance(storage.get("postgresql"), dict) else {}
        dsn = str(pg.get("dsn") or os.getenv("INTELLECT_PG_DSN") or "").strip()
        result = bool(dsn)
        _storage_config_cache = (now, result)
        return result
    except Exception:
        _storage_config_cache = (now, False)
        return False


# ── First-run onboarding window ────────────────────────────────────────────
# When multi-user is enabled but no owner exists yet the system is in a
# "first-run" state.  Onboarding endpoints MUST be accessible without auth so
# the first owner account can be created.  Once an owner exists the window
# closes and normal member auth applies everywhere.
_owner_status_cache: tuple[float, dict] | None = None
_owner_status_cache_ttl: float = 300.0  # 5 min — keeps first-run window open during onboarding


def _members_enabled_no_storage() -> bool:
    """Return True when members are enabled but storage is not yet configured.

    This is the earliest stage of first-run: the user has turned on
    ``members.enabled`` but hasn't set up a database yet.  The onboarding
    wizard should guide them through DB setup.
    """
    return _multi_user_members_enabled() and not _storage_is_configured()


def _first_run_onboarding_open() -> bool:
    """Return True during the first-run window (members enabled, no provisioned owner).

    Prerequisite: storage must be configured.  When storage is NOT configured,
    use ``_members_enabled_no_storage()`` instead — it skips the doomed DB query.
    """
    if not _multi_user_members_enabled():
        return False
    if not _storage_is_configured():
        return False
    return not _cached_owner_exists()


def _cached_owner_exists() -> bool:
    """Return True if at least one *provisioned* owner exists.

    A "provisioned" owner is one that has a password set.  The automatic
    bootstrap owner (created by ``run_members_bootstrap()`` when
    ``members.enabled`` is first turned on) has no password and is NOT
    counted — the onboarding window stays open so the user can set it up.
    """
    global _owner_status_cache
    now = time.time()
    if _owner_status_cache and (now - _owner_status_cache[0]) < _owner_status_cache_ttl:
        return bool(_owner_status_cache[1].get("owner_provisioned"))
    try:
        status = _owner_provisioned_status()
    except Exception:
        status = {}
    _owner_status_cache = (now, status)
    return bool(status.get("owner_provisioned"))


def _owner_provisioned_status() -> dict:
    """Return ``{owner_provisioned: bool, owner_exists: bool, ...}``.

    An owner is *provisioned* when it has a password (vs. the bootstrapped
    default owner which is created password-less and needs the onboarding
    wizard to set credentials).
    """
    result = {"owner_provisioned": False, "owner_exists": False}
    try:
        from agent.membership import MembershipDB
        from intellect_cli.config import load_config

        store = MembershipDB(config=load_config())
        try:
            members = store.list_members(enabled_only=False) or []
            for m in members:
                if m.get("role") == "owner":
                    result["owner_exists"] = True
                    # A password hash means the owner was set up through
                    # the onboarding wizard (or CLI) — it's provisioned.
                    if m.get("password_hash"):
                        result["owner_provisioned"] = True
                    break
        finally:
            store.close()
    except Exception:
        pass
    return result


def _invalidate_owner_cache() -> None:
    """Clear the cached owner-exists check (call after creating/deleting an owner)."""
    global _owner_status_cache
    _owner_status_cache = None


def _refresh_owner_cache_ttl() -> None:
    """Refresh the timestamp on the cached owner-exists check without changing
    the cached value.  Call this after creating an owner during onboarding to
    keep the first-run window open for another TTL period — the wizard needs
    time to finish the remaining steps before the window closes."""
    global _owner_status_cache
    if _owner_status_cache is not None:
        _owner_status_cache = (time.time(), _owner_status_cache[1])


def _onboarding_needs_local() -> bool:
    """Return True when onboarding write endpoints should require local access.

    True when auth is NOT enabled (legacy single-user), OR when the first-run
    window is open (multi-user enabled but no provisioned owner yet), OR when
    members are enabled but storage is not yet configured.
    When auth is fully active (owner provisioned + logged in), returns False.
    """
    if not is_auth_enabled():
        return True
    if _first_run_onboarding_open():
        return True
    return _members_enabled_no_storage()


def _members_flag_from_config() -> bool:
    """Best-effort read of members.enabled without requiring agent imports."""
    try:
        if _multi_user_members_enabled():
            return True
    except Exception:
        pass
    try:
        from api.config import _get_config_path
        import yaml

        path = _get_config_path()
        if not path.exists():
            return False
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        members = raw.get("members") if isinstance(raw.get("members"), dict) else {}
        return bool(members.get("enabled"))
    except Exception:
        return False


def build_login_context(handler, parsed) -> dict:
    """Public login page context (legacy vs multi_user — mutually exclusive)."""
    from api.members import agent_membership_available, resolve_member_id

    webui_auth = is_auth_enabled()
    webui_logged_in = False
    if webui_auth:
        cv = parse_cookie(handler)
        webui_logged_in = bool(cv and verify_session(cv))

    mode = "legacy"
    members_block: dict = {"enabled": False}
    actor: str | None = None
    agent_ok = agent_membership_available()

    # W-5 batch 3: gateway chain takes precedence — the gateway members BFF
    # IS the multi-user authority; the team package is not needed.  Mode is
    # always multi_user when the gateway surface is reachable (system
    # capability, not login state).
    from api.gateway_members_client import gateway_chain_usable, gateway_members_enabled

    if gateway_members_enabled() and gateway_chain_usable():
        mode = "multi_user"
        # Resolve actor from the gateway member token cookie (if present).
        from http.cookies import SimpleCookie

        cookies = SimpleCookie(handler.headers.get("Cookie", ""))
        token = cookies.get("intellect_member_session")
        token_value = token.value.strip() if token else ""
        actor = None
        display_name = None
        if token_value.startswith("imt_"):
            from api.gateway_members_client import member_me

            me = member_me(token_value)
            if me:
                actor = me.get("id")
                display_name = me.get("display_name")
        return {
            "mode": mode,
            "webui_auth_enabled": webui_auth,
            "webui_logged_in": webui_logged_in,
            "member_logged_in": bool(actor),
            "actor_member_id": actor,
            "actor_display_name": display_name,
            "show_local_dev_form": False,
            "login_complete": bool(actor),
            "agent_available": True,
            "members": {
                "enabled": True,
                "gateway": True,
                "teams_enabled": False,
                "oauth_enabled": False,
            },
        }

    if agent_ok:
        from agent.membership import is_members_enabled
        from api.members import get_status, load_members_config

        config = load_members_config()
        if is_members_enabled(config):
            mode = "multi_user"
            status = get_status(handler, parsed)
            actor = status.get("actor_member_id")
            # Login/register must only offer providers that can actually start
            # a flow. The full list (including is_ready=false entries) is used
            # by the members identity panel so it can explain why a provider
            # cannot be bound; clickable login buttons must stay ready-only.
            ready_providers = _ready_login_providers(status.get("oauth_providers"))
            members_block = {
                "enabled": True,
                "teams_enabled": bool(status.get("teams_enabled")),
                "oauth_enabled": bool(status.get("oauth_enabled")),
                "oauth_required": bool(status.get("oauth_required")),
                "oauth_providers": ready_providers,
                "oauth_callback_uri": status.get("oauth_callback_uri"),
                # 登录页自动跳转决策字段：必须透传，否则前端 autoReady 恒为 false
                # （login.js 只读 members.*，且内嵌上下文优先于接口回源）。
                "oauth_auto_redirect": bool(status.get("oauth_auto_redirect")),
                "oauth_default_provider": str(
                    status.get("oauth_default_provider") or ""
                ),
                "oauth_auto_ready": bool(status.get("oauth_auto_ready")),
            }
    else:
        members_block["agent_available"] = False
        if _members_flag_from_config():
            members_block["enabled"] = True
            members_block["config_enabled"] = True

    show_local = False  # local dev picker is not used in multi-user mode
    ready = False
    if mode == "legacy":
        ready = (not webui_auth) or webui_logged_in
    else:
        ready = bool(actor)

    return {
        "mode": mode,
        "webui_auth_enabled": webui_auth,
        "webui_logged_in": webui_logged_in,
        "member_logged_in": bool(actor),
        "actor_member_id": actor,
        "show_local_dev_form": show_local,
        "login_complete": ready,
        "agent_available": agent_ok,
        "members": members_block,
    }


def _ready_login_providers(providers) -> list[dict]:
    """Return providers that can actually start a login flow.

    Providers without an ``is_ready`` flag are treated as ready for backward
    compatibility with older backend payloads.
    """
    if not providers:
        return []
    return [p for p in providers if p.get("is_ready", True)]


def build_register_context(handler, parsed) -> dict:
    """Public register page context (multi-user registration)."""
    from api.members import local_registration_requires_approval, load_members_config

    ctx = build_login_context(handler, parsed)
    ctx["registration_open"] = ctx.get("mode") == "multi_user"
    if ctx["registration_open"]:
        config = load_members_config()
        local_enabled = local_registration_requires_approval(config)
        ctx["local_registration_requires_approval"] = local_enabled
        default_tab = "local" if local_enabled else "oauth"
        ctx["register_default_tab"] = default_tab
    return ctx


def parse_cookie(handler) -> str | None:
    """Extract the auth cookie from the request headers."""
    cookie_header = handler.headers.get('Cookie', '')
    if not cookie_header:
        return None
    cookie = http.cookies.SimpleCookie()
    try:
        cookie.load(cookie_header)
    except http.cookies.CookieError:
        return None
    morsel = cookie.get(COOKIE_NAME)
    return morsel.value if morsel else None


def check_auth(handler, parsed) -> bool:
    """Check if request is authorized. Returns True if OK.
    If not authorized, sends 401 (API) or 302 redirect (page) and returns False."""
    if not is_auth_enabled():
        return True
    # During the first-run window (multi-user enabled, storage configured, but no
    # provisioned owner exists yet), /login and /register are meaningless — no
    # owner exists to authenticate against.  Redirect to / so the onboarding
    # wizard can guide the user through setup.
    # Gate with a cheap path check before calling _first_run_onboarding_open() to
    # avoid the config + cache overhead on the hot path for every other request.
    if parsed.path in ('/login', '/register'):
        _skip_env = os.environ.get("INTELLECT_WEBUI_SKIP_ONBOARDING", "").strip()
        _skip_requested = _skip_env in {"1", "true", "yes"}
        if _first_run_onboarding_open() and not _skip_requested:
            handler.send_response(302)
            # 请求进入认证层前已经剥离了 INTELLECT_BASE_PATH，因此 parsed.path
            # 只包含内部路由。返回给浏览器的 Location 必须重新拼回公开前缀，
            # 否则 /intellect/login 会被重定向到宿主站点根目录 /。
            handler.send_header('Location', public_path('/'))
            handler.end_headers()
            return False
    # Public paths don't require auth
    if parsed.path in PUBLIC_PATHS or parsed.path.startswith('/static/') or parsed.path.startswith('/session/static/'):
        return True
    if parsed.path.startswith('/api/health/'):
        return True
    if parsed.path.startswith('/api/members/oauth/'):
        return True
    if parsed.path == '/api/members/redeem':
        return True
    if parsed.path.startswith('/api/members/register') or parsed.path == '/api/members/login':
        return True
    # Localhost member-picker login (POST): creates a member session without a
    # prior session, so it must bypass the auth gate like /api/members/login.
    # The POST handler is loopback-gated (is_loopback_client). DELETE is left
    # auth-gated — it ends a member's DB session and must not be reachable by
    # an unauthenticated client.
    if parsed.path == '/api/members/session' and handler.command == 'POST':
        return True
    # First-run: members enabled in config but the storage database is not yet
    # reachable (e.g. PostgreSQL not running, role not created).  bind_request_member_context
    # sets a thread-local flag when it fails to open the member store.  Treat
    # this identically to the "no owner exists" window below so the onboarding
    # wizard can guide the user through database setup.  We check this BEFORE
    # _first_run_onboarding_open() to avoid a redundant (and doomed) DB connection
    # attempt inside _cached_owner_exists().
    try:
        from api.members import is_members_db_unavailable
    except ImportError:
        pass
    else:
        if is_members_db_unavailable():
            if parsed.path in ('/',):
                return True
            if parsed.path.startswith('/static/') or parsed.path.startswith('/session/static/'):
                return True
            # Read-only API paths the frontend needs during boot.  No sensitive
            # data exists yet and write endpoints are not needed (onboarding
            # wizard handles setup through its own paths below).
            if parsed.path in _READ_ONLY_API_PATHS:
                return True
    # Members enabled but storage not yet configured — the earliest stage of
    # first-run.  The DB doesn't exist, so no sensitive data and no owner.
    # Allow onboarding paths + read-only APIs so the wizard can guide DB setup.
    if _members_enabled_no_storage():
        if parsed.path in ('/',):
            return True
        if parsed.path.startswith('/static/') or parsed.path.startswith('/session/static/'):
            return True
        if parsed.path in _ONBOARDING_PATHS or parsed.path in _READ_ONLY_API_PATHS:
            return True
    # First-run onboarding window: when multi-user is enabled but no
    # provisioned owner exists yet, allow the paths the onboarding wizard
    # needs (API endpoints, settings, root HTML, and /api/members/status
    # which is called by fetchMembersStatus/refreshMemberChrome during boot).
    if _first_run_onboarding_open():
        if parsed.path in ('/',):
            return True
        if parsed.path.startswith('/static/') or parsed.path.startswith('/session/static/'):
            return True
        if parsed.path in _ONBOARDING_PATHS or parsed.path in _READ_ONLY_API_PATHS:
            return True

    # Multi-user: member OAuth / redeem session satisfies the WebUI gate (production).
    if _multi_user_members_enabled():
        try:
            from api.members import resolve_member_id

            if resolve_member_id(handler, parsed):
                return True
        except Exception:
            pass
    # Check session cookie
    cookie_val = parse_cookie(handler)
    if cookie_val and verify_session(cookie_val):
        return True
    # Not authorized
    if parsed.path.startswith('/api/'):
        body = (
            b'{"error":{"code":"authentication_required",'
            b'"message":"Authentication required"}}'
        )
        handler.send_response(401)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Content-Length', str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    else:
        handler.send_response(302)
        # Pass the original path as ?next= so login.js redirects back after auth.
        # SECURITY/CORRECTNESS: the inner `?` and `&` MUST be percent-encoded
        # when stuffed into the outer `?next=` parameter, otherwise:
        #   (a) multi-param query strings get truncated at the first inner `&`
        #       (e.g. `/api/sessions?limit=50&offset=0` would round-trip as
        #       just `/api/sessions?limit=50` after the browser parses the
        #       outer URL — `offset=0` becomes a separate top-level query
        #       parameter that the login page ignores).
        #   (b) attacker-controlled paths could inject a second `next=`
        #       parameter; per RFC 3986 the duplicate behaviour is undefined
        #       and parsers diverge (Python's parse_qs returns last-match,
        #       URLSearchParams returns first-match), opening a query-pollution
        #       footgun even though _safeNextPath() rejects most malicious
        #       shapes downstream.
        # Encoding the entire `path?query` blob with quote(safe='/') turns
        # `?` → `%3F` and `&` → `%26`, so the outer parameter holds exactly
        # one path-with-query string and `searchParams.get('next')` returns
        # the full original URL (the browser auto-decodes once).
        # (Opus pre-release advisor finding for v0.50.258.)
        from api.helpers import login_redirect_location

        handler.send_header('Location', login_redirect_location(parsed))
        handler.end_headers()
    return False


def _is_secure_context(handler=None) -> bool:
    """Return True if cookies should carry the Secure flag.

    Behaviour is overridable via INTELLECT_WEBUI_SECURE env var for
    reverse-proxy setups where TLS terminates at a frontend proxy
    (nginx, Cloudflare, etc.) and Python only sees plain HTTP.
    1/true/yes → force Secure on; 0/false/no → force Secure off.
    When unset, fall back to heuristics: direct TLS socket (getpeercert)
    or X-Forwarded-Proto header from the request.

    .. warning::
       The ``X-Forwarded-Proto`` header is only trustworthy when a
       reverse proxy (nginx, Cloudflare, etc.) is deployed in front
       of the application.  Without a proxy, any client can forge the
       header and cause the Secure flag to be set on plain HTTP.
    """
    env = os.getenv('INTELLECT_WEBUI_SECURE', '').strip().lower()
    if env in ('1', 'true', 'yes'):
        return True
    if env in ('0', 'false', 'no'):
        return False
    if handler is not None:
        if getattr(handler.request, 'getpeercert', None) is not None:
            return True
        if handler.headers.get('X-Forwarded-Proto', '') == 'https':
            return True
    return False


def set_auth_cookie(handler, cookie_value) -> None:
    """设置认证 Cookie，并清理切换子路径部署前遗留的根路径 Cookie。"""
    for line in webui_auth_cookie_lines(handler, cookie_value):
        handler.send_header('Set-Cookie', line)


def webui_auth_cookie_line(handler, cookie_value: str) -> str:
    """生成 WebUI 会话 Cookie，并限制在当前公开挂载路径内。"""
    cookie = http.cookies.SimpleCookie()
    cookie[COOKIE_NAME] = cookie_value
    cookie[COOKIE_NAME]['httponly'] = True
    cookie[COOKIE_NAME]['samesite'] = 'Lax'
    cookie[COOKIE_NAME]['path'] = cookie_path()
    cookie[COOKIE_NAME]['max-age'] = str(_resolve_session_ttl())
    if _is_secure_context(handler):
        cookie[COOKIE_NAME]['secure'] = True
    return cookie[COOKIE_NAME].OutputString()


def webui_auth_cookie_lines(handler, cookie_value: str) -> list[str]:
    """返回认证响应需要发送的全部 Set-Cookie 行。

    从旧的根路径部署迁移到子路径时，浏览器可能同时保存 ``Path=/`` 与
    ``Path=/intellect`` 的同名 Cookie。先让历史根 Cookie 过期，再写入当前路径
    Cookie，可以避免服务端收到两个同名值后依赖不稳定的请求头顺序。
    """
    lines: list[str] = []
    if cookie_path() != '/':
        legacy = http.cookies.SimpleCookie()
        legacy[COOKIE_NAME] = ''
        legacy[COOKIE_NAME]['httponly'] = True
        legacy[COOKIE_NAME]['path'] = '/'
        legacy[COOKIE_NAME]['max-age'] = '0'
        lines.append(legacy[COOKIE_NAME].OutputString())
    lines.append(webui_auth_cookie_line(handler, cookie_value))
    return lines


def clear_auth_cookie(handler) -> None:
    """清除与当前挂载路径对应的 WebUI 会话 Cookie。"""
    cookie = http.cookies.SimpleCookie()
    cookie[COOKIE_NAME] = ''
    cookie[COOKIE_NAME]['httponly'] = True
    cookie[COOKIE_NAME]['path'] = cookie_path()
    cookie[COOKIE_NAME]['max-age'] = '0'
    handler.send_header('Set-Cookie', cookie[COOKIE_NAME].OutputString())
    if cookie_path() != '/':
        # 退出时同时删除历史根路径 Cookie；仅删除 /intellect 无法覆盖旧版本写入的
        # Path=/ Cookie，后者会在下次请求中继续携带并造成身份歧义。
        legacy = http.cookies.SimpleCookie()
        legacy[COOKIE_NAME] = ''
        legacy[COOKIE_NAME]['httponly'] = True
        legacy[COOKIE_NAME]['path'] = '/'
        legacy[COOKIE_NAME]['max-age'] = '0'
        handler.send_header('Set-Cookie', legacy[COOKIE_NAME].OutputString())
