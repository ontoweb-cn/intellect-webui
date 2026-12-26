"""Tests for cron session title fallback in get_cli_sessions().

When a CLI session originates from cron and has no title in the session store,
the WebUI sidebar should display the human-friendly job name from
cron/jobs.json instead of a generic "Cron Session" label.

Session ID format produced by intellect-team: cron_<job_id>_<YYYYMMDD>_<HHMMSS>
"""
import json

import pytest

import api.models as models


def _row(session_id, title, source):
    """Build an importable-agent-session row as returned by the store bridge."""
    return {
        "id": session_id,
        "title": title,
        "model": "gpt-x",
        "message_count": 1,
        "actual_message_count": 1,
        "actual_user_message_count": 1,
        "started_at": 1700000000.0,
        "last_activity": 1700000001.0,
        "source": source,
        "session_source": "cron" if source == "cron" else "cli",
        "raw_source": source,
        "source_label": "Cron" if source == "cron" else "CLI",
    }


def _write_jobs_json(intellect_home, jobs):
    """Write cron/jobs.json with the given jobs list."""
    cron_dir = intellect_home / "cron"
    cron_dir.mkdir(parents=True, exist_ok=True)
    (cron_dir / "jobs.json").write_text(
        json.dumps({"jobs": jobs}), encoding="utf-8"
    )


@pytest.fixture
def fake_intellect_home(tmp_path, monkeypatch):
    """Point get_cli_sessions() at a temporary INTELLECT_HOME with injectable
    store rows so the test runs hermetically without PostgreSQL/team modules."""
    home = tmp_path / "intellect"
    home.mkdir()
    sessions_dir = home / "sessions"
    sessions_dir.mkdir()
    rows = []

    monkeypatch.setattr(models, "SESSION_DIR", sessions_dir)
    monkeypatch.setattr(
        models,
        "_resolve_cli_sessions_context",
        lambda: (home, home / "state.db", None, (str(home),), True),
    )
    monkeypatch.setattr(
        models,
        "read_importable_agent_session_rows_for_profile",
        lambda *args, **kwargs: [dict(r) for r in rows],
    )
    monkeypatch.setattr(models, "get_claude_code_sessions", lambda: [])
    monkeypatch.setattr(models, "ensure_cron_project", lambda: "cron-proj")
    models.clear_cli_sessions_cache()

    yield home, rows
    models.clear_cli_sessions_cache()


def test_cron_session_uses_job_name_when_title_missing(fake_intellect_home):
    """A cron session with no title should display the friendly job name."""
    home, rows = fake_intellect_home
    _write_jobs_json(home, [
        {"id": "cd65df6fc1a8", "name": "wiki-auto-ingest"},
    ])
    rows.extend([
        _row("cron_cd65df6fc1a8_20260417_191049", None, "cron"),
    ])

    sessions = models.get_cli_sessions()

    assert len(sessions) == 1
    assert sessions[0]["title"] == "wiki-auto-ingest"


def test_cron_session_falls_back_when_jobs_json_missing(fake_intellect_home):
    """No jobs.json should not crash; title falls back to 'Cron Session'."""
    _home, rows = fake_intellect_home
    rows.extend([
        _row("cron_abc123_20260417_191049", None, "cron"),
    ])

    sessions = models.get_cli_sessions()

    assert sessions[0]["title"] == "Cron Session"


def test_cron_session_falls_back_when_job_id_not_in_jobs_json(fake_intellect_home):
    """Stale session whose job has been deleted falls back gracefully."""
    home, rows = fake_intellect_home
    _write_jobs_json(home, [
        {"id": "different_job", "name": "Some Other Job"},
    ])
    rows.extend([
        _row("cron_orphan_20260417_191049", None, "cron"),
    ])

    sessions = models.get_cli_sessions()

    assert sessions[0]["title"] == "Cron Session"


def test_explicit_title_is_preserved(fake_intellect_home):
    """If the store already has a title, the cron job lookup should not
    override it."""
    home, rows = fake_intellect_home
    _write_jobs_json(home, [
        {"id": "cd65df6fc1a8", "name": "wiki-auto-ingest"},
    ])
    rows.extend([
        _row("cron_cd65df6fc1a8_20260417_191049", "User-edited title", "cron"),
    ])

    sessions = models.get_cli_sessions()

    assert sessions[0]["title"] == "User-edited title"


def test_non_cron_sessions_unaffected(fake_intellect_home):
    """The cron-name lookup must not run for cli-source sessions, so the
    generic 'Cli Session' fallback still applies when title is empty."""
    home, rows = fake_intellect_home
    _write_jobs_json(home, [
        {"id": "cd65df6fc1a8", "name": "wiki-auto-ingest"},
    ])
    # A 'cli' session whose ID coincidentally starts with 'cron_' must not
    # pick up the job name — the source check guards against this.
    rows.extend([
        _row("cron_cd65df6fc1a8_xx", None, "cli"),
    ])

    sessions = models.get_cli_sessions()

    assert sessions[0]["title"] == "Cli Session"
