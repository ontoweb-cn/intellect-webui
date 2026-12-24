"""W-4b cleanup guards: no stale python-backend/in-process launch paths."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _src(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_deployment_envs_use_remote_not_python():
    assert "INTELLECT_WEBUI_AGENT_BACKEND=remote" in _src("Dockerfile.Jenkins-source")
    assert "INTELLECT_WEBUI_AGENT_BACKEND=python" not in _src("Dockerfile.Jenkins-source")
    for rel in (
        "deploy/k8s/webui-shared-deployment.yaml",
        "deploy/k8s/webui-python.yaml",
    ):
        text = _src(rel)
        assert "INTELLECT_WEBUI_AGENT_BACKEND" in text
        assert 'value: "remote"' in text
        assert 'value: "python"' not in text
        assert "INTELLECT_REMOTE_AGENT_URL" in text


def test_bootstrap_only_checks_webui_dependencies():
    src = _src("bootstrap.py")
    assert "_python_can_run_webui(" in src
    assert "from run_agent" not in src
    assert "AIAgent" not in src
    assert "--skip-agent-install" not in src
    assert "install_intellect_agent" not in src
    assert "Optional Intellect Agent checkout not found" in src


def test_config_has_no_python_backend_branch_or_banner_prompt():
    src = _src("api/config.py")
    assert '_AGENT_BACKEND_MODE == "python"' not in src
    assert "INTELLECT_WEBUI_AGENT_BACKEND=python" not in src
    assert "Or run the agent in-process" not in src
    assert "agent_module_available" not in src
    assert "def verify_intellect_imports() -> tuple:" in src


def test_server_has_no_dead_python_auto_install_path():
    src = _src("server.py")
    assert "auto_install_agent_deps" not in src
    assert 'agent_backend() == "python"' not in src


def test_python_agent_bridge_and_streaming_tail_removed():
    streaming = _src("api/streaming.py")
    bridge = _src("api/agent_bridge.py")
    assert "_run_agent_streaming_python_binary" not in streaming
    assert "PythonAgentBridge" not in streaming
    assert "PythonAgentBridge" not in bridge
    assert "_resolve_python_agent_binary" not in bridge


def test_production_sources_have_no_inprocess_run_agent_import_or_constructor():
    for path in sorted((ROOT / "api").glob("*.py")) + [ROOT / "bootstrap.py", ROOT / "server.py"]:
        text = path.read_text(encoding="utf-8")
        assert "from run_agent" not in text, path
        assert "AIAgent(" not in text, path
