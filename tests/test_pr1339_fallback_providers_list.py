"""Tests for WebUI fallback config handling.

Before the fix, when config had ``fallback_providers: [{provider, model, ...}, ...]``,
streaming.py read it as if it were a dict and called ``.get('model', '')`` on a
list, which would raise ``AttributeError: 'list' object has no attribute 'get'``.

W-4 note: fallback resolution now lives in
``api.config.resolve_agent_config_params`` (returned as ``fallback_chain``) and
``api/streaming.py`` forwards it to the Gateway as ``fallback_model`` on
``session.create``.  Entries from ``fallback_providers`` are tried first, then
legacy ``fallback_model`` entries are appended when they do not duplicate an
earlier route.
"""
from pathlib import Path

STREAMING_PY = Path(__file__).resolve().parent.parent / "api" / "streaming.py"


def _chain(cfg):
    from api.config import resolve_agent_config_params

    return resolve_agent_config_params(cfg)["fallback_chain"]


def test_fallback_handles_both_dict_and_list_config():
    """Both legacy dict fallback_model and list-form fallback_providers resolve."""
    dict_chain = _chain(
        {"fallback_model": {"provider": "openrouter", "model": "openai/gpt-5.4-mini"}}
    )
    assert dict_chain == [
        {
            "model": "openai/gpt-5.4-mini",
            "provider": "openrouter",
            "base_url": None,
            "api_key": None,
            "key_env": None,
        }
    ]

    list_chain = _chain(
        {
            "fallback_providers": [
                {"provider": "anthropic", "model": "claude-sonnet-4.6"},
                {"provider": "google", "model": "gemini-3.1-pro-preview"},
            ]
        }
    )
    assert [entry["provider"] for entry in list_chain] == ["anthropic", "google"]


def test_fallback_list_iteration_builds_chain_before_legacy_fallback():
    """fallback_providers entries stay ahead of legacy fallback_model entries."""
    chain = _chain(
        {
            "fallback_providers": [
                {"provider": "anthropic", "model": "claude-sonnet-4.6"}
            ],
            "fallback_model": {"provider": "openrouter", "model": "openai/gpt-5.4-mini"},
        }
    )
    assert [(entry["provider"], entry["model"]) for entry in chain] == [
        ("anthropic", "claude-sonnet-4.6"),
        ("openrouter", "openai/gpt-5.4-mini"),
    ]

    # The resolved chain is forwarded to the Gateway session.create payload.
    streaming_src = STREAMING_PY.read_text(encoding="utf-8")
    assert '"fallback_model": _params["fallback_chain"],' in streaming_src


def test_fallback_resolved_initialized_to_none():
    """No configured fallback must surface as an explicit None chain."""
    assert _chain({}) is None
    assert _chain({"fallback_providers": []}) is None
    # Malformed entries without provider/model are ignored rather than raising.
    assert _chain({"fallback_providers": [{"provider": "openrouter"}, "bad"]}) is None


def test_fallback_resolved_preserves_credential_hints():
    """Fallback entries must keep credential hints for backend fallback activation."""
    chain = _chain(
        {
            "fallback_providers": [
                {
                    "provider": "openrouter",
                    "model": "openai/gpt-5.4-mini",
                    "base_url": "https://openrouter.ai/api/v1",
                    "api_key": "sk-or-fallback",
                    "key_env": "OPENROUTER_API_KEY",
                }
            ]
        }
    )
    entry = chain[0]
    assert entry["api_key"] == "sk-or-fallback"
    assert entry["key_env"] == "OPENROUTER_API_KEY"
    assert entry["base_url"] == "https://openrouter.ai/api/v1"


def test_fallback_chain_deduplicates_routes():
    """Duplicate provider/model/base_url entries must not be passed twice."""
    chain = _chain(
        {
            "fallback_providers": [
                {"provider": "openrouter", "model": "openai/gpt-5.4-mini"},
                {"provider": "OpenRouter", "model": "OpenAI/GPT-5.4-mini"},
            ],
            "fallback_model": {
                "provider": "openrouter",
                "model": "openai/gpt-5.4-mini",
                "base_url": "https://openrouter.ai/api/v1",
            },
        }
    )
    assert [(entry["provider"], entry["model"]) for entry in chain] == [
        ("openrouter", "openai/gpt-5.4-mini"),
        ("openrouter", "openai/gpt-5.4-mini"),
    ]
    # First two are case-insensitive duplicates of the same base_url-less route;
    # the third differs by base_url and stays distinct.
    assert chain[0]["base_url"] is None and chain[1]["base_url"] == "https://openrouter.ai/api/v1"
