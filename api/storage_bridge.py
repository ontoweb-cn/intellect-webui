"""
W1 storage bridge — WebUI state.db access via agent storage factory.

Resolves the active or named profile's INTELLECT_HOME, loads merged
``storage.*`` config, and opens ``SessionDB`` on the same path the agent
uses (``storage.sqlite.path`` or default ``state.db``).

Callers should use :func:`get_session_db` / :func:`resolve_state_db_path`
instead of constructing ``SessionDB`` or ``sqlite3.connect`` directly.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger(__name__)


def resolve_intellect_home(profile: str | None = None) -> Path:
    """Return INTELLECT_HOME for *profile* (name) or the active WebUI profile.

    When *profile* is explicit, invalid names or resolution failures raise
    :class:`LookupError` so callers do not fall back to the active profile's
    DB (#2762).
    """
    if profile is None:
        try:
            from api.profiles import get_active_intellect_home

            return Path(get_active_intellect_home()).expanduser().resolve()
        except Exception:
            logger.debug("active profile home resolution failed, using env")
            return Path(
                os.getenv("INTELLECT_HOME", str(Path.home() / ".intellect"))
            ).expanduser().resolve()

    from api.profiles import (
        _PROFILE_ID_RE,
        _is_root_profile,
        _resolve_profile_home_for_name,
    )

    if profile == "":
        raise LookupError("empty profile name")
    if not _is_root_profile(profile) and not _PROFILE_ID_RE.fullmatch(profile):
        raise LookupError(f"invalid profile name: {profile!r}")

    return Path(_resolve_profile_home_for_name(profile)).expanduser().resolve()


@contextmanager
def _scoped_intellect_home(home: Path) -> Iterator[None]:
    previous = os.environ.get("INTELLECT_HOME")
    os.environ["INTELLECT_HOME"] = str(home)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("INTELLECT_HOME", None)
        else:
            os.environ["INTELLECT_HOME"] = previous


def get_storage_manager_for_profile(profile: str | None = None) -> Any | None:
    """Return agent :class:`~agent.storage.StorageManager` for *profile*, or None."""
    try:
        from agent.webui_storage import get_webui_storage_manager
    except ImportError:
        return None

    home = resolve_intellect_home(profile)
    try:
        with _scoped_intellect_home(home):
            return get_webui_storage_manager()
    except Exception:
        logger.debug("get_storage_manager_for_profile failed", exc_info=True)
        return None


def resolve_storage_backend_name(profile: str | None = None) -> str:
    """Active storage backend for *profile* (``sqlite`` or ``postgresql``)."""
    try:
        from agent.storage.factory import get_storage_backend_name
        from intellect_cli.config import load_config
    except ImportError:
        return "sqlite"

    try:
        home = resolve_intellect_home(profile)
    except LookupError:
        return "sqlite"

    try:
        with _scoped_intellect_home(home):
            return get_storage_backend_name(load_config())
    except Exception:
        logger.debug("resolve_storage_backend_name failed", exc_info=True)
        return "sqlite"


def resolve_state_db_path(profile: str | None = None) -> Path | None:
    """Return the on-disk SQLite ``state.db`` path when backend is sqlite.

    When ``storage.backend`` is ``postgresql``, returns ``None`` — the active store
    is PostgreSQL; do not use this for existence checks or ``sqlite3.connect``.
    """
    if resolve_storage_backend_name(profile) == "postgresql":
        return None
    home = resolve_intellect_home(profile)
    with _scoped_intellect_home(home):
        manager = get_storage_manager_for_profile(profile)
        if manager is not None:
            db_path = getattr(manager.db, "db_path", None)
            if db_path:
                try:
                    return Path(db_path).expanduser().resolve()
                except Exception:
                    logger.debug("storage manager db path failed", exc_info=True)
        from intellect_cli.config import load_config

        cfg = load_config()
        storage = cfg.get("storage") if isinstance(cfg.get("storage"), dict) else {}
        sqlite = storage.get("sqlite") if isinstance(storage.get("sqlite"), dict) else {}
        custom = str(sqlite.get("path") or "").strip()
        if custom:
            return Path(custom).expanduser().resolve()
    return (home / "state.db").resolve()


def state_storage_available(profile: str | None = None) -> bool:
    """True when the profile has a readable session store (SQLite file or PG backend)."""
    if resolve_storage_backend_name(profile) == "postgresql":
        try:
            from intellect_cli.config import load_config
        except ImportError:
            return False
        try:
            home = resolve_intellect_home(profile)
        except LookupError:
            return False
        try:
            with _scoped_intellect_home(home):
                cfg = load_config()
        except Exception:
            logger.debug("state_storage_available config load failed", exc_info=True)
            return False
        storage = cfg.get("storage") if isinstance(cfg.get("storage"), dict) else {}
        pg = storage.get("postgresql") if isinstance(storage.get("postgresql"), dict) else {}
        dsn = str(pg.get("dsn") or os.getenv("INTELLECT_PG_DSN") or "").strip()
        return bool(dsn)
    db_path = resolve_state_db_path(profile)
    return bool(db_path and db_path.is_file())


def table_column_names(db: Any, table: str) -> set[str]:
    """Return column names for *table* on the active SessionDB connection."""
    conn = db._conn
    dialect = getattr(getattr(db, "_storage_backend", None), "dialect", "sqlite")
    if dialect == "postgresql":
        cur = conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ?",
            (table,),
        )
        names: set[str] = set()
        for row in cur.fetchall():
            if hasattr(row, "keys"):
                names.add(str(row["column_name"]))
            else:
                names.add(str(row[0]))
        return names
    cur = conn.execute(f'PRAGMA table_info("{table}")')
    return {str(row[1]) for row in cur.fetchall()}


@contextmanager
def open_session_db(profile: str | None = None) -> Iterator[Any]:
    """Context manager around :func:`get_session_db` (always closes)."""
    db = get_session_db(profile)
    if db is None:
        yield None
        return
    try:
        yield db
    finally:
        try:
            db.close()
        except Exception:
            logger.debug("open_session_db close failed", exc_info=True)


def get_session_db(profile: str | None = None):
    """Open :class:`intellect_state.SessionDB` for *profile* (caller must ``close()``).

    Uses the agent storage factory when ``storage.backend`` is ``postgresql`` (W2).
    For SQLite, opens the profile's ``state.db`` file when it exists.
    """
    try:
        from intellect_state import SessionDB
    except ImportError:
        return None

    try:
        home = resolve_intellect_home(profile)
    except LookupError:
        logger.debug("refusing state.db open for invalid profile %r", profile)
        return None

    try:
        with _scoped_intellect_home(home):
            if resolve_storage_backend_name(profile) == "postgresql":
                return SessionDB()
            db_path = resolve_state_db_path(profile)
            if db_path is None or not db_path.is_file():
                return None
            return SessionDB(db_path=db_path)
    except Exception:
        logger.debug("Failed to open SessionDB for profile %r", profile, exc_info=True)
        return None
