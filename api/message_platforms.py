"""Message-platform configuration API (P1).

Implements the unified config contract from
``docs/plans/message-platform-settings-design.md``:

- config.yaml top-level ``<platform>:`` blocks are the canonical location for
  non-secret behaviour (enabled, allowed_users, home_channel, ...);
- credentials live in ``~/.intellect/.env`` only;
- env vars remain compatibility overrides (env > YAML > default);
- legacy ``platforms.<id>`` / ``gateway.platforms.<id>`` are read-only aliases
  that can be migrated to the canonical top-level block.
"""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path
from typing import Any

from api.config import reload_config
from api.providers import _get_intellect_home, _load_env_file, _write_env_file

logger = logging.getLogger(__name__)


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raw = str(value).strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def _env_bool_override(name: str) -> bool | None:
    raw = os.getenv(name, "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return None


def _env_sync_enabled() -> bool:
    """Transition flag for env-var compatibility sync (default on until P3)."""
    raw = os.getenv("INTELLECT_WEBUI_SYNC_MSG_PLATFORM_ENV", "").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _secret_hint(value: str) -> str:
    value = str(value or "").strip()
    if not value:
        return ""
    if len(value) <= 8:
        return "•" * len(value)
    return value[:6] + "…"


def _value_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ",".join(str(v) for v in value)
    return str(value)


# ── Platform registry ────────────────────────────────────────────────────────

_PLATFORM_DEFS: dict[str, dict[str, Any]] = {
    "telegram": {
        "label": "Telegram",
        "emoji": "💬",
        "fields": [
            {"key": "token", "label_key": "message_platforms_field_token",
             "type": "password", "secret": True, "required": True,
             "env_var": "TELEGRAM_BOT_TOKEN", "yaml_key": ["telegram", "token"]},
            {"key": "allowed_users", "label_key": "message_platforms_field_allowed_users",
             "type": "textarea", "secret": False,
             "env_var": "TELEGRAM_ALLOWED_USERS", "yaml_key": ["telegram", "allowed_users"]},
            {"key": "home_channel", "label_key": "message_platforms_field_home_channel",
             "type": "text", "secret": False,
             "env_var": "TELEGRAM_HOME_CHANNEL", "yaml_key": ["telegram", "home_channel"]},
            {"key": "reply_to_mode", "label_key": "message_platforms_field_reply_to_mode",
             "type": "select", "secret": False,
             "options": ["first", "all", "off"],
             "yaml_key": ["telegram", "reply_to_mode"]},
            {"key": "require_mention", "label_key": "message_platforms_field_require_mention",
             "type": "bool", "secret": False,
             "yaml_key": ["telegram", "require_mention"]},
        ],
    },
    "discord": {
        "label": "Discord",
        "emoji": "🎮",
        "fields": [
            {"key": "token", "label_key": "message_platforms_field_token",
             "type": "password", "secret": True, "required": True,
             "env_var": "DISCORD_BOT_TOKEN", "yaml_key": ["discord", "token"]},
            {"key": "allowed_users", "label_key": "message_platforms_field_allowed_users",
             "type": "textarea", "secret": False,
             "env_var": "DISCORD_ALLOWED_USERS", "yaml_key": ["discord", "allowed_users"]},
            {"key": "home_channel", "label_key": "message_platforms_field_home_channel",
             "type": "text", "secret": False,
             "env_var": "DISCORD_HOME_CHANNEL", "yaml_key": ["discord", "home_channel"]},
        ],
    },
    "slack": {
        "label": "Slack",
        "emoji": "📝",
        "fields": [
            {"key": "bot_token", "label_key": "message_platforms_field_bot_token",
             "type": "password", "secret": True, "required": True,
             "env_var": "SLACK_BOT_TOKEN", "yaml_key": ["slack", "token"]},
            {"key": "app_token", "label_key": "message_platforms_field_app_token",
             "type": "password", "secret": True,
             "env_var": "SLACK_APP_TOKEN", "yaml_key": ["slack", "app_token"]},
            {"key": "allowed_users", "label_key": "message_platforms_field_allowed_users",
             "type": "textarea", "secret": False,
             "env_var": "SLACK_ALLOWED_USERS", "yaml_key": ["slack", "allowed_users"]},
            {"key": "home_channel", "label_key": "message_platforms_field_home_channel",
             "type": "text", "secret": False,
             "env_var": "SLACK_HOME_CHANNEL", "yaml_key": ["slack", "home_channel"]},
        ],
    },
    "dingtalk": {
        "label": "钉钉",
        "emoji": "📌",
        "fields": [
            {"key": "client_id", "label_key": "message_platforms_field_client_id",
             "type": "text", "secret": False, "required": True,
             "env_var": "DINGTALK_CLIENT_ID", "yaml_key": ["dingtalk", "client_id"]},
            {"key": "client_secret", "label_key": "message_platforms_field_client_secret",
             "type": "password", "secret": True, "required": True,
             "env_var": "DINGTALK_CLIENT_SECRET", "yaml_key": ["dingtalk", "client_secret"]},
            {"key": "allowed_users", "label_key": "message_platforms_field_allowed_users",
             "type": "textarea", "secret": False,
             "env_var": "DINGTALK_ALLOWED_USERS", "yaml_key": ["dingtalk", "allowed_users"]},
            {"key": "home_channel", "label_key": "message_platforms_field_home_channel",
             "type": "text", "secret": False,
             "env_var": "DINGTALK_HOME_CHANNEL", "yaml_key": ["dingtalk", "home_channel"]},
        ],
    },
    "feishu": {
        "label": "飞书",
        "emoji": "🐦",
        "fields": [
            {"key": "app_id", "label_key": "message_platforms_field_app_id",
             "type": "text", "secret": False, "required": True,
             "env_var": "FEISHU_APP_ID", "yaml_key": ["feishu", "app_id"]},
            {"key": "app_secret", "label_key": "message_platforms_field_app_secret",
             "type": "password", "secret": True, "required": True,
             "env_var": "FEISHU_APP_SECRET", "yaml_key": ["feishu", "app_secret"]},
            {"key": "domain", "label_key": "message_platforms_field_domain",
             "type": "select", "secret": False,
             "options": ["feishu", "lark"],
             "env_var": "FEISHU_DOMAIN", "yaml_key": ["feishu", "domain"]},
            {"key": "connection_mode", "label_key": "message_platforms_field_connection_mode",
             "type": "select", "secret": False,
             "options": ["websocket", "webhook"],
             "env_var": "FEISHU_CONNECTION_MODE", "yaml_key": ["feishu", "connection_mode"]},
            {"key": "allowed_users", "label_key": "message_platforms_field_allowed_users",
             "type": "textarea", "secret": False,
             "env_var": "FEISHU_ALLOWED_USERS", "yaml_key": ["feishu", "allowed_users"]},
            {"key": "home_channel", "label_key": "message_platforms_field_home_channel",
             "type": "text", "secret": False,
             "env_var": "FEISHU_HOME_CHANNEL", "yaml_key": ["feishu", "home_channel"]},
        ],
    },
    "wecom": {
        "label": "企业微信",
        "emoji": "💼",
        "fields": [
            {"key": "bot_id", "label_key": "message_platforms_field_bot_id",
             "type": "text", "secret": False, "required": True,
             "env_var": "WECOM_BOT_ID", "yaml_key": ["wecom", "bot_id"]},
            {"key": "secret", "label_key": "message_platforms_field_secret",
             "type": "password", "secret": True, "required": True,
             "env_var": "WECOM_SECRET", "yaml_key": ["wecom", "secret"]},
            {"key": "allowed_users", "label_key": "message_platforms_field_allowed_users",
             "type": "textarea", "secret": False,
             "env_var": "WECOM_ALLOWED_USERS", "yaml_key": ["wecom", "allowed_users"]},
            {"key": "home_channel", "label_key": "message_platforms_field_home_channel",
             "type": "text", "secret": False,
             "env_var": "WECOM_HOME_CHANNEL", "yaml_key": ["wecom", "home_channel"]},
        ],
    },
    "weixin": {
        "label": "微信",
        "emoji": "💚",
        "fields": [
            {"key": "account_id", "label_key": "message_platforms_field_account_id",
             "type": "text", "secret": False, "required": True,
             "env_var": "WEIXIN_ACCOUNT_ID", "yaml_key": ["weixin", "account_id"]},
            {"key": "token", "label_key": "message_platforms_field_token",
             "type": "password", "secret": True, "required": True,
             "env_var": "WEIXIN_TOKEN", "yaml_key": ["weixin", "token"]},
            {"key": "allowed_users", "label_key": "message_platforms_field_allowed_users",
             "type": "textarea", "secret": False,
             "env_var": "WEIXIN_ALLOWED_USERS", "yaml_key": ["weixin", "allowed_users"]},
            {"key": "home_channel", "label_key": "message_platforms_field_home_channel",
             "type": "text", "secret": False,
             "env_var": "WEIXIN_HOME_CHANNEL", "yaml_key": ["weixin", "home_channel"]},
        ],
    },
    "email": {
        "label": "Email",
        "emoji": "📧",
        "fields": [
            {"key": "address", "label_key": "message_platforms_field_address",
             "type": "text", "secret": False, "required": True,
             "env_var": "EMAIL_ADDRESS", "yaml_key": ["email", "address"]},
            {"key": "password", "label_key": "message_platforms_field_password",
             "type": "password", "secret": True, "required": True,
             "env_var": "EMAIL_PASSWORD", "yaml_key": ["email", "password"]},
            {"key": "imap_host", "label_key": "message_platforms_field_imap_host",
             "type": "text", "secret": False, "required": True,
             "env_var": "EMAIL_IMAP_HOST", "yaml_key": ["email", "imap_host"]},
            {"key": "smtp_host", "label_key": "message_platforms_field_smtp_host",
             "type": "text", "secret": False, "required": True,
             "env_var": "EMAIL_SMTP_HOST", "yaml_key": ["email", "smtp_host"]},
            {"key": "allowed_senders", "label_key": "message_platforms_field_allowed_senders",
             "type": "textarea", "secret": False,
             "env_var": "EMAIL_ALLOWED_SENDERS", "yaml_key": ["email", "allowed_senders"]},
            {"key": "home_channel", "label_key": "message_platforms_field_home_channel",
             "type": "text", "secret": False,
             "env_var": "EMAIL_HOME_ADDRESS", "yaml_key": ["email", "home_channel"]},
        ],
    },
}


def _config_path() -> Path:
    from api.intellect_home import get_config_path
    return get_config_path()


def _load_raw_config() -> dict:
    from api.config import _load_yaml_config_file
    return _load_yaml_config_file(_config_path())


def _env_values() -> dict[str, str]:
    return _load_env_file(_get_intellect_home() / ".env")


def _yaml_platform_block(cfg: dict, platform_id: str) -> dict:
    block = cfg.get(platform_id)
    return block if isinstance(block, dict) else {}


def _legacy_platform_block(cfg: dict, platform_id: str) -> dict:
    legacy = {}
    platforms = cfg.get("platforms")
    if isinstance(platforms, dict) and isinstance(platforms.get(platform_id), dict):
        legacy = dict(platforms[platform_id])
    gateway = cfg.get("gateway")
    if isinstance(gateway, dict):
        gw_platforms = gateway.get("platforms")
        if isinstance(gw_platforms, dict) and isinstance(gw_platforms.get(platform_id), dict):
            gw_block = gw_platforms[platform_id]
            if isinstance(gw_block, dict):
                legacy = {**legacy, **gw_block}
    return legacy


def _field_value(field: dict, platform_id: str, cfg: dict, env_values: dict) -> tuple[str, str]:
    """Return (effective_value, source) for a field: env > YAML > default."""
    env_var = field.get("env_var")
    if env_var:
        env_value = os.getenv(env_var, "").strip()
        if not env_value:
            env_value = str(env_values.get(env_var) or "").strip()
        if env_value:
            return env_value, "env"

    yaml_key = field.get("yaml_key")
    if yaml_key:
        node: Any = cfg
        for part in yaml_key:
            if not isinstance(node, dict) or part not in node:
                node = None
                break
            node = node[part]
        if node is not None and str(node).strip():
            return _value_str(node), "yaml"

    legacy = _legacy_platform_block(cfg, platform_id)
    if legacy:
        legacy_key = field.get("legacy_key") or field.get("key")
        if legacy_key in legacy and str(legacy.get(legacy_key) or "").strip():
            return _value_str(legacy[legacy_key]), "yaml_legacy"
    return "", "default"


def _platform_configured(platform_id: str, cfg: dict, env_values: dict) -> bool:
    definition = _PLATFORM_DEFS.get(platform_id)
    if not definition:
        return False
    for field in definition["fields"]:
        if not field.get("required"):
            continue
        value, _source = _field_value(field, platform_id, cfg, env_values)
        if not value.strip():
            return False
    return True


def _effective_enabled(platform_id: str, cfg: dict, env_values: dict) -> tuple[bool, str]:
    env_flag = _env_bool_override(f"{platform_id.upper()}_ENABLED")
    if env_flag is not None:
        return env_flag, "env"
    block = _yaml_platform_block(cfg, platform_id)
    if "enabled" in block:
        return _coerce_bool(block["enabled"], False), "yaml"
    return _platform_configured(platform_id, cfg, env_values), "credentials"


def _runtime_platform_states() -> tuple[dict[str, dict], bool]:
    """Return (platform_states, gateway_configured_or_running)."""
    try:
        from gateway.status import read_runtime_status
        payload = read_runtime_status() or {}
        platforms = payload.get("platforms") or {}
        gateway_state = payload.get("gateway_state")
        return (
            {str(k): v for k, v in platforms.items() if isinstance(v, dict)},
            gateway_state in {"running", "stopped"},
        )
    except Exception:
        try:
            home = _get_intellect_home()
            payload_path = home.parent / "gateway_state.json"
            if not payload_path.exists():
                payload_path = home / "gateway_state.json"
            if payload_path.exists():
                import json
                payload = json.loads(payload_path.read_text(encoding="utf-8"))
                platforms = payload.get("platforms") or {}
                gateway_state = payload.get("gateway_state")
                return (
                    {str(k): v for k, v in platforms.items() if isinstance(v, dict)},
                    gateway_state in {"running", "stopped"},
                )
        except Exception:
            pass
    return {}, False


def get_message_platforms() -> dict[str, Any]:
    cfg = _load_raw_config()
    env_values = _env_values()
    platform_states, gateway_known = _runtime_platform_states()
    platforms = []

    for platform_id, definition in _PLATFORM_DEFS.items():
        block = _yaml_platform_block(cfg, platform_id)
        legacy = _legacy_platform_block(cfg, platform_id)
        enabled, enabled_source = _effective_enabled(platform_id, cfg, env_values)
        configured = _platform_configured(platform_id, cfg, env_values)
        fields = []
        for field in definition["fields"]:
            value, source = _field_value(field, platform_id, cfg, env_values)
            item: dict[str, Any] = {
                "key": field["key"],
                "label_key": field.get("label_key", ""),
                "type": field.get("type", "text"),
                "secret": bool(field.get("secret")),
                "required": bool(field.get("required")),
                "source": source,
            }
            if field.get("options"):
                item["options"] = field["options"]
            if field.get("env_var"):
                item["env_var"] = field["env_var"]
            if field.get("secret"):
                item["has_value"] = bool(value)
                if value:
                    item["hint"] = _secret_hint(value)
            else:
                item["value"] = value
            fields.append(item)

        runtime = platform_states.get(platform_id, {})
        state = str(runtime.get("state") or "").strip() or "unknown"
        if not gateway_known:
            state = "down"
        error = runtime.get("error_message") or runtime.get("error_code")

        platforms.append({
            "id": platform_id,
            "label": definition["label"],
            "emoji": definition.get("emoji", "📡"),
            "source": "builtin",
            "enabled": enabled,
            "enabled_source": enabled_source,
            "configured": configured,
            "legacy_source": bool(legacy) or any(
                field.get("yaml_key") and str(block.get(field["yaml_key"][-1]) or "").strip()
                for field in definition["fields"]
                if field.get("secret")
            ),
            "connected": state,
            "error": error,
            "fields": fields,
            "config_section": {
                "enabled": block.get("enabled"),
                **{
                    f["key"]: block.get(f["key"])
                    for f in definition["fields"]
                    if f["key"] in block and not f.get("secret")
                },
            },
        })

    return {
        "gateway": {
            "configured": gateway_known,
            "running": gateway_known and any(
                st.get("state") in {"connected", "connecting", "retrying"}
                for st in platform_states.values()
            ),
        },
        "platforms": platforms,
    }


def _set_nested(cfg: dict, dotted_key: str, value: Any) -> None:
    parts = dotted_key.split(".")
    node = cfg
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = child
    node[parts[-1]] = value


def _save_config_yaml(updates: dict[str, Any]) -> None:
    config_path = _config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from utils import atomic_roundtrip_yaml_update
        for dotted_key, value in updates.items():
            atomic_roundtrip_yaml_update(config_path, dotted_key, value)
        return
    except Exception:
        logger.debug("atomic_roundtrip_yaml_update unavailable; falling back to yaml rewrite")

    from api.config import _load_yaml_config_file, _save_yaml_config_file
    cfg = _load_yaml_config_file(config_path)
    for dotted_key, value in updates.items():
        _set_nested(cfg, dotted_key, value)
    _save_yaml_config_file(config_path, cfg)


def set_message_platform(platform_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    platform_id = str(platform_id or "").strip().lower()
    definition = _PLATFORM_DEFS.get(platform_id)
    if not definition:
        return {"ok": False, "error": f"Unknown platform: {platform_id}"}

    fields = payload.get("fields") or {}
    if not isinstance(fields, dict):
        return {"ok": False, "error": "fields must be an object"}

    env_updates: dict[str, str | None] = {}
    yaml_updates: dict[str, Any] = {}
    for field in definition["fields"]:
        key = field["key"]
        if key not in fields:
            continue
        raw = fields[key]
        if field.get("secret"):
            env_var = field.get("env_var")
            if not env_var:
                continue
            if raw is None:
                env_updates[env_var] = None
                continue
            value = str(raw).strip()
            if "\n" in value or "\r" in value:
                return {"ok": False, "error": f"{key} must not contain newline characters."}
            if value:
                env_updates[env_var] = value
            # empty string = keep existing value
        else:
            yaml_key = field.get("yaml_key")
            if not yaml_key:
                continue
            dotted = ".".join(yaml_key)
            if raw is None or str(raw).strip() == "":
                yaml_updates[dotted] = None
                env_var = field.get("env_var")
                if env_var:
                    env_updates[env_var] = None
                continue
            value: Any = str(raw).strip()
            if field.get("type") == "bool":
                value = _coerce_bool(raw, False)
            elif field.get("type") == "textarea":
                value = [v.strip() for v in str(raw).split(",") if v.strip()]
            yaml_updates[dotted] = value
            env_var = field.get("env_var")
            if env_var and _env_sync_enabled():
                env_updates[env_var] = _value_str(value)

    if "enabled" in payload:
        yaml_updates[f"{platform_id}.enabled"] = _coerce_bool(payload.get("enabled"), False)

    try:
        if env_updates:
            _write_env_file(_get_intellect_home() / ".env", env_updates)
        if yaml_updates:
            _save_config_yaml(yaml_updates)
        reload_config()
    except Exception as exc:
        logger.exception("Failed to save message platform %s", platform_id)
        return {"ok": False, "error": str(exc)}

    return {
        "ok": True,
        "platform": platform_id,
        "restart_required": True,
        "platform_status": next(
            (p for p in get_message_platforms()["platforms"] if p["id"] == platform_id),
            None,
        ),
    }


def migrate_message_platforms(dry_run: bool = False) -> dict[str, Any]:
    config_path = _config_path()
    if not config_path.exists():
        return {"ok": True, "migrated": [], "message": "No config.yaml found."}

    cfg = _load_raw_config()
    backup = config_path.with_name(config_path.name + ".bak")

    migrated = []
    conflicts: dict[str, list[str]] = {}
    platforms_cfg = cfg.get("platforms")
    gateway_cfg = cfg.get("gateway")
    gateway_platforms = gateway_cfg.get("platforms") if isinstance(gateway_cfg, dict) else None

    for platform_id in _PLATFORM_DEFS:
        legacy: dict[str, Any] = {}
        if isinstance(platforms_cfg, dict) and isinstance(platforms_cfg.get(platform_id), dict):
            legacy = dict(platforms_cfg[platform_id])
        if isinstance(gateway_platforms, dict) and isinstance(gateway_platforms.get(platform_id), dict):
            gw_block = gateway_platforms[platform_id]
            if isinstance(gw_block, dict):
                legacy = {**legacy, **gw_block}
        if not legacy:
            continue

        block = _yaml_platform_block(cfg, platform_id)
        for key, legacy_value in legacy.items():
            if key in block and block[key] != legacy_value:
                conflicts.setdefault(platform_id, []).append(key)
        merged = {**legacy, **block}
        merged.pop("extra", None)
        cfg[platform_id] = merged
        if isinstance(platforms_cfg, dict):
            platforms_cfg.pop(platform_id, None)
        if isinstance(gateway_platforms, dict):
            gateway_platforms.pop(platform_id, None)
        migrated.append(platform_id)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "migrated": migrated,
            "conflicts": conflicts,
            "backup": str(backup),
            "message": "Dry run — no files were changed.",
        }

    try:
        shutil.copy2(config_path, backup)
    except Exception as exc:
        return {"ok": False, "error": f"Failed to create backup: {exc}"}

    if isinstance(platforms_cfg, dict) and not platforms_cfg:
        cfg.pop("platforms", None)
    if isinstance(gateway_cfg, dict) and isinstance(gateway_platforms, dict) and not gateway_platforms:
        gateway_cfg.pop("platforms", None)
        if not gateway_cfg:
            cfg.pop("gateway", None)

    if not migrated:
        return {"ok": True, "migrated": [], "message": "No legacy platform config found."}

    try:
        from api.config import _save_yaml_config_file
        _save_yaml_config_file(config_path, cfg)
        reload_config()
    except Exception as exc:
        return {"ok": False, "error": f"Failed to write migrated config: {exc}"}

    return {
        "ok": True,
        "migrated": migrated,
        "conflicts": conflicts,
        "backup": str(backup),
        "message": "Legacy platform config migrated to top-level <platform> blocks.",
    }


def rollback_message_platforms_migration() -> dict[str, Any]:
    """Restore ``config.yaml.bak`` created by :func:`migrate_message_platforms`."""
    config_path = _config_path()
    backup = config_path.with_name(config_path.name + ".bak")
    if not backup.exists():
        return {"ok": False, "error": "No migration backup found."}
    try:
        shutil.copy2(backup, config_path)
        reload_config()
    except Exception as exc:
        return {"ok": False, "error": f"Failed to restore backup: {exc}"}
    return {"ok": True, "message": "Restored config.yaml from migration backup."}


def test_message_platform(platform_id: str) -> dict[str, Any]:
    """Lightweight connection probe (P4). Only Telegram is implemented for now."""
    platform_id = str(platform_id or "").strip().lower()
    definition = _PLATFORM_DEFS.get(platform_id)
    if not definition:
        return {"ok": False, "error": f"Unknown platform: {platform_id}"}

    if platform_id == "telegram":
        cfg = _load_raw_config()
        env_values = _env_values()
        token_field = next(
            (f for f in definition["fields"] if f["key"] == "token"),
            None,
        )
        token, _source = _field_value(token_field, platform_id, cfg, env_values) if token_field else ("", "default")
        if not token.strip():
            return {"ok": False, "error": "Telegram bot token is not configured."}
        import json as _json
        import urllib.request as _urlreq
        url = f"https://api.telegram.org/bot{token}/getMe"
        try:
            with _urlreq.urlopen(url, timeout=8) as resp:  # nosec B310
                data = _json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            # P1-1b: urllib exception text can embed the full request URL
            # (bot token included). Redact before it reaches the client —
            # this response exits via j(), not bad(), so redact at source.
            from api.helpers import _redact_text
            return {"ok": False, "error": _redact_text(str(exc))[:300]}
        if not data.get("ok"):
            return {"ok": False, "error": str(data.get("description") or "Telegram API error")[:300]}
        return {"ok": True, "platform": platform_id, "result": data.get("result")}

    return {"ok": False, "error": f"Connection test is not implemented for {platform_id}."}
