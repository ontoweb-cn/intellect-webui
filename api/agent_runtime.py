"""WebUI ↔ 进程内 Python agent 的唯一导入边界（W-1）。

设计约束见 ``tests/e2e-tests/spec/webui-agent-backend-spec.md`` §9.2：

- 默认后端是 ``remote``：该模式下任何代码路径都不应导入 ``run_agent``；
- 只有 ``python`` 后端在进程内构造 ``AIAgent``，导入集中在本模块；
- 启动自检（``api.config._INTELLECT_FOUND``）与运行时取类共用同一套
  「模块可解析」判定，避免「目录存在但不可导入」的假就绪。

本模块不导入 ``api.config``（除 ``backend_status()`` 内部延迟导入），
因此可被 ``api.config`` 反过来引用而不产生循环依赖。
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

AGENT_MODULE = "run_agent"
AGENT_CLASS_NAME = "AIAgent"

_cached_class: Any = None
_import_error: str | None = None


class AgentRuntimeUnavailable(RuntimeError):
    """进程内 Python agent 不可用（后端不是 python，或模块不可导入）。"""


def agent_module_available(agent_dir: Path | str | None = None) -> bool:
    """``run_agent`` 是否可解析——只查路径，不执行模块代码。"""
    if agent_dir is not None:
        try:
            if (Path(agent_dir) / f"{AGENT_MODULE}.py").is_file():
                return True
        except OSError:
            pass
    try:
        return importlib.util.find_spec(AGENT_MODULE) is not None
    except (ImportError, AttributeError, ValueError):
        return False


def get_agent_class(*, refresh: bool = False):
    """返回 ``run_agent.AIAgent``；不可用时返回 ``None``。

    成功后缓存，避免每次会话重复 import；``refresh=True`` 供
    ``auto_install_agent_deps()`` 补装依赖后重试（失败结果不缓存）。
    """
    global _cached_class, _import_error
    if _cached_class is not None and not refresh:
        return _cached_class
    try:
        module = importlib.import_module(AGENT_MODULE)
        _cached_class = getattr(module, AGENT_CLASS_NAME)
        _import_error = None
        return _cached_class
    except (ImportError, AttributeError) as exc:
        _cached_class = None
        _import_error = str(exc)
        logger.debug("agent runtime unavailable: %s", exc)
        return None


def require_agent_class():
    """同 :func:`get_agent_class`，但不可用时抛 :class:`AgentRuntimeUnavailable`。"""
    cls = get_agent_class()
    if cls is None:
        raise AgentRuntimeUnavailable(
            f"in-process agent unavailable ({AGENT_MODULE}.{AGENT_CLASS_NAME}): "
            f"{_import_error or 'not importable'}"
        )
    return cls


def require_python_backend() -> None:
    """W-2：非 ``python`` 后端禁止构造进程内 agent。"""
    from api import config

    mode = config.agent_backend()
    if mode != "python":
        raise AgentRuntimeUnavailable(
            f"in-process agent is disabled (agent backend = {mode!r}); "
            "remote callers must use the remote client"
        )


def build_agent(**kwargs):
    """W-2：python 后端唯一构造入口——校验后端 → 取类 → 实例化。

    ``routes.py`` / ``streaming.py`` 不得再直接调用 ``AIAgent(...)``，
    这样「remote 路径永不实例化进程内 agent」可以由一条源码扫描门禁保证。
    """
    require_python_backend()
    return require_agent_class()(**kwargs)


def backend_status() -> dict[str, Any]:
    """启动自检/诊断快照（不触发 ``run_agent`` 导入）。"""
    from api import config

    mode = config.agent_backend()
    agent_dir = getattr(config, "_AGENT_DIR", None)
    return {
        "backend": mode,
        "in_process": mode == "python",
        "agent_dir": str(agent_dir) if agent_dir else None,
        "importable": agent_module_available(agent_dir) if mode == "python" else None,
    }
