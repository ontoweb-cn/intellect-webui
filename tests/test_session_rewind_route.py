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


def test_rewind_panel_has_keyboard_support():
    block = COMMANDS.split("function openRewindPanel(", 1)[1].split("function _rewindHighlight", 1)[0]
    assert "addEventListener('keydown'" in block
    assert "Escape" in block and "ArrowDown" in block and "ArrowUp" in block


def test_rewind_panel_probes_durability():
    block = COMMANDS.split("async function cmdRewind(", 1)[1].split("function openRewindPanel(", 1)[0]
    assert "dry_run:true" in block
    assert "probe.durable" in block


def test_rewind_fork_reports_mirror_mismatch():
    assert "r.mirror_synced===false" in COMMANDS


def test_remote_visibility_guard_present():
    assert "def _remote_session_visible(" in ROUTES
    assert "not _remote_session_visible(sid)" in ROUTES
    # _rewind_last_user_via_gateway must fail closed when the sidecar is absent.
    helper = ROUTES.split("def _rewind_last_user_via_gateway(", 1)[1].split("\ndef ", 1)[0]
    assert "_remote_session_visible(session_id)" in helper


def test_usage_fallback_checks_visibility():
    block = ROUTES.split('parsed.path == "/api/session/usage"', 1)[1].split('parsed.path == "/api/background/status"', 1)[0]
    assert "session_row_visible_for_request" in block
    assert "read_importable_agent_session_rows_for_profile" not in block


def test_truncate_to_user_drops_stale_context():
    ops = (ROOT / "api" / "session_ops.py").read_text(encoding="utf-8")
    block = ops.split("def truncate_to_user(", 1)[1].split("\ndef ", 1)[0]
    assert "s.context_messages = []" in block
    assert "_truncate_at_last_user(s.context_messages)" not in block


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
