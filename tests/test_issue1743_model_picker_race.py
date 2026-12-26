"""Regression coverage for #1743 model picker async catalog race."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI_JS = (ROOT / "static" / "ui.js").read_text()


def _body_between(src: str, start: str, end: str) -> str:
    start_idx = src.index(start)
    end_idx = src.index(end, start_idx)
    return src[start_idx:end_idx]


def test_model_picker_waits_for_async_model_catalog_before_opening():
    """The picker must await the async model catalog before rendering/opening."""
    body = _body_between(UI_JS, "async function toggleModelDropdown", "function closeModelDropdown")

    assert "window._ensureModelDropdownReady" in body
    await_idx = body.index("await window._ensureModelDropdownReady()")
    guard_idx = body.index("if(dd.classList.contains('open')) return;", await_idx)
    render_idx = body.index("renderModelDropdown()", guard_idx)
    open_idx = body.index("dd.classList.add('open')", render_idx)
    assert await_idx < guard_idx < render_idx < open_idx


def test_populate_model_dropdown_rerenders_if_picker_is_already_open():
    """If the async catalog finishes while open, refresh the visible custom rows."""
    body = _body_between(UI_JS, "async function populateModelDropdown", "// Cache so we don't re-fetch")

    assert "composerModelDropdown" in body
    assert "classList.contains('open')" in body or 'classList.contains("open")' in body
    assert "renderModelDropdown()" in body
