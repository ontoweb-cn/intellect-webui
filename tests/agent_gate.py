"""Gating helpers for tests that require the private intellect-team checkout.

CI for intellect-webui does not check out intellect-team (private repo, no
token available to GitHub-hosted runners).  ``tests/conftest.py`` computes
``AGENT_MODULES_AVAILABLE`` and publishes it via the
``INTELLECT_WEBUI_TEST_AGENT_MODULES`` env var before test collection; modules
whose tests exercise team-backed endpoints import ``requires_team`` from here
and either set ``pytestmark = requires_team`` or decorate individual tests.

When a developer runs locally with intellect-team on PYTHONPATH the modules
are available and the tests execute normally.
"""

from __future__ import annotations

import os

import pytest

TEAM_MODULES_AVAILABLE = os.environ.get("INTELLECT_WEBUI_TEST_AGENT_MODULES") == "1"

requires_team = pytest.mark.skipif(
    not TEAM_MODULES_AVAILABLE,
    reason="requires intellect-team Python modules (private repo not available)",
)
