"""P1 tests for the message-platform configuration API."""

import json
import os
import urllib.request

from tests._pytest_port import BASE


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read()), r.status


def test_get_message_platforms_lists_builtin_platforms():
    data, status = get("/api/message-platforms")
    assert status == 200
    ids = {p["id"] for p in data["platforms"]}
    assert {"telegram", "discord", "slack", "feishu", "dingtalk", "email"} <= ids
    telegram = next(p for p in data["platforms"] if p["id"] == "telegram")
    assert "enabled_source" in telegram
    assert all("has_value" in f or "value" in f for f in telegram["fields"])


def test_get_message_platforms_never_exposes_yaml_secrets(tmp_path, monkeypatch):
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))

    (tmp_path / "config.yaml").write_text(
        "telegram:\n"
        "  enabled: true\n"
        "  token: \"123456:raw-secret\"\n"
        "  home_channel: \"42\"\n",
        encoding="utf-8",
    )

    payload = message_platforms.get_message_platforms()
    telegram = next(p for p in payload["platforms"] if p["id"] == "telegram")
    assert "token" not in telegram["config_section"]
    assert "raw-secret" not in json.dumps(payload)


def test_set_message_platform_writes_env_and_config(tmp_path, monkeypatch):
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))

    result = message_platforms.set_message_platform("telegram", {
        "enabled": True,
        "fields": {
            "token": "123456:test-token",
            "allowed_users": "111,222",
            "home_channel": "333",
        },
    })
    assert result["ok"] is True
    assert result["restart_required"] is True

    env_path = tmp_path / ".env"
    assert "TELEGRAM_BOT_TOKEN=123456:test-token" in env_path.read_text(encoding="utf-8")

    config_text = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    assert "telegram:" in config_text
    assert "allowed_users:" in config_text
    assert "home_channel: '333'" in config_text or "home_channel: \"333\"" in config_text

    # secrets must never be returned by the read API
    payload = message_platforms.get_message_platforms()
    telegram = next(p for p in payload["platforms"] if p["id"] == "telegram")
    token_field = next(f for f in telegram["fields"] if f["key"] == "token")
    assert token_field["has_value"] is True
    assert "test-token" not in json.dumps(payload)


def test_explicit_disabled_is_kill_switch(tmp_path, monkeypatch):
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))

    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=123456:present\n", encoding="utf-8")
    result = message_platforms.set_message_platform("telegram", {"enabled": False, "fields": {}})
    assert result["ok"] is True

    payload = message_platforms.get_message_platforms()
    telegram = next(p for p in payload["platforms"] if p["id"] == "telegram")
    assert telegram["enabled"] is False
    assert telegram["enabled_source"] == "yaml"


def test_clear_non_secret_field_removes_synced_env_var(tmp_path, monkeypatch):
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    monkeypatch.delenv("TELEGRAM_ALLOWED_USERS", raising=False)

    (tmp_path / ".env").write_text("TELEGRAM_ALLOWED_USERS=alice,bob\n", encoding="utf-8")
    (tmp_path / "config.yaml").write_text(
        "telegram:\n"
        "  allowed_users: [alice, bob]\n",
        encoding="utf-8",
    )

    result = message_platforms.set_message_platform("telegram", {
        "fields": {"allowed_users": ""},
    })
    assert result["ok"] is True

    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "TELEGRAM_ALLOWED_USERS" not in env_text

    payload = message_platforms.get_message_platforms()
    telegram = next(p for p in payload["platforms"] if p["id"] == "telegram")
    allowed = next(f for f in telegram["fields"] if f["key"] == "allowed_users")
    assert allowed["value"] == ""
    assert allowed["source"] != "env"


def test_save_without_enabled_does_not_persist_kill_switch(tmp_path, monkeypatch):
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))

    result = message_platforms.set_message_platform("telegram", {
        "fields": {"token": "123456:first-token"},
    })
    assert result["ok"] is True

    import yaml
    config_path = tmp_path / "config.yaml"
    if config_path.exists():
        cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert "enabled" not in (cfg.get("telegram") or {})
    else:
        # Secret-only saves never create config.yaml; no kill switch is written.
        pass

    payload = message_platforms.get_message_platforms()
    telegram = next(p for p in payload["platforms"] if p["id"] == "telegram")
    assert telegram["enabled"] is True
    assert telegram["enabled_source"] == "credentials"


def test_migrate_legacy_platforms_to_top_level(tmp_path, monkeypatch):
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "platforms:\n"
        "  telegram:\n"
        "    enabled: true\n"
        "    home_channel: \"legacy\"\n"
        "telegram:\n"
        "  home_channel: \"canonical\"\n",
        encoding="utf-8",
    )

    result = message_platforms.migrate_message_platforms()
    assert result["ok"] is True
    assert "telegram" in result["migrated"]
    assert (tmp_path / "config.yaml.bak").exists()

    import yaml
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert "platforms" not in cfg
    assert cfg["telegram"]["home_channel"] == "canonical"


def test_migrate_is_idempotent(tmp_path, monkeypatch):
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "platforms:\n"
        "  telegram:\n"
        "    enabled: true\n",
        encoding="utf-8",
    )

    first = message_platforms.migrate_message_platforms()
    second = message_platforms.migrate_message_platforms()
    assert first["ok"] is True
    assert second["ok"] is True
    assert second["migrated"] == []


def test_migrate_dry_run_does_not_modify_config(tmp_path, monkeypatch):
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))

    config_path = tmp_path / "config.yaml"
    original = (
        "platforms:\n"
        "  telegram:\n"
        "    enabled: true\n"
        "    home_channel: \"legacy\"\n"
        "telegram:\n"
        "  home_channel: \"canonical\"\n"
    )
    config_path.write_text(original, encoding="utf-8")

    dry = message_platforms.migrate_message_platforms(dry_run=True)
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert dry["migrated"] == ["telegram"]
    assert dry["conflicts"]["telegram"] == ["home_channel"]
    assert config_path.read_text(encoding="utf-8") == original
    assert not (tmp_path / "config.yaml.bak").exists()

    # Actual migration still works after the dry run.
    result = message_platforms.migrate_message_platforms()
    assert result["ok"] is True
    assert result["migrated"] == ["telegram"]


def test_migrate_rollback_restores_backup(tmp_path, monkeypatch):
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        "platforms:\n"
        "  telegram:\n"
        "    enabled: false\n",
        encoding="utf-8",
    )
    message_platforms.migrate_message_platforms()

    # Simulate post-migration edits, then roll back.
    config_path.write_text("telegram:\n  enabled: true\n", encoding="utf-8")
    result = message_platforms.rollback_message_platforms_migration()
    assert result["ok"] is True

    import yaml
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert "platforms" in cfg
    assert cfg["platforms"]["telegram"]["enabled"] is False


def test_test_message_platform_telegram_ok(tmp_path, monkeypatch):
    import urllib.request
    from api import message_platforms

    monkeypatch.setattr(message_platforms, "_get_intellect_home", lambda: tmp_path)
    monkeypatch.setattr(message_platforms, "_config_path", lambda: tmp_path / "config.yaml")
    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path))
    monkeypatch.setenv("INTELLECT_CONFIG_PATH", str(tmp_path / "config.yaml"))
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=123456:test-token\n", encoding="utf-8")

    class FakeResponse:
        def read(self):
            return b'{"ok": true, "result": {"id": 1, "username": "testbot"}}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda url, timeout=8: FakeResponse())
    result = message_platforms.test_message_platform("telegram")
    assert result["ok"] is True
    assert result["result"]["username"] == "testbot"
    assert "test-token" not in json.dumps(result)


def test_test_message_platform_unimplemented():
    from api import message_platforms

    result = message_platforms.test_message_platform("feishu")
    assert result["ok"] is False
    assert "not implemented" in result["error"]
