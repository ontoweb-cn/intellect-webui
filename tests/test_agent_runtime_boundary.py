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
    assert _source("routes.py").count("build_agent(") == 5
    assert _source("streaming.py").count("build_agent(") == 4


def test_runtime_module_owns_construction():
    runtime = _source("agent_runtime.py")
    assert "def require_python_backend" in runtime
    assert "def build_agent" in runtime
    assert "AGENT_CLASS_NAME" in runtime


def test_remote_backend_refuses_to_build(tmp_path):
    result = _run(
        "import json, sys\n"
        "from api.agent_runtime import AgentRuntimeUnavailable, build_agent\n"
        "try:\n"
        "    build_agent(model='x')\n"
        "except AgentRuntimeUnavailable as exc:\n"
        "    print(json.dumps({\n"
        "        'raised': True,\n"
        "        'msg': str(exc),\n"
        "        'imported': 'run_agent' in sys.modules,\n"
        "    }))\n"
        "else:\n"
        "    print(json.dumps({'raised': False}))\n",
        {
            "INTELLECT_WEBUI_AGENT_BACKEND": "remote",
            "INTELLECT_HOME": str(tmp_path),
        },
    )
    assert result["raised"] is True
    assert "remote" in result["msg"]
    assert result["imported"] is False, "remote 模式拒绝构造时不得导入 run_agent"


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
