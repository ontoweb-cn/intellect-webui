"""PERF-2 regression tests: sidebar polling avoids DOM rebuild when unchanged."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_render_skips_dom_rebuild_when_signature_unchanged():
    src = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
    sig_fn = src.index("function _sessionListRenderSignatureFor(")
    render_fn = src.index("function renderSessionListFromCache(")
    assert sig_fn < render_fn
    body = src[render_fn:]
    inner = body.index("list.innerHTML='';")
    skip = body.index("_sessionListLastAppliedSignature===renderSignature")
    assert skip < inner, "signature check must happen before clearing innerHTML"
    assert "return;" in body[skip:inner]
    # Signature inputs must cover filter state, time bucket and session data.
    sig_body = src[sig_fn:render_fn]
    for needle in (
        "sourceFilter",
        "channel",
        "project",
        "showArchived",
        "showAllProfiles",
        "selectMode",
        "expanded",
        "timeBucket",
        "projects:",
        "sessions:",
    ):
        assert needle in sig_body, needle
    assert "_sessionListLastAppliedSignature=renderSignature" in body
    assert "_sessionListLastAppliedHasRows=Boolean(list.children.length)" in body


def test_gateway_poll_backs_off_when_idle_and_uses_recursive_timer():
    src = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
    start = src.index("let _gatewayPollBaseMs")
    end = src.index("function _scheduleGatewayPollTick(", start)
    block = src[start:end]
    assert "let _gatewayPollTimer = null;" in src
    assert "_gatewayPollIdleStreak" in block
    assert "Math.min(300000" in block
    poll_block = src[src.index("function _scheduleGatewayPollTick("):src.index("function startGatewayPollFallback(")]
    assert "document.hidden" in poll_block
    assert "setTimeout" in poll_block
    assert "clearTimeout(_gatewayPollTimer)" in src
    poll_start = src.index("function _scheduleGatewayPollTick(")
    poll_block = src[poll_start:src.index("function startGatewayPollFallback(", poll_start)]
    assert "_gatewayPollSignature() !== before" in poll_block
    assert "_gatewayPollIdleStreak = changed ? 0" in poll_block
