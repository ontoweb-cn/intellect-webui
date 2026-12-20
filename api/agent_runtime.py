"""WebUI ↔ Agent 后端模式判定（W-4 后仅保留模式判定，无构造能力）。

α-1（4f4141a）退役了 python 后端的配置入口；W-4（Phase 5，2026-12-20）删除了
进程内 AIAgent 构造路径——本模块不再持有任何构造或导入逻辑。

保留职责：
- ``agent_module_available()``：``run_agent`` 模块可解析判定（config.py 启动自检）。
- ``backend_status()``：诊断快照（不触发 ``run_agent`` 导入）。
"""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def agent_module_available(agent_dir: Path | str | None = None) -> bool:
    """``run_agent`` 是否可解析——只查路径，不执行模块代码。"""
    if agent_dir is not None:
        try:
            if (Path(agent_dir) / "run_agent.py").is_file():
                return True
        except OSError:
            pass
    try:
        return importlib.util.find_spec("run_agent") is not None
    except (ImportError, AttributeError, ValueError):
        return False


def backend_status() -> dict[str, Any]:
    """启动自检/诊断快照（不触发 ``run_agent`` 导入）。"""
    from api import config

    mode = config.agent_backend()
    agent_dir = getattr(config, "_AGENT_DIR", None)
    return {
        "backend": mode,
        "in_process": False,  # W-4：进程内构造已永久移除
        "agent_dir": str(agent_dir) if agent_dir else None,
        "importable": agent_module_available(agent_dir),
    }
