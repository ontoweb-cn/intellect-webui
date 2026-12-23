"""Regression coverage for WebUI streaming provider failure handling.

The incident this guards against: WebUI-created AIAgent instances did not pass
config.yaml's max_tokens, so a fallback Claude model via OpenRouter requested its
native 64k output ceiling and failed with HTTP 402 "more credits / fewer
max_tokens". The stream then looked like a stuck Thinking card instead of a
clear quota error.
"""
from pathlib import Path


STREAMING = Path(__file__).resolve().parents[1] / "api" / "streaming.py"


def _src() -> str:
    return STREAMING.read_text(encoding="utf-8")


def test_streaming_passes_configured_max_tokens_to_agent():
    src = _src()
    assert "resolve_agent_config_params(_cfg, session_id=session_id)" in src
    assert '"max_tokens": _params["max_tokens"]' in src
    assert '"fallback_model": _params["fallback_chain"]' in src


def test_openrouter_more_credits_error_is_classified_as_quota():
    from api.streaming import _classify_provider_error, _is_quota_error_text

    for phrase in ("more credits", "can only afford", "fewer max_tokens"):
        err = f"HTTP 402: {phrase}"
        assert _is_quota_error_text(err), phrase
        assert _classify_provider_error(err)["type"] == "quota_exhausted", phrase
