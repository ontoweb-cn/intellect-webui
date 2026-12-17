"""OPT-1: continuation_of lineage field, persistence, archive/search exposure."""

from pathlib import Path


def test_session_continuation_of_persisted_and_compact_exposed(tmp_path, monkeypatch):
    from api import models

    monkeypatch.setattr(models, "SESSION_DIR", tmp_path)
    monkeypatch.setattr(models, "SESSION_INDEX_FILE", tmp_path / "index.json")
    monkeypatch.setattr(models, "_write_session_index", lambda **kwargs: None)

    s = models.Session(
        title="continued",
        messages=[{"role": "user", "content": "hi"}],
        parent_session_id="parent-1",
        continuation_of="parent-1",
    )
    compact = s.compact()
    assert compact["parent_session_id"] == "parent-1"
    assert compact["continuation_of"] == "parent-1"

    s.save()
    loaded = models.Session.load(s.session_id)
    assert loaded is not None
    assert loaded.continuation_of == "parent-1"
    assert loaded.compact()["continuation_of"] == "parent-1"

    # Sessions without lineage do not leak None fields.
    plain = models.Session(title="plain", messages=[])
    assert "continuation_of" not in plain.compact()
    assert "parent_session_id" not in plain.compact()


def test_import_cli_session_marks_continuation(tmp_path, monkeypatch):
    from api import models

    monkeypatch.setattr(models, "SESSION_DIR", tmp_path)
    monkeypatch.setattr(models, "SESSION_INDEX_FILE", tmp_path / "index.json")
    monkeypatch.setattr(models, "_write_session_index", lambda **kwargs: None)
    monkeypatch.setattr(models, "get_last_workspace", lambda: str(tmp_path))

    imported = models.import_cli_session(
        "child-cli",
        "continued cli",
        [{"role": "user", "content": "hello"}],
        model="test-model",
        parent_session_id="parent-cli",
    )
    assert imported.parent_session_id == "parent-cli"
    assert imported.continuation_of == "parent-cli"


def test_archive_compact_includes_continuation_of(tmp_path, monkeypatch):
    from api import models

    monkeypatch.setattr(models, "SESSION_DIR", tmp_path)
    monkeypatch.setattr(models, "SESSION_INDEX_FILE", tmp_path / "index.json")
    monkeypatch.setattr(models, "_write_session_index", lambda **kwargs: None)
    s = models.Session(
        title="archived child",
        messages=[],
        archived=True,
        parent_session_id="root",
        continuation_of="root",
    )
    payload = s.compact()
    assert payload["archived"] is True
    assert payload["parent_session_id"] == "root"
    assert payload["continuation_of"] == "root"


def test_search_results_attach_lineage_root():
    from api.routes import _attach_search_lineage

    all_rows = [
        {"session_id": "root", "title": "root", "parent_session_id": None},
        {"session_id": "mid", "title": "mid", "continuation_of": "root"},
        {"session_id": "leaf", "title": "leaf", "parent_session_id": "mid"},
        {"session_id": "solo", "title": "solo"},
    ]
    results = _attach_search_lineage(
        [{"session_id": "mid"}, {"session_id": "leaf"}, {"session_id": "solo"}],
        all_rows,
    )
    by_id = {r["session_id"]: r for r in results}
    assert by_id["mid"]["lineage_root_id"] == "root"
    assert by_id["mid"]["continuation_of"] == "root"
    assert by_id["leaf"]["lineage_root_id"] == "root"
    assert by_id["leaf"]["parent_session_id"] == "mid"
    assert "lineage_root_id" not in by_id["solo"]


def test_fork_route_wires_continuation_of():
    src = Path("api/routes.py").read_text(encoding="utf-8")
    assert "continuation_of=source.session_id" in src
    assert '"continuation_of": source.session_id' in src
