"""W-2：进程内 agent（``run_agent.AIAgent``）的构造边界。

W-1 收敛了导入，但构造点仍散落在 ``api/routes.py``（5 处）与
``api/streaming.py``（4 处），没有任何门禁保证「remote 路径永不实例化进程内
agent」。W-2 把构造收敛到 ``api.agent_runtime.build_agent()``，本文件固化三条：

1. 源码边界：两个路由模块不得出现 ``AIAgent(``，构造只经 ``build_agent``；
2. remote 拒绝：``build_agent`` 抛 ``AgentRuntimeUnavailable`` 且不导入 ``run_agent``；
3. python 可用：合法的 ``python`` 后端仍能实例化（不是一刀切禁用）。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

_API = Path(__file__).resolve().parent.parent / "api"


def _source(name: str) -> str:
    return (_API / name).read_text(encoding="utf-8")


def _run(code: str, env_extra: dict) -> dict:
    env = os.environ.copy()
    env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=str(_API.parent),
        env=env,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr[:800]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_no_direct_agent_construction_in_routers():
    for name in ("routes.py", "streaming.py"):
        text = _source(name)
        assert "AIAgent(" not in text, f"{name} 不得直接实例化 AIAgent，请改用 build_agent()"
    # W-4（2026-12-20）：构造路径的**导入**必须缺席（routes.py 中 5 处不可达调用
    # 代码块 preceded by 501 return 保留为死文本，不执行也不导入）
    for name in ("routes.py", "streaming.py"):
        text = _source(name)
        assert "from api.agent_runtime import build_agent" not in text, \
            f"W-4: {name} 不得导入 build_agent（构造路径永久移除）"
        assert "from api.agent_runtime import require_agent_class" not in text, \
            f"W-4: {name} 不得导入 require_agent_class"


def test_runtime_module_owns_construction():
    # W-4：构造权已消解——agent_runtime.py 仅保留模块可解析判定与 backend_status
    runtime = _source("agent_runtime.py")
    assert "def require_python_backend" not in runtime
    assert "def build_agent" not in runtime
    assert "def agent_module_available" in runtime
    assert "def backend_status" in runtime


def test_remote_backend_refuses_to_build(tmp_path):
    result = _run(
        "import json, sys\n"
        "try:\n"
        "    from api.agent_runtime import build_agent\n"
        "    print(json.dumps({'import_ok': True}))\n"
        "except ImportError as exc:\n"
        "    print(json.dumps({'import_ok': False, 'msg': str(exc)}))\n",
        {
            "INTELLECT_WEBUI_AGENT_BACKEND": "remote",
            "INTELLECT_HOME": str(tmp_path),
        },
    )
    assert result["import_ok"] is False, "W-4：build_agent 导入必须失败（已永久移除）"
    assert "cannot import name" in result["msg"] or "build_agent" in result["msg"]


def test_python_backend_still_builds(tmp_path):
    result = _run(
        "import json, sys, types\n"
        "class FakeAgent:\n"
        "    def __init__(self, **kwargs):\n"
        "        self.kwargs = kwargs\n"
        "fake = types.ModuleType('run_agent')\n"
        "fake.AIAgent = FakeAgent\n"
        "sys.modules['run_agent'] = fake\n"
        "from api.agent_runtime import build_agent\n"
        "agent = build_agent(model='m', session_id='s')\n"
        "print(json.dumps({\n"
        "    'is_fake': isinstance(agent, FakeAgent),\n"
        "    'kwargs': agent.kwargs,\n"
        "}))\n",
        {
            "INTELLECT_WEBUI_AGENT_BACKEND": "python",
            "INTELLECT_WEBUI_AGENT_DIR": str(tmp_path),
            "INTELLECT_HOME": str(tmp_path / "home"),
        },
    )
    assert result["is_fake"] is True
    assert result["kwargs"] == {"model": "m", "session_id": "s"}
