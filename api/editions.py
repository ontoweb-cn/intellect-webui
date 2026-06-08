"""Edition metadata for health checks and ops (Community vs Team)."""

from __future__ import annotations

from typing import Any


def get_edition_health_metadata() -> dict[str, Any]:
    """Return edition fields for GET /health (always best-effort)."""
    out: dict[str, Any] = {
        "edition": "unknown",
        "members_enabled": None,
        "storage_backend": None,
        "cache_backend": None,
        "events_backend": None,
        "webui_workers": 1,
    }
    try:
        from intellect_cli.config import load_config
        from intellect_cli.editions import detect_edition

        cfg = load_config()
        out["edition"] = detect_edition(cfg)
        try:
            from agent.membership import is_members_enabled

            out["members_enabled"] = bool(is_members_enabled(cfg))
        except Exception:
            members = cfg.get("members") if isinstance(cfg.get("members"), dict) else {}
            out["members_enabled"] = bool(members.get("enabled"))
        try:
            from agent.storage.factory import get_storage_backend_name
            from agent.cache.factory import get_cache_backend_name
            from agent.events.factory import get_events_backend_name

            out["storage_backend"] = get_storage_backend_name(cfg)
            out["cache_backend"] = get_cache_backend_name(cfg)
            out["events_backend"] = get_events_backend_name(cfg)
        except Exception:
            pass
    except Exception:
        return out

    try:
        from agent.webui_ha import parse_webui_worker_count

        out["webui_workers"] = parse_webui_worker_count()
    except Exception:
        pass

    return out
