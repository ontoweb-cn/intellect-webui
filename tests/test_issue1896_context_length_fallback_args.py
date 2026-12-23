"""Regression checks for #1896 — context-length fallback ignores config overrides.

The original issue pinned two `get_model_context_length()` fallback callsites in
`api/streaming.py` (session persistence and SSE usage payload).  Those callsites
lived in the in-process Python agent path that was removed in W-4, so only the
sibling fallback in `api/routes.py` (session-load path) remains and is pinned
below.
"""

from pathlib import Path


REPO = Path(__file__).resolve().parent.parent

# ── Sibling fallback in api/routes.py session-load path ─────────────────────

ROUTES_PY = (REPO / "api" / "routes.py").read_text(encoding="utf-8")


def test_routes_session_load_fallback_passes_config_overrides():
    """The session-load fallback at api/routes.py (around 'older sessions
    (pre-#1318) that have context_length=0 persisted') must pass
    config_context_length, provider, and custom_providers, with a TypeError
    fallback to the legacy 2-arg form. Without this, the very first paint of a
    reloaded old session shows the wrong window until a turn is sent.
    """
    # Anchor: find the comment that pins this fallback's purpose.
    anchor = "older sessions (pre-#1318) that have context_length=0 persisted"
    idx = ROUTES_PY.find(anchor)
    assert idx != -1, "session-load fallback comment moved/removed"
    # The route block may delegate the resolver details to a helper, but the
    # session-load path must still call the helper and that helper must preserve
    # the same kwargs as the streaming.py fix.
    block_end = ROUTES_PY.find("if _fb_cl:", idx)
    assert block_end != -1, "_fb_cl assignment not found after fallback comment"
    block = ROUTES_PY[idx:block_end]
    helper_start = ROUTES_PY.find("def _resolve_context_length_for_session_model")
    assert helper_start != -1, "context-length resolver helper not found"
    helper_end = ROUTES_PY.find("\ndef ", helper_start + 1)
    helper = ROUTES_PY[helper_start:helper_end if helper_end != -1 else len(ROUTES_PY)]
    assert "_resolve_context_length_for_session_model" in block
    # Same kwargs as the streaming.py fix.
    assert "config_context_length=" in helper, (
        "session-load fallback in api/routes.py must pass config_context_length= "
        "so user-set model.context_length wins over the 256K default. See #1896."
    )
    assert "provider=provider or" in helper, (
        "session-load fallback in api/routes.py must pass provider= "
        "so the registry lookup is provider-aware. See #1896."
    )
    assert "custom_providers=" in helper, (
        "session-load fallback in api/routes.py must pass custom_providers= "
        "so the per-model override path applies. See #1896."
    )
    # Legacy fallback for older intellect-team builds that pre-date the kwargs.
    assert "except TypeError:" in helper, (
        "session-load fallback must catch TypeError to support older "
        "intellect-team builds without the new kwargs."
    )
