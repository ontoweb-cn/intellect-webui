"""WebUI 与 Python 源码树的边界契约（分离方案 D7）。

工具层包的位置属于 Rust agent 的运行时契约，由
``intellect_config::find_python_src_root()`` 自己解析。WebUI 既不再探测另一仓的
``python_tool_server/`` 目录，也不再注入 ``INTELLECT_PYTHON_SRC_ROOT``；算子显式
配置的该变量会经 ``os.environ`` 原样继承给 Rust 子进程。
"""

from pathlib import Path

WEBUI_ROOT = Path(__file__).resolve().parent.parent
STREAMING = WEBUI_ROOT / "api" / "streaming.py"
AGENT_BRIDGE = WEBUI_ROOT / "api" / "agent_bridge.py"


def test_webui_no_longer_owns_src_root_resolution():
    """源码根解析归 Rust，WebUI 侧不再保留同名 helper。"""
    from api import streaming

    assert not hasattr(streaming, "_resolve_python_src_root")


def test_streaming_never_injects_src_root():
    """WebUI 不注入 INTELLECT_PYTHON_SRC_ROOT，也不探测对方源码布局。"""
    source = STREAMING.read_text(encoding="utf-8")

    assert 'extra_env["INTELLECT_PYTHON_SRC_ROOT"]' not in source
    assert "_is_src_root" not in source
    assert '"python_tool_server"' not in source


def test_rust_bridge_inherits_operator_env():
    """删除注入后，算子配置仍能到达子进程（继承 os.environ）。"""
    source = AGENT_BRIDGE.read_text(encoding="utf-8")

    assert "proc_env = os.environ.copy()" in source
