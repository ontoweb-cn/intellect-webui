"""Regression coverage for new-session model catalog readiness (R6-06)."""

from pathlib import Path

SESSIONS_JS = Path("static/sessions.js").read_text(encoding="utf-8")


def _extract_function(source: str, signature: str) -> str:
    start = source.index(signature)
    brace = source.index("{\n", start)
    depth = 0
    for idx in range(brace, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise AssertionError(f"Function body not closed for {signature}")


def _new_session_function() -> str:
    return _extract_function(SESSIONS_JS, "async function newSession")


def test_new_session_waits_for_model_catalog_before_reading_model():
    fn = _new_session_function()
    assert "if(typeof window._ensureModelDropdownReady==='function')" in fn
    wait_idx = fn.index("await window._ensureModelDropdownReady()")
    model_idx = fn.index("const modelSel=$('modelSelect')")
    assert wait_idx < model_idx, (
        "newSession() must await the async model catalog before reading the "
        "model dropdown so the stale static HTML default is never submitted"
    )


def test_new_session_model_wait_failure_is_non_fatal():
    fn = _new_session_function()
    assert "try{ await window._ensureModelDropdownReady(); }catch(_e){}" in fn


def test_new_session_pending_state_set_before_catalog_wait():
    fn = _new_session_function()
    pending_idx = fn.index("_setNewSessionPending(true)")
    wait_idx = fn.index("await window._ensureModelDropdownReady()")
    assert pending_idx < wait_idx


def test_new_session_reuses_resolved_model_catalog_promise():
    fn = _new_session_function()
    assert "const _modelReady=window._modelDropdownReady;" in fn
    assert "try{ await _modelReady; }catch(_e){}" in fn
    assert "else{\n      try{ await window._ensureModelDropdownReady(); }catch(_e){}" in fn


def test_new_session_waits_for_early_boot_hook_registration():
    fn = _new_session_function()
    boot_wait_idx = fn.index("await window._modelBootReadyPromise")
    model_idx = fn.index("const modelSel=$('modelSelect')")
    assert boot_wait_idx < model_idx
    assert "window._modelBootReadyPromise && typeof window._modelBootReadyPromise.then==='function'" in fn


def test_boot_exposes_readiness_promise_before_binding_new_chat():
    boot_js = Path("static/boot.js").read_text(encoding="utf-8")
    promise_idx = boot_js.index("window._modelBootReadyPromise=new Promise")
    bind_idx = boot_js.index("$('btnNewChat').onclick=async()=>{")
    resolve_idx = boot_js.index("window._resolveModelBootReady();")
    assign_idx = boot_js.index("window._ensureModelDropdownReady=_startBootModelDropdown;")
    assert promise_idx < bind_idx, "boot readiness promise must exist before the button is clickable"
    assert assign_idx < resolve_idx, "readiness promise must resolve only after the hook is installed"


def test_boot_model_hydration_dedupes_inflight_requests():
    boot_js = Path("static/boot.js").read_text(encoding="utf-8")
    assert "let _modelDropdownInFlight=null;" in boot_js
    assert "if(_modelDropdownInFlight) return _modelDropdownInFlight;" in boot_js
    assert "_modelDropdownInFlight=_runHydration();" in boot_js
    assert ".finally(()=>{ _modelDropdownInFlight=null; })" in boot_js
