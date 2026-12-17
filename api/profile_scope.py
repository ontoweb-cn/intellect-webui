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
    """Return True when both WebUI and toolkit home resolution match *expected_home*."""
    expected = _norm_home(expected_home)
    webui, toolkit = _current_homes()
    if webui is not None and webui != expected:
        return False
    if toolkit is not None and toolkit != expected:
        return False
    return True


def begin_profile_run_scope(home) -> dict:
    """Enter a per-run profile scope on the calling thread.

    Sets context-local home overrides for WebUI + toolkit and patches imported
    skill-module globals from a snapshot.  Does not write ``os.environ`` — the
    caller keeps its legacy env fallback separate.
    """
    from api.profiles import patch_skill_home_modules, snapshot_skill_home_modules

    home_path = Path(home).expanduser()
    state: dict = {
        "home": str(home_path),
        "webui_token": None,
        "toolkit_token": None,
        "skill_snapshot": None,
    }
    try:
        state["webui_token"] = _set_webui_override(home_path)
    except Exception:
        state["webui_token"] = None
    state["toolkit_token"] = _set_toolkit_override(home_path)
    with PROFILE_ENV_LOCK:
        state["skill_snapshot"] = snapshot_skill_home_modules()
        try:
            patch_skill_home_modules(home_path)
        except Exception:
            pass
    return state


def end_profile_run_scope(state: dict | None) -> None:
    """Exit a per-run profile scope, restoring skill globals and overrides."""
    if not state:
        return
    from api.profiles import restore_skill_home_modules

    snapshot = state.get("skill_snapshot")
    if snapshot is not None:
        with PROFILE_ENV_LOCK:
            try:
                restore_skill_home_modules(snapshot)
            except Exception:
                pass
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


def begin_stream_session_context(session_id: str, workspace: str) -> dict:
    """Bind per-run session id / platform / terminal cwd via ContextVars.

    Replaces process-global ``os.environ`` writes for ``TERMINAL_CWD`` and
    ``INTELLECT_SESSION_*`` so concurrent streaming sessions cannot overwrite
    each other's workspace or session identity.  Tools read the values through
    ``gateway.session_context.get_session_env`` (with os.environ fallback).

    Returns a state dict for :func:`end_stream_session_context`.
    """
    state: dict = {
        "tokens": None,
        "session_id_token": None,
        "terminal_cwd_token": None,
    }
    try:
        from gateway.session_context import (
            set_session_id_contextvar,
            set_session_vars,
            set_terminal_cwd,
        )

        state["tokens"] = set_session_vars(
            platform="webui",
            session_key=str(session_id),
        )
        state["session_id_token"] = set_session_id_contextvar(str(session_id))
        state["terminal_cwd_token"] = set_terminal_cwd(str(workspace))
    except Exception:
        pass
    return state


def end_stream_session_context(state: dict | None) -> None:
    """Clear per-run ContextVars started by :func:`begin_stream_session_context`."""
    if not state:
        return
    try:
        from gateway.session_context import (
            clear_session_vars,
            reset_session_id_contextvar,
            reset_terminal_cwd,
        )
    except Exception:
        return
    token = state.get("terminal_cwd_token")
    if token is not None:
        try:
            reset_terminal_cwd(token)
        except Exception:
            pass
        state["terminal_cwd_token"] = None
    token = state.get("session_id_token")
    if token is not None:
        try:
            reset_session_id_contextvar(token)
        except Exception:
            pass
        state["session_id_token"] = None
    tokens = state.get("tokens")
    if tokens is not None:
        try:
            clear_session_vars(tokens)
        except Exception:
            pass
        state["tokens"] = None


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
    if expected is not None:
        if not profile_scope_matches(expected):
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
