"""
Canonical INTELLECT_HOME resolution for Intellect WebUI.

Import-safe module with no internal project dependencies — can be imported from
anywhere without risk of circular imports.  Mirrors the zero-dependency pattern
from intellect-team's ``intellect_constants.py``.

All other modules that need the Intellect home directory should import from here
rather than constructing ``Path.home() / ".intellect"`` themselves.

Usage::

    from api.intellect_home import get_intellect_home

    home = get_intellect_home()
    config_path = home / "config.yaml"

Well-known path getters are provided for the most common paths::

    from api.intellect_home import get_config_path, get_state_dir

    cfg = yaml.safe_load(get_config_path().read_text())
"""

from __future__ import annotations

import os
from contextvars import ContextVar, Token
from pathlib import Path

# ── Override system (per-task, in-process — does not mutate os.environ) ──────────
_UNSET = object()
_INTELLECT_HOME_OVERRIDE: ContextVar[str | object] = ContextVar(
    "_webui_intellect_home_override", default=_UNSET
)


def set_intellect_home_override(path: str | Path | None) -> Token:
    """Set a context-local Intellect home override and return its reset token.

    This is for in-process, per-task scoping.  It deliberately does **not** mutate
    ``os.environ`` because that is shared by every thread in the process.
    """
    value: str | object = _UNSET if path is None else str(path)
    return _INTELLECT_HOME_OVERRIDE.set(value)


def reset_intellect_home_override(token: Token) -> None:
    """Restore the previous context-local Intellect home override."""
    _INTELLECT_HOME_OVERRIDE.reset(token)


def get_intellect_home_override() -> str | None:
    """Return the active context-local Intellect home override, if any."""
    override = _INTELLECT_HOME_OVERRIDE.get()
    if override is _UNSET or not override:
        return None
    return str(override)


# ── Platform-aware default ───────────────────────────────────────────────────────


def _intellect_home_has_webui_state(base: Path) -> bool:
    """Return True when *base* looks like a populated Intellect home with WebUI state.

    Used only on Windows to detect a pre-migration install at the legacy
    ``%USERPROFILE%\\.intellect`` location so we don't strand the user's existing
    sessions/pins/settings if the default moves to ``%LOCALAPPDATA%\\intellect``
    (#2905).  We treat the home as "real" if any of the durable WebUI artifacts
    exist under it — specifically webui/ state, NOT agent-owned files like
    ``config.yaml`` / ``auth.json``.  The agent has defaulted to
    ``%LOCALAPPDATA%\\intellect`` on Windows, so a long-time agent user who never
    ran WebUI at the legacy location would have a stray ``auth.json`` there —
    keying on that would wrongly divert a *fresh* WebUI install to the legacy dir.
    Only ``webui/`` state is what actually gets stranded by the move, so it is
    the correct and narrow signal.  Cheap stat-only checks; never raises.
    """
    try:
        if not base.is_dir():
            return False
        markers = (
            base / "webui" / "sessions",      # WebUI session store
            base / "webui" / "settings.json", # WebUI UI settings + pins
            base / "webui",                   # WebUI state dir at all
        )
        return any(m.exists() for m in markers)
    except OSError:
        return False


def _platform_default_intellect_home() -> Path:
    """Return the platform-aware default Intellect home when INTELLECT_HOME is unset.

    Native Windows Intellect Agent installs default to %LOCALAPPDATA%\\intellect,
    while POSIX installs use ~/.intellect.

    Windows migration safety (#2905): If the Windows default ever moves from
    ``%USERPROFILE%\\.intellect`` to ``%LOCALAPPDATA%\\intellect`` to match the agent,
    upgrading users whose WebUI state still lives at the old location would see an
    empty app.  To avoid stranding that data, prefer the legacy
    ``%USERPROFILE%\\.intellect`` ONLY when it is populated AND the new
    ``%LOCALAPPDATA%\\intellect`` location is not yet established.  This is a
    non-destructive, self-healing fallback: no files are moved, and once the
    new location has state the legacy path is never preferred.  Explicit
    INTELLECT_HOME / INTELLECT_WEBUI_STATE_DIR overrides take precedence upstream
    and are unaffected.
    """
    if os.name == "nt":
        local_app_data = os.getenv("LOCALAPPDATA", "").strip()
        if local_app_data:
            new_home = Path(local_app_data) / "intellect"
            legacy_home = Path.home() / ".intellect"
            # Only fall back to the legacy home if it actually holds state and
            # the new location has not been established yet — the exact
            # post-upgrade fingerprint from #2905.
            if (
                legacy_home != new_home
                and not _intellect_home_has_webui_state(new_home)
                and _intellect_home_has_webui_state(legacy_home)
            ):
                return legacy_home
            return new_home
    return Path.home() / ".intellect"


# ── Primary resolution — the single source of truth ──────────────────────────────


def get_intellect_home() -> Path:
    """Return the Intellect home directory.

    Resolution order:
        1. ContextVar override (per-task, in-process scoping)
        2. ``INTELLECT_HOME`` environment variable
        3. Platform-aware default (``~/.intellect`` on POSIX,
           ``%LOCALAPPDATA%\\intellect`` on Windows)

    This is the **single source of truth** for Intellect home resolution.
    All code that needs the home directory should call this function rather
    than constructing ``Path.home() / ".intellect"`` directly.

    Does NOT consider per-request profile cookies — for that, use
    :func:`api.profiles.get_active_intellect_home`.
    """
    override = get_intellect_home_override()
    if override:
        return Path(override).expanduser()

    val = os.environ.get("INTELLECT_HOME", "").strip()
    if val:
        return Path(val).expanduser()

    return _platform_default_intellect_home()


def _unwrap_profile_home_to_base(home: Path) -> Path:
    """Return the base Intellect home when *home* is already a named profile dir."""
    if home.parent.name == "profiles":
        return home.parent.parent
    return home


def get_default_intellect_root() -> Path:
    """Return the root Intellect directory for profile-level operations.

    Resolution order:
        1. ``INTELLECT_BASE_HOME`` env var (explicit override, highest priority)
        2. ``INTELLECT_HOME`` env var, unwrapping profile subdirs as needed
        3. Platform-aware default (``~/.intellect`` or ``%LOCALAPPDATA%\\intellect``)

    In standard deployments this is ``~/.intellect``.

    In Docker or custom deployments where ``INTELLECT_HOME`` points outside
    ``~/.intellect`` (e.g. ``/opt/data``), returns ``INTELLECT_HOME`` directly
    — that IS the root.

    In profile mode where ``INTELLECT_HOME`` is ``<root>/profiles/<name>``,
    returns ``<root>`` so that profile-level operations can see all profiles.
    Works both for standard (``~/.intellect/profiles/coder``) and Docker
    (``/opt/data/profiles/coder``) layouts.

    Import-safe — no dependencies beyond stdlib.
    """
    # 0. ContextVar override (per-task, in-process scoping)
    override = get_intellect_home_override()
    if override:
        return _unwrap_profile_home_to_base(Path(override).expanduser())

    # 1. Explicit base-home override (test isolation, unusual setups)
    base_override = os.environ.get("INTELLECT_BASE_HOME", "").strip()
    if base_override:
        return _unwrap_profile_home_to_base(Path(base_override).expanduser())

    # 2. Derive from INTELLECT_HOME
    env_home = os.environ.get("INTELLECT_HOME", "").strip()
    if env_home:
        return _unwrap_profile_home_to_base(Path(env_home).expanduser())

    # 3. Platform default
    return _platform_default_intellect_home()


def display_intellect_home() -> str:
    """Return a user-friendly display string for the current INTELLECT_HOME.

    Uses ``~/`` shorthand for readability::

        default:  ``~/.intellect``
        profile:  ``~/.intellect/profiles/coder``
        custom:   ``/opt/intellect-custom``

    Use this in **user-facing** print/log messages instead of hardcoding
    ``~/.intellect``.  For code that needs a real ``Path``, use
    :func:`get_intellect_home` instead.
    """
    home = get_intellect_home()
    try:
        return "~/" + str(home.relative_to(Path.home()))
    except ValueError:
        return str(home)


# ── Profile-aware resolution helper ──────────────────────────────────────────────


def resolve_active_intellect_home() -> Path:
    """Return the active Intellect home directory, with profile awareness.

    Tries the profile-aware :func:`api.profiles.get_active_intellect_home` first
    (which respects the per-request profile cookie), falling back to the base
    :func:`get_intellect_home` when profile resolution is unavailable — e.g. at
    module-import time before profiles are initialized, or in a background thread
    that has no request context.

    This replaces the repeated try/except pattern that was scattered across
    ~14 call sites::

        # Before (repeated at every call site):
        try:
            from api.profiles import get_active_intellect_home
            home = get_active_intellect_home()
        except Exception:
            from api.intellect_home import get_intellect_home
            home = get_intellect_home()

        # After:
        from api.intellect_home import resolve_active_intellect_home
        home = resolve_active_intellect_home()
    """
    try:
        from api.profiles import get_active_intellect_home
        return get_active_intellect_home()
    except Exception:
        return get_intellect_home()


# ── Well-Known Paths ─────────────────────────────────────────────────────────────
# Canonical getters for the most commonly referenced paths under INTELLECT_HOME.
# Using these eliminates scattered Path.home() / ".intellect" / "subdir" patterns
# and ensures consistency across the codebase.


def get_state_dir() -> Path:
    """Return the WebUI state directory.

    ``INTELLECT_WEBUI_STATE_DIR`` env var, or ``<intellect_home>/webui``.
    """
    raw = os.environ.get("INTELLECT_WEBUI_STATE_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return get_intellect_home() / "webui"


def get_config_path() -> Path:
    """Return the path to ``config.yaml`` under the active Intellect home."""
    return get_intellect_home() / "config.yaml"


def get_auth_store_path() -> Path:
    """Return the path to ``auth.json`` under the active Intellect home."""
    return get_intellect_home() / "auth.json"


def get_dotenv_path() -> Path:
    """Return the path to ``.env`` under the active Intellect home."""
    return get_intellect_home() / ".env"


def get_profiles_dir() -> Path:
    """Return the canonical ``profiles/`` directory under the Intellect root.

    This is always ``<root>/profiles`` regardless of which profile is active.
    """
    return get_default_intellect_root() / "profiles"


def get_skills_dir() -> Path:
    """Return the path to the skills directory under the active Intellect home."""
    return get_intellect_home() / "skills"


def get_memories_dir() -> Path:
    """Return the path to the memories directory under the active Intellect home."""
    return get_intellect_home() / "memories"


def get_logs_dir() -> Path:
    """Return the path to the logs directory under the active Intellect home."""
    return get_intellect_home() / "logs"


def get_cron_dir() -> Path:
    """Return the path to the cron directory under the active Intellect home."""
    return get_intellect_home() / "cron"


def get_active_profile_file() -> Path:
    """Return the path to the sticky active_profile file under the Intellect root."""
    return get_default_intellect_root() / "active_profile"
