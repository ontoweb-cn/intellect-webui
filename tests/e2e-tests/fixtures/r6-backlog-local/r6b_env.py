"""Shared helpers for r6-backlog-local fixtures (paths, env, isolated WebUI)."""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(os.environ.get("R6_WEBUI_REPO") or FIXTURE_DIR.parents[3]).resolve()
TEAM_REPO = Path(os.environ.get("R6_TEAM_REPO") or (REPO_ROOT.parent / "intellect-team")).resolve()
TEMP_ROOT = Path(os.environ.get("R6_TMP_DIR") or Path(tempfile.gettempdir()) / "r6b-run")
OUT_DIR = Path(
    os.environ.get("R6B_OUT_DIR") or REPO_ROOT / "tests" / "e2e-tests" / "results" / "r6-backlog-local"
)
PYTHON = os.environ.get("R6B_PYTHON") or str(REPO_ROOT / ".venv" / "bin" / "python")


def load_webui_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    dotenv = REPO_ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key and key not in env:
                env[key] = value.strip().strip('"').strip("'")
    if extra:
        env.update({k: str(v) for k, v in extra.items()})
    return env


def chrome_path() -> str:
    explicit = os.environ.get("R6_CHROME")
    if explicit:
        return explicit
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if os.path.exists(mac):
        return mac
    for name in ("google-chrome", "chromium", "chromium-browser"):
        from shutil import which

        found = which(name)
        if found:
            return found
    return "Google Chrome"


def start_webui(port: int, extra_env: dict[str, str], log_name: str) -> tuple[subprocess.Popen, Path]:
    env = load_webui_env({"INTELLECT_WEBUI_PORT": str(port), "INTELLECT_WEBUI_HOST": "127.0.0.1", **extra_env})
    log_path = TEMP_ROOT / log_name
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [PYTHON, "server.py"],
        cwd=str(REPO_ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    deadline = time.time() + 45
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as resp:
                if resp.status == 200:
                    return proc, log_path
        except Exception:
            pass
        time.sleep(0.4)
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        pass
    tail = ""
    try:
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
    except Exception:
        pass
    raise RuntimeError(f"isolated WebUI on :{port} failed to start; log={log_path}\n{tail}")


def stop_proc(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=8)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
