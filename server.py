"""
Intellect Web UI -- Main server entry point.
Thin routing shell: imports Handler, delegates to api/routes.py, runs server.
All business logic lives in api/*.
"""
import logging
import os
import re
import socket
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ── Test-mode network isolation ─────────────────────────────────────────────
# When `INTELLECT_WEBUI_TEST_NETWORK_BLOCK=1` is set in the environment, refuse
# outbound socket connections to anything that is not loopback / RFC1918 /
# link-local / reserved-TLD. This catches accidental real outbound (forgotten
# mocks, leaked credentials triggering SDK init, new code paths bypassing an
# existing mock) so the test suite stays hermetic and fast.
#
# tests/conftest.py sets this env var on every test_server subprocess so the
# server.py-side network isolation matches the pytest-process-side isolation
# already installed there.
#
# A test that legitimately needs real outbound spawns the server with the env
# var unset (no current callers — every test_server-using test should be
# mockable).
if os.environ.get("INTELLECT_WEBUI_TEST_NETWORK_BLOCK", "").strip() in ("1", "true", "yes"):
    _REAL_CREATE_CONN = socket.create_connection
    _REAL_SOCK_CONNECT = socket.socket.connect

    import re as _re

    def _re_match_unique_local_ipv6(h):
        """Match IPv6 fc00::/7 (canonical syntax). Tighter than startswith('fc')
        so we don't mistakenly classify hostnames like 'food.example.com' as local."""
        return bool(_re.match(r"^f[cd][0-9a-f]{0,2}:", h))

    def _addr_is_local(host):
        if not isinstance(host, str):
            return False
        h = host.strip().lower()
        if not h:
            return False
        # IPv6 unique-local fc00::/7: require hex pair + colon to avoid
        # matching hostnames like "food.example.com" or "fdsa.test".
        if h in ("::1", "0:0:0:0:0:0:0:1") or h.startswith("fe80:") or _re_match_unique_local_ipv6(h):
            return True
        if h == "localhost" or h.endswith(".localhost"):
            return True
        if h.endswith(".local") or h.endswith(".test") or h.endswith(".invalid"):
            return True
        if h == "example.com" or h.endswith(".example.com"):
            return True
        if h == "example.net" or h.endswith(".example.net"):
            return True
        if h == "example.org" or h.endswith(".example.org"):
            return True
        if h.endswith(".example"):
            return True
        if h and h[0].isdigit() and h.count(".") == 3:
            try:
                o1, o2, o3, o4 = [int(p) for p in h.split(".")]
            except ValueError:
                return False
            if o1 == 127:
                return True
            if o1 == 10:
                return True
            if o1 == 192 and o2 == 168:
                return True
            if o1 == 172 and 16 <= o2 <= 31:
                return True
            if o1 == 169 and o2 == 254:
                return True
            if o1 == 203 and o2 == 0 and o3 == 113:
                return True
        return False

    def _blocked_create_connection(address, *a, **kw):
        try:
            host = address[0]
        except (TypeError, IndexError):
            host = ""
        if _addr_is_local(host):
            return _REAL_CREATE_CONN(address, *a, **kw)
        raise OSError(
            f"intellect test network isolation (server.py): outbound to {address!r} blocked"
        )

    def _blocked_socket_connect(self, address):
        try:
            host = address[0]
        except (TypeError, IndexError):
            host = ""
        if _addr_is_local(host):
            return _REAL_SOCK_CONNECT(self, address)
        raise OSError(
            f"intellect test network isolation (server.py): socket.connect to {address!r} blocked"
        )

    socket.create_connection = _blocked_create_connection
    socket.socket.connect = _blocked_socket_connect


try:
    import resource
except ImportError:  # pragma: no cover - resource is Unix-only
    resource = None
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_CSP_CONNECT_BASE = (
    "'self' http://127.0.0.1:* http://localhost:* "
    "ws://127.0.0.1:* ws://localhost:*"
)
_CSP_EXTRA_CONNECT_RE = re.compile(
    r"^(?:https?|wss?)://(?:\*\.)?[A-Za-z0-9._~-]+(?::(?P<port>\d{1,5}|\*))?$"
)


def _valid_csp_extra_connect_source(source: str) -> bool:
    # Backward-compatible helper; validation lives in api.csp (SEC-2).
    match = _CSP_EXTRA_CONNECT_RE.fullmatch(source)
    if not match:
        return False
    port = match.group("port")
    if not port or port == "*":
        return True
    try:
        return 1 <= int(port) <= 65535
    except ValueError:
        return False


def _csp_extra_connect_src() -> str:
    from api.csp import csp_connect_extra_sources

    sources = csp_connect_extra_sources()
    return (" " + " ".join(sources)) if sources else ""


def _build_csp_report_only_policy() -> str:
    from api.csp import build_report_only_policy

    return build_report_only_policy()

from api.auth import check_auth
from api.config import (
    BASE_PATH,
    HOST,
    PORT,
    STATE_DIR,
    SESSION_DIR,
    DEFAULT_WORKSPACE,
    public_path,
    strip_base_path,
)
from api.helpers import j, get_profile_cookie, _CLIENT_DISCONNECT_ERRORS
from api.profiles import set_request_profile, clear_request_profile
from api.routes import handle_delete, handle_get, handle_patch, handle_post, handle_put
from api.session_visibility import SessionAccessDenied
from api.startup import auto_install_agent_deps, fix_credential_permissions
from api.updates import WEBUI_VERSION


class QuietHTTPServer(ThreadingHTTPServer):
    """Custom HTTP server that silently handles common network errors."""
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 128
    timeout = 10

    def __init__(self, *args, **kwargs):
        server_address = args[0] if args else kwargs.get('server_address', None)
        if server_address and ':' in server_address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(*args, **kwargs)
        self.accept_loop_requests_total = 0
        self.accept_loop_last_request_at = 0.0

    def _handle_request_noblock(self):
        """Record accept-loop progress before dispatching a request handler.

        A process can be alive and still stop accepting/dispatching requests.
        Exposing this heartbeat on /health gives supervisors and watchdogs a
        cheap signal that the accept loop is still moving.

        Note: this method is called only from the single ``serve_forever()``
        thread in CPython socketserver, so the un-locked ``+=`` increment is
        safe — there is no other thread mutating these counters. The /health
        readers may see a stale value momentarily but never an inconsistent
        one (Python int reads are atomic). Per Opus advisor on stage-297.
        """
        self.accept_loop_requests_total += 1
        self.accept_loop_last_request_at = time.time()
        return super()._handle_request_noblock()
    
    def handle_error(self, request, client_address):
        """Override to suppress logging for common client disconnect errors."""
        exc_type, exc_value, _ = sys.exc_info()
        
        # Silently ignore common connection errors caused by client disconnects
        if exc_type in _CLIENT_DISCONNECT_ERRORS:
            return
        
        # Also handle socket errors that indicate client disconnect
        if issubclass(exc_type, OSError):
            # errno 54 is Connection reset by peer on macOS/BSD
            # errno 104 is Connection reset by peer on Linux
            if getattr(exc_value, 'errno', None) in (32, 54, 104, 110):  # EPIPE, ECONNRESET, ETIMEDOUT
                return
        
        # For other errors, use default logging
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    # HTTP/1.1 enables keep-alive connection reuse — major latency win on
    # high-RTT links where every saved TCP handshake is 2×RTT. Each response
    # MUST declare framing (Content-Length, Transfer-Encoding: chunked, or
    # Connection: close) so the client knows where the message ends. Helpers
    # j()/t() emit Content-Length; SSE/streaming endpoints emit
    # Connection: close because the body has no terminator. See PR notes.
    protocol_version = "HTTP/1.1"
    timeout = 30  # seconds — kills idle/incomplete connections to prevent thread exhaustion
    
    def setup(self):
        """Set socket options for each accepted connection."""
        super().setup()
        # TCP_NODELAY — universal, disables Nagle for HTTP latency
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        # SO_KEEPALIVE — universal master switch (must be set before timing params)
        try:
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass
        # Per-platform timing parameters
        if hasattr(socket, 'TCP_KEEPIDLE'):  # Linux
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 10)
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 5)
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)
            except OSError:
                pass
        elif hasattr(socket, 'TCP_KEEPALIVE'):  # macOS
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPALIVE, 10)
            except OSError:
                pass
    _ver_suffix = WEBUI_VERSION.removeprefix('v')
    server_version = ('IntellectWebUI/' + _ver_suffix) if _ver_suffix != 'unknown' else 'IntellectWebUI'
    @classmethod
    def csp_report_only_policy(cls) -> str:
        # CSP 的 report-uri 不受 HTML <base> 标签影响，因此必须在响应时显式拼接
        # 部署前缀，不能依赖浏览器对相对地址的解析。
        return _build_csp_report_only_policy().replace(
            "report-uri /api/csp-report",
            f"report-uri {public_path('/api/csp-report', BASE_PATH)}",
        )

    @classmethod
    def csp_report_to(cls) -> str:
        """生成与当前公开路由一致的 Report-To JSON 响应头。"""
        import json as _json

        return _json.dumps(
            {
                "group": "csp-endpoint",
                "max_age": 10886400,
                "endpoints": [
                    {"url": public_path("/api/csp-report", BASE_PATH)}
                ],
            },
            separators=(",", ":"),
        )

    def end_headers(self) -> None:
        self.send_header("Content-Security-Policy-Report-Only", self.csp_report_only_policy())
        self.send_header("Report-To", self.csp_report_to())
        super().end_headers()

    def log_message(self, fmt, *args): pass  # suppress default Apache-style log

    def log_request(self, code: str='-', size: str='-') -> None:
        """Structured JSON logs for each request."""
        import json as _json
        duration_ms = round((time.time() - getattr(self, '_req_t0', time.time())) * 1000, 1)
        remote = '-'
        try:
            if getattr(self, 'client_address', None):
                remote = str(self.client_address[0])
        except Exception:
            remote = '-'
        forwarded_for = None
        try:
            forwarded_for = (self.headers.get('X-Forwarded-For') or '').split(',')[0].strip() or None
        except Exception:
            forwarded_for = None
        record_data = {
            'ts': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'remote': remote,
            'method': getattr(self, 'command', None) or '-',
            # 路由处理时 self.path 会被改写为内部根路径；日志保留客户端真实请求，
            # 这样排查反向代理和前缀配置问题时不会丢失最关键的信息。
            'path': getattr(self, '_external_path', None) or getattr(self, 'path', None) or '-',
            'status': int(code) if str(code).isdigit() else code,
            'ms': duration_ms,
        }
        if forwarded_for:
            record_data['forwarded_for'] = forwarded_for
        record = _json.dumps(record_data)
        print(f'[webui] {record}', flush=True)

    def _prepare_base_path_request(self):
        """校验公开挂载路径，并把合法请求改写为现有路由表使用的根路径。

        业务路由仍然只认识 ``/api/...``、``/static/...`` 等内部路径；所有 HTTP
        方法都先经过这里，因此 API、SSE、静态资源、PWA 和健康检查天然共享同一
        套前缀规则。开启挂载后不接受无前缀请求，避免代理配置错误时意外暴露第二
        套根路由。
        """
        self._external_path = self.path
        parsed = urlparse(self.path)

        # 挂载根必须带尾斜杠，否则浏览器会把相对资源解析到站点根目录。保留查询串
        # 能确保书签或代理附加的参数在规范化跳转后不丢失。
        if BASE_PATH and parsed.path == BASE_PATH:
            location = public_path("/", BASE_PATH)
            if parsed.query:
                location += "?" + parsed.query
            self.send_response(308)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None

        internal_path = strip_base_path(parsed.path, BASE_PATH)
        if internal_path is None:
            j(self, {'error': 'not found'}, status=404)
            return None

        # 仅替换 URL 的 path 部分，完整保留查询串。self.path 同步改写是为了兼容
        # 少量直接读取 handler.path 的旧代码；后续统一使用返回的 ParseResult。
        self.path = parsed._replace(path=internal_path).geturl()
        return urlparse(self.path)

    def do_GET(self) -> None:
        self._req_t0 = time.time()
        # Per-request profile context from cookie (issue #798)
        cookie_profile = get_profile_cookie(self)
        if cookie_profile:
            set_request_profile(cookie_profile)
        try:
            from api.members import (
                bind_request_member_context,
                check_member_access,
                clear_request_member_context,
                maybe_redirect_oauth_canonical_host,
            )
            parsed = self._prepare_base_path_request()
            if parsed is None:
                return
            if maybe_redirect_oauth_canonical_host(self, parsed):
                return
            if parsed.path.startswith('/static/') or parsed.path.startswith('/api/health/'):
                result = handle_get(self, parsed)
                if result is False:
                    return j(self, {'error': 'not found'}, status=404)
                return
            
            bind_request_member_context(self, parsed)
            if not check_auth(self, parsed): return
            if not check_member_access(self, parsed): return
            result = handle_get(self, parsed)
            if result is False:
                if parsed.path.startswith('/api/'):
                    return j(self, {'error': 'not found'}, status=404)
                else:
                    static_root = os.path.join(os.path.dirname(__file__), 'static')
                    index_path = os.path.join(static_root, 'index.html')
                    if os.path.exists(index_path):
                        with open(index_path, 'rb') as f:
                            # 未命中明确页面路由时仍可能进入前端客户端路由。至少注入
                            # 公共前缀，确保该兜底页面不会把资源请求发送到站点根目录。
                            import json as _json
                            content = f.read().replace(
                                b"__INTELLECT_BASE_PATH_JSON__",
                                _json.dumps(BASE_PATH).encode("utf-8"),
                            )
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/html; charset=utf-8')
                        self.send_header('Content-Length', len(content))
                        self.end_headers()
                        self.wfile.write(content)
                        return
                    else:
                        return j(self, {'error': 'not found'}, status=404)
        except _CLIENT_DISCONNECT_ERRORS:
            # The browser/client closed the socket while we were writing the
            # response. This is expected for probes, tab closes, and SSE
            # reconnect races; do not convert it into a misleading server 500.
            return
        except SessionAccessDenied:
            j(self, {'error': {'code': 'session_not_found', 'message': 'Session not found'}}, status=404)
            return
        except Exception:
            print(f'[webui] ERROR {self.command} {self.path}\n' + traceback.format_exc(), flush=True)
            try:
                j(self, {'error': 'Internal server error'}, status=500)
            except _CLIENT_DISCONNECT_ERRORS:
                # Client disconnected while we were sending the 500 — nothing to do.
                pass
            except Exception:
                # Unexpected failure while sending the error response itself.
                # Log it so we know something is wrong with our error handler.
                traceback.print_exc()
        finally:
            clear_request_member_context()
            clear_request_profile()

    def _handle_write(self, route_func) -> None:
        self._req_t0 = time.time()
        # Reset per-request body-drain flag. On keep-alive connections the handler
        # object is reused across requests; without this reset, a prior request's
        # _body_drained=True causes drain_body() to no-op and leak POST bodies
        # into the next request on the same connection (501 Unsupported method).
        self._body_drained = False
        # Reset per-request body cache for the same reason: read_body() caches
        # the parsed JSON on the handler, and without this reset a prior
        # request's body is returned to every subsequent POST on the same
        # connection (all writes silently target the first request's URI).
        self._body_cache = None
        # Per-request profile context from cookie (issue #798)
        cookie_profile = get_profile_cookie(self)
        if cookie_profile:
            set_request_profile(cookie_profile)
        try:
            parsed = self._prepare_base_path_request()
            if parsed is None:
                from api.helpers import drain_body
                drain_body(self)
                return
            # Stage-346 Opus SHOULD-FIX defense-in-depth: scope the CSP-report
            # auth carve-out to POST only. The endpoint is intentionally
            # unauthenticated (browsers omit cookies on CSP reports), but the
            # carve-out should not extend to PATCH/DELETE on that path even
            # though they currently fail through CSRF/routing fallthrough.
            _is_csp_report_post = (
                parsed.path == "/api/csp-report" and self.command == "POST"
            )
            from api.members import bind_request_member_context, check_member_access, clear_request_member_context
            if not _is_csp_report_post:
                # 浏览器的 CSP 上报不会携带可靠的登录上下文。该端点既然明确绕过
                # 认证，也必须跳过成员上下文解析，否则成员依赖缺失或 Cookie 冲突
                # 会在到达收集器前产生 500，导致前缀部署下的安全报告全部丢失。
                bind_request_member_context(self, parsed)
                if not check_auth(self, parsed):
                    from api.helpers import drain_body
                    drain_body(self)
                    return
                if not check_member_access(self, parsed):
                    from api.helpers import drain_body
                    drain_body(self)
                    return
            result = route_func(self, parsed)
            if result is False:
                return j(self, {'error': 'not found'}, status=404)
        except _CLIENT_DISCONNECT_ERRORS:
            # The browser/client closed the socket while we were writing the
            # response. This is expected for probes, tab closes, and SSE
            # reconnect races; do not convert it into a misleading server 500.
            # Drain any unread body so keep-alive connections are not corrupted.
            from api.helpers import drain_body
            drain_body(self)
            return
        except SessionAccessDenied:
            from api.helpers import drain_body
            drain_body(self)
            j(self, {'error': {'code': 'session_not_found', 'message': 'Session not found'}}, status=404)
            return
        except Exception as e:
            from api.helpers import drain_body
            drain_body(self)
            print(f'[webui] ERROR {self.command} {self.path}\n' + traceback.format_exc(), flush=True)
            try:
                j(self, {'error': 'Internal server error'}, status=500)
            except _CLIENT_DISCONNECT_ERRORS:
                # Client disconnected while we were sending the 500 — nothing to do.
                pass
            except Exception:
                # Unexpected failure while sending the error response itself.
                # Log it so we know something is wrong with our error handler.
                traceback.print_exc()
        finally:
            from api.helpers import drain_body
            drain_body(self)
            drained = getattr(self, '_body_drained', False)
            if not drained:
                self.close_connection = True
            clear_request_member_context()
            clear_request_profile()

    def do_POST(self) -> None:
        self._handle_write(handle_post)

    def do_PUT(self) -> None:
        self._handle_write(handle_put)

    def do_PATCH(self) -> None:
        self._handle_write(handle_patch)

    def do_OPTIONS(self) -> None:
        """Handle CORS preflight requests."""
        self._req_t0 = time.time()
        parsed = self._prepare_base_path_request()
        if parsed is None:
            return
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_DELETE(self) -> None:
        self._handle_write(handle_delete)


def _raise_fd_soft_limit(target: int = 4096) -> dict:
    """Best-effort raise of RLIMIT_NOFILE for persistent WebUI hosts.

    macOS launchd jobs often start with a 256 soft limit. If a future FD leak
    regresses, that low ceiling turns a leak into a hard HTTP wedge quickly.
    Raising the soft limit does not hide leaks; it buys enough headroom for
    diagnostics and watchdog recovery.
    """
    if resource is None:
        return {"status": "unsupported"}
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    except Exception as exc:
        return {"status": "error", "error": str(exc)}

    # On Unix, RLIM_INFINITY is commonly a large int; keep the logic explicit
    # so tests can use ordinary integers without depending on platform values.
    desired = int(target)
    if hard not in (-1, getattr(resource, "RLIM_INFINITY", object())):
        desired = min(desired, int(hard))
    if soft >= desired:
        return {"status": "unchanged", "soft": soft, "hard": hard}
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (desired, hard))
    except Exception as exc:
        return {"status": "error", "soft": soft, "hard": hard, "error": str(exc)}
    return {"status": "raised", "soft": desired, "hard": hard, "previous_soft": soft}


def _ensure_pg_schema_once() -> bool:
    """Run PostgreSQL schema init once at startup, before the server accepts
    requests.  Uses a file lock so concurrent workers (multi-process mode)
    do not race on DDL.  Returns True if schema init ran (or was already
    done), False if PostgreSQL is not configured."""
    import json

    from api.config import STATE_DIR as _state_dir

    _failed_marker = _state_dir / ".pg_schema_init_failed"
    if _failed_marker.exists():
        print(
            "[startup] WARNING: PostgreSQL schema init FAILED on a previous "
            "startup — the server is running with per-request DDL fallback. "
            f"Check PostgreSQL connectivity and remove {_failed_marker} to "
            "silence this warning.", flush=True,
        )

    # Only applicable when PostgreSQL is configured as the storage backend.
    try:
        from intellect_cli.config import load_config as _load_intellect_config
        from agent.membership import is_members_enabled as _is_members_enabled
        _cfg = _load_intellect_config()
        _storage = _cfg.get("storage", {}) if isinstance(_cfg, dict) else {}
        if _storage.get("backend") != "postgresql":
            return False  # SQLite — nothing to do
    except Exception:
        return False  # Intellect not importable — nothing to do

    # fcntl is Unix-only; skip file-locking on Windows and proceed with
    # per-request DDL fallback (which is idempotent).
    try:
        import fcntl
    except ImportError:
        print("[startup] fcntl unavailable on this platform — skipping PG schema init file lock.", flush=True)
        return True

    _lock_path = _state_dir / ".pg_schema_init.lock"
    _state_dir.mkdir(parents=True, exist_ok=True)
    try:
        _lock_fd = open(str(_lock_path), "w")
        fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, IOError):
        # Another process is already initialising — wait for it
        print("[startup] PostgreSQL schema init in progress (another worker), waiting...", flush=True)
        try:
            fcntl.flock(_lock_fd, fcntl.LOCK_EX)  # blocking wait
            print("[startup] PostgreSQL schema init lock acquired.", flush=True)
        except Exception:
            # If we still can't lock, proceed anyway — per-request DDL is idempotent
            print("[startup] WARNING: Could not acquire schema init lock, proceeding.", flush=True)
            return True

    try:
        from agent.storage.postgres_backend import init_postgresql_schema as _init_schema
        import time as _time
        _dsn = _storage.get("postgresql", {}).get("dsn", "") if isinstance(_storage, dict) else ""
        _t0 = _time.time()
        _init_schema(dsn=_dsn, config=_cfg, update_config=False, verify_only=False)
        # Clear any failure marker from a previous failed startup
        try:
            _failed_marker.unlink(missing_ok=True)
        except Exception:
            pass
        _elapsed = _time.time() - _t0
        # Count tables created for visibility
        try:
            import psycopg2
            _pg_dsn = _dsn or _storage.get("postgresql", {}).get("dsn", "")
            if _pg_dsn:
                _pg = psycopg2.connect(_pg_dsn)
                _cur = _pg.cursor()
                _cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
                _n = _cur.fetchone()[0]
                _cur.close(); _pg.close()
                print(f"[startup] PostgreSQL schema initialized ({_n} tables, {_elapsed*1000:.0f}ms).", flush=True)
            else:
                print(f"[startup] PostgreSQL schema initialized ({_elapsed*1000:.0f}ms).", flush=True)
        except Exception:
            print(f"[startup] PostgreSQL schema initialized ({_elapsed*1000:.0f}ms).", flush=True)
        return True
    except Exception as e:
        print(f"[startup] WARNING: PostgreSQL schema init failed: {e}", flush=True)
        print("[startup] Falling back to per-request DDL (idempotent).", flush=True)
        # Write a persistent marker so the warning survives restarts.
        # Remove this marker once PostgreSQL connectivity is restored and
        # the server completes a successful schema init.
        try:
            _state_dir.mkdir(parents=True, exist_ok=True)
            _failed_marker.write_text(
                json.dumps({"ts": _time.time(), "error": str(e)})
            )
        except Exception:
            pass
        return True  # not fatal — per-request DDL is idempotent


def main() -> None:
    from api.config import print_startup_config, verify_intellect_imports, _INTELLECT_FOUND, agent_backend
    from api.helpers import install_log_redaction

    # P1-1a: scrub credentials from every log record before it reaches any
    # handler. Must run before startup logging (config print, recovery, HA).
    install_log_redaction()

    print_startup_config()

    fd_limit = _raise_fd_soft_limit()
    if fd_limit.get("status") == "raised":
        print(
            f"[ok] Raised file descriptor soft limit "
            f"{fd_limit.get('previous_soft')} -> {fd_limit.get('soft')}",
            flush=True,
        )
    elif fd_limit.get("status") == "error":
        print(f"[!!] WARNING: Could not raise file descriptor limit: {fd_limit.get('error')}", flush=True)

    # Fix sensitive file permissions before doing anything else
    fix_credential_permissions()

    # W4b / T5: multi-worker requires PostgreSQL + Redis cache/events.
    try:
        from agent.webui_ha import format_webui_ha_errors, validate_webui_ha_startup
        from intellect_cli.config import load_config

        ha_errors = validate_webui_ha_startup(load_config())
        if ha_errors:
            print(format_webui_ha_errors(ha_errors), flush=True)
            raise SystemExit(1)
    except SystemExit:
        raise
    except Exception as exc:
        print(f'[!!] WARNING: WebUI HA config check skipped: {exc}', flush=True)

    # ── #1558 startup self-heal ─────────────────────────────────────────
    # If a previous process wrote a session JSON with fewer messages than
    # its .bak (the data-loss shape #1558 produced), restore from the .bak.
    # Safe to run unconditionally — a clean install is a no-op.
    try:
        from api.session_recovery import recover_all_sessions_on_startup
        result = recover_all_sessions_on_startup(
            SESSION_DIR,
            rebuild_index=True,
            state_db_path=None,
        )
        if result.get("restored"):
            print(f"[recovery] Restored {result['restored']}/{result['scanned']} sessions from .bak (see #1558).", flush=True)
    except Exception as exc:
        # Recovery is best-effort; never block server startup.
        print(f"[recovery] startup recovery failed: {exc}", flush=True)

    within_container = False
    # Check for the "/.within_container" file to determine if we're running inside a container; this file is created in the Dockerfile
    try:
        with open('/.within_container', 'r') as f:
            within_container = True
    except FileNotFoundError:
        pass

    if within_container:
        print('[ok] Running within container.', flush=True)

    # Security: warn if binding non-loopback without authentication
    from api.auth import is_auth_enabled
    if HOST not in ('127.0.0.1', '::1', 'localhost') and not is_auth_enabled():
        print(f'[!!] WARNING: Binding to {HOST} with NO PASSWORD SET.', flush=True)
        print(f'     Anyone on the network can access your filesystem and agent.', flush=True)
        print(f'     Set a password via Settings or INTELLECT_WEBUI_PASSWORD env var.', flush=True)
        print(f'     To suppress: bind to 127.0.0.1 or set a password.', flush=True)
        if within_container:
            print(f'     Note: You are running within a container, must bind to 0.0.0.0 (IPv4) or :: (IPv6) to publish the port.', flush=True)
    elif not is_auth_enabled():
        print(f'  [tip] No password set. Any process on this machine can read sessions', flush=True)
        print(f'        and memory via the local API. Set INTELLECT_WEBUI_PASSWORD to', flush=True)
        print(f'        enable authentication.', flush=True)

    ok, missing, errors = verify_intellect_imports()
    if not ok and _INTELLECT_FOUND and agent_backend() == "python":
        print(f'[!!] Warning: Intellect agent found but missing modules: {missing}', flush=True)
        for mod, err in errors.items():
            print(f'     {mod}: {err}', flush=True)
        print('     Attempting to install missing dependencies from agent requirements.txt...', flush=True)
        auto_install_agent_deps()
        ok, missing, errors = verify_intellect_imports()
        if not ok:
            print(f'[!!] Still missing after install attempt: {missing}', flush=True)
            for mod, err in errors.items():
                print(f'     {mod}: {err}', flush=True)
            print('     Agent features may not work correctly.', flush=True)
        else:
            print('[ok] Agent dependencies installed successfully.', flush=True)

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_WORKSPACE.mkdir(parents=True, exist_ok=True)

    # Run PostgreSQL schema init once before the server accepts requests.
    # Without this, the first N concurrent requests each trigger DDL via
    # _store() → PGStorageBackend.initialize() → init_intellect_schema(),
    # exhausting the connection pool with parallel CREATE INDEX statements.
    _ensure_pg_schema_once()

    # Step 2 (§8.4 reverse direction): when the DB-primary switch is live,
    # .env is a compatibility export of the DB — propagate DB keys to the
    # file so legacy consumers see them (and remove .env keys whose DB rows
    # are gone — revocation propagation).  No-op unless the Step 2 gate
    # (signal row + registry mode) is active.  Runs BEFORE the first-run
    # import (review F3): import_env_keys inserts .env values into the DB
    # insert-if-absent, so an import-first ordering would RESURRECT a
    # revoked key (its .env line) into the DB at every boot — export-first
    # removes the stale line first, and the import then has nothing to
    # resurrect.
    try:
        from api.provider_store import export_env_from_db

        _export = export_env_from_db()
        if not _export.get("skipped") and (_export.get("exported") or _export.get("removed")):
            print(
                f"[startup] provider registry: exported "
                f"{_export.get('exported', 0)} / removed "
                f"{_export.get('removed', 0)} DB key(s) in .env "
                f"(Step 2 compat export).",
                flush=True,
            )
    except Exception as e:
        print(f"[startup] WARNING: provider .env compat export skipped: {e}", flush=True)

    # First-run import of LLM provider config into the shared inference
    # registry DB (design: docs/plans/webui-llm-provider-db-backend.md §8).
    # No-op unless storage.backend == "postgresql" AND the team's Rust
    # migrations created the inference_* tables — the actual gate is the
    # read-only table check inside provider_store, not the schema-init
    # return value (which is True even on failure).  Sibling try block: a
    # failure in one subsystem must not silently disable the other — the
    # two startup states stay distinguishable in the logs (review F12).
    try:
        from api.provider_store import run_first_run_import, startup_warnings

        for _w in startup_warnings():
            print(f"[startup] WARNING: {_w}", flush=True)
        _import = run_first_run_import()
        if _import.get("attempted"):
            if _import.get("ok"):
                print("[startup] provider registry first-run import done.", flush=True)
            else:
                print(
                    f"[startup] WARNING: provider registry import failed: "
                    f"{_import.get('error')} — file-based provider config "
                    f"remains authoritative.", flush=True,
                )
    except Exception as e:
        print(f"[startup] WARNING: provider registry import skipped: {e}", flush=True)

    # Start the gateway session watcher for real-time SSE updates
    try:
        from api.gateway_watcher import start_watcher
        start_watcher()
    except Exception as e:
        print(f'[!!] WARNING: Gateway watcher failed to start: {e}', flush=True)

    try:
        from api.session_events import start_session_events_bridge
        start_session_events_bridge()
    except Exception as e:
        print(f'[!!] WARNING: Session events bridge failed to start: {e}', flush=True)

    try:
        from api.kanban_events import start_kanban_events_bridge
        start_kanban_events_bridge()
    except Exception as e:
        print(f'[!!] WARNING: Kanban events bridge failed to start: {e}', flush=True)

    try:
        from agent.webui_ha import parse_webui_worker_count

        if parse_webui_worker_count() > 1:
            print(
                '[ok] Multi-worker mode: member auth uses session store member_sessions '
                '(.member-sessions files are not shared across workers)',
                flush=True,
            )
    except Exception:
        pass

    httpd = QuietHTTPServer((HOST, PORT), Handler)

    # OPS-1: install idempotent SIGTERM/SIGINT handlers that close run
    # admission first, then ask serve_forever() to unwind so the finally block
    # can drain active runs with a bounded timeout.
    try:
        from api.shutdown_gate import install_signal_handlers

        install_signal_handlers(httpd.shutdown)
    except Exception as _sig_err:
        print(f'[!!] WARNING: shutdown signal handlers not installed: {_sig_err}', flush=True)

    # ── TLS/HTTPS setup (optional) ─────────────────────────────────────────
    from api.config import TLS_ENABLED, TLS_CERT, TLS_KEY
    scheme = 'https' if TLS_ENABLED else 'http'
    if TLS_ENABLED:
        try:
            import ssl
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(TLS_CERT, TLS_KEY)
            httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
            print(f'  TLS enabled: cert={TLS_CERT}, key={TLS_KEY}', flush=True)
        except Exception as e:
            print(f'[!!] WARNING: TLS setup failed ({e}), falling back to HTTP', flush=True)
            scheme = 'http'

    print(f'  Intellect Web UI listening on {scheme}://{HOST}:{PORT}', flush=True)
    if HOST in ('127.0.0.1', '::1') or within_container:
        print(f'  Remote access: ssh -N -L {PORT}:127.0.0.1:{PORT} <user>@<your-server>', flush=True)
    print(f'  Then open:     {scheme}://localhost:{PORT}', flush=True)
    print('', flush=True)
    try:
        httpd.serve_forever()
    finally:
        # OPS-1: close admission, drain active WebUI runs (bounded), then
        # persist any leftovers as interrupted before tearing down helpers.
        try:
            from api.shutdown_gate import begin_draining, drain_active_runs

            begin_draining("server shutdown")
            _drain_report = drain_active_runs()
            logger.info("Shutdown drain completed: %s", _drain_report)
        except Exception:
            logger.debug("Shutdown drain failed", exc_info=True)
        # Stop the gateway watcher on shutdown
        try:
            from api.gateway_watcher import stop_watcher
            stop_watcher()
        except Exception:
            logger.debug("Failed to stop gateway watcher during shutdown")
        try:
            from api.session_events import stop_session_events_bridge
            stop_session_events_bridge()
        except Exception:
            logger.debug("Failed to stop session events bridge during shutdown")
        # Drain pending memory-provider lifecycle commits before exit
        try:
            from api.session_lifecycle import drain_all_on_shutdown
            drain_all_on_shutdown()
        except Exception:
            logger.debug("Failed to drain lifecycle on shutdown", exc_info=True)

if __name__ == '__main__':
    main()
