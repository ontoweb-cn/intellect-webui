"""Regression checks for WebUI AIAgent iteration-budget parity.

WebUI agents must honor Intellect' configured ``agent.max_turns``. Otherwise
browser-originated long-running tasks silently fall back to the backend's
constructor default and hit the "maximum number of tool-calling iterations"
summary path even when the operator raised the global Intellect budget.

W-4 note: the in-process Python AIAgent path was removed.  Config-level agent
params are now resolved once by ``api.config.resolve_agent_config_params`` and
forwarded to the remote Gateway's ``session.create`` payload.
"""

from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
STREAMING_PY = (REPO / "api" / "streaming.py").read_text(encoding="utf-8")


def test_streaming_agent_reads_agent_max_turns_from_config():
    from api.config import resolve_agent_config_params

    assert resolve_agent_config_params({"agent": {"max_turns": 37}})["max_iterations"] == 37
    # Root-level max_turns remains a legacy fallback.
    assert resolve_agent_config_params({"max_turns": 12})["max_iterations"] == 12
    # agent.max_turns wins over the root-level value.
    assert (
        resolve_agent_config_params({"agent": {"max_turns": 9}, "max_turns": 12})[
            "max_iterations"
        ]
        == 9
    )


def test_streaming_agent_passes_max_iterations_to_default_gateway():
    from api.config import resolve_agent_config_params

    assert "_params = resolve_agent_config_params(_cfg, session_id=session_id)" in STREAMING_PY
    assert '"max_iterations": _params["max_iterations"],' in STREAMING_PY
    assert resolve_agent_config_params({"agent": {"max_turns": 20}})["max_iterations"] == 20


def test_agent_max_turns_resolution_rejects_invalid_budgets():
    from api.config import resolve_agent_config_params

    assert resolve_agent_config_params({})["max_iterations"] is None
    assert resolve_agent_config_params({"agent": {"max_turns": 0}})["max_iterations"] is None
    assert resolve_agent_config_params({"agent": {"max_turns": -5}})["max_iterations"] is None
    assert (
        resolve_agent_config_params({"agent": {"max_turns": "not-a-number"}})["max_iterations"]
        is None
    )
