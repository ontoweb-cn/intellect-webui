"""W-1：进程内 agent 的导入边界与 ``_INTELLECT_FOUND`` 可导入性校验。

- remote 后端不允许导入 ``run_agent``；
- 只有 python 后端在进程内取类，且失败时抛领域错误而不是 ImportError；
- 只有编译二进制、没有 ``run_agent.py`` 的 checkout 不算「就绪」。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

_PROJECT = Path(__file__).resolve().parent.parent


def _run(code: str, env_extra: dict) -> dict:
    env = os.environ.copy()
    env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=str(_PROJECT),
        env=env,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr[:800]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_remote_backend_does_not_import_run_agent(tmp_path):
    result = _run(
        "import sys, json\n"
        "from api.agent_runtime import backend_status\n"
        "status = backend_status()\n"
        "print(json.dumps({**status, 'imported': 'run_agent' in sys.modules}))\n",
        {
            "INTELLECT_WEBUI_AGENT_BACKEND": "remote",
            "INTELLECT_HOME": str(tmp_path),
        },
    )
    assert result["backend"] == "remote"
    assert result["in_process"] is False
    assert result["imported"] is False, "remote 模式不得导入 run_agent"


# test_require_agent_class_raises_domain_error 已移除（W-4：require_agent_class 已删除）


def test_binary_only_checkout_is_not_importable_under_rust_backend(tmp_path):
    """W-4: python 后端已退役；rust 后端可使用仅有二进制的目录，但 run_agent 仍不可导入。"""
    agent_dir = tmp_path / "intellect-team"
    (agent_dir / "bin").mkdir(parents=True)
    (agent_dir / "bin" / "intellect-agent").write_text("#!/bin/sh\n")
    home = tmp_path / "home"
    home.mkdir()

    result = _run(
        "import json\n"
        "import api.config as cfg\n"
        "from api.agent_runtime import backend_status\n"
        "print(json.dumps({\n"
        "    'backend': cfg.agent_backend(),\n"
        "    'dir': str(cfg._AGENT_DIR) if cfg._AGENT_DIR is not None else None,\n"
        "    'found': cfg._INTELLECT_FOUND,\n"
        "    'status': backend_status(),\n"
        "}))\n",
        {
            "INTELLECT_WEBUI_AGENT_BACKEND": "rust",
            "INTELLECT_WEBUI_AGENT_DIR": str(agent_dir),
            "INTELLECT_HOME": str(home),
        },
    )
    assert result["backend"] == "rust"
    assert result["dir"] == str(agent_dir.resolve())
    assert result["found"] is True, "rust 后端不依赖 run_agent.py 判定就绪"
    assert result["status"]["backend"] == "rust"
    assert result["status"]["in_process"] is False
    assert result["status"]["importable"] is False, (
        "仅有二进制、没有 run_agent.py 的目录不得被判为可导入"
    )

    retired = _run(
        "import json\n"
        "import api.config as cfg\n"
        "print(json.dumps({'backend': cfg.agent_backend(), 'dir': cfg._AGENT_DIR}))\n",
        {
            "INTELLECT_WEBUI_AGENT_BACKEND": "python",
            "INTELLECT_WEBUI_AGENT_DIR": str(agent_dir),
            "INTELLECT_HOME": str(home),
        },
    )
    assert retired == {"backend": "remote", "dir": None}, (
        "W-4: python 后端已退役，非法值应回退到 remote"
    )
