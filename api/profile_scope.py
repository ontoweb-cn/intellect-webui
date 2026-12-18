"""Per-run profile scope for streaming agent threads (Hermes 批次 A · ISO-1/ISO-2).

Establishes a context-local INTELLECT_HOME override for a streaming run without
mutating ``os.environ``, snapshots/restores skill-module globals that are patched
during the run, and projects a small fail-closed ``memory_status`` code for
observability.

Notes
-----
* Both the WebUI ``api.intellect_home`` override and the toolkit
  ``intellect_toolkit.intellect_constants`` override are set, because upstream
  agent code resolves ``get_intellect_home()`` from the toolkit module.
* ``tools.skills_tool`` / ``tools.skill_manager_tool`` now resolve their
  skills directory dynamically (ContextVar override first), so concurrent
  overlapping profiles no longer depend on the patched module globals.
  The snapshot/restore here is retained for legacy callers.
* ``memory_status`` contains code fields only — never paths, usernames, tokens
  or API keys.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from api.config import PROFILE_ENV_LOCK

_MEMORY_STATUS_KEYS = ("enabled", "reason")
_PROVIDER_HOME_ATTRS = ("profile_home", "intellect_home", "_profile_home", "_intellect_home")

# Active profile run scopes, ordered by begin time. Module globals patched by
# patch_skill_home_modules() are process-wide, so concurrent run scopes must be
# restored in stack order: only the outermost scope restores the baseline
# snapshot, and ending an inner scope re-applies the remaining top-of-stack
# profile instead of clobbering it with its own old snapshot.
_SKILL_SCOPE_STACK: list[dict] = []
_SKILL_SCOPE_BASELINE: Any = None


def _norm_home(value: Any) -> str:
    try:
        return os.path.realpath(os.path.expanduser(str(value)))
    except Exception:
        return str(value)


def _set_webui_override(home):
    from api.intellect_home import set_intellect_home_override

    return set_intellect_home_override(home)


def _reset_webui_override(token):
    from api.intellect_home import reset_intellect_home_override

    reset_intellect_home_override(token)


def _set_toolkit_override(home):
    try:
        from intellect_toolkit.intellect_constants import set_intellect_home_override
    except Exception:
        try:
            from intellect_constants import set_intellect_home_override  # type: ignore
        except Exception:
            return None
    return set_intellect_home_override(home)


def _reset_toolkit_override(token):
    if token is None:
        return
    try:
        from intellect_toolkit.intellect_constants import reset_intellect_home_override
    except Exception:
        try:
            from intellect_constants import reset_intellect_home_override  # type: ignore
        except Exception:
            return
    try:
        reset_intellect_home_override(token)
    except Exception:
        pass


def _current_homes() -> tuple[str | None, str | None]:
    webui = toolkit = None
    try:
        from api.intellect_home import get_intellect_home

        webui = _norm_home(get_intellect_home())
    except Exception:
        pass
    try:
        from intellect_toolkit.intellect_constants import get_intellect_home as tk_home

        toolkit = _norm_home(tk_home())
    except Exception:
        try:
            from intellect_constants import get_intellect_home as tk_home  # type: ignore

            toolkit = _norm_home(tk_home())
        except Exception:
            pass
    return webui, toolkit


def profile_scope_matches(expected_home) -> bool:
    """Return True when both WebUI and toolkit home resolution match *expected_home*.

    Fail-closed: a missing/empty expected home or an environment where neither
    home can be resolved is treated as a mismatch rather than a match.
    """
    if not expected_home:
        return False
    expected = _norm_home(expected_home)
    webui, toolkit = _current_homes()
    if webui is None and toolkit is None:
        return False
    if webui is not None and webui != expected:
        return False
    if toolkit is not None and toolkit != expected:
        return False
    return True


def begin_profile_run_scope(home) -> dict:
    """Enter a per-run profile scope on the calling thread.

    Sets context-local home overrides for WebUI + toolkit and patches imported
    skill-module globals from a stack-maintained baseline snapshot.  Does not
    write ``os.environ`` — the caller keeps its legacy env fallback separate.
    """
    from api.profiles import patch_skill_home_modules, snapshot_skill_home_modules

    home_path = Path(home).expanduser()
    state: dict = {
        "home": str(home_path),
        "webui_token": None,
        "toolkit_token": None,
        "skill_snapshot": None,
        "skill_entry": None,
    }
    try:
        state["webui_token"] = _set_webui_override(home_path)
    except Exception:
        state["webui_token"] = None
    state["toolkit_token"] = _set_toolkit_override(home_path)
    with PROFILE_ENV_LOCK:
        global _SKILL_SCOPE_BASELINE
        entry = {"home": home_path}
        if not _SKILL_SCOPE_STACK:
            # Outermost scope captures the process-wide baseline restored when
            # the last concurrent scope ends.
            _SKILL_SCOPE_BASELINE = snapshot_skill_home_modules()
        _SKILL_SCOPE_STACK.append(entry)
        state["skill_entry"] = entry
        state["skill_snapshot"] = _SKILL_SCOPE_BASELINE
        # Patch to this scope's home; when nested/concurrent scopes overlap,
        # the most recently started scope wins until it ends.
        try:
            patch_skill_home_modules(home_path)
        except Exception:
            pass
    return state


def end_profile_run_scope(state: dict | None) -> None:
    """Exit a per-run profile scope, restoring skill globals and overrides."""
    if not state:
        return
    from api.profiles import patch_skill_home_modules, restore_skill_home_modules

    entry = state.get("skill_entry")
    if entry is not None:
        global _SKILL_SCOPE_BASELINE
        with PROFILE_ENV_LOCK:
            try:
                _SKILL_SCOPE_STACK[:] = [e for e in _SKILL_SCOPE_STACK if e is not entry]
                if _SKILL_SCOPE_STACK:
                    top_home = _SKILL_SCOPE_STACK[-1].get("home")
                    if top_home is not None:
                        patch_skill_home_modules(top_home)
                elif _SKILL_SCOPE_BASELINE is not None:
                    restore_skill_home_modules(_SKILL_SCOPE_BASELINE)
                    _SKILL_SCOPE_BASELINE = None
            except Exception:
                pass
        state["skill_entry"] = None
    state["skill_snapshot"] = None
    token = state.get("toolkit_token")
    if token is not None:
        _reset_toolkit_override(token)
        state["toolkit_token"] = None
    token = state.get("webui_token")
    if token is not None:
        try:
            _reset_webui_override(token)
        except Exception:
            pass
        state["webui_token"] = None


def _gateway_session_context():
    """Return the neutral session-context module (legacy name kept for callers)."""
    try:
        from intellect_toolkit import session_context

        return session_context
    except Exception:
        pass
    try:
        from gateway import session_context

        return session_context
    except Exception:
        return None


def begin_stream_session_context(session_id: str, workspace: str) -> dict:
    """Bind per-run session id / platform / terminal cwd via ContextVars.

    Replaces process-global ``os.environ`` writes for ``TERMINAL_CWD`` and
    ``INTELLECT_SESSION_*`` so concurrent streaming sessions cannot overwrite
    each other's workspace or session identity.  Tools read the values through
    ``intellect_toolkit.session_context.get_session_env`` (legacy
    ``gateway.session_context`` shim remains compatible; os.environ fallback).

    Capability detection is per function: older/incomplete gateway providers
    that lack a ContextVar setter fall back to a saved-and-restored
    ``os.environ`` entry for that value instead of silently dropping it.

    Returns a state dict for :func:`end_stream_session_context`.
    """
    state: dict = {
        "tokens": None,
        "session_id_token": None,
        "terminal_cwd_token": None,
        "session_id_var_set": False,
        "env_fallback": {},
        "context_module": None,
        "cleared": False,
    }
    sid = str(session_id)
    gsc = _gateway_session_context()
    state["context_module"] = gsc
    env_keys = {
        "TERMINAL_CWD": str(workspace),
        "INTELLECT_SESSION_KEY": sid,
        "INTELLECT_SESSION_ID": sid,
        "INTELLECT_SESSION_PLATFORM": "webui",
        "intellect_SESSION_KEY": sid,
        "intellect_SESSION_ID": sid,
        "intellect_SESSION_PLATFORM": "webui",
    }
    covered: set[str] = set()
    if gsc is not None:
        set_session_vars = getattr(gsc, "set_session_vars", None)
        if callable(set_session_vars):
            try:
                state["tokens"] = set_session_vars(platform="webui", session_key=sid)
                covered.update(
                    {
                        "intellect_SESSION_PLATFORM",
                        "INTELLECT_SESSION_PLATFORM",
                        "INTELLECT_SESSION_KEY",
                        "intellect_SESSION_KEY",
                    }
                )
            except Exception:
                state["tokens"] = None
        set_sid = getattr(gsc, "set_session_id_contextvar", None)
        if callable(set_sid):
            try:
                state["session_id_token"] = set_sid(sid)
                state["session_id_var_set"] = True
                covered.update({"intellect_SESSION_ID", "INTELLECT_SESSION_ID"})
            except Exception:
                state["session_id_token"] = None
                state["session_id_var_set"] = False
        set_cwd = getattr(gsc, "set_terminal_cwd", None)
        if callable(set_cwd):
            try:
                state["terminal_cwd_token"] = set_cwd(str(workspace))
                covered.add("TERMINAL_CWD")
            except Exception:
                state["terminal_cwd_token"] = None
    fallback: dict[str, str | None] = {}
    for key, value in env_keys.items():
        if key in covered:
            continue
        fallback[key] = os.environ.get(key)
        os.environ[key] = value
    state["env_fallback"] = fallback
    return state


def end_stream_session_context(state: dict | None) -> None:
    """Clear per-run ContextVars started by :func:`begin_stream_session_context`."""
    if not state or state.get("cleared"):
        return
    state["cleared"] = True
    gsc = state.get("context_module") or _gateway_session_context()
    token = state.get("terminal_cwd_token")
    if token is not None:
        reset = getattr(gsc, "reset_terminal_cwd", None) if gsc is not None else None
        if callable(reset):
            try:
                reset(token)
            except Exception:
                pass
        state["terminal_cwd_token"] = None
    token = state.get("session_id_token")
    if token is not None or state.get("session_id_var_set"):
        reset = getattr(gsc, "reset_session_id_contextvar", None) if gsc is not None else None
        if token is not None and callable(reset):
            try:
                reset(token)
            except Exception:
                pass
        else:
            setter = getattr(gsc, "set_session_id_contextvar", None) if gsc is not None else None
            if callable(setter):
                try:
                    setter("")
                except Exception:
                    pass
        state["session_id_token"] = None
        state["session_id_var_set"] = False
    tokens = state.get("tokens")
    if tokens is not None:
        clear = getattr(gsc, "clear_session_vars", None) if gsc is not None else None
        if callable(clear):
            try:
                clear(tokens)
            except Exception:
                pass
        state["tokens"] = None
    fallback = state.get("env_fallback") or {}
    if isinstance(fallback, dict):
        for key, previous in fallback.items():
            try:
                if previous is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = previous
            except Exception:
                pass
    state["env_fallback"] = {}


def _provider_scope_mismatch(agent, expected: str) -> bool:
    manager = getattr(agent, "_memory_manager", None)
    providers = getattr(manager, "providers", None) if manager is not None else None
    if not providers:
        return False
    for provider in providers:
        for attr in _PROVIDER_HOME_ATTRS:
            try:
                value = getattr(provider, attr, None)
            except Exception:
                value = None
            if value and _norm_home(value) != expected:
                return True
    return False


def evaluate_memory_status(
    agent,
    *,
    skip_memory: bool = False,
    expected_home=None,
) -> dict:
    """Return a code-only memory status projection for a running agent.

    Fail-closed: when the run scope does not match ``expected_home`` or a
    memory provider reports a different profile home, the agent's memory
    manager is disabled (and the caller must not cache the agent) and the
    status reason is ``scope_mismatch``.
    """
    expected = _norm_home(expected_home) if expected_home else None
    mismatch = False
    if expected is None:
        # Fail-closed: without a resolvable expected profile home we cannot
        # prove the run is inside the intended scope.
        mismatch = True
    elif not profile_scope_matches(expected):
        mismatch = True
    elif agent is not None and _provider_scope_mismatch(agent, expected):
        mismatch = True
    if mismatch:
        if agent is not None:
            try:
                agent._memory_manager = None
            except Exception:
                pass
        return {"enabled": False, "reason": "scope_mismatch"}

    if skip_memory:
        return {"enabled": False, "reason": "skip_memory"}

    if agent is None:
        return {"enabled": False, "reason": "memory_disabled"}

    manager = getattr(agent, "_memory_manager", None)
    providers = getattr(manager, "providers", None) if manager is not None else None
    if providers:
        return {"enabled": True, "reason": "ok"}
    if getattr(agent, "_memory_enabled", False) or getattr(agent, "_memory_store", None) is not None:
        return {"enabled": True, "reason": "ok"}
    if manager is not None:
        # Manager exists but no provider is available (configured provider failed
        # to load or was filtered out).
        return {"enabled": False, "reason": "provider_unavailable"}
    return {"enabled": False, "reason": "memory_disabled"}
