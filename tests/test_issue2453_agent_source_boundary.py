"""Regression coverage for issue #2453 agent-source boundary docs/warnings."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_agent_source_boundary_rfc_inventories_import_coupling():
    """The #2453 source-boundary work must keep a concrete import inventory.

    The risk in #2453 is not just a Docker mount mode; it is that WebUI behavior
    still relies on Hermes Agent internals. Pinning these rows prevents the docs
    from degrading into a vague security note without the follow-up task list.
    """
    doc = REPO / "docs" / "rfcs" / "agent-source-boundary.md"
    assert doc.exists(), "#2453 needs a durable source/API boundary RFC"
    src = doc.read_text(encoding="utf-8")

    required_terms = [
        "run_agent.AIAgent",
        "intellect_cli.profiles",
        "intellect_cli.goals",
        "intellect_cli.commands",
        "intellect_cli.plugins",
        "intellect_cli.models",
        "intellect_cli.auth",
        "agent.credential_pool",
        "agent.redact.redact_sensitive_text",
        "state.db",
    ]
    for term in required_terms:
        assert term in src, f"agent source-boundary RFC must inventory {term}"

    for api_phrase in (
        "Run lifecycle API",
        "Profile management API",
        "Command/plugin capability discovery API",
        "Provider registry, model catalog, auth status",
        "Session listing/transcript/metadata API",
    ):
        assert api_phrase in src, f"RFC must name replacement contract: {api_phrase}"


