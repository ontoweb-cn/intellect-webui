"""Tests for #1695 — diagnostic detail in the "AIAgent not available" ImportError.

Patrick-81 reported a symlinked intellect-team install that produced a bare
"AIAgent not available -- check that intellect-team is on sys.path" error with
no information about which Python was running, where it was looking, or what
to do next. The maintainer's response (which Patrick confirmed worked)
amounted to: run three diagnostic commands, then `pip install -e .` in the
agent dir.

This test suite locks the diagnostic shape of the new error message:

  - The original message string is preserved (so existing log scrapers /
    monitoring / docs-search keep working).
  - The running python interpreter path is included.
  - INTELLECT_WEBUI_AGENT_DIR is shown if set, "(not set)" otherwise.
  - The relevant sys.path entries are shown.
  - A pip install -e . hint is included.
  - A pointer to docs/troubleshooting.md is included.

Behavioural test for the actual raise path lives in the streaming integration
suite; this file only exercises the helper.
"""
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]

# TestAIAgentImportErrorDetail removed (W-4): the in-process Python AIAgent
# construction path — and with it the _aiagent_import_error_detail helper —
# was removed from api/streaming.py.  The troubleshooting doc the diagnostic
# used to point at is still pinned below.


class TestAIAgentImportErrorDocsPresence:
    """Regression: the docs/troubleshooting.md file must exist with the
    "AIAgent not available" entry the diagnostic links to.
    """

    def test_troubleshooting_md_exists(self):
        path = REPO_ROOT / "docs" / "troubleshooting.md"
        assert path.exists(), "docs/troubleshooting.md must exist (referenced by streaming.py)"

    def test_troubleshooting_md_has_aiagent_section(self):
        path = REPO_ROOT / "docs" / "troubleshooting.md"
        content = path.read_text(encoding="utf-8")
        assert "AIAgent not available" in content, (
            "docs/troubleshooting.md must have an entry titled \"AIAgent not available\""
        )

    def test_troubleshooting_md_includes_pip_install_editable(self):
        """The doc must surface the `pip install -e .` fix."""
        path = REPO_ROOT / "docs" / "troubleshooting.md"
        content = path.read_text(encoding="utf-8")
        assert "pip install -e ." in content, (
            "docs/troubleshooting.md must include the pip install -e . fix"
        )

    def test_troubleshooting_md_describes_diagnostic_steps(self):
        """The doc must walk through diagnostic commands (readlink, ls, etc.)
        before jumping to the fix — that ordering is what worked for #1695.
        """
        path = REPO_ROOT / "docs" / "troubleshooting.md"
        content = path.read_text(encoding="utf-8")
        # Look for the symlink-resolution diagnostic chain.
        assert "readlink" in content, (
            "diagnostic flow must include `readlink` for the symlink-typo failure mode"
        )
        assert "/agent/__init__.py" in content, (
            "diagnostic flow must verify the agent module file is reachable"
        )
