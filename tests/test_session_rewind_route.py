"""Phase 3 `/rewind` 静态与纯函数回归（WebUI BFF + 前端 + i18n）。

覆盖：
  1. BFF 路由与降级/镜像 helper 存在；
  2. `/rewind` 命令与面板函数已注册；
  3. 12 个 locale 均带面板文案；
  4. `user_target_index` 的正/负序号语义与越界。

真实 HTTP/浏览器验收见 team 仓 `tests/e2e-tests/cases/cli-tui-webapp/TC-CTW-P3-*`。
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
ROUTES = (ROOT / "api" / "routes.py").read_text(encoding="utf-8")
COMMANDS = (ROOT / "static" / "commands.js").read_text(encoding="utf-8")
I18N = (ROOT / "static" / "i18n.js").read_text(encoding="utf-8")

LOCALES = ("en", "fr", "it", "ja", "ru", "es", "de", "zh", "zh-Hant", "pt", "ko", "tr")


def test_rewind_route_registered():
    assert 'parsed.path == "/api/session/rewind"' in ROUTES


def test_rewind_route_validates_shape():
    block = ROUTES.split('parsed.path == "/api/session/rewind"', 1)[1]
    block = block.split('parsed.path == "/api/session/retry"', 1)[0]
    assert 'require(body, "session_id")' in block
    assert "user_ordinal" in block
    assert "mode must be truncate or fork_before" in block
    assert "enforce_session_access" in block


def test_rewind_degrades_only_for_no_user_rows():
    assert "_REWIND_DEGRADE_CODES" in ROUTES
    assert '"rewind_target_unavailable"' in ROUTES
    assert "legacy_sidecar" in ROUTES
    assert "mirror_synced" in ROUTES


def test_rewind_fork_mirror_helper_present():
    assert "def _mirror_forked_session(" in ROUTES
    assert "import_cli_session(" in ROUTES


def test_rewind_command_and_panel_present():
    assert "{name:'rewind'" in COMMANDS
    for fn in (
        "function cmdRewind(",
        "function openRewindPanel(",
        "function rewindExecuteArmed(",
    ):
        assert fn in COMMANDS, fn


def test_rewind_arm_runs_before_send():
    messages = (ROOT / "static" / "messages.js").read_text(encoding="utf-8")
    assert "rewindExecuteArmed(activeSid)" in messages


def test_rewind_i18n_covers_all_locales():
    block = I18N.split("const REWIND_I18N = {", 1)[1].split("Object.entries(REWIND_I18N)", 1)[0]
    for code in LOCALES:
        assert re.search(rf"(^|\n) '?{re.escape(code)}'?: \{{", block), code
    for key in (
        "cmd_rewind", "rewind_title", "rewind_edit", "rewind_fork",
        "rewind_cancel", "rewind_no_turns", "rewind_busy",
        "rewind_cli_unsupported", "rewind_armed", "rewind_failed",
        "rewind_legacy", "rewind_irreversible",
    ):
        assert I18N.count(f"{key}:") >= 12, key


def test_user_target_index_semantics():
    from api.session_ops import user_target_index

    messages = [
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
        {"role": "tool", "content": "t1"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a2"},
        {"role": "user", "content": "u3"},
    ]
    assert user_target_index(messages, 1) == 0
    assert user_target_index(messages, 3) == 5
    assert user_target_index(messages, -1) == 5
    assert user_target_index(messages, -3) == 0
    assert user_target_index(messages, 4) is None
    assert user_target_index(messages, -4) is None
    assert user_target_index([], 1) is None
