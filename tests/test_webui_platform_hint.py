"""Regression: WebUI AIAgent call sites must use platform='webui', not 'cli'.

These are static source-level checks that will catch any future regression where
a developer accidentally reverts the platform kwarg back to 'cli'.
"""
import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).parent.parent
PLATFORM_KWARG_RE = r'platform\s*=\s*["\']{platform}["\']'


def _load_source(relative_path: str) -> str:
    """Load a repository source file with a focused assertion on missing files."""
    path = REPO_ROOT / relative_path
    assert path.exists(), f"{relative_path} does not exist"
    return path.read_text(encoding="utf-8")


def _count_platform_kwargs(source: str, platform: str) -> int:
    return len(re.findall(PLATFORM_KWARG_RE.format(platform=re.escape(platform)), source))


def test_streaming_uses_webui_platform():
    """api/streaming.py must declare platform='webui' for Gateway session.create.

    W-4 removed the in-process Python AIAgent path, so the platform kwarg now
    travels in the session.create params dict to the remote agent.
    """
    streaming_py = _load_source("api/streaming.py")
    assert _count_platform_kwargs(streaming_py, "cli") == 0, (
        "streaming.py still passes platform='cli' to an agent call"
    )
    assert '"platform": "webui"' in streaming_py, (
        "streaming.py expected a platform='webui' entry in session.create params"
    )
    assert "AIAgent(" not in streaming_py, (
        "streaming.py must not instantiate the removed in-process Python AIAgent"
    )


def test_routes_uses_webui_platform_for_all_agent_calls():
    """api/routes.py must not bypass the WebUI platform with in-process agents."""
    routes_py = _load_source("api/routes.py")
    assert _count_platform_kwargs(routes_py, "cli") == 0, (
        "routes.py still passes platform='cli' to an agent call"
    )
    assert "AIAgent(" not in routes_py, (
        "routes.py must not instantiate the removed in-process Python AIAgent"
    )
