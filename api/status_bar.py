"""D-03 WebUI status bar field contract and member-preference resolution.

The field vocabulary and canonical ordering mirror the CLI/TUI
``display.status_bar.fields`` contract (see
``docs/cli-tui-webapp-interaction-manual.md`` §8.4).  WebUI only renders a
subset of those fields today; the others are accepted/preserved so a config
written for a newer client never breaks or loses data here.
"""

from __future__ import annotations

from typing import Any

# Canonical order mirrors intellect-tui/src/status.rs rendering order.
STATUS_BAR_FIELD_ORDER = [
    "model",
    "title",
    "total_tokens",
    "duration",
    "prompt_elapsed",
    "context_pct",
    "cache_hit",
    "cache_state",
    "tps",
    "latency",
    "context_detail",
    "compressions",
    "bg_subagents",
    "bg_tasks",
    "bg_processes",
    "goal",
    "queue_depth",
    "focus",
    "vim_mode",
    "git_branch",
    "idle_since",
    "stash",
    "battery",
    "yolo",
]

ALL_KNOWN_FIELDS = frozenset(STATUS_BAR_FIELD_ORDER)

# Fields WebUI Phase 1 can actually render.  ``vim_mode`` intentionally stays
# out until D-02 lands; ``total_tokens`` / ``git_branch`` are opt-in only.
WEBUI_SUPPORTED_FIELDS = [
    "model",
    "total_tokens",
    "duration",
    "context_pct",
    "cache_hit",
    "tps",
    "latency",
    "context_detail",
    "bg_tasks",
    "queue_depth",
    "git_branch",
]

WEBUI_SUPPORTED_SET = frozenset(WEBUI_SUPPORTED_FIELDS)

# TUI default set intersected with WebUI-supported fields (vim_mode excluded;
# total_tokens/git_branch are opt-in per contract).
WEBUI_DEFAULT_FIELDS = [
    "model",
    "duration",
    "context_pct",
    "cache_hit",
    "tps",
    "latency",
    "context_detail",
    "bg_tasks",
    "queue_depth",
]

WEBUI_OPT_IN_FIELDS = ["total_tokens", "git_branch"]

MAX_FIELDS = 64
MAX_FIELD_NAME_LEN = 64


def sanitize_status_bar_fields(raw: Any) -> list[str]:
    """Normalize a raw fields list while preserving unknown names.

    - non-list / non-string entries are dropped;
    - values are stripped, deduped and capped;
    - unknown field names are kept (forward compatibility) for storage, but
      rendering later filters them against the supported set.
    """
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        name = item.strip()
        if not name or len(name) > MAX_FIELD_NAME_LEN:
            continue
        if name in out:
            continue
        out.append(name)
        if len(out) >= MAX_FIELDS:
            break
    return out


def _ordered_supported(selected: set[str]) -> list[str]:
    return [
        field
        for field in STATUS_BAR_FIELD_ORDER
        if field in WEBUI_SUPPORTED_SET and field in selected
    ]


def load_config_status_bar_fields() -> list[str]:
    """Read ``display.status_bar.fields`` from the active config.yaml."""
    try:
        from api.config import _get_config_path, _load_yaml_config_file

        data = _load_yaml_config_file(_get_config_path()) or {}
        display = data.get("display") if isinstance(data, dict) else None
        status_bar = display.get("status_bar") if isinstance(display, dict) else None
        raw = status_bar.get("fields") if isinstance(status_bar, dict) else None
        return sanitize_status_bar_fields(raw)
    except Exception:
        return []


def resolve_status_bar_preferences(
    stored_fields: Any,
    config_fields: Any = None,
) -> dict[str, Any]:
    """Resolve effective WebUI fields with precedence member > config > default.

    ``effective_fields`` is always in the canonical fixed order (filter only,
    never reorder).  Unknown/unsupported names are ignored for rendering while
    remaining in ``saved_fields`` for forward compatibility.
    """
    saved = sanitize_status_bar_fields(stored_fields)
    if config_fields is None:
        config = load_config_status_bar_fields()
    else:
        config = sanitize_status_bar_fields(config_fields)

    if saved:
        source = "member"
        selected = _ordered_supported(set(saved))
    elif config:
        source = "config"
        selected = _ordered_supported(set(config))
    else:
        source = "default"
        selected = _ordered_supported(set(WEBUI_DEFAULT_FIELDS))

    return {
        "saved_fields": saved,
        "effective_fields": selected,
        "default_fields": _ordered_supported(set(WEBUI_DEFAULT_FIELDS)),
        "supported_fields": _ordered_supported(WEBUI_SUPPORTED_SET),
        "field_order": [
            field for field in STATUS_BAR_FIELD_ORDER if field in ALL_KNOWN_FIELDS
        ],
        "opt_in_fields": list(WEBUI_OPT_IN_FIELDS),
        "source": source,
    }
