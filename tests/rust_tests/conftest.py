"""Pytest configuration for Rust bridge tests.

Overrides the session-scoped ``test_server`` fixture from the parent
``tests/conftest.py`` with a no-op — these tests exercise the
``RustAgentBridge`` directly and do not need the HTTP server.

All other fixtures (``mock_bridge``, ``rust_bridge``, ``requires_rust_agent``)
are re-exported from the parent conftest and available without import.
"""
import sys
from pathlib import Path

import pytest

# Ensure the repo root is on sys.path so api/agent_bridge etc. resolve.
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Ensure the tests/ directory is on sys.path so `from tests.conftest import ...` works.
_TESTS_DIR = _REPO_ROOT / "tests"
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))


# pytest marker registration (matches the parent conftest for consistency).
def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "requires_rust_agent: skip when intellect-agent-rust binary is not found",
    )


# ── No-op override of the parent's session-scoped autouse test_server ────────
# These tests use RustAgentBridge directly — no HTTP server needed.
@pytest.fixture(scope="session", autouse=True)
def test_server():
    """No-op: Rust bridge tests don't need the WebUI HTTP server."""
    yield


# ── Re-export fixtures from the parent conftest ─────────────────────────────
# Import the shared fixtures so test files in this directory can reference
# ``mock_bridge`` and ``rust_bridge`` without importing from the parent.
from tests.conftest import (  # noqa: E402, F401
    mock_bridge,
    rust_bridge,
    requires_rust_agent,
)
