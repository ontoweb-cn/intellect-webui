"""Start an isolated second gateway instance with its own tenant + PostgreSQL.

Verifies R6-08 second-instance tenant boundary:
  * fresh PG container/database (instance-per-tenant startup assertion passes)
  * GET /v1/models with matching X-Intellect-Tenant -> 200
  * mismatching tenant on B (and A) -> 403 tenant_mismatch
  * primary gateway rejects B's tenant header

All values are overridable via environment (R6B_*); nothing is hardcoded.
Secrets are read from the source config/.env and never printed.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

FIXTURE_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(os.environ.get("R6_WEBUI_REPO") or FIXTURE_DIR.parents[3]).resolve()
TEAM_REPO = Path(os.environ.get("R6_TEAM_REPO") or (REPO_ROOT.parent / "intellect-team")).resolve()
OUT_DIR = Path(
    os.environ.get("R6B_OUT_DIR")
    or REPO_ROOT / "tests" / "e2e-tests" / "results" / "r6-backlog-local"
)
SOURCE_HOME = Path(os.environ.get("R6B_SOURCE_HOME") or Path.home() / ".intellect")
GATEWAY_BIN = Path(
    os.environ.get("R6B_GATEWAY_BIN")
    or TEAM_REPO / "target" / "debug" / "intellect-gateway"
)
PORT_B = int(os.environ.get("R6B_PORT", "8643"))
PORT_A = int(os.environ.get("R6B_PRIMARY_PORT", "8642"))
TENANT_B = os.environ.get("R6B_TENANT_ID") or ("e2eb" + secrets.token_hex(14))
TENANT_A = os.environ.get("R6B_PRIMARY_TENANT", "0" * 32)
PG_PORT = int(os.environ.get("R6B_PG_PORT", "55432"))
PG_CONTAINER = os.environ.get("R6B_PG_CONTAINER", "r6b-pg-tenant-b")
PG_IMAGE = os.environ.get("R6B_PG_IMAGE", "postgres:16-alpine")
REDIS_DB = os.environ.get("R6B_REDIS_DB", "7")


def _parse_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _http(url: str, *, token: str | None = None, tenant: str | None = None) -> dict:
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if tenant:
        headers["X-Intellect-Tenant"] = tenant
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", "replace")
            body = json.loads(raw) if raw.strip().startswith("{") else raw[:200]
            return {"status": resp.status, "body": body}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = raw[:300]
        return {"status": exc.code, "body": body}


def _wait_health(url: str, proc: subprocess.Popen, log_path: Path, timeout: float = 120) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def _tail(path: Path, limit: int = 800) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        return text[-limit:]
    except Exception:
        return ""


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    src_yaml = SOURCE_HOME / "config.yaml"
    src_env = _parse_dotenv(SOURCE_HOME / ".env")
    if not src_yaml.exists():
        print(f"missing source config: {src_yaml}", file=sys.stderr)
        return 2
    if not GATEWAY_BIN.exists():
        print(f"missing gateway binary: {GATEWAY_BIN}", file=sys.stderr)
        return 2
    cfg = yaml.safe_load(src_yaml.read_text(encoding="utf-8")) or {}
    pg = (cfg.get("storage") or {}).get("postgresql") or {}
    dsn = str(pg.get("dsn") or "")
    if not dsn:
        print("source config has no storage.postgresql.dsn", file=sys.stderr)
        return 2
    parsed = urllib.parse.urlsplit(dsn)
    pg_user = urllib.parse.unquote(parsed.username or "intellect_team")
    pg_password = urllib.parse.unquote(parsed.password or "")
    api_key = src_env.get("API_SERVER_KEY") or src_env.get("API_SERVER_TOKEN") or ""
    if not api_key:
        print("source .env has no API_SERVER_KEY", file=sys.stderr)
        return 2
    new_db = "intellect_team_r6b"

    tmp_home = Path(tempfile.mkdtemp(prefix="r6b-gw-"))
    log_path = tmp_home / "gateway.log"
    proc = None
    try:
        subprocess.run(["docker", "rm", "-f", PG_CONTAINER], capture_output=True, text=True)
        run = subprocess.run(
            [
                "docker", "run", "-d", "--name", PG_CONTAINER,
                "-e", f"POSTGRES_USER={pg_user}",
                "-e", f"POSTGRES_PASSWORD={pg_password}",
                "-e", f"POSTGRES_DB={new_db}",
                "-p", f"127.0.0.1:{PG_PORT}:5432",
                PG_IMAGE,
            ],
            capture_output=True, text=True,
        )
        if run.returncode != 0:
            print("docker run failed:", run.stderr.strip()[:300], file=sys.stderr)
            return 3
        ready = False
        for _ in range(60):
            chk = subprocess.run(
                ["docker", "exec", PG_CONTAINER, "pg_isready", "-U", pg_user, "-d", new_db],
                capture_output=True, text=True,
            )
            if chk.returncode == 0:
                ready = True
                break
            time.sleep(0.5)
        if not ready:
            print("isolated postgres did not become ready", file=sys.stderr)
            return 3

        new_dsn = f"postgresql://{pg_user}:{pg_password}@127.0.0.1:{PG_PORT}/{new_db}?sslmode=disable"
        cfg.setdefault("storage", {}).setdefault("postgresql", {})
        cfg["storage"]["postgresql"]["dsn"] = new_dsn
        for section in ("cache", "events"):
            block = cfg.get(section)
            if isinstance(block, dict) and block.get("redis_url"):
                u = urllib.parse.urlsplit(str(block["redis_url"]))
                block["redis_url"] = urllib.parse.urlunsplit(
                    (u.scheme, u.netloc, f"/{REDIS_DB}", u.query, u.fragment)
                )
        (tmp_home / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        os.chmod(tmp_home / "config.yaml", 0o600)
        (tmp_home / ".env").write_text("", encoding="utf-8")

        env = dict(os.environ)
        env.update({
            "INTELLECT_HOME": str(tmp_home),
            "INTELLECT_TENANT_ID": TENANT_B,
            "INTELLECT_TENANT_STARTUP_ASSERT": "1",
            "API_SERVER_ENABLED": "1",
            "API_SERVER_PORT": str(PORT_B),
            "API_SERVER_BIND_ADDRESS": "127.0.0.1",
            "API_SERVER_KEY": api_key,
            "INTELLECT_MCP_API_WARMUP": "0",
            "RUST_LOG": "info",
        })
        env.pop("INTELLECT_PG_DSN", None)
        base_b = f"http://127.0.0.1:{PORT_B}"

        def spawn(assert_tenant: bool, log_name: str):
            run_env = dict(env)
            run_env["INTELLECT_TENANT_STARTUP_ASSERT"] = "1" if assert_tenant else "0"
            log_file = open(tmp_home / log_name, "w", encoding="utf-8")
            return subprocess.Popen(
                [str(GATEWAY_BIN)], env=run_env, stdout=log_file,
                stderr=subprocess.STDOUT, cwd=str(TEAM_REPO),
            )

        # Bootstrap pass: migrations seed the default tenant alongside ours;
        # remove the seed row so instance-per-tenant assertion (1 row) holds.
        init_proc = spawn(False, "gateway-init.log")
        try:
            if not _wait_health(f"{base_b}/health", init_proc, tmp_home / "gateway-init.log"):
                print("init gateway failed; log tail:", file=sys.stderr)
                print(_tail(tmp_home / "gateway-init.log"), file=sys.stderr)
                return 4
        finally:
            try:
                init_proc.terminate()
                init_proc.wait(timeout=10)
            except Exception:
                try:
                    init_proc.kill()
                except Exception:
                    pass
        clean = subprocess.run(
            [
                "docker", "exec", PG_CONTAINER, "psql", "-U", pg_user, "-d", new_db,
                "-c", f"DELETE FROM tenants WHERE id <> '{TENANT_B}'",
            ],
            capture_output=True, text=True,
        )
        if clean.returncode != 0:
            print("tenant prune failed:", clean.stderr[:300], file=sys.stderr)
            return 4

        proc = spawn(True, "gateway.log")
        if not _wait_health(f"{base_b}/health", proc, log_path):
            print("second gateway failed to start; log tail:", file=sys.stderr)
            print(_tail(log_path), file=sys.stderr)
            print("exit code:", proc.poll(), file=sys.stderr)
            return 4

        b_ok = _http(f"{base_b}/v1/models", token=api_key, tenant=TENANT_B)
        b_wrong = _http(f"{base_b}/v1/models", token=api_key, tenant=TENANT_A)
        b_no_header = _http(f"{base_b}/v1/models", token=api_key)
        a_ok = _http(f"http://127.0.0.1:{PORT_A}/v1/models", token=api_key, tenant=TENANT_A)
        a_wrong = _http(f"http://127.0.0.1:{PORT_A}/v1/models", token=api_key, tenant=TENANT_B)

        models = 0
        if isinstance(b_ok.get("body"), dict):
            data = b_ok["body"].get("data")
            models = len(data) if isinstance(data, list) else 0

        evidence = {
            "case": "TC-R6B-02-second-gateway",
            "secondInstance": {
                "port": PORT_B,
                "tenantId": TENANT_B,
                "isolatedPostgres": {"container": PG_CONTAINER, "hostPort": PG_PORT, "database": new_db},
                "redisDb": REDIS_DB,
                "startupAssert": True,
                "health": "200",
            },
            "primaryInstance": {"port": PORT_A, "tenantId": TENANT_A},
            "checks": {
                "secondModelsWithOwnTenant": {"status": b_ok["status"], "modelCount": models},
                "secondModelsWithOtherTenant": b_wrong,
                "secondModelsWithoutTenantHeader": {
                    "status": b_no_header["status"],
                    "errorCode": ((b_no_header.get("body") or {}).get("error") or {}).get("code")
                    if isinstance(b_no_header.get("body"), dict) else None,
                },
                "primaryModelsWithOwnTenant": {
                    "status": a_ok["status"],
                    "modelCount": len((a_ok.get("body") or {}).get("data") or [])
                    if isinstance(a_ok.get("body"), dict) else 0,
                },
                "primaryModelsWithSecondTenant": a_wrong,
            },
        }
        out_file = OUT_DIR / "r6b-second-gateway-evidence.json"
        out_file.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
        ok = (
            b_ok["status"] == 200
            and models >= 0
            and b_wrong["status"] == 403
            and isinstance(b_wrong.get("body"), dict)
            and ((b_wrong["body"].get("error") or {}).get("code") == "tenant_mismatch")
            and a_ok["status"] == 200
            and a_wrong["status"] == 403
            and isinstance(a_wrong.get("body"), dict)
            and ((a_wrong["body"].get("error") or {}).get("code") == "tenant_mismatch")
        )
        print("RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 5
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        subprocess.run(["docker", "rm", "-f", PG_CONTAINER], capture_output=True, text=True)
        shutil.rmtree(tmp_home, ignore_errors=True)
        try:
            subprocess.run(
                ["redis-cli", "-n", REDIS_DB, "FLUSHDB"],
                capture_output=True, text=True, timeout=5,
            )
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
