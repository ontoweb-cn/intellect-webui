"""Shared, parameterized configuration for R6 follow-up fixtures.

All paths/URLs/ports come from environment variables with repo-relative or
tempdir defaults, so these fixtures can run from any checkout without editing
hardcoded absolute paths. Variable names: R6_WEBUI_REPO, R6_TEAM_REPO,
R6_TMP_DIR, R6_CHROME, R6_OUT_DIR, R6_BASE_URL, R6_DEBUG_PORT_BASE,
R6_PROFILE_DIR, R6_FIXTURE_PATH, R6_MEMBER_PW_PATH, R6_REDIS_URL.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

FIXTURE_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(os.environ.get("R6_WEBUI_REPO") or FIXTURE_DIR.parents[3]).resolve()
TEAM_REPO = Path(
    os.environ.get("R6_TEAM_REPO") or (REPO_ROOT.parent / "intellect-team")
).resolve()
TEMP_ROOT = Path(os.environ.get("R6_TMP_DIR") or tempfile.gettempdir())


def _env(name: str, default: str | None = None) -> str | None:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw


def chrome_path() -> str:
    explicit = _env("R6_CHROME")
    if explicit:
        return explicit
    for candidate in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(candidate)
        if found:
            return found
    mac = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if os.path.exists(mac):
        return mac
    return "Google Chrome"


def out_dir() -> Path:
    raw = _env("R6_OUT_DIR")
    path = Path(raw) if raw else REPO_ROOT / "tests" / "e2e-tests" / "results" / "r6-followup"
    path.mkdir(parents=True, exist_ok=True)
    return path


def base_url(default: str = "http://localhost:9119") -> str:
    return str(_env("R6_BASE_URL", default)).rstrip("/")


def debug_port(offset: int = 0) -> int:
    base = int(_env("R6_DEBUG_PORT_BASE", "9334"))
    return base + int(offset)


def profile_dir(name: str) -> Path:
    raw = _env("R6_PROFILE_DIR")
    if raw:
        return Path(raw)
    return TEMP_ROOT / f"r6f-{name}-chrome"


def fixture_path() -> Path:
    raw = _env("R6_FIXTURE_PATH")
    return Path(raw) if raw else TEMP_ROOT / "r6f_fixture.json"


def member_pw_path() -> Path:
    raw = _env("R6_MEMBER_PW_PATH")
    return Path(raw) if raw else TEMP_ROOT / "r6f_member_pw"


def load_fixture() -> dict:
    return json.loads(fixture_path().read_text(encoding="utf-8"))


def load_member_password() -> str:
    return member_pw_path().read_text(encoding="utf-8").strip()


def redis_url(default: str = "redis://127.0.0.1:6379/0") -> str:
    return str(_env("R6_REDIS_URL", default))


def load_dotenv(path: Path | None = None, *, override: bool = False) -> None:
    """Load KEY=VALUE pairs from a .env file without echoing values."""
    env_path = Path(path) if path is not None else REPO_ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and (override or key not in os.environ):
            os.environ[key] = value
