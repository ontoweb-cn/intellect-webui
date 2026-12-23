"""
Shared pytest fixtures for webui-mvp tests.

TEST ISOLATION:
  Tests run against a SEPARATE server instance on an auto-derived test port
  with a completely separate state directory. Production data is never touched.
  The test state dir is wiped before each full test run and again on teardown.

PATH DISCOVERY:
  No hardcoded paths. Discovery order:
    1. Environment variables (INTELLECT_WEBUI_AGENT_DIR, INTELLECT_WEBUI_PYTHON, etc.)
    2. Sibling checkout heuristics relative to this repo
    3. Common install paths (~/.intellect/intellect-team)
    4. System python3 as a last resort
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.request
import urllib.error
import pytest

# ── Repo root discovery ────────────────────────────────────────────────────
# conftest.py lives at <repo>/tests/conftest.py
TESTS_DIR  = pathlib.Path(__file__).parent.resolve()
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
REPO_ROOT  = TESTS_DIR.parent.resolve()
HOME       = pathlib.Path.home()
INTELLECT_HOME = pathlib.Path(os.getenv('INTELLECT_HOME', str(HOME / '.intellect')))

# ── Test server config ────────────────────────────────────────────────────
# Port and state dir auto-derive from the repo path when no env var is set,
# giving every worktree its own isolated port (20000-29999) and state directory.
# Override with INTELLECT_WEBUI_TEST_PORT / INTELLECT_WEBUI_TEST_STATE_DIR to pin.

def _auto_test_port(repo_root) -> int:
    """Map repo path to a unique port in 20000-29999 (10k range = near-zero collisions).
    Far from system port ranges and Linux ephemeral ports (32768+).
    Override with INTELLECT_WEBUI_TEST_PORT to use a specific port."""
    import hashlib
    h = int(hashlib.md5(str(repo_root).encode()).hexdigest(), 16)
    return 20000 + (h % 10000)

def _auto_state_dir_name(repo_root) -> str:
    import hashlib
    h = hashlib.md5(str(repo_root).encode()).hexdigest()[:8]
    return f"webui-test-{h}"

TEST_PORT      = int(os.getenv('INTELLECT_WEBUI_TEST_PORT',
                               str(_auto_test_port(REPO_ROOT))))
TEST_BASE      = f"http://127.0.0.1:{TEST_PORT}"
TEST_STATE_DIR = pathlib.Path(os.getenv(
    'INTELLECT_WEBUI_TEST_STATE_DIR',
    str(INTELLECT_HOME / _auto_state_dir_name(REPO_ROOT))
))
TEST_WORKSPACE = TEST_STATE_DIR / 'test-workspace'

# Publish at module level so api.config, _pytest_port.py, and any test module
# importing stateful API code during collection see the isolated test paths.
#
# Direct assignment is intentional for production-risk paths: tests that import
# api.config/api.models in the pytest process must never inherit the real
# ~/.intellect state tree before the server subprocess fixture starts.
os.environ['INTELLECT_WEBUI_TEST_PORT'] = str(TEST_PORT)
os.environ['INTELLECT_WEBUI_TEST_STATE_DIR'] = str(TEST_STATE_DIR)
os.environ['INTELLECT_WEBUI_STATE_DIR'] = str(TEST_STATE_DIR)
os.environ['INTELLECT_WEBUI_DEFAULT_WORKSPACE'] = str(TEST_WORKSPACE)
os.environ['INTELLECT_HOME'] = str(TEST_STATE_DIR)
os.environ['INTELLECT_BASE_HOME'] = str(TEST_STATE_DIR)
# Intellect Agent sessions may inherit INTELLECT_CONFIG_PATH pointing at the live
# ~/.intellect/config.yaml.  Override it before any product modules are imported so
# tests that read/write config.yaml stay inside the isolated test home.
os.environ['INTELLECT_CONFIG_PATH'] = str(TEST_STATE_DIR / 'config.yaml')

# ── Server script: always relative to repo root ───────────────────────────
SERVER_SCRIPT = REPO_ROOT / 'server.py'
if not SERVER_SCRIPT.exists():
    raise RuntimeError(
        f"server.py not found at {SERVER_SCRIPT}. "
        "Is conftest.py in the tests/ subdirectory of the repo?"
    )

# ── Intellect agent discovery (mirrors api/config._discover_agent_dir) ───────
def _discover_agent_dir() -> pathlib.Path:
    candidates = [
        os.getenv('INTELLECT_WEBUI_AGENT_DIR', ''),
        str(INTELLECT_HOME / 'intellect-team'),
        str(REPO_ROOT.parent / 'intellect-team'),
        str(HOME / '.intellect' / 'intellect-team'),
        str(HOME / 'intellect-team'),
    ]
    for c in candidates:
        if not c:
            continue
        p = pathlib.Path(c).expanduser()
        if p.exists() and (p / 'run_agent.py').exists():
            return p.resolve()
    return None

# ── Python discovery (mirrors api/config._discover_python) ────────────────
def _discover_python(agent_dir) -> str:
    if os.getenv('INTELLECT_WEBUI_PYTHON'):
        return os.getenv('INTELLECT_WEBUI_PYTHON')
    if agent_dir:
        venv_py = agent_dir / 'venv' / 'bin' / 'python'
        if venv_py.exists():
            return str(venv_py)
    local_venv = REPO_ROOT / '.venv' / 'bin' / 'python'
    if local_venv.exists():
        return str(local_venv)
    return shutil.which('python3') or shutil.which('python') or 'python3'

INTELLECT_AGENT = _discover_agent_dir()
VENV_PYTHON  = _discover_python(INTELLECT_AGENT)

# Legacy workdir label (bootstrap foreground tests); the test server always
# runs server.py from the WebUI repo root so static assets and imports resolve.
WORKDIR = str(INTELLECT_AGENT) if INTELLECT_AGENT else str(REPO_ROOT)
SERVER_CWD = str(REPO_ROOT)

# ── Agent availability detection ─────────────────────────────────────────────
# Tests that require intellect-team modules (cron, skills, approval, chat/stream)
# are skipped when the agent isn't installed, instead of failing with 500 errors.
AGENT_AVAILABLE = INTELLECT_AGENT is not None

def _check_agent_modules():
    """Verify intellect-team Python modules are actually importable."""
    if not INTELLECT_AGENT:
        return False
    try:
        import importlib
        # These are the modules that cause 500 errors when missing
        for mod in ['cron.jobs', 'tools.skills_tool']:
            importlib.import_module(mod)
        return True
    except (ImportError, ModuleNotFoundError):
        return False

AGENT_MODULES_AVAILABLE = _check_agent_modules()
# Publish availability before any test module is collected so tests/_agent_gate
# (and individual modules that cannot import the private team packages) can
# decide whether to skip without re-running discovery.
os.environ["INTELLECT_WEBUI_TEST_AGENT_MODULES"] = (
    "1" if AGENT_MODULES_AVAILABLE else "0"
)

# pytest marker: skip tests that need intellect-team when it's not present
requires_agent = pytest.mark.skipif(
    not AGENT_AVAILABLE,
    reason="intellect-team not found (skipping agent-dependent test)"
)
requires_agent_modules = pytest.mark.skipif(
    not AGENT_MODULES_AVAILABLE,
    reason="intellect-team Python modules not importable (cron, skills_tool)"
)

# ── PostgreSQL test isolation ─────────────────────────────────────────────────
# agent.membership.MembershipStore is PostgreSQL-only.  Without isolation, member
# integration tests connect to the shared dev DB (resolve_postgresql_dsn falls
# back to localhost:5432/intellect) and fail on stale bootstrap state — e.g. a
# leftover "alice" that is not owner, so create_invite() returns None.  Mirror
# the agent suite's pg_backend pattern: provision one isolated
# intellect_test_<uuid> database per session and point INTELLECT_PG_DSN at it so
# both the pytest process and the spawned server subprocess use it.

def _pg_admin_dsn() -> str | None:
    """DSN with CREATE DATABASE rights, used to provision the test database.

    Prefers INTELLECT_TEST_PG_DSN, then derives from the REAL profile config
    (read directly — INTELLECT_HOME is already redirected to the isolated test
    home above, so load_config() would return the test config which has no
    ``storage`` section).
    """
    env = (os.getenv("INTELLECT_TEST_PG_DSN") or "").strip()
    if env:
        return env
    try:
        import yaml
        real_cfg = HOME / ".intellect" / "config.yaml"
        if real_cfg.exists():
            data = yaml.safe_load(real_cfg.read_text(encoding="utf-8")) or {}
            dsn = ((data.get("storage") or {}).get("postgresql") or {}).get("dsn")
            if dsn:
                return str(dsn)
    except Exception:
        pass
    return None


def _pg_test_available() -> bool:
    dsn = _pg_admin_dsn()
    if not dsn:
        return False
    try:
        import psycopg2
        conn = psycopg2.connect(dsn, connect_timeout=2)
        conn.close()
        return True
    except Exception:
        return False


def _derive_test_db_dsn(admin_dsn: str, db_name: str) -> str:
    """Same-credentials DSN for *db_name*, derived from the admin DSN.

    Returns a URL-form DSN (``postgresql://...``) so both ``psycopg2.connect``
    and ``sqlalchemy.create_engine`` can use it.  psycopg2's ``make_dsn`` emits
    libpq keyword form (``user=... dbname=...``) which SQLAlchemy cannot parse.
    """
    from sqlalchemy.engine import make_url

    if "://" not in admin_dsn:
        return admin_dsn.rsplit("/", 1)[0] + f"/{db_name}"
    return make_url(admin_dsn).set(database=db_name).render_as_string(hide_password=False)


_PG_AVAILABLE = _pg_test_available()


@pytest.fixture(scope="session")
def _pg_test_db():
    """Provision one isolated PostgreSQL database for the whole test session.

    When PostgreSQL is unavailable (or the schema can't be applied), this is a
    no-op and member integration tests degrade to their previous behaviour.
    """
    if not _PG_AVAILABLE:
        yield None
        return

    import uuid
    import psycopg2

    admin_dsn = _pg_admin_dsn()
    test_db = f"intellect_test_{uuid.uuid4().hex[:12]}"
    try:
        admin_conn = psycopg2.connect(admin_dsn)
        admin_conn.autocommit = True
        with admin_conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE {test_db}")
        admin_conn.close()
    except Exception:
        yield None
        return

    # Apply the schema so SessionDB / MembershipStore tables exist in the fresh
    # database.  The normal deployment does this via the migration runner;
    # mirror the agent pg_backend fixture and run the DDL + FTS migration here.
    try:
        if INTELLECT_AGENT and str(INTELLECT_AGENT) not in sys.path:
            sys.path.insert(0, str(INTELLECT_AGENT))
        from sqlalchemy import create_engine, text
        from agent.storage.ddl_postgresql import postgresql_ddl_statements

        test_dsn = _derive_test_db_dsn(admin_dsn, test_db)
        engine = create_engine(test_dsn, pool_size=1, max_overflow=0)
        with engine.begin() as conn:
            for stmt in postgresql_ddl_statements():
                conn.execute(text(stmt))
        fts = INTELLECT_AGENT / "migrations" / "20260615000002_fts_indexes.sql"
        if fts.exists():
            raw = engine.raw_connection()
            cur = raw.cursor()
            try:
                cur.execute(fts.read_text(encoding="utf-8"))
                raw.commit()
            finally:
                cur.close()
                raw.close()
        engine.dispose()
    except Exception:
        # Schema init failed — drop the DB and run without PG isolation.
        try:
            admin_conn = psycopg2.connect(admin_dsn)
            admin_conn.autocommit = True
            with admin_conn.cursor() as cur:
                cur.execute(f"DROP DATABASE IF EXISTS {test_db}")
            admin_conn.close()
        except Exception:
            pass
        yield None
        return

    os.environ["INTELLECT_PG_DSN"] = test_dsn
    yield test_dsn

    # Teardown: drop the isolated test database.
    os.environ.pop("INTELLECT_PG_DSN", None)
    try:
        admin_conn = psycopg2.connect(admin_dsn)
        admin_conn.autocommit = True
        with admin_conn.cursor() as cur:
            cur.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s",
                (test_db,),
            )
            cur.execute(f"DROP DATABASE IF EXISTS {test_db}")
        admin_conn.close()
    except Exception:
        pass


# ── Rust agent binary discovery ────────────────────────────────────────────────

_RUST_AGENT_BINARY_ENV = "RUST_AGENT_BINARY"


def _discover_rust_agent_binary():
    """Find the agent stdio binary (D-22, 2026-12-14).

    Order: ``RUST_AGENT_BINARY`` env var → PATH lookup (new name
    ``intellect-agent-rust`` first, legacy ``intellect-team-rust`` alias as
    fallback until 2027-06-09) → ``None``.
    """
    explicit = os.environ.get(_RUST_AGENT_BINARY_ENV, "").strip()
    if explicit:
        return explicit
    candidates = ("intellect-agent-rust", "intellect-team-rust")
    for name in candidates:
        for dir_candidate in os.environ.get("PATH", "").split(os.pathsep):
            candidate = pathlib.Path(dir_candidate) / name
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


RUST_AGENT_BINARY = _discover_rust_agent_binary()
RUST_AGENT_AVAILABLE = RUST_AGENT_BINARY is not None

requires_rust_agent = pytest.mark.skipif(
    not RUST_AGENT_AVAILABLE,
    reason="agent stdio binary not available (intellect-agent-rust). Set RUST_AGENT_BINARY or add to PATH.",
)


# ── Mock Rust agent responder ──────────────────────────────────────────────────
# A Python script that speaks the same JSON-RPC over stdio protocol as the real
# agent stdio binary (intellect-agent-rust).  Used by the ``mock_bridge`` fixture so test files
# can validate the bridge's protocol handling without needing the compiled binary.

_MOCK_RESPONDER_SCRIPT = r"""\
import json, sys
sys.stdout.write(json.dumps({"type":"ready","version":"mock"}) + "\n")
sys.stdout.flush()
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
    except json.JSONDecodeError:
        continue
    rid = req.get("id", "0")
    method = req.get("method", "")
    params = req.get("params", {})

    if method == "ping":
        resp = {"id": rid, "result": {"ok": True, "version": "mock"}}
    elif method == "session.create":
        mc = params.get("member_context", {})
        role = mc.get("role", "member")
        if role == "viewer":
            resp = {"id": rid, "error": {"code": 403, "message": "insufficient_role"}}
        else:
            resp = {"id": rid, "result": {"ok": True}}
    elif method == "run_turn":
        mc = params.get("member_context", {})
        role = mc.get("role", "member")
        if role == "viewer":
            sys.stdout.write(json.dumps({"type": "error", "code": 403, "message": "insufficient role: viewer < member"}) + "\n")
            sys.stdout.flush()
            resp = {"id": rid, "error": {"code": 403, "message": "role 'viewer' may not perform chat"}}
        else:
            sys.stdout.write(json.dumps({"type": "message.delta", "text": "Mock response from Rust agent."}) + "\n")
            sys.stdout.flush()
            sys.stdout.write(json.dumps({"type": "message.complete", "text": "Mock response from Rust agent.", "usage": {"input": 10, "output": 5}}) + "\n")
            sys.stdout.flush()
            resp = {"id": rid, "result": {"ok": True, "session_id": params.get("session_id", "")}}
    elif method == "session.close":
        resp = {"id": rid, "result": {"ok": True}}
    elif method == "cancel":
        resp = {"id": rid, "result": {"ok": True}}
    elif method == "get_usage":
        resp = {"id": rid, "result": {"ok": True, "usage": {"input_tokens": 100, "output_tokens": 50}}}
    else:
        resp = {"id": rid, "error": {"code": -32601, "message": f"unknown method: {method}"}}

    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
"""


@pytest.fixture
def mock_bridge(tmp_path, monkeypatch):
    """Start a RustAgentBridge wired to a mock Python responder subprocess.

    The mock handles basic JSON-RPC methods (ping, session.create/close,
    run_turn, cancel, get_usage) with synthetic data.  Some RBAC scenarios
    are simulated: ``viewer`` role is rejected with 403 on both
    ``session.create`` and ``run_turn``.  Unknown methods return code
    -32601 (Method not found).
    """
    responder = tmp_path / "_mock_responder.py"
    responder.write_text("#!/usr/bin/env python3\n" + _MOCK_RESPONDER_SCRIPT, encoding="utf-8")
    responder.chmod(0o755)  # make executable for subprocess.Popen
    monkeypatch.setenv("RUST_AGENT_BINARY", str(responder))

    from api.agent_bridge import RustAgentBridge

    bridge = RustAgentBridge()
    bridge.start()
    yield bridge
    bridge.stop()


@pytest.fixture
def rust_bridge():
    """Start a RustAgentBridge connected to the actual agent stdio binary
    (``intellect-agent-rust``, legacy alias accepted).

    Resolves runtime provider credentials (API key, base URL, model) from
    the WebUI config so the subprocess can authenticate with the LLM
    provider.  Skips the test when the binary is not available.
    """
    if not RUST_AGENT_AVAILABLE:
        pytest.skip("agent stdio binary not found on PATH")

    from api.agent_bridge import RustAgentBridge

    extra_env = {}
    try:
        from api.streaming import _resolve_runtime_credentials
        # Use a sensible default model if none is configured
        import os
        test_model = os.environ.get("AGENT_MODEL", "openai/gpt-5.4-mini")
        extra_env = _resolve_runtime_credentials(test_model, None) or {}
    except Exception:
        pass

    bridge = RustAgentBridge()
    bridge.start(extra_env=extra_env or None)
    yield bridge
    bridge.stop()


def pytest_configure(config):
    config.addinivalue_line("markers", "requires_agent: skip when intellect-team dir is not found")
    config.addinivalue_line("markers", "requires_agent_modules: skip when intellect-team Python modules are not importable")
    config.addinivalue_line("markers", "requires_rust_agent: skip when the agent stdio binary is not found")


# ── Disable AWS IMDS probing for the pytest session ────────────────────────
# Background: when intellect-team's bedrock_adapter / botocore credential chain
# runs during test execution (e.g. provider catalog enumeration triggered by
# api/config.py imports), botocore probes the EC2 Instance Metadata Service at
# 169.254.169.254 looking for an instance role. On VPS hosts where IMDS is
# reachable but rate-limited (HTTP 429) or non-responsive, this dominates wall
# time and turns a 161s test run into 600+s.
#
# Tests have no legitimate reason to call IMDS — the bedrock-related tests use
# explicit mocks or env-var creds. Setting AWS_EC2_METADATA_DISABLED before
# anything imports botocore is the supported way to silence the probe (matches
# the guard the intellect_cli/doctor.py command already uses in its parallel-probe
# block).
#
# Setting this here instead of in a fixture so it lands BEFORE any test-file
# imports trigger botocore initialisation.
os.environ.setdefault("AWS_EC2_METADATA_DISABLED", "true")

# ── Permanent os.execv guard for the pytest session ────────────────────────
# Several tests in tests/test_update_banner_fixes.py exercise
# api.updates._schedule_restart(), which spawns a DAEMON thread that sleeps
# for a short delay and then calls ``os.execv(sys.executable, sys.argv)``.
# Those tests monkeypatch ``os.execv`` to a no-op for the test scope, but
# monkeypatch teardown happens at test exit — if the daemon thread has not
# yet woken up by then (system load, GC pause, _apply_lock contention), the
# real ``os.execv`` is restored before the thread fires it. The daemon then
# REPLACES the pytest process image with a fresh ``pytest tests/ -q ...``
# invocation, looking from the outside like pytest "hangs at 99%" and then
# restarts the entire suite from 0% — a self-perpetuating loop.
#
# Daemon threads cannot be reliably joined from a test fixture (they live in
# ``api.updates`` module scope), so the only safe answer is to render
# ``os.execv`` permanently inert for the pytest session. Production code is
# unaffected because production never imports this conftest.
#
# Tests that need to verify execv WAS called still monkeypatch it themselves
# — their patched version takes precedence over this no-op wrapper for the
# test's lifetime, and the no-op only kicks in after teardown for daemon
# threads that wake up late.
_real_execv = os.execv

def _pytest_session_safe_execv(_exe, _args):  # pragma: no cover — never called in prod
    # Drop the call on the floor. A late-firing daemon thread from
    # _schedule_restart() must not be able to re-exec the pytest process.
    return None

os.execv = _pytest_session_safe_execv

# ── Hermetic network isolation ─────────────────────────────────────────────
# Tests must not reach the public internet. Outbound to Anthropic / OpenAI /
# Amazon / OpenRouter / etc. is forbidden by default. The test suite already
# mocks every legitimate outbound (probe_provider_endpoint, get_available_models,
# urlopen calls inside api/config.py), so a real outbound socket is either a
# missing mock, a leaked credential triggering an SDK init, or an unintended
# regression like the one PR #1970 introduced where a new code path bypassed
# an existing mock and tried to hit the real LM Studio host.
#
# This module-level monkey-patch wraps socket.create_connection so any
# non-loopback / non-RFC1918 / non-link-local / non-TEST-NET destination
# raises OSError("intellect test network isolation").  Tests that deliberately
# attempt outbound (only test_dns_resolution_failure today) opt back in
# explicitly via the `allow_outbound_network` fixture below.
#
# Allowed destinations (silent pass-through):
#   - 127.0.0.0/8     loopback
#   - ::1             IPv6 loopback
#   - 192.168.0.0/16  RFC1918 private
#   - 10.0.0.0/8      RFC1918 private
#   - 172.16.0.0/12   RFC1918 private (16-31)
#   - 169.254.0.0/16  link-local (covers IMDS — already separately blocked
#                     by AWS_EC2_METADATA_DISABLED, but allowed at the socket
#                     layer because IMDS-using tests mock the response)
#   - 203.0.113.0/24  RFC5737 TEST-NET-3 (used as documentation IPs in tests)
#   - hostnames `localhost`, `*.local`, `*.test`, `*.example`, `*.example.com`
#     `*.example.net`, `*.example.org`, `*.invalid` (RFC2606/6761 reserved)
#
# A test that opts in via the `allow_outbound_network` fixture sees the real
# socket.create_connection.
import socket as _intellect_test_socket
_REAL_CREATE_CONNECTION = _intellect_test_socket.create_connection
_REAL_SOCKET_CONNECT = _intellect_test_socket.socket.connect


def _intellect_addr_is_local(host: str) -> bool:
    """Return True for loopback / RFC1918 / link-local / reserved-TLD hosts."""
    if not isinstance(host, str):
        return False
    h = host.strip().lower()
    if not h:
        return False
    # IPv6 loopback / link-local
    # IPv6 unique-local: fc00::/7 — any address starting with fc?? or fd?? (?? = hex pair).
    # Loose "startswith('fc')" / "startswith('fd')" would also match the hostnames
    # "food.example.com" or "fdsa.test", so require the second char to be a hex
    # digit followed by either a colon or another hex digit (canonical IPv6 syntax).
    import re as _re
    if h in ('::1', '0:0:0:0:0:0:0:1') or h.startswith('fe80:') or _re.match(r'^f[cd][0-9a-f]{0,2}:', h):
        return True
    # Hostname allow-list (RFC2606/6761 reserved TLDs + localhost)
    if h == 'localhost' or h.endswith('.localhost'):
        return True
    if h.endswith('.local') or h.endswith('.test') or h.endswith('.invalid'):
        return True
    if h == 'example.com' or h.endswith('.example.com'):
        return True
    if h == 'example.net' or h.endswith('.example.net'):
        return True
    if h == 'example.org' or h.endswith('.example.org'):
        return True
    if h.endswith('.example'):
        return True
    # IPv4 — parse octets if it looks like a dotted quad
    if h[0].isdigit() and h.count('.') == 3:
        try:
            o1, o2, o3, o4 = [int(p) for p in h.split('.')]
        except ValueError:
            return False
        if o1 == 127:                          # loopback
            return True
        if o1 == 10:                           # RFC1918 10.0.0.0/8
            return True
        if o1 == 192 and o2 == 168:            # RFC1918 192.168.0.0/16
            return True
        if o1 == 172 and 16 <= o2 <= 31:       # RFC1918 172.16.0.0/12
            return True
        if o1 == 169 and o2 == 254:            # link-local 169.254.0.0/16
            return True
        if o1 == 203 and o2 == 0 and o3 == 113:  # RFC5737 TEST-NET-3
            return True
    return False


def _intellect_blocked_create_connection(address, *a, **kw):
    try:
        host = address[0]
    except (TypeError, IndexError):
        host = ""
    if _intellect_addr_is_local(host):
        return _REAL_CREATE_CONNECTION(address, *a, **kw)
    raise OSError(
        f"intellect test network isolation: outbound socket to {address!r} is blocked. "
        f"Tests should mock urllib.request.urlopen / requests / socket.create_connection. "
        f"If a test genuinely needs real outbound, request the allow_outbound_network fixture."
    )


def _intellect_blocked_socket_connect(self, address):
    try:
        host = address[0]
    except (TypeError, IndexError):
        host = ""
    if _intellect_addr_is_local(host):
        return _REAL_SOCKET_CONNECT(self, address)
    raise OSError(
        f"intellect test network isolation: socket.connect to {address!r} is blocked."
    )


_intellect_test_socket.create_connection = _intellect_blocked_create_connection
_intellect_test_socket.socket.connect = _intellect_blocked_socket_connect


@pytest.fixture
def allow_outbound_network(monkeypatch):
    """Opt-in to real outbound network for the duration of one test.

    Swaps `socket.create_connection` and `socket.socket.connect` back to the
    real (unwrapped) implementations for this test only, then monkeypatch
    teardown restores the wrapped versions. Direct swap is more reliable
    than a module-global toggle on CI runners where wrapper-closure
    lookup semantics can surprise.

    Use sparingly. Today zero tests in the repo call this — the previous
    test_dns_resolution_failure case was rewritten to mock socket.getaddrinfo
    instead, which is fully hermetic.
    """
    monkeypatch.setattr(_intellect_test_socket, "create_connection", _REAL_CREATE_CONNECTION)
    monkeypatch.setattr(_intellect_test_socket.socket, "connect", _REAL_SOCKET_CONNECT)
    yield




# ── Environment isolation for tests ────────────────────────────────────────
# INTELLECT_WEBUI_SKIP_ONBOARDING is set by hosting providers (e.g. Agent37) and
# by some isolated test harnesses to short-circuit the onboarding wizard.
# When it leaks into the pytest environment, tests that exercise the wizard
# code paths (apply_onboarding_setup, etc.) fail because the function returns
# early without writing config files.
#
# This autouse fixture removes the variable for the test session. Tests that
# specifically need to validate the SKIP_ONBOARDING short-circuit can opt back
# in with `monkeypatch.setenv("INTELLECT_WEBUI_SKIP_ONBOARDING", "1")`.
@pytest.fixture(autouse=True, scope="session")
def _strip_skip_onboarding_env():
    prior = os.environ.pop("INTELLECT_WEBUI_SKIP_ONBOARDING", None)
    yield
    if prior is not None:
        os.environ["INTELLECT_WEBUI_SKIP_ONBOARDING"] = prior

def pytest_collection_modifyitems(config, items):
    """Auto-skip agent-dependent tests when intellect-team is not available.

    Instead of requiring markers on every test function, we pattern-match
    test names to known categories that depend on intellect-team modules.
    This keeps the test files clean and ensures new cron/skills tests
    get auto-skipped without manual annotation.
    """
    if AGENT_MODULES_AVAILABLE:
        return  # everything available, run all tests

    # Exact list of tests known to fail without intellect-team.
    # These hit server endpoints that import cron.jobs, tools.skills_tool,
    # or require a running agent backend — returning 500 without the agent.
    _AGENT_DEPENDENT_TESTS = {
        # Cron endpoints (need cron.jobs module)
        'test_crons_list',
        'test_crons_list_has_required_fields',
        'test_crons_output_requires_job_id',
        'test_crons_output_real_job',
        'test_crons_run_nonexistent',
        'test_cron_create_success',
        'test_cron_update_unknown_job_404',
        'test_cron_delete_unknown_404',
        'test_crons_output_limit_param',
        'test_delivery_options_returns_200',
        'test_delivery_options_has_platforms',
        'test_delivery_options_structure',
        'test_delivery_options_includes_common_platforms',
        'test_delivery_options_local_label',
        # Skills endpoints (need tools.skills_tool module)
        'test_skills_list',
        'test_skills_list_has_required_fields',
        'test_skills_content_known',
        'test_skills_content_requires_name',
        'test_skills_search_returns_subset',
        'test_skill_save_delete_roundtrip',
        'test_skill_delete_unknown_404',
        # Agent backend (need running AIAgent)
        'test_chat_stream_opens_successfully',
        'test_approval_submit_and_respond',
        # Security redaction (flaky — session state varies across test ordering)
        'test_api_sessions_list_redacts_titles',
        # Workspace path (macOS /tmp -> /private/tmp symlink)
        'test_new_session_inherits_workspace',
        'test_workspace_add_valid',
        'test_workspace_rename',
        'test_last_workspace_updates_on_session_update',
        'test_new_session_inherits_last_workspace',
        # Agent health (needs intellect_constants.get_default_hermes_root)
        'test_returns_root_pid_when_root_level_file_exists',
        'test_falls_back_to_profile_pid_when_root_absent',
        'test_returns_root_path_when_neither_pid_exists',
        'test_returns_root_path_when_profile_lookup_raises',
        'test_root_takes_priority_over_profile_when_both_exist',
        # CLI session import (profile resolution bypasses monkeypatch)
        'test_get_cli_sessions_cache_invalidates_when_sqlite_wal_changes',
        'test_session_import_cli_returns_read_only_claude_code_payload',
        'test_get_cli_session_messages_preserves_tool_call_metadata',
        'test_existing_cli_import_refreshes_same_length_tool_metadata',
    }

    skip_marker = pytest.mark.skip(reason="requires intellect-team (not installed)")
    skipped = 0

    for item in items:
        if item.name in _AGENT_DEPENDENT_TESTS:
            item.add_marker(skip_marker)
            skipped += 1

    if skipped:
        print(f"\nWARNING: intellect-team not found; {skipped} agent-dependent tests will be skipped\n")


# ── Helpers ──────────────────────────────────────────────────────────────────

def _localhost_urlopener():
    """urllib opener that never routes 127.0.0.1 through HTTP(S)_PROXY.

    Corporate proxies often return 502 for localhost health checks, which made
    the session-scoped test_server fixture time out even when server.py was up.
    """
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _free_test_port(port: int) -> None:
    """Release stale listeners on *port* before starting the test server.

    Linux: pure-Python /proc reaper — no external tools.  ``fuser -k`` used
    to be used here, but on WSL2 a fuser /proc scan can wedge in an
    uninterruptible (D) state; subprocess.run's timeout then cannot kill the
    child, so the whole test session hangs forever.  macOS keeps lsof.
    """
    if sys.platform == "darwin":
        try:
            subprocess.run(
                ["sh", "-c", f"lsof -ti :{port} | xargs kill -9 2>/dev/null || true"],
                capture_output=True,
                timeout=5,
            )
        except Exception:
            pass
        return

    import signal as _signal

    hex_port = f"{port:04X}"
    listeners: set[str] = set()  # socket inodes with a LISTEN entry on *port*
    for table_path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table_path, encoding="utf-8") as _f:
                next(_f, None)  # header line
                for line in _f:
                    parts = line.split()
                    if len(parts) < 10 or parts[3] != "0A":
                        continue  # not LISTEN
                    _local_addr, _local_port = parts[1].rsplit(":", 1)
                    if _local_port.upper() == hex_port:
                        listeners.add(parts[9])  # inode
        except OSError:
            continue

    if not listeners:
        return

    try:
        proc_entries = list(pathlib.Path("/proc").iterdir())
    except OSError:
        return  # /proc unreadable — never fail the session over this
    for pid_dir in proc_entries:
        if not pid_dir.name.isdigit():
            continue
        try:
            if int(pid_dir.name) == os.getpid():
                continue  # never kill ourselves
        except ValueError:
            continue
        try:
            for fd in (pid_dir / "fd").iterdir():
                try:
                    target = fd.resolve()
                except OSError:
                    continue
                if target.name.startswith("socket:[") and target.name[8:-1] in listeners:
                    try:
                        os.kill(int(pid_dir.name), _signal.SIGKILL)
                    except (OSError, ValueError):
                        pass
                    break  # one kill per pid is enough
        except OSError:
            continue


def _post(base, path, body=None):
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(
        base + path, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with _localhost_urlopener().open(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except Exception:
            return {}


def _wait_for_server(base, timeout=20):
    opener = _localhost_urlopener()
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with opener.open(base + "/health", timeout=2) as r:
                if json.loads(r.read()).get("status") == "ok":
                    return True
        except Exception:
            time.sleep(0.3)
    return False


_REAL_URLOPEN = urllib.request.urlopen


def _urlopen_via_test_server(url, data=None, timeout=None, **kwargs):
    """Route loopback requests around HTTP(S)_PROXY; pass everything else through."""
    from urllib.parse import urlparse

    target = url.full_url if isinstance(url, urllib.request.Request) else url
    host = (urlparse(target).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        opener = _localhost_urlopener()
        if isinstance(url, urllib.request.Request):
            return opener.open(url, timeout=timeout)
        return opener.open(url, data=data, timeout=timeout)
    return _REAL_URLOPEN(url, data=data, timeout=timeout, **kwargs)


urllib.request.urlopen = _urlopen_via_test_server


# ── Session-scoped test server ────────────────────────────────────────────────

@pytest.fixture(scope="session", autouse=True)
def test_server(_pg_test_db):
    """
    Start an isolated test server on TEST_PORT with a clean state directory.
    Paths are discovered dynamically -- no hardcoded absolute path assumptions.
    """
    # Kill any leftover process on the test port before starting.
    # Stale servers from QA harness runs or prior test sessions cause
    # conftest to think the server is already up, producing false failures.
    _free_test_port(TEST_PORT)
    time.sleep(0.5)  # brief pause to let the port release

    # Clean slate
    if TEST_STATE_DIR.exists():
        shutil.rmtree(TEST_STATE_DIR)
    TEST_STATE_DIR.mkdir(parents=True)
    TEST_WORKSPACE.mkdir(parents=True)
    # 显式播种 legacy 配置：intellect-toolkit DEFAULT_CONFIG 默认 members.enabled=True，
    # 未播种时旧测试（legacy 单用户断言）会受运行环境是否可导入 agent 影响。
    (TEST_STATE_DIR / "config.yaml").write_text(
        "members:\n  enabled: false\n", encoding="utf-8"
    )

    # Symlink real skills into test home so skill-related tests work,
    # but all write-heavy state stays isolated.
    real_skills  = INTELLECT_HOME / 'skills'
    test_skills  = TEST_STATE_DIR / 'skills'
    if real_skills.exists() and not test_skills.exists():
        test_skills.symlink_to(real_skills)

    # Isolated cron state
    (TEST_STATE_DIR / 'cron').mkdir(parents=True, exist_ok=True)

    # Expose TEST_STATE_DIR to the test process itself so that tests which write
    # directly to state.db (e.g. test_gateway_sync.py) always use the same path
    # as the server.  Other test files (test_auth_sessions.py) may override
    # INTELLECT_WEBUI_STATE_DIR for their own purposes, but INTELLECT_WEBUI_TEST_STATE_DIR
    # is reserved for this mapping and is never overridden by individual test files.
    # Export both port and state-dir as env vars so individual test files
    # can read them without importing conftest (avoids circular imports).
    os.environ.setdefault('INTELLECT_WEBUI_TEST_PORT', str(TEST_PORT))
    # os.environ already set at module level above; no-op here.

    env = os.environ.copy()
    # Strip ANY real credential env var so the test subprocess never inherits
    # production creds. The test server uses a mock/isolated config — no real
    # API calls are made, no real OAuth flow runs, no real cloud SDK should
    # ever be initialised with usable credentials.
    #
    # Without this strip, a stray credential left in the runner's env was
    # observed making outbound TLS to a real provider during test runs.
    # See investigation notes in pytest-pitfalls SKILL §B.3.
    _CRED_ENV_PREFIXES = (
        # LLM providers
        'OPENROUTER_API_KEY', 'OPENAI_API_KEY', 'OPENAI_BASE_URL',
        'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN',
        'GOOGLE_API_KEY', 'GOOGLE_APPLICATION_CREDENTIALS',
        'DEEPSEEK_API_KEY', 'XIAOMI_API_KEY',
        'XAI_API_KEY', 'MISTRAL_API_KEY', 'OLLAMA_API_KEY',
        'GROQ_API_KEY', 'TOGETHER_API_KEY', 'PERPLEXITY_API_KEY',
        'CEREBRAS_API_KEY', 'COHERE_API_KEY', 'FIREWORKS_API_KEY',
        'NOUS_API_KEY', 'NOVITA_API_KEY', 'TENCENT_API_KEY',
        'BIGMODEL_API_KEY', 'GLM_API_KEY', 'STEPFUN_API_KEY',
        'MINIMAX_API_KEY', 'LM_API_KEY', 'LMSTUDIO_API_KEY',
        'AZURE_OPENAI_API_KEY', 'AZURE_OPENAI_ENDPOINT',
        # AWS — must be stripped or botocore probes IMDS / picks up real creds
        'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN',
        'AWS_PROFILE', 'AWS_BEARER_TOKEN_BEDROCK',
        # Memory providers, telemetry, dashboards
        'MEM0_API_KEY', 'HONCHO_API_KEY', 'SUPERMEMORY_API_KEY',
        # Messaging / gateway
        'TELEGRAM_BOT_TOKEN', 'DISCORD_BOT_TOKEN', 'SLACK_BOT_TOKEN',
        'SIGNAL_API_TOKEN', 'WHATSAPP_API_TOKEN',
        # Browser / image-gen / search
        'FIRECRAWL_API_KEY', 'FAL_KEY', 'TAVILY_API_KEY',
        'SERPER_API_KEY', 'BRAVE_API_KEY',
        # Github tokens (PR/issue tools shouldn't be exercised in tests)
        'GH_TOKEN', 'GITHUB_TOKEN',
    )
    for _k in list(env):
        if any(_k.startswith(p) for p in _CRED_ENV_PREFIXES):
            del env[_k]
    # Belt-and-suspenders: keep IMDS disabled in the spawn env too (we set it
    # at module level above for the pytest process, but make it explicit here
    # so it's never accidentally cleared by an env.update later).
    env["AWS_EC2_METADATA_DISABLED"] = "true"
    # Activate the same network-isolation block in the test_server subprocess
    # that conftest.py installs in the pytest process. server.py reads this
    # env var at import time and installs an identical socket-block guard.
    # Without this, the subprocess can make outbound requests that the
    # pytest-side block can't see.
    env["INTELLECT_WEBUI_TEST_NETWORK_BLOCK"] = "1"
    # Keep loopback out of any inherited proxy so server-side self-checks behave.
    env.setdefault("NO_PROXY", "127.0.0.1,localhost")
    env.setdefault("no_proxy", "127.0.0.1,localhost")
    env.update({
        "INTELLECT_WEBUI_PORT":              str(TEST_PORT),
        "INTELLECT_WEBUI_HOST":              "127.0.0.1",
        "INTELLECT_WEBUI_STATE_DIR":         str(TEST_STATE_DIR),
        "INTELLECT_WEBUI_DEFAULT_WORKSPACE": str(TEST_WORKSPACE),
        "INTELLECT_WEBUI_DEFAULT_MODEL":     "openai/gpt-5.4-mini",
        "INTELLECT_HOME":                    str(TEST_STATE_DIR),
        "INTELLECT_CONFIG_PATH":             str(TEST_STATE_DIR / 'config.yaml'),
        # Belt-and-suspenders: INTELLECT_BASE_HOME hard-locks _DEFAULT_INTELLECT_HOME
        # in api/profiles.py to the test state dir regardless of profile switching
        # or any os.environ mutation that happens inside the server process.
        # Without this, a profile switch or active_profile file in the real
        # ~/.intellect can redirect _get_active_intellect_home() out of the sandbox,
        # causing onboarding writes (config.yaml, .env) to land in the production
        # ~/.intellect/profiles/webui/ and overwrite real API keys.
        "INTELLECT_BASE_HOME":               str(TEST_STATE_DIR),
        "INTELLECT_WEBUI_PASSWORD":          "",
        # The isolated test workspace is disposable; enable destructive workspace
        # git operations for the git route contract tests (discard/commit/checkout).
        "INTELLECT_WEBUI_WORKSPACE_GIT_DESTRUCTIVE": "1",
    })

    # Pass agent dir if discovered so server.py doesn't have to re-discover
    if INTELLECT_AGENT:
        env["INTELLECT_WEBUI_AGENT_DIR"] = str(INTELLECT_AGENT)

    proc = subprocess.Popen(
        [VENV_PYTHON, str(SERVER_SCRIPT)],
        cwd=SERVER_CWD,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    if not _wait_for_server(TEST_BASE, timeout=30):
        proc.kill()
        try:
            _stderr_tail = proc.stderr.read().decode("utf-8", errors="replace")[-4000:]
        except Exception:
            _stderr_tail = "(could not read server stderr)"
        pytest.fail(
            f"Test server on port {TEST_PORT} did not start within 30s.\n"
            f"  server.py : {SERVER_SCRIPT}\n"
            f"  python    : {VENV_PYTHON}\n"
            f"  agent dir : {INTELLECT_AGENT}\n"
            f"  cwd       : {SERVER_CWD}\n"
            f"  stderr (tail):\n{_stderr_tail}\n"
        )

    yield proc

    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()

    try:
        shutil.rmtree(TEST_STATE_DIR)
    except Exception:
        pass


# ── Test base URL ─────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def base_url():
    return TEST_BASE


# ── Per-test model cache invalidation ────────────────────────────────────────
# The TTL cache for get_available_models() persists across tests within the
# same process. Tests that modify cfg in-memory won't trigger the mtime path,
# so the cache must be explicitly invalidated after each test that exercises
# provider/model detection.

@pytest.fixture(autouse=True)
def _invalidate_models_cache_after_test():
    """Force the TTL cache to be cleared before and after every test.

    This prevents state bleed where a test that calls get_available_models()
    populates the cache with a particular config, and the next test sees stale
    results even though it has mutated _cfg_cache in-memory.
    """
    try:
        from api.config import invalidate_models_cache
        invalidate_models_cache()
    except Exception:
        pass
    yield
    try:
        from api.config import invalidate_models_cache
        invalidate_models_cache()
    except Exception:
        pass


# ── Per-test session cleanup ──────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def cleanup_test_sessions():
    """
    Yields a list for tests to register created session IDs.
    Deletes all registered sessions after each test.
    Resets last_workspace to the test workspace to prevent state bleed.
    """
    created: list[str] = []
    yield created

    for sid in created:
        try:
            _post(TEST_BASE, "/api/session/delete", {"session_id": sid})
        except Exception:
            pass

    try:
        _post(TEST_BASE, "/api/sessions/cleanup_zero_message")
    except Exception:
        pass

    try:
        last_ws_file = TEST_STATE_DIR / "last_workspace.txt"
        last_ws_file.write_text(str(TEST_WORKSPACE), encoding='utf-8')
    except Exception:
        pass


# ── Convenience helpers ────────────────────────────────────────────────────────

def make_session_tracked(created_list, ws=None):
    """
    Create a session on the test server and register it for cleanup.

    Usage:
        def test_something(cleanup_test_sessions):
            sid, ws = make_session_tracked(cleanup_test_sessions)
    """
    body = {}
    if ws:
        body["workspace"] = str(ws)
    d = _post(TEST_BASE, "/api/session/new", body)
    sid = d["session"]["session_id"]
    ws_path = pathlib.Path(d["session"]["workspace"])
    created_list.append(sid)
    return sid, ws_path


# Multi-user session isolation integration fixture (see fixtures_members_scope.py).
from fixtures_members_scope import members_scope_home  # noqa: E402, F401
