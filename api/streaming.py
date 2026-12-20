"""
Intellect Web UI -- SSE streaming engine and agent thread runner.
Includes Sprint 10 cancel support via CANCEL_FLAGS.
"""
import base64
from collections import OrderedDict
import concurrent.futures
import contextlib
import json
import logging
import mimetypes
import os
import queue
import re
import shlex
import sys
import subprocess
import threading
import time
import traceback
import copy
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Shared thread pool for llm-service streaming so we reuse OS threads
# across chat turns instead of creating + destroying one per request.
# Each task creates its own ephemeral asyncio event loop internally.
_LLM_SERVICE_POOL = concurrent.futures.ThreadPoolExecutor(
    max_workers=8,
    thread_name_prefix="llm-svc-",
)

from api.config import (
    get_config,
    STREAMS, STREAMS_LOCK, CANCEL_FLAGS, AGENT_INSTANCES, STREAM_PARTIAL_TEXT,
    STREAM_REASONING_TEXT, STREAM_LIVE_TOOL_CALLS,
    STREAM_GOAL_RELATED, PENDING_GOAL_CONTINUATION,
    STREAM_LAST_EVENT_ID,
    LOCK, SESSIONS, SESSION_DIR,
    _get_session_agent_lock, _set_thread_env, _clear_thread_env,
    PROFILE_ENV_LOCK,
    register_active_run, update_active_run, unregister_active_run,
    SESSION_AGENT_LOCKS, SESSION_AGENT_LOCKS_LOCK,
    resolve_model_provider,
    resolve_custom_provider_connection,
    model_with_provider_context,
    load_settings,
)
from api.helpers import redact_session_data, _redact_text
from api.profile_scope import (
    begin_profile_run_scope,
    begin_stream_session_context,
    end_profile_run_scope,
    end_stream_session_context,
    evaluate_memory_status,
)
from api.compression_anchor import is_context_compression_marker, visible_messages_for_anchor
from api.metering import meter
from api.run_journal import RunJournalWriter
from api.turn_journal import append_turn_journal_event_for_stream
from api.usage import prompt_cache_hit_percent
from api.models import get_state_db_session_messages, reconciled_state_db_messages_for_session

# Global lock for os.environ writes. Per-session locks (_agent_lock) prevent
# concurrent runs of the SAME session, but two DIFFERENT sessions can still
# interleave their os.environ writes. This global lock serializes the env
# save/restore — held only briefly across the env-mutation critical section,
# NOT for the entire agent run. The agent runs outside the lock; the finally
# block re-acquires to atomically restore env vars. See narrow-lock pattern
# in _run_agent_streaming (line ~2719) and profile_env_for_background_worker
# (api/profiles.py:715).
_ENV_LOCK = PROFILE_ENV_LOCK

_KEYLESS_CUSTOM_API_KEY = "dummy-key"


def _resolve_custom_provider_runtime_overrides(
    resolved_provider: str | None,
    resolved_api_key: str | None,
    resolved_base_url: str | None,
) -> tuple[str | None, str | None, str | None]:
    """Return provider/key/base_url overrides for ``custom:*`` endpoints.

    Intellect Agent treats named custom providers as routing hints around an
    OpenAI-compatible base URL.  Local OpenAI-compatible servers often run
    without authentication, so a missing key should not fail before the first
    request; pass a harmless placeholder to the SDK and let the endpoint accept
    it or return its own auth error.
    """
    if not (isinstance(resolved_provider, str) and resolved_provider.startswith("custom:")):
        return resolved_provider, resolved_api_key, resolved_base_url

    _cp_key, _cp_base = resolve_custom_provider_connection(resolved_provider)
    if not resolved_api_key and _cp_key:
        resolved_api_key = _cp_key
    if not resolved_base_url and _cp_base:
        resolved_base_url = _cp_base
    if resolved_base_url:
        # Route through the generic custom OpenAI-compatible client once the
        # named provider has supplied the concrete endpoint. Keeping the
        # provider as custom:<slug> would make Agent init synthesize invalid
        # env-var hints like CUSTOM:SOMETHING-8000_API_KEY on keyless setups.
        resolved_provider = "custom"
        if not resolved_api_key:
            resolved_api_key = _KEYLESS_CUSTOM_API_KEY
    return resolved_provider, resolved_api_key, resolved_base_url


def _is_fallback_lifecycle_message(kind: str, message: str) -> bool:
    """Return True if an agent lifecycle status should surface as a fallback warning."""
    k = str(kind or '').strip().lower()
    m = str(message or '').strip().lower()
    return (
        k == 'lifecycle'
        and (
            'rate limited' in m
            or 'switching to fallback' in m
            or 'falling back' in m
            or 'fallback activated' in m
            or 'trying fallback' in m
        )
    )


def _prewarm_skill_tool_modules():
    """Import tools.skills_tool and tools.skill_manager_tool outside any lock.

    First-time module imports can trigger heavy initialisation (disk I/O,
    transitive imports, plugin discovery).  Performing those imports while
    holding ``_ENV_LOCK`` serialises every concurrent session behind the
    slowest import.  Prewarming ensures the modules are already in
    ``sys.modules`` before the lock is acquired, so the lock body only
    does lightweight attribute patching.

    We cannot place these at module top-level because ``tools.*`` lives
    in the intellect-team package which may not be on ``sys.path`` at
    import time (Docker volume-mount ordering).  A dedicated helper
    keeps the lazy-import try/except in one place and makes the intent
    explicit.
    """
    for _mod_name in ('tools.skills_tool', 'tools.skill_manager_tool'):
        try:
            __import__(_mod_name)
        except ImportError:
            pass




def _is_quota_error_text(err_text: str) -> bool:
    """Return True when provider text looks like quota/usage exhaustion."""
    _err_lower = str(err_text or '').lower()
    return (
        'insufficient credit' in _err_lower
        or 'credit balance' in _err_lower
        or 'credits exhausted' in _err_lower
        or 'more credits' in _err_lower
        or 'can only afford' in _err_lower
        or 'fewer max_tokens' in _err_lower
        or 'quota_exceeded' in _err_lower
        or 'quota exceeded' in _err_lower
        or 'exceeded your current quota' in _err_lower
        # OpenAI Codex OAuth usage-exhaustion shapes (#1765).
        or 'plan limit reached' in _err_lower
        or 'usage_limit_exceeded' in _err_lower
        or 'usage limit exceeded' in _err_lower
        or 'reached the limit of messages' in _err_lower
        or 'used up your usage' in _err_lower
        or ('plan' in _err_lower and 'limit' in _err_lower and 'reached' in _err_lower)
    )


def _clarify_timeout_seconds(default: int = 120) -> int:
    """Resolve clarify timeout from config, with bounded fallback."""
    try:
        cfg = get_config()
        raw = cfg.get("clarify", {}).get("timeout", default)
        timeout_seconds = int(raw)
        if timeout_seconds <= 0:
            return default
        return timeout_seconds
    except Exception:
        return default


def _remote_agent_api_token(member_id: str | None) -> str | None:
    """Prefer the gateway-issued member token for remote agent calls.

    Falls back to the deployment-wide service token when the member has no
    stored token (legacy OAuth mode, sessions created before gateway login,
    or an expired 7-day token), so existing deployments keep working.
    """
    if member_id:
        try:
            from api.members import _store, load_member_team_token

            token = load_member_team_token(_store(), member_id)
            if token:
                return token
            # Gateway mode can require a member-bound token: falling back to the
            # deployment-wide token would grant deployment-level access to a
            # member session that never completed SSO (J3).
            from api.members import _oauth_gateway_settings

            if _oauth_gateway_settings(get_config()).get("require_member_token"):
                logger.warning(
                    "gateway mode requires a member token; member %s has none",
                    member_id,
                )
                return None
        except Exception:
            logger.debug("member team token lookup failed", exc_info=True)
    from api.config import remote_agent_token

    return remote_agent_token()


_CANCEL_MARKER_PATTERNS = ('task cancelled', 'task canceled', 'response interrupted')


_WEBUI_PROGRESS_PROMPT = """
WebUI progress guidance:
- Match the normal Intellect messaging style; do not add extra status updates solely because this is a browser session.
- For long multi-step work that uses tools, you may provide brief user-visible progress updates before continuing with tool calls.
- Each update should say what you are about to check, what you just confirmed, or why the next tool call is needed.
- Keep updates concise, factual, and in the user's language. One or two short sentences are enough.
- Do not reveal hidden reasoning, chain-of-thought, private scratchpads, secrets, raw logs, or long tool output.
- For direct answers or very short tasks, skip progress updates and answer normally.
""".strip()


def _webui_surface_context_prompt(surface_context: Optional[dict]) -> str:
    """Return safe WebUI session metadata for the agent's ephemeral context.

    Messaging gateways inject platform/channel context before each run. Browser
    sessions do not have a chat platform wrapper, so provide an explicit, small
    surface description here instead of relying on the model to infer where it
    is running from the transcript alone.
    """
    if not isinstance(surface_context, dict):
        return ""

    lines = [
        "WebUI session context:",
        "- This browser session is not the same live transcript as Telegram, Discord, Slack, or other messaging surfaces.",
        "- Use durable memory, saved sessions, and available tools for cross-surface recall instead of assuming those transcripts are in this browser chat.",
    ]
    fields = (
        ("source", "Source"),
        ("session_id", "Session ID"),
        ("profile", "Profile"),
        ("workspace", "Workspace"),
    )
    for key, label in fields:
        raw = surface_context.get(key)
        value = str(raw).strip() if raw is not None else ""
        if value:
            lines.append(f"- {label}: {value}")
    return "\n".join(lines)


def _webui_ephemeral_system_prompt(
    personality_prompt: Optional[str],
    surface_context: Optional[dict] = None,
) -> str:
    """Build WebUI-only runtime instructions that are not persisted to history."""
    parts = []
    if personality_prompt:
        parts.append(str(personality_prompt).strip())
    surface_prompt = _webui_surface_context_prompt(surface_context)
    if surface_prompt:
        parts.append(surface_prompt)
    parts.append(_WEBUI_PROGRESS_PROMPT)
    return "\n\n".join(part for part in parts if part)


_SECRET_SHAPED_RE = re.compile(
    r"(?i)(api[_-]?key|token|password|secret)\s*[:=]\s*[^\s]+|"
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b|"
    r"[A-Za-z0-9_-]{24,}\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"
)

def _redact_prefill_status_text(text: str) -> str:
    """Return a short, non-secret diagnostic string for prefill status."""
    clean = _SECRET_SHAPED_RE.sub("[REDACTED]", str(text or ""))
    return " ".join(clean.split())[:240]


def _valid_prefill_messages(value) -> list[dict]:
    """Normalize a prefill payload to role/content messages."""
    if not isinstance(value, list):
        return []
    messages: list[dict] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in {"system", "user", "assistant"} or not isinstance(content, str) or not content.strip():
            continue
        messages.append({"role": role, "content": content})
    return messages


def _resolve_prefill_path(raw: str) -> Path:
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        try:
            from api.config import _get_config_path
            path = _get_config_path().parent / path
        except Exception:
            path = Path.cwd() / path
    return path


_PREFILL_SCRIPT_OUTPUT_LIMIT = 262_144


def _prefill_not_configured() -> dict:
    return {"status": "not_configured", "source": "none", "label": "", "messages": [], "message_count": 0}


def _load_prefill_messages_file(file_raw: str, *, source: str = "file", status: str = "loaded") -> dict:
    path = _resolve_prefill_path(file_raw)
    label = path.name or "prefill file"
    if not path.exists():
        return {"status": "error", "source": source, "label": label, "messages": [], "message_count": 0, "error": "prefill file not found"}
    try:
        messages = _valid_prefill_messages(json.loads(path.read_text(encoding="utf-8")))
        return {"status": status, "source": source, "label": label, "messages": messages, "message_count": len(messages)}
    except Exception as exc:
        return {"status": "error", "source": source, "label": label, "messages": [], "message_count": 0, "error": _redact_prefill_status_text(str(exc))}


def _prefill_script_timeout(config_data: dict) -> float:
    raw = os.getenv("INTELLECT_WEBUI_PREFILL_MESSAGES_SCRIPT_TIMEOUT", "") or str(config_data.get("webui_prefill_messages_script_timeout") or "")
    try:
        return max(0.1, min(float(raw or 5), 30.0))
    except Exception:
        return 5.0


def _prefill_script_command(raw) -> list[str]:
    if isinstance(raw, (list, tuple)):
        return [str(part) for part in raw if str(part)]
    parts = shlex.split(str(raw or ""))
    if not parts:
        return []
    # A single script path mirrors prefill_messages_file path resolution.  More
    # complex commands keep their argv untouched so admins can pass arguments.
    if len(parts) == 1:
        parts[0] = str(_resolve_prefill_path(parts[0]))
    return parts


def _messages_from_prefill_script_output(text: str) -> list[dict]:
    stripped = str(text or "").strip()
    if not stripped:
        return []
    try:
        payload = json.loads(stripped)
    except Exception:
        payload = None
    if isinstance(payload, dict):
        payload = payload.get("messages")
    messages = _valid_prefill_messages(payload)
    if messages:
        return messages
    return [{"role": "system", "content": stripped}]


def _load_prefill_messages_script(config_data: dict) -> dict:
    script_raw = os.getenv("INTELLECT_WEBUI_PREFILL_MESSAGES_SCRIPT", "") or config_data.get("webui_prefill_messages_script")
    if not script_raw:
        return _prefill_not_configured()
    command = _prefill_script_command(script_raw)
    label = Path(command[0]).name if command else "prefill script"
    if not command:
        return {"status": "error", "source": "script", "label": label, "messages": [], "message_count": 0, "error": "prefill script is empty"}
    try:
        proc = subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=_prefill_script_timeout(config_data),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"status": "error", "source": "script", "label": label, "messages": [], "message_count": 0, "error": "prefill script timed out"}
    except Exception as exc:
        return {"status": "error", "source": "script", "label": label, "messages": [], "message_count": 0, "error": _redact_prefill_status_text(str(exc))}
    if proc.returncode != 0:
        err = _redact_prefill_status_text(proc.stderr or proc.stdout or f"prefill script exited {proc.returncode}")
        return {"status": "error", "source": "script", "label": label, "messages": [], "message_count": 0, "error": err}
    if len(proc.stdout.encode("utf-8")) > _PREFILL_SCRIPT_OUTPUT_LIMIT:
        return {
            "status": "error",
            "source": "script",
            "label": label,
            "messages": [],
            "message_count": 0,
            "error": f"prefill script output exceeded {_PREFILL_SCRIPT_OUTPUT_LIMIT} bytes",
        }
    messages = _messages_from_prefill_script_output(proc.stdout)
    return {"status": "loaded", "source": "script", "label": label, "messages": messages, "message_count": len(messages)}


def _load_webui_prefill_context(
    config_data: Optional[dict] = None,
) -> dict:
    """Load configured WebUI session prefill messages.

    Supports the same bounded JSON-file shape used by Intellect Agent.  WebUI also
    supports its own explicitly opt-in script hook so admins can bridge Joplin,
    Obsidian, Notion, llm-wiki, or another local notes source into ephemeral
    turn context without baking any one note provider into the WebUI.
    """
    cfg = config_data if isinstance(config_data, dict) else get_config()
    script_context = _load_prefill_messages_script(cfg)
    if script_context.get("status") != "not_configured":
        return script_context
    file_raw = os.getenv("INTELLECT_PREFILL_MESSAGES_FILE", "") or str(cfg.get("prefill_messages_file") or "")
    if file_raw:
        return _load_prefill_messages_file(file_raw)
    return _prefill_not_configured()


def _public_prefill_context_status(prefill_context: dict) -> dict:
    """Strip message bodies before sending context status to the browser."""
    return {
        "status": prefill_context.get("status", "not_configured"),
        "source": prefill_context.get("source", "none"),
        "label": prefill_context.get("label", ""),
        "message_count": int(prefill_context.get("message_count") or 0),
        **({"error": prefill_context.get("error", "")} if prefill_context.get("error") else {}),
    }


def _has_new_assistant_reply(all_messages: list, prev_count: int) -> bool:
    """Return True if *new* messages (beyond ``prev_count``) contain an
    assistant message with non-empty content.

    ``all_messages`` is ``result.get('messages')`` which includes the full
    conversation history.  ``prev_count`` is ``len(_previous_context_messages)``
    — the number of messages present before the current turn started.  Only
    messages at index >= prev_count are inspected so that historical assistant
    replies don't mask a silent failure on the current turn.

    If ``len(all_messages) < prev_count`` (an edge-case shrink), there is no
    reliable new-message slice to inspect. Treat that as "no new assistant
    reply" so stale historical assistant replies cannot mask a silent failure.
    When ``len == prev_count``, there are no new messages and we return False.
    """
    if len(all_messages) > prev_count:
        # Normal case: new messages appended beyond the pre-turn history.
        candidates = all_messages[prev_count:]
    elif len(all_messages) < prev_count:
        return False
    else:
        # Same length. In production this means no new messages were appended.
        # However, some test fixtures replace the entire message list rather
        # than appending, so check whether the tail changed.
        return False
    return any(
        m.get('role') == 'assistant' and str(m.get('content') or '').strip()
        for m in candidates
    )


def _preferred_agent_display_name() -> str:
    """Return the configured assistant display name for user-facing copy."""
    try:
        name = str((load_settings() or {}).get('bot_name') or '').strip()
    except Exception:
        logger.debug("Failed to load bot_name for cancellation copy", exc_info=True)
        name = ''
    return name or 'Intellect'


def _preferred_agent_display_name_for_session(session) -> str:
    """Return the agent display name, preferring session-level overrides."""
    try:
        name = str(getattr(session, 'agent_name', '') or '').strip()
    except Exception:
        name = ''
    return name or _preferred_agent_display_name()


def _cancelled_turn_hint(agent_name: str | None = None) -> str:
    name = str(agent_name or _preferred_agent_display_name()).strip() or 'Intellect'
    return f'The run was cancelled by the user before {name} finished. No provider failure occurred.'


def _classify_provider_error(err_str: str, exc=None, *, silent_failure: bool = False) -> dict:
    """Classify provider/agent failure text for WebUI apperror UX.

    Keep this string-based until intellect-team exposes stable structured
    provider error classes for Codex OAuth plan limits.
    """
    err_str = str(err_str or '')
    _err_lower = err_str.lower()
    _exc_name = type(exc).__name__ if exc is not None else ''
    _is_cancelled = (
        'cancelled by user' in _err_lower
        or 'canceled by user' in _err_lower
        or 'user cancelled' in _err_lower
        or 'user canceled' in _err_lower
        or 'task cancelled' in _err_lower
        or 'task canceled' in _err_lower
        or 'cancellederror' in _err_lower
        or (exc is not None and _exc_name in ('CancelledError', 'CanceledError'))
    )
    _is_interrupted = (
        not _is_cancelled
        and (
            'interrupted by user' in _err_lower
            or 'response interrupted' in _err_lower
            or 'operation interrupted' in _err_lower
            or 'operation was interrupted' in _err_lower
            or 'operation aborted' in _err_lower
            or 'request was aborted' in _err_lower
            or 'aborterror' in _err_lower
            or (exc is not None and type(exc).__name__ in ('KeyboardInterrupt', 'AbortError'))
        )
    )
    if _is_cancelled:
        return {
            'label': 'Task cancelled',
            'type': 'cancelled',
            'hint': _cancelled_turn_hint(),
        }
    if _is_interrupted:
        return {
            'label': 'Response interrupted',
            'type': 'interrupted',
            'hint': 'The run stopped before a provider response completed. If you did not cancel it, try again.',
        }
    _is_quota = _is_quota_error_text(err_str)
    _is_auth = (
        not _is_quota and (
            '401' in err_str
            or (exc is not None and 'AuthenticationError' in _exc_name)
            or 'authentication' in _err_lower
            or 'unauthorized' in _err_lower
            or 'invalid api key' in _err_lower
            or 'invalid_api_key' in _err_lower
            or 'no cookie auth credentials' in _err_lower
        )
    )
    _is_not_found = (
        # model_not_found hints mention Settings / `intellect model` below.
        '404' in err_str
        or 'not found' in _err_lower
        or 'does not exist' in _err_lower
        or 'model not found' in _err_lower
        or 'model_not_found' in _err_lower  # hint below points to Settings / `intellect model`
        or 'invalid model' in _err_lower
        or 'does not match any known model' in _err_lower
        or 'unknown model' in _err_lower
    )
    _is_rate_limit = (not _is_quota) and (
        'rate limit' in _err_lower or '429' in err_str or (exc is not None and 'RateLimitError' in _exc_name)
    )
    if _is_quota:
        return {
            'label': 'Out of credits',
            'type': 'quota_exhausted',
            'hint': 'Your provider account is out of credits or usage. Top up, wait for the plan window to reset, or switch providers via `intellect model`.',
        }
    if _is_rate_limit:
        return {
            'label': 'Rate limit reached',
            'type': 'rate_limit',
            'hint': 'Rate limit reached. The fallback model (if configured) was also exhausted. Try again in a moment.',
        }
    if _is_auth:
        return {
            'label': 'Authentication failed',
            'type': 'auth_mismatch',
            'hint': 'The selected model may not be supported by your configured provider or your API key is invalid. Run `intellect model` in your terminal to update credentials, then restart the WebUI.',
        }
    if _is_not_found:
        return {
            'label': 'Model not found',
            'type': 'model_not_found',
            'hint': 'The selected model was not found by the provider. Check the model ID in Settings or run `intellect model` to verify it exists for your provider.',
        }
    if silent_failure:
        return {
            'label': 'No response from provider',
            # Preserve the existing no_response event type (#373) while making
            # the catch-all silent-failure message more specific for #1765.
            'type': 'no_response',
            'hint': 'The provider returned no content and no error. This often means a usage/rate limit was hit silently. Check provider status, switch providers via `intellect model`, or try again in a moment.',
        }
    return {'label': 'Error', 'type': 'error', 'hint': ''}


def _provider_error_payload(message: str, err_type: str, hint: str = '') -> dict:
    """Build a bounded, redacted apperror payload with provider details."""
    _message = str(message or '')
    _safe_message = _redact_text(_message).strip() if _message else ''
    payload: dict = {'message': _safe_message or _message, 'type': err_type}
    if hint:
        payload['hint'] = hint
    if _safe_message:
        _details = _safe_message
        if len(_details) > 1200:
            _details = _details[:1197].rstrip() + '…'
        if _details:
            payload['details'] = _details
    return payload


def _session_has_cancel_marker(session) -> bool:
    """Return True if a visible cancel/interrupted marker is already persisted."""
    for msg in reversed(getattr(session, 'messages', None) or []):
        if not isinstance(msg, dict):
            continue
        if msg.get('role') == 'user':
            return False
        if msg.get('role') != 'assistant':
            continue
        content = msg.get('content')
        text = ''
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict):
                    parts.append(str(part.get('text') or part.get('content') or ''))
            text = '\n'.join(parts)
        normalized = text.strip().lower()
        if any(pattern in normalized for pattern in _CANCEL_MARKER_PATTERNS):
            return True
    return False


def _cancelled_turn_content(message: str = 'Task cancelled.', agent_name: str | None = None) -> str:
    """Return cancelled-turn copy matching the verbose provider-error layout."""
    _message = str(message or 'Task cancelled.').strip()
    if not _message.endswith('.'):
        _message += '.'
    return (
        f"**Task cancelled:** {_message}\n\n"
        f"*{_cancelled_turn_hint(agent_name)}*"
    )


def _persist_cancelled_turn(session, *, message: str = 'Task cancelled.') -> None:
    """Persist a user-cancelled terminal state without provider-error wording.

    cancel_stream() usually writes this marker first, but the streaming thread can
    later unwind through the silent-failure or exception path. Those paths must
    not append a misleading provider no-response error after an explicit cancel.
    """
    _materialize_pending_user_turn_before_error(session)
    session.active_stream_id = None
    session.pending_user_message = None
    session.pending_attachments = []
    session.pending_started_at = None
    if not _session_has_cancel_marker(session):
        agent_name = _preferred_agent_display_name_for_session(session)
        session.messages.append({
            'role': 'assistant',
            'content': _cancelled_turn_content(message, agent_name),
            '_error': True,
            'provider_details': str(message or 'Task cancelled.').strip(),
            'provider_details_label': 'Cancellation details',
            'timestamp': int(time.time()),
        })


def _cleanup_ephemeral_cancelled_turn(session) -> None:
    """Remove transient /btw session state after a cancel without saving it."""
    session.active_stream_id = None
    session.pending_user_message = None
    session.pending_attachments = []
    session.pending_started_at = None
    try:
        import pathlib
        pathlib.Path(session.path).unlink(missing_ok=True)
    except Exception:
        logger.debug("Failed to clean up ephemeral cancelled session", exc_info=True)


def _finalize_cancelled_turn(session, *, ephemeral: bool = False, message: str = 'Task cancelled.') -> None:
    """Finalize a cancelled turn for persistent or ephemeral sessions."""
    if ephemeral:
        _cleanup_ephemeral_cancelled_turn(session)
        return
    _persist_cancelled_turn(session, message=message)
    try:
        session.save()
    except Exception:
        logger.debug("Failed to persist cancelled turn", exc_info=True)


def _clean_gateway_routing_scalar(value):
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        text = str(value).strip()
        if not text:
            return None
        return value if isinstance(value, (int, float, bool)) else text[:240]
    return None


def _find_gateway_metadata_payload(payload):
    if not isinstance(payload, dict):
        return None
    if any(k in payload for k in _GATEWAY_ROUTING_TOP_LEVEL_KEYS) or isinstance(payload.get('routing'), list):
        return payload
    for key in _GATEWAY_ROUTING_CONTAINER_KEYS:
        nested = payload.get(key)
        found = _find_gateway_metadata_payload(nested)
        if found:
            return found
    return None


def _normalize_gateway_routing_metadata(payload, requested_model=None, requested_provider=None):
    """Return safe LLM Gateway routing metadata, or None when absent.

    LLM Gateway response metadata can contain provider/model routing details,
    but WebUI must only persist display-safe scalars and a bounded routing list.
    Secrets or provider-specific request objects are deliberately ignored.
    """
    src = _find_gateway_metadata_payload(payload)
    if not src:
        return None

    normalized = {}
    for key in _GATEWAY_ROUTING_TOP_LEVEL_KEYS:
        value = _clean_gateway_routing_scalar(src.get(key))
        if value is not None:
            normalized[key] = value

    if 'requested_model' not in normalized:
        fallback_model = _clean_gateway_routing_scalar(requested_model)
        if fallback_model is not None:
            normalized['requested_model'] = fallback_model
    if 'requested_provider' not in normalized:
        fallback_provider = _clean_gateway_routing_scalar(requested_provider)
        if fallback_provider is not None:
            normalized['requested_provider'] = fallback_provider

    routing = []
    raw_routing = src.get('routing')
    if isinstance(raw_routing, list):
        for attempt in raw_routing[:12]:
            if not isinstance(attempt, dict):
                continue
            clean_attempt = {}
            for key in _GATEWAY_ROUTING_ATTEMPT_KEYS:
                value = _clean_gateway_routing_scalar(attempt.get(key))
                if value is not None:
                    clean_attempt[key] = value
            if clean_attempt:
                routing.append(clean_attempt)
    if routing:
        normalized['routing'] = routing

    used_provider = str(normalized.get('used_provider') or '').strip().lower()
    requested_provider_norm = str(normalized.get('requested_provider') or '').strip().lower()
    used_model = str(normalized.get('used_model') or '').strip().lower()
    requested_model_norm = str(normalized.get('requested_model') or '').strip().lower()
    provider_changed = bool(used_provider and requested_provider_norm and used_provider != requested_provider_norm)
    model_changed = bool(used_model and requested_model_norm and used_model != requested_model_norm)
    attempted_providers = [
        str(a.get('provider') or '').strip().lower()
        for a in routing
        if a.get('provider')
    ]
    distinct_attempted_providers = {p for p in attempted_providers if p}
    failed_before_selection = any(
        str(a.get('status') or '').strip().lower() in {'failed', 'error', 'timeout', 'rejected'}
        for a in routing
    )
    has_failover = bool(provider_changed or len(distinct_attempted_providers) > 1 or failed_before_selection)

    if not (
        normalized.get('used_provider') or normalized.get('used_model') or routing or provider_changed or model_changed
    ):
        return None
    normalized['provider_changed'] = provider_changed
    normalized['model_changed'] = model_changed
    normalized['has_failover'] = has_failover
    return normalized


def _extract_gateway_routing_metadata(agent, result, requested_model=None, requested_provider=None):
    candidates = []
    if isinstance(result, dict):
        candidates.extend([
            result.get('llm_gateway'),
            result.get('gateway'),
            result.get('metadata'),
            result.get('response_metadata'),
            result.get('routing_metadata'),
            result.get('usage'),
            result,
        ])
    for attr in (
        'llm_gateway_metadata',
        'gateway_metadata',
        'last_response_metadata',
        'response_metadata',
        'routing_metadata',
        'last_usage',
    ):
        if agent is not None:
            candidates.append(getattr(agent, attr, None))
    for candidate in candidates:
        normalized = _normalize_gateway_routing_metadata(
            candidate,
            requested_model=requested_model,
            requested_provider=requested_provider,
        )
        if normalized:
            return normalized
    return None


def _build_agent_thread_env(profile_runtime_env: dict | None, workspace: str, session_id: str, profile_home: str) -> dict:
    """Build thread-local agent env with per-run values overriding profile defaults.

    Profile runtime env may include TERMINAL_CWD from config.yaml. Passing it as
    **kwargs alongside an explicit TERMINAL_CWD raises TypeError before the
    agent starts, so merge into one dict first and let the active workspace win.
    """
    env = dict(profile_runtime_env or {})
    env.update({
        'TERMINAL_CWD': str(workspace),
        'INTELLECT_EXEC_ASK': '1',
        'INTELLECT_SESSION_KEY': session_id,
        'INTELLECT_SESSION_ID': session_id,
        'INTELLECT_SESSION_PLATFORM': 'webui',
        'INTELLECT_HOME': profile_home,
    })
    return env


def _format_process_notification(evt: dict) -> str:
    """Format a completed background process notification for agent input."""
    if not isinstance(evt, dict):
        return ''
    if evt.get('type') != 'completion':
        return ''
    _sid = evt.get('session_id', '')
    _cmd = evt.get('command', '')
    _exit = evt.get('exit_code', '')
    _out = evt.get('output') or ''
    if len(_out) > 4000:
        _out = _out[:4000] + '\n... (truncated)'
    return (
        f"[IMPORTANT: Background process {_sid} completed (exit code {_exit}).\n"
        f"Command: {_cmd}\n"
        f"Output:\n{_out}]"
    )


def _mark_process_completion_consumed(process_registry, process_id: str) -> None:
    """Best-effort bridge to the agent registry's private completion marker."""
    try:
        with process_registry._lock:
            process_registry._completion_consumed.add(process_id)
    except Exception:
        logger.debug("Failed to mark process completion consumed", exc_info=True)


def _drain_webui_process_notifications(session_id: str) -> list[str]:
    """Return completion notifications that belong to this WebUI session.

    The agent registry completion queue is process-wide and events do not carry
    the WebUI session key directly. Look up the live process session before
    delivery so completions from other tabs remain queued for their owners.
    """
    if not session_id:
        return []
    try:
        from tools.process_registry import process_registry
    except Exception:
        return []

    notifications: list[str] = []
    skipped_events: list[dict] = []
    completion_queue = getattr(process_registry, 'completion_queue', None)
    if completion_queue is None:
        return []

    while True:
        try:
            evt = completion_queue.get_nowait()
        except queue.Empty:
            break
        except Exception:
            logger.debug("Failed to drain process completion queue", exc_info=True)
            break

        evt_sid = str(evt.get('session_id') or '') if isinstance(evt, dict) else ''
        if not evt_sid:
            skipped_events.append(evt)
            continue
        try:
            if process_registry.is_completion_consumed(evt_sid):
                continue
            proc = process_registry.get(evt_sid)
        except Exception:
            proc = None
        if getattr(proc, 'session_key', None) != session_id:
            skipped_events.append(evt)
            continue

        notification = _format_process_notification(evt)
        if notification:
            notifications.append(notification)
            _mark_process_completion_consumed(process_registry, evt_sid)

    for evt in skipped_events:
        try:
            completion_queue.put(evt)
        except Exception:
            logger.debug("Failed to requeue process completion event", exc_info=True)
            break
    return notifications


def _attachment_name(att) -> str:
    if isinstance(att, dict):
        return str(att.get('name') or att.get('filename') or att.get('path') or '').strip()
    return str(att or '').strip()


_IMAGE_MAGIC: dict[bytes | None, frozenset[str]] = {
    b'\x89PNG\r\n\x1a\n': frozenset({'image/png'}),
    b'\xff\xd8\xff': frozenset({'image/jpeg'}),
    b'GIF87a': frozenset({'image/gif'}),
    b'GIF89a': frozenset({'image/gif'}),
    b'RIFF': frozenset({'image/webp'}),
    b'BM': frozenset({'image/bmp'}),
    None: frozenset({'image/svg+xml'}),
}


def _is_valid_image(path: Path, mime: str) -> bool:
    """Check that the file's first bytes match the expected image MIME type.

    Uses simple magic-number detection (no external dependency). SVG is
    allowed through because it is text-based and has no binary signature.
    """
    if not mime.startswith('image/'):
        return False
    mime_base = mime.split(';', 1)[0]
    if mime_base == 'image/svg+xml':
        return True
    try:
        with path.open('rb') as fh:
            head = fh.read(16)
    except OSError:
        return False
    for magic, mimes in _IMAGE_MAGIC.items():
        if magic is not None and head.startswith(magic) and mime_base in mimes:
            return True
    return False


def _resolve_image_input_mode(cfg: dict) -> str:
    """Return ``"native"`` or ``"text"`` based on config, mirroring
    ``agent/image_routing.py:decide_image_input_mode``.

    The agent has this logic, but the WebUI's ``_build_native_multimodal_message``
    was unconditionally embedding images as native ``image_url`` parts, completely
    bypassing ``image_input_mode``.  This caused silent failures when the main model
    does not support images and the fallback model is also text-only (#21160-related).
    """
    agent_cfg = cfg.get("agent") or {}
    mode = str(agent_cfg.get("image_input_mode", "auto") or "auto").strip().lower()
    if mode not in ("auto", "native", "text"):
        mode = "auto"

    if mode == "native":
        return "native"
    if mode == "text":
        return "text"

    # auto: if auxiliary.vision is explicitly configured → text mode
    # (user opted into a dedicated vision backend)
    aux = cfg.get("auxiliary") or {}
    vision = aux.get("vision") or {}
    provider = str(vision.get("provider") or "").strip().lower()
    model_name = str(vision.get("model") or "").strip()
    base_url = str(vision.get("base_url") or "").strip()
    if provider not in ("", "auto") or model_name or base_url:
        return "text"

    # No explicit vision config, no model-capability lookup available in WebUI.
    # Default to native — the agent's ``_strip_images_from_messages`` guard will
    # strip images on rejection and retry as text.
    return "native"


def _build_native_multimodal_message(workspace_ctx: str, msg_text: str, attachments, workspace: str, *, cfg: dict = None):
    """Build native multimodal content parts for current-turn image uploads.

    WebUI uploads files into the active workspace. For image files, pass the
    bytes to Intellect as OpenAI-style image_url data URLs so vision-capable main
    models can consume them in the same request. Non-image files intentionally
    stay as text path attachments so the agent can inspect them with file tools.

    When *cfg* is provided, respects ``agent.image_input_mode`` — if the resolved
    mode is ``"text"``, returns a plain string (attachments are not embedded) so
    the agent's text-mode pipeline (``vision_analyze``) handles images.
    """
    if not attachments:
        return workspace_ctx + msg_text

    # ── Check image_input_mode before embedding anything ──
    if cfg is not None and _resolve_image_input_mode(cfg) == "text":
        return workspace_ctx + msg_text

    parts = [{'type': 'text', 'text': workspace_ctx + msg_text}]
    workspace_root = Path(workspace).expanduser().resolve()
    # Stage-361 maintainer fix (Opus SHOULD-FIX): chat uploads from #2319 now
    # land in ~/.intellect/webui/attachments/<sid>/ (outside workspace_root by
    # design). The pre-existing `path.relative_to(workspace_root)` guard would
    # silently reject every image upload for vision-capable models. Allow the
    # configured attachment root in addition to workspace_root so native
    # multimodal embeds still build the base64 image_url part. The
    # _attachment_root() helper applies expanduser+resolve and is also reused
    # by _upload_destination — single source of truth for the inbox root.
    try:
        from api.upload import _attachment_root
        attachment_root = _attachment_root()
        _allowed_roots = (workspace_root, attachment_root)
    except Exception:
        _allowed_roots = (workspace_root,)
    image_count = 0

    for att in attachments or []:
        if not isinstance(att, dict):
            continue
        raw_path = str(att.get('path') or '').strip()
        if not raw_path:
            continue
        try:
            path = Path(raw_path).expanduser().resolve()
            # Uploads should live inside the selected workspace OR the
            # session attachment inbox (#2319). Do not read arbitrary paths
            # from client-provided attachment metadata.
            if not any(path.is_relative_to(r) for r in _allowed_roots):
                continue
            if not path.is_file():
                continue
            size = path.stat().st_size
            if size <= 0 or size > _NATIVE_IMAGE_MAX_BYTES:
                continue
            mime = str(att.get('mime') or '').strip() or (mimetypes.guess_type(path.name)[0] or '')
            if not mime.startswith('image/') or not _is_valid_image(path, mime):
                continue
            data = base64.b64encode(path.read_bytes()).decode('ascii')
        except Exception:
            continue
        parts.append({
            'type': 'image_url',
            'image_url': {'url': f'data:{mime};base64,{data}'},
        })
        image_count += 1

    return parts if image_count else workspace_ctx + msg_text


def _strip_thinking_markup(text: str) -> str:
    """Remove common reasoning/thinking wrappers from model text."""
    if not text:
        return ''
    s = str(text)
    # Treat provider thinking wrappers as metadata only when they lead the
    # response. Literal discussion of these tags later in normal prose should
    # stay visible (#2152).
    s = re.sub(r'^\s*<think>.*?</think>\s*', ' ', s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r'^\s*<\|channel\|?>thought\n?.*?<channel\|>\s*', ' ', s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r'^\s*<\|turn\|>thinking\n.*?<turn\|>\s*', ' ', s, flags=re.IGNORECASE | re.DOTALL)  # Gemma 4
    s = re.sub(r'^\s*(the|ther)\s+user\s+is\s+asking[^\n]*(?:\n|$)', ' ', s, flags=re.IGNORECASE)
    # Strip plain-text thinking preambles from models that don't use <think> tags (e.g. Qwen3).
    # These appear as the very first sentence of the assistant response and are not useful as titles.
    s = re.sub(
        r"^\s*(?:here(?:'s| is) (?:a |my )?(?:thinking|thought) (?:process|trace|through)\b[^\n]*\n?"
        r"|let me (?:think|work|reason|analyze|walk) (?:through|about|this|step)\b[^\n]*\n?"
        r"|i(?:'ll| will) (?:think|work|reason|analyze|break this down)\b[^\n]*\n?"
        r"|(?:okay|alright|sure|of course),?\s+let me\b[^\n]*\n?)",
        ' ', s, flags=re.IGNORECASE
    )
    s = re.sub(r'\s+', ' ', s).strip()
    return s


def _strip_xml_tool_calls(text: str) -> str:
    """Strip XML-style function_calls blocks that DeepSeek and similar models
    emit in their raw response text.  These blocks are processed separately as
    tool calls; leaving them in the assistant content causes them to render
    visibly in the chat bubble.

    Handles both complete blocks (<function_calls>…</function_calls>) and
    partial/orphaned opening tags that may appear at the tail of a stream.
    Also handles variants like <｜DSML｜function_calls> from DeepSeek on Bedrock.
    """
    if not text:
        return text
    s = str(text)
    # Check if contains any function_calls/DSML marker (case-insensitive)
    _lo = s.lower()
    if 'function_calls' not in _lo and 'dsml' not in _lo:
        return text
    
    _dsml_prefix = r'(?:\s*｜\s*DSML\s*[｜|]\s*)?'
    open_tag = rf'<{_dsml_prefix}function_calls'
    close_tag = rf'</{_dsml_prefix}function_calls>'
    # Strip complete blocks for both <function_calls> and <｜DSML｜function_calls>.
    s = re.sub(
        rf'{open_tag}>.*?{close_tag}',
        '',
        s,
        flags=re.IGNORECASE | re.DOTALL
    )
    # Strip orphaned/truncated opening tags, including missing ">" at stream tail.
    s = re.sub(
        rf'{open_tag}(?:>|$).*$',
        '',
        s,
        flags=re.IGNORECASE | re.DOTALL
    )
    # Remove malformed DSML fragments like "<｜DSML |" that can leak in tokens.
    s = re.sub(r'<\s*｜\s*DSML\s*[｜|]\s*', '', s, flags=re.IGNORECASE)
    return s.strip()


def _sanitize_generated_title(text: str) -> str:
    """Sanitize LLM-generated title text before persisting to session."""
    s = _strip_thinking_markup(text or '')
    s = re.sub(
        r'^\s*(?:[*_`~]+\s*)?(?:session\s+title|title)\s*:\s*(?:[*_`~]+\s*)?',
        '',
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r'^\s*title\s*:\s*', '', s, flags=re.IGNORECASE)
    s = s.strip(" \t\r\n\"'`*_~")
    s = re.sub(r'\s+', ' ', s).strip()
    # Guard against chain-of-thought leakage and meta-reasoning patterns.
    if _looks_invalid_generated_title(s):
        return ''
    return s[:80]


def _looks_invalid_generated_title(text: str) -> bool:
    s = str(text or '')
    if not s.strip():
        return True
    return bool(
        re.search(r'<think>|<\|channel\|>thought|<\|turn\|>thinking', s, flags=re.IGNORECASE)
        or re.search(r'^\s*(the|ther)\s+user\s+', s, flags=re.IGNORECASE)
        or re.search(r'^\s*user\s+\w+\s+', s, flags=re.IGNORECASE)
        or re.search(r'\b(they|user)\s+want(s)?\s+me\s+to\b', s, flags=re.IGNORECASE)
        or re.search(r'^\s*(i|we)\s+(should|need to|will|can)\b', s, flags=re.IGNORECASE)
        or re.search(r'^\s*let me\b', s, flags=re.IGNORECASE)
        or re.search(r"^\s*here(?:'s| is) (?:a |my )?(?:thinking|thought)", s, flags=re.IGNORECASE)
        or re.search(r'^\s*(ok|okay|done|all set|complete|completed|finished)\b[\s.!?]*$', s, flags=re.IGNORECASE)
    )


def _message_text(value) -> str:
    """Extract plain text from mixed message content payloads."""
    if isinstance(value, list):
        parts = []
        for p in value:
            if not isinstance(p, dict):
                continue
            ptype = str(p.get('type') or '').lower()
            if ptype in ('', 'text', 'input_text', 'output_text'):
                parts.append(str(p.get('text') or p.get('content') or ''))
        return _strip_thinking_markup('\n'.join(parts).strip())
    return _strip_thinking_markup(str(value or '').strip())


_WORKSPACE_PREFIX_RE = re.compile(r'^\s*\[Workspace::v1:\s*(?:\\.|[^\]\\])+\]\s*')
_LEGACY_WORKSPACE_PREFIX_RE = re.compile(r'^\s*\[Workspace:[^\]]+\]\s*')
_WORKSPACE_PREFIX_ANY_RE = re.compile(r'\[Workspace::v1:\s*(?:\\.|[^\]\\])+\]\s*')
_LEGACY_WORKSPACE_PREFIX_ANY_RE = re.compile(r'\[Workspace:[^\]]+\]\s*')


def _escape_workspace_prefix_path(path: str) -> str:
    return str(path or '').replace('\\', '\\\\').replace(']', '\\]')


def _workspace_context_prefix(path: str) -> str:
    return f"[Workspace::v1: {_escape_workspace_prefix_path(path)}]\n"


def _strip_workspace_prefix(text: str, *, include_legacy: bool = False) -> str:
    """Remove WebUI-injected workspace tags without eating user-typed text."""
    value = str(text or '')
    stripped = _WORKSPACE_PREFIX_RE.sub('', value, count=1)
    if include_legacy and stripped == value:
        stripped = _LEGACY_WORKSPACE_PREFIX_RE.sub('', value, count=1)
    return stripped.strip()


def _looks_like_current_user_turn(msg, msg_text) -> bool:
    """Match the current human turn even if an internal workspace tag leaked mid-text.

    Normal model-facing messages start with the workspace sentinel. A failed
    retry/merge path can also return an optimistic draft followed by the
    sentinel and the real prompt. Only treat that shape as the current turn
    when the text after the sentinel exactly matches the submitted prompt.
    """
    if not isinstance(msg, dict) or msg.get('role') != 'user':
        return False
    needle = " ".join(str(msg_text or '').split())
    if not needle:
        return False
    text = _message_text(msg.get('content', ''))
    candidates = [_strip_workspace_prefix(text, include_legacy=True)]
    for pattern in (_WORKSPACE_PREFIX_ANY_RE, _LEGACY_WORKSPACE_PREFIX_ANY_RE):
        for match in pattern.finditer(text):
            candidates.append(text[match.end():])
    return any(" ".join(str(candidate or '').split()) == needle for candidate in candidates)


def _first_exchange_snippets(messages):
    """Return (first_user_text, first_assistant_text) snippets for title generation.

    Prefer the first substantive assistant answer in the opening exchange,
    skipping empty placeholders and assistant tool-call preambles.
    """
    user_text = ''
    asst_text = ''
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        role = m.get('role')
        if role == 'user':
            candidate = _message_text(m.get('content'))
            if not user_text and candidate:
                user_text = candidate
                continue
            if user_text and candidate:
                break
        elif role == 'assistant' and user_text:
            candidate = _message_text(m.get('content'))
            # Skip tool-call preambles *only* when content is empty or looks
            # like meta-reasoning ("Let me check my memory first.", "The user
            # is asking...", etc.). Assistant rows that carry tool_calls but
            # also contain a substantive answer text are kept — those are
            # agentic first-turn plans that are legitimate title candidates.
            if m.get('tool_calls') and (not candidate or _looks_invalid_generated_title(candidate)):
                continue
            if candidate:
                asst_text = candidate
        if user_text and asst_text:
            break
    return user_text[:500], asst_text[:500]


def _latest_exchange_snippets(messages):
    """Return (last_user_text, last_assistant_text) snippets for title refresh.

    Walks the message list backwards to find the last user+assistant pair,
    skipping empty or tool-call-only assistant messages.
    """
    user_text = ''
    asst_text = ''
    for m in reversed(messages or []):
        if not isinstance(m, dict):
            continue
        role = m.get('role')
        if role == 'assistant' and not asst_text:
            candidate = _message_text(m.get('content'))
            # Skip tool-call-only preambles
            if m.get('tool_calls') and (not candidate or _looks_invalid_generated_title(candidate)):
                continue
            if candidate:
                asst_text = candidate
        elif role == 'user' and not user_text:
            candidate = _message_text(m.get('content'))
            if candidate:
                user_text = candidate
        if user_text and asst_text:
            break
    return user_text[:500], asst_text[:500]


def _count_exchanges(messages):
    """Count the number of user messages (rough exchange count)."""
    count = 0
    for m in messages or []:
        if isinstance(m, dict) and m.get('role') == 'user':
            content = m.get('content', '')
            if isinstance(content, list):
                content = ' '.join(p.get('text', '') for p in content if isinstance(p, dict) and p.get('type') == 'text')
            if str(content).strip():
                count += 1
    return count


def _get_title_refresh_interval() -> int:
    """Read the auto_title_refresh_every setting (0 = disabled)."""
    try:
        from api.config import load_settings
        settings = load_settings()
        val = settings.get('auto_title_refresh_every', '0')
        return int(val) if str(val).strip().isdigit() and int(val) > 0 else 0
    except Exception:
        return 0


def _is_provisional_title(current_title: str, messages) -> bool:
    """Heuristic: title equals first-message substring placeholder."""
    derived = title_from(messages, '') or ''
    if not derived:
        return False
    current = re.sub(r'\s+', ' ', str(current_title or '')).strip()
    candidate = re.sub(r'\s+', ' ', str(derived[:64] or '')).strip()
    if not current or not candidate:
        return False
    return current == candidate


def _title_prompts(user_text: str, assistant_text: str) -> tuple[str, list[str]]:
    qa = f"User question:\n{user_text[:500]}\n\nAssistant answer:\n{assistant_text[:500]}"
    prompts = [
        (
            "Generate a short session title from this conversation start.\n"
            "Use BOTH the user's question and the assistant's visible answer.\n"
            "Return only the title text, 3-8 words, as a topic label.\n"
            "Do not use markdown, bullets, labels, or prefixes like Session Title:.\n"
            "Do not output a full sentence.\n"
            "Do not output acknowledgements or completion phrases like OK, done, or all set.\n"
            "Do not describe internal reasoning.\n"
            "Bad: The user is asking..., OK, all set.\n"
            "Good: Title Generation Test, Clarify Dialog Layout, GitHub Issue Triage"
        ),
        (
            "Rewrite this conversation start as a concise noun-phrase title.\n"
            "Use the actual topic, not the task outcome.\n"
            "Return title text only.\n"
            "Do not use markdown, bullets, labels, or prefixes like Session Title:.\n"
            "Never output acknowledgements, completion status, or meta commentary."
        ),
    ]
    return qa, prompts


def _is_minimax_route(provider: str = '', model: str = '', base_url: str = '') -> bool:
    text = ' '.join([
        str(provider or '').lower(),
        str(model or '').lower(),
        str(base_url or '').lower(),
    ])
    return 'minimax' in text or 'minimaxi.com' in text


def _get_aux_title_config() -> dict:
    """Return title_generation auxiliary config, or an empty dict on errors."""
    try:
        from agent.auxiliary_client import _get_auxiliary_task_config
        tg = _get_auxiliary_task_config('title_generation')
        return tg if isinstance(tg, dict) else {}
    except Exception:
        return {}


def _aux_title_configured() -> bool:
    """Return True when any auxiliary title_generation config field is meaningfully set."""
    tg = _get_aux_title_config()
    provider = tg.get('provider', '') or ''
    model = tg.get('model', '') or ''
    base_url = tg.get('base_url', '') or ''
    return bool(model or base_url or (provider and provider.lower() != 'auto'))

def _aux_title_timeout(default: float = 15.0) -> float:
    """Return the configured timeout (seconds) for auxiliary title generation.

    Only accepts positive numeric values.  Falls back to *default* when the
    value is ``None``, non-numeric, zero, or negative, and emits a debug log
    so mis-configurations are visible in server output.
    """
    try:
        tg = _get_aux_title_config()
        raw = tg.get('timeout')
        if raw is None:
            return default
        try:
            value = float(raw)
        except (ValueError, TypeError):
            logger.debug("aux title timeout: non-numeric value %r, falling back to %s", raw, default)
            return default
        if value > 0:
            return value
        logger.debug("aux title timeout: non-positive value %s, falling back to %s", value, default)
        return default
    except Exception:
        return default

def _title_completion_budget(provider: str = '', model: str = '', base_url: str = '') -> int:
    # Title generation is a small auxiliary task, but reasoning models may
    # spend a surprising amount of the completion budget before emitting final
    # content.  Keep the budget high enough for MiniMax/Kimi-style reasoning
    # responses without making title generation depend on provider-specific
    # one-off branches.
    return 512


def _title_retry_completion_budget(provider: str = '', model: str = '', base_url: str = '') -> int:
    return max(1024, _title_completion_budget(provider, model, base_url) * 2)


def _title_retry_status(status: str) -> bool:
    # Whether to grant a second budget attempt within the same prompt+model
    # combination.  ``llm_length`` indicates the model would have produced
    # content with more headroom, so doubling the budget can help.
    #
    # ``llm_empty_reasoning`` historically also triggered a retry, but for
    # reasoning models (Qwen3-thinking, DeepSeek-R1, Kimi-K2, etc.) that
    # status means the model burned its entire budget on hidden reasoning
    # tokens and emitted nothing visible.  Doubling the budget in that case
    # just doubles the GPU/credit cost without changing the outcome — the
    # next attempt produces the same shape.  We skip the retry for empty-
    # reasoning statuses and let the title path fall through to the local
    # fallback summary.  See issue #2083 for the LM Studio + Qwen3 repro.
    return status in {
        'llm_length',
        'llm_length_aux',
    }


def _title_should_skip_remaining_attempts(status: str) -> bool:
    """Statuses where re-issuing the next prompt against the same model
    produces the same failing shape (model burned its budget on hidden
    reasoning, hit a hard provider gate, etc.).

    Short-circuit the prompt-iteration loop so we don't issue a second
    full-budget LLM call (and twice the GPU/credit burn) only to land in
    the same fallback path. See issue #2083.

    Add a status here only when retrying the next prompt is provably
    wasted work (single-call signal already establishes that the next
    call will return the same shape). Length-truncation WITHOUT
    reasoning is NOT in the set — that's legitimately recoverable by
    a larger budget on a different prompt and stays in
    :func:`_title_retry_status`.
    """
    return status in {
        'llm_empty_reasoning',
        'llm_empty_reasoning_aux',
    }


def _safe_obj_value(obj, key: str):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(key)
    value = getattr(obj, key, None)
    # Missing MagicMock attrs stringify as mock reprs and look truthy.  Treat
    # them as absent so tests model real provider objects accurately.
    if value.__class__.__module__.startswith('unittest.mock'):
        return None
    return value


def _safe_text_value(value) -> str:
    if value is None:
        return ''
    if value.__class__.__module__.startswith('unittest.mock'):
        return ''
    return str(value or '').strip()


def _extract_title_response(resp, *, aux: bool = False) -> tuple[str, str]:
    """Return (content, empty_status) from an OpenAI-compatible response."""
    suffix = '_aux' if aux else ''
    try:
        choices = _safe_obj_value(resp, 'choices') or []
        choice = choices[0] if choices else None
        message = _safe_obj_value(choice, 'message')
        content = _safe_text_value(_safe_obj_value(message, 'content'))
        if content:
            return content, ''
        finish_reason = _safe_text_value(_safe_obj_value(choice, 'finish_reason')).lower()
        reasoning = (
            _safe_text_value(_safe_obj_value(message, 'reasoning'))
            or _safe_text_value(_safe_obj_value(message, 'reasoning_content'))
            or _safe_text_value(_safe_obj_value(message, 'thinking'))
        )
        # When the model emitted reasoning tokens but no visible content, it
        # burned its budget on hidden thinking — retrying with a larger budget
        # almost never recovers a useful title (see issue #2083: Qwen3-thinking
        # via LM Studio loops indefinitely on auto-title generation).  Report
        # this case distinctly so callers can short-circuit instead of double-
        # billing the GPU/credit on a near-certain repeat.
        if reasoning:
            return '', f'llm_empty_reasoning{suffix}'
        if finish_reason == 'length':
            return '', f'llm_length{suffix}'
        return '', f'llm_empty{suffix}'
    except Exception:
        return '', f'llm_empty{suffix}'


def generate_title_raw_via_aux(
    user_text: str,
    assistant_text: str,
    provider: str = '',
    model: str = '',
    base_url: str = '',
) -> tuple[Optional[str], str]:
    """Return (raw_text, status) via auxiliary LLM route."""
    if not user_text or not assistant_text:
        return None, 'missing_exchange'
    qa, prompts = _title_prompts(user_text, assistant_text)
    configured = _get_aux_title_config()
    caller_supplied_route = bool(provider or model or base_url)
    provider = provider or configured.get('provider', '') or ''
    if str(provider).strip().lower() == 'auto':
        provider = ''
    model = model or configured.get('model', '') or ''
    base_url = base_url or configured.get('base_url', '') or ''
    api_key = ''
    if not caller_supplied_route:
        api_key = str(configured.get('api_key', '') or '').strip()
    base_max_tokens = _title_completion_budget(provider, model, base_url)
    reasoning_extra = {"reasoning": {"enabled": False}}
    if _is_minimax_route(provider, model, base_url):
        reasoning_extra["reasoning_split"] = True
    try:
        _timeout = _aux_title_timeout()
        from agent.auxiliary_client import call_llm
        last_status = 'llm_error_aux'
        for idx, prompt in enumerate(prompts):
            messages = [
                {"role": "system", "content": prompt},
                {"role": "user", "content": qa},
            ]
            budgets = [base_max_tokens]
            try:
                for budget_idx, max_tokens in enumerate(budgets):
                    resp = call_llm(
                        task='title_generation',
                        provider=provider or None,
                        model=model or None,
                        base_url=base_url or None,
                        api_key=api_key or None,
                        messages=messages,
                        max_tokens=max_tokens,
                        temperature=0.2,
                        timeout=_timeout,
                        extra_body=reasoning_extra,
                    )
                    raw, empty_status = _extract_title_response(resp, aux=True)
                    if raw:
                        return raw, ('llm_aux' if idx == 0 and budget_idx == 0 else 'llm_aux_retry')
                    last_status = empty_status or 'llm_empty_aux'
                    if budget_idx == 0 and _title_retry_status(last_status):
                        budgets.append(_title_retry_completion_budget(provider, model, base_url))
            except Exception as e:
                last_status = 'llm_error_aux'
                logger.debug("Aux title generation attempt %s failed: %s", idx + 1, e)
            # If the model just burned its budget on hidden reasoning, retrying
            # the next prompt against the same model produces the same shape.
            # Short-circuit to the local fallback path (#2083).
            if _title_should_skip_remaining_attempts(last_status):
                logger.debug(
                    "Aux title generation short-circuiting after %s (reasoning-only response).",
                    last_status,
                )
                break
        return None, last_status
    except Exception as e:
        logger.debug("Aux title generation failed: %s", e)
        return None, 'llm_error_aux'


def generate_title_raw_via_agent(agent, user_text: str, assistant_text: str) -> tuple[Optional[str], str]:
    """Return (raw_text, status) via active-agent route."""
    if not user_text or not assistant_text:
        return None, 'missing_exchange'
    if agent is None:
        return None, 'missing_agent'

    qa, prompts = _title_prompts(user_text, assistant_text)
    base_max_tokens = _title_completion_budget(
        getattr(agent, 'provider', ''),
        getattr(agent, 'model', ''),
        getattr(agent, 'base_url', ''),
    )
    disabled_reasoning = {"enabled": False}
    prev_reasoning = getattr(agent, 'reasoning_config', None)
    try:
        agent.reasoning_config = disabled_reasoning
        for idx, prompt in enumerate(prompts):
            api_messages = [
                {"role": "system", "content": prompt},
                {"role": "user", "content": qa},
            ]
            budgets = [base_max_tokens]
            try:
                last_status = 'llm_empty'
                for budget_idx, max_tokens in enumerate(budgets):
                    raw = ""
                    empty_status = ''
                    if getattr(agent, 'api_mode', '') == 'codex_responses':
                        codex_kwargs = agent._build_api_kwargs(api_messages)
                        codex_kwargs.pop('tools', None)
                        if 'max_output_tokens' in codex_kwargs:
                            codex_kwargs['max_output_tokens'] = max_tokens
                        resp = agent._run_codex_stream(codex_kwargs)
                        assistant_message, _ = agent._normalize_codex_response(resp)
                        raw = (assistant_message.content or '') if assistant_message else ''
                        if not raw:
                            empty_status = 'llm_empty'
                    elif getattr(agent, 'api_mode', '') == 'anthropic_messages':
                        from agent.anthropic_adapter import build_anthropic_kwargs, normalize_anthropic_response
                        ant_kwargs = build_anthropic_kwargs(
                            model=agent.model,
                            messages=api_messages,
                            tools=None,
                            max_tokens=max_tokens,
                            reasoning_config=disabled_reasoning,
                            is_oauth=getattr(agent, '_is_anthropic_oauth', False),
                            preserve_dots=agent._anthropic_preserve_dots(),
                            base_url=getattr(agent, '_anthropic_base_url', None),
                        )
                        resp = agent._anthropic_messages_create(ant_kwargs)
                        assistant_message, _ = normalize_anthropic_response(
                            resp, strip_tool_prefix=getattr(agent, '_is_anthropic_oauth', False)
                        )
                        raw = (assistant_message.content or '') if assistant_message else ''
                        if not raw:
                            empty_status = 'llm_empty'
                    else:
                        api_kwargs = agent._build_api_kwargs(api_messages)
                        api_kwargs.pop('tools', None)
                        api_kwargs['temperature'] = 0.1
                        api_kwargs['timeout'] = 15.0
                        if _is_minimax_route(getattr(agent, 'provider', ''), getattr(agent, 'model', ''), getattr(agent, 'base_url', '')):
                            extra_body = dict(api_kwargs.get('extra_body') or {})
                            extra_body['reasoning_split'] = True
                            api_kwargs['extra_body'] = extra_body
                        if 'max_completion_tokens' in api_kwargs:
                            api_kwargs['max_completion_tokens'] = max_tokens
                        else:
                            api_kwargs['max_tokens'] = max_tokens
                        resp = agent._ensure_primary_openai_client(reason='title_generation').chat.completions.create(
                            **api_kwargs,
                        )
                        raw, empty_status = _extract_title_response(resp)
                    raw = str(raw or '').strip()
                    if raw:
                        return raw, ('llm' if idx == 0 and budget_idx == 0 else 'llm_retry')
                    last_status = empty_status or 'llm_empty'
                    if budget_idx == 0 and _title_retry_status(last_status):
                        budgets.append(_title_retry_completion_budget(
                            getattr(agent, 'provider', ''),
                            getattr(agent, 'model', ''),
                            getattr(agent, 'base_url', ''),
                        ))
            except Exception as e:
                last_status = 'llm_error'
                logger.debug(
                    "Agent title generation attempt %s failed: provider=%s model=%s error=%s",
                    idx + 1,
                    getattr(agent, 'provider', None),
                    getattr(agent, 'model', None),
                    e,
                )
            # If the model just burned its budget on hidden reasoning, retrying
            # the next prompt against the same model produces the same shape.
            # Short-circuit to the local fallback path (#2083).
            if _title_should_skip_remaining_attempts(last_status):
                logger.debug(
                    "Agent title generation short-circuiting after %s (reasoning-only response).",
                    last_status,
                )
                break
        return None, last_status
    except Exception as e:
        logger.debug("Agent title generation failed: %s", e)
        return None, 'llm_error'
    finally:
        agent.reasoning_config = prev_reasoning


def _generate_llm_session_title_for_agent(agent, user_text: str, assistant_text: str) -> tuple[Optional[str], str, str]:
    """Generate a title via active-agent route, then sanitize/validate result."""
    raw, status = generate_title_raw_via_agent(agent, user_text, assistant_text)
    if not raw:
        return None, status, ''
    title = _sanitize_generated_title(raw)
    if title:
        return title, status, ''
    return None, 'llm_invalid', str(raw)[:120]


def _generate_llm_session_title_via_aux(user_text: str, assistant_text: str, agent=None, *, use_agent_model: bool = False) -> tuple[Optional[str], str, str]:
    """Generate a title via dedicated auxiliary LLM route, then sanitize/validate result.

    When use_agent_model is False (default), the auxiliary client resolves
    provider/model/base_url from config.yaml auxiliary.title_generation, which
    prevents the session's chat model (e.g. a Chinese model) from overriding
    the dedicated title model.  When True, the agent's attrs are passed through
    (legacy fallback behaviour).
    """
    if use_agent_model and agent:
        provider = getattr(agent, 'provider', '')
        model = getattr(agent, 'model', '')
        base_url = getattr(agent, 'base_url', '')
    else:
        provider = ''
        model = ''
        base_url = ''
    raw, status = generate_title_raw_via_aux(
        user_text,
        assistant_text,
        provider=provider,
        model=model,
        base_url=base_url,
    )
    if not raw:
        return None, status, ''
    title = _sanitize_generated_title(raw)
    if title:
        return title, status, ''
    return None, 'llm_invalid_aux', str(raw)[:120]


def _put_title_status(put_event, session_id: str, status: str, reason: str = '', title: str = '', raw_preview: str = '') -> None:
    payload = {'session_id': session_id, 'status': status}
    if reason:
        payload['reason'] = reason
    if title:
        payload['title'] = title
    if raw_preview:
        payload['raw_preview'] = raw_preview
    put_event('title_status', payload)
    logger.info(
        "title_status session=%s status=%s reason=%s title=%r raw_preview=%r",
        session_id,
        status,
        reason or '-',
        title or '',
        (raw_preview or '')[:120],
    )


def _fallback_title_from_exchange(user_text: str, assistant_text: str) -> Optional[str]:
    """Generate a readable local fallback title when LLM title generation fails."""
    user_text = (user_text or '').strip()
    assistant_text = _strip_thinking_markup(assistant_text or '').strip()
    if not user_text:
        return None
    user_text = _strip_workspace_prefix(user_text)
    user_text = re.sub(r'\s+', ' ', user_text).strip()
    assistant_text = re.sub(r'\s+', ' ', assistant_text).strip()
    combined = f"{user_text} {assistant_text}".strip().lower()
    combined_raw = f"{user_text} {assistant_text}".strip()

    def _contains_latin(text: str) -> bool:
        return bool(re.search(r'[A-Za-z]', text or ''))

    def _extract_named_topic(text: str) -> str:
        m = re.search(r'"([^"\n]{2,24})"', text)
        if m:
            return (m.group(1) or '').strip()
        m = re.search(r'“([^”\n]{2,24})”', text)
        if m:
            return (m.group(1) or '').strip()
        return ''

    topic_name = _extract_named_topic(combined_raw)
    if topic_name:
        if not _contains_latin(topic_name):
            if any(k in combined for k in ('time', 'schedule', 'efficiency', 'manage', 'fitness', 'singing', 'calligraphy')):
                return 'Time management discussion'
            if any(k in combined for k in ('intellect', 'codex', 'ai')):
                return 'AI productivity discussion'
            return 'Conversation topic'
        if any(k in combined for k in ('time', 'schedule', 'efficiency', 'manage', 'fitness', 'singing', 'calligraphy')):
            return f'{topic_name} time management'
        if any(k in combined for k in ('intellect', 'codex', 'ai')):
            return f'{topic_name} AI productivity'
        return f'{topic_name} discussion'

    if any(k in combined for k in ('title', 'session title')) and any(k in combined for k in ('summary', 'summar', 'short title')):
        if any(k in combined for k in ('test', 'ok', 'reply ok')):
            return 'Session title auto-summary test'
        return 'Session title auto-summary'
    if any(k in combined for k in ('clarify', 'clarification')) and any(k in combined for k in ('dialog', 'card')):
        return 'Clarify dialog card'
    if any(k in combined for k in ('issue', 'github', 'pr')) and any(k in combined for k in ('triage', 'bug', 'review')):
        return 'GitHub Issue Triage'

    head = re.split(r'[.!?\n]', user_text)[0].strip()
    if not head:
        return None

    stop_en = {
        'the', 'this', 'that', 'with', 'from', 'into', 'just', 'reply', 'please',
        'need', 'needs', 'want', 'wants', 'user', 'assistant', 'could', 'would',
        'should', 'about', 'there', 'here', 'test', 'testing', 'title', 'summary',
    }
    # Unicode-aware Latin tokenization: keep the old "no leading underscore"
    # and non-Latin placeholder behavior while allowing letters such as ä/ö/ü/ß.
    # The previous ASCII-only pattern turned "führe" into "f" + "hre"; the short
    # "f" was filtered and the broken "hre" became part of the title.
    latin_word = r'A-Za-z0-9À-ÖØ-öø-ÿ'
    tokens = re.findall(rf'[{latin_word}][{latin_word}_./+-]*', head)
    if not tokens:
        return 'Conversation topic'

    picked = []
    for tok in tokens:
        lower_tok = tok.lower()
        if lower_tok in stop_en or len(lower_tok) < 3:
            continue
        if tok not in picked:
            picked.append(tok)
        if len(picked) >= 4:
            break

    if picked:
        return ' '.join(picked)[:60]
    return 'Conversation topic'


def _is_generic_fallback_title(title: str) -> bool:
    """Return True for low-information fallback labels that should not be persisted."""
    return str(title or '').strip().lower() in {'conversation topic'}


def _run_background_title_update(session_id: str, user_text: str, assistant_text: str, placeholder_title: str, put_event, agent=None):
    """Generate and publish a better title after `done`, then end the stream."""
    try:
        try:
            s = get_session(session_id)
        except KeyError:
            _put_title_status(put_event, session_id, 'skipped', 'missing_session')
            return
        # Allow self-heal when a previously generated title leaked thinking text.
        _invalid_existing = _looks_invalid_generated_title(s.title)
        if getattr(s, 'llm_title_generated', False) and not _invalid_existing:
            _put_title_status(put_event, session_id, 'skipped', 'already_generated', str(s.title or ''))
            return
        current = str(s.title or '').strip()
        still_auto = (
            current == placeholder_title
            or current in ('Untitled', 'New Chat', '')
            or _is_provisional_title(current, s.messages)
            or _invalid_existing
        )
        if not still_auto:
            _put_title_status(put_event, session_id, 'skipped', 'manual_title', current)
            return
        from api import profiles as profiles_api

        with profiles_api.profile_env_for_background_worker(s, "background title", logger_override=logger):
            aux_title_configured = _aux_title_configured()
            if agent and not aux_title_configured:
                next_title, llm_status, raw_preview = _generate_llm_session_title_for_agent(agent, user_text, assistant_text)
                if not next_title and llm_status in ('llm_error', 'llm_invalid'):
                    next_title, llm_status, raw_preview = _generate_llm_session_title_via_aux(user_text, assistant_text, agent=agent, use_agent_model=True)
            else:
                next_title, llm_status, raw_preview = _generate_llm_session_title_via_aux(user_text, assistant_text)
                if not next_title and agent and llm_status in ('llm_error_aux', 'llm_invalid_aux'):
                    next_title, llm_status, raw_preview = _generate_llm_session_title_for_agent(agent, user_text, assistant_text)
            source = llm_status
            if not next_title:
                fallback_title = _fallback_title_from_exchange(user_text, assistant_text)
                if fallback_title and not _is_generic_fallback_title(fallback_title):
                    logger.debug("Using local fallback for session title generation")
                    next_title = fallback_title
                    source = 'fallback'
                elif fallback_title:
                    logger.debug("Skipping generic local fallback for session title generation: %r", fallback_title)
        fallback_reason = (
            f'local_summary:{llm_status}'
            if source == 'fallback' and llm_status
            else 'local_summary'
        )
        wrote_title = False
        effective_title = current
        if next_title:
            with _get_session_agent_lock(session_id):
                with LOCK:
                    s = SESSIONS.get(session_id, s)
                    effective_title = str(s.title or '').strip()
                    invalid_existing_now = _looks_invalid_generated_title(s.title)
                    still_auto = (
                        effective_title == placeholder_title
                        or effective_title in ('Untitled', 'New Chat', '')
                        or _is_provisional_title(effective_title, s.messages)
                        or invalid_existing_now
                    )
                if not still_auto:
                    _put_title_status(put_event, session_id, 'skipped', 'manual_title', effective_title)
                    return
                if next_title != effective_title:
                    s.title = next_title
                    s.llm_title_generated = True
                    # Keep chronological ordering stable in the sidebar.
                    s.save(touch_updated_at=False)
                    effective_title = s.title
                    wrote_title = True

        if wrote_title:
            if source == 'fallback':
                _put_title_status(put_event, session_id, source, fallback_reason, effective_title, raw_preview)
            else:
                _put_title_status(put_event, session_id, source, llm_status, effective_title, raw_preview)
            put_event('title', {'session_id': session_id, 'title': effective_title})
        else:
            _put_title_status(put_event, session_id, 'skipped', source or 'unchanged', effective_title, raw_preview)
    finally:
        put_event('stream_end', {'session_id': session_id})


def _run_background_title_refresh(session_id: str, user_text: str, assistant_text: str, current_title: str, put_event, agent=None):
    """Refresh an existing LLM-generated title using the latest exchange text.

    Unlike _run_background_title_update, this does NOT guard on
    llm_title_generated — it assumes the title was already LLM-generated
    and the session has progressed enough to warrant a refresh.
    It does NOT emit stream_end (the caller already did).
    """
    try:
        try:
            s = get_session(session_id)
        except KeyError:
            return
        # Safety: skip if user manually renamed since the check
        effective = str(s.title or '').strip()
        if effective != current_title:
            _put_title_status(put_event, session_id, 'skipped', 'manual_title', effective)
            return
        if not effective or effective in ('Untitled', 'New Chat'):
            return
        from api import profiles as profiles_api

        with profiles_api.profile_env_for_background_worker(s, "background title", logger_override=logger):
            aux_title_configured = _aux_title_configured()
            if agent and not aux_title_configured:
                next_title, llm_status, raw_preview = _generate_llm_session_title_for_agent(agent, user_text, assistant_text)
                if not next_title and llm_status in ('llm_error', 'llm_invalid'):
                    next_title, llm_status, raw_preview = _generate_llm_session_title_via_aux(user_text, assistant_text, agent=agent, use_agent_model=True)
            else:
                next_title, llm_status, raw_preview = _generate_llm_session_title_via_aux(user_text, assistant_text)
                if not next_title and agent and llm_status in ('llm_error_aux', 'llm_invalid_aux'):
                    next_title, llm_status, raw_preview = _generate_llm_session_title_for_agent(agent, user_text, assistant_text)
        if not next_title:
            _put_title_status(put_event, session_id, 'refresh_skipped', llm_status or 'empty', effective, raw_preview)
            return
        # Skip if the new title is essentially the same (after normalization)
        normalized_current = re.sub(r'\s+', ' ', effective).strip().lower()
        normalized_new = re.sub(r'\s+', ' ', next_title).strip().lower()
        if normalized_current == normalized_new:
            _put_title_status(put_event, session_id, 'refresh_skipped', 'same_title', effective, raw_preview)
            return
        with _get_session_agent_lock(session_id):
            with LOCK:
                s = SESSIONS.get(session_id, s)
                # Re-check: user may have renamed while we were generating
                if str(s.title or '').strip() != current_title:
                    _put_title_status(put_event, session_id, 'skipped', 'manual_title', str(s.title or '').strip())
                    return
                s.title = next_title
                s.llm_title_generated = True
                effective_title = s.title
            # Session.save() calls _write_session_index(), which acquires LOCK.
            # Keep the per-session agent lock for mutation serialization, but
            # release the global session LOCK before persisting to avoid a
            # self-deadlock in the background title-refresh thread.
            s.save(touch_updated_at=False)
        _put_title_status(put_event, session_id, 'refreshed', llm_status, effective_title, raw_preview)
        put_event('title', {'session_id': session_id, 'title': effective_title})
        logger.info("Adaptive title refresh: session=%s new_title=%r", session_id, effective_title)
    except Exception:
        logger.debug("Background title refresh failed for session %s", session_id, exc_info=True)


def _preserve_pre_compression_snapshot(s, old_sid: str) -> None:
    """Persist old_sid as a read-only pre-compression snapshot.

    Context compression rotates the active WebUI session id from old_sid to the
    agent's new continuation id. The old JSON must remain on disk for lineage
    traversal, but it should not continue to appear as an active sidebar row.
    """
    old_path = SESSION_DIR / f'{old_sid}.json'
    if not old_path.exists():
        return
    try:
        existing_text = old_path.read_text(encoding='utf-8')
        try:
            existing = json.loads(existing_text)
            existing_msgs = len(existing.get('messages') or [])
            existing_snapshot = bool(existing.get('pre_compression_snapshot'))
        except (json.JSONDecodeError, ValueError):
            # Treat corrupt/malformed old JSON as missing history and rewrite it
            # from the in-memory pre-compression messages below. That is safer
            # than leaving an unreadable recovery snapshot behind.
            existing_msgs = -1
            existing_snapshot = False
        if len(s.messages) > existing_msgs:
            # In-memory messages are newer than the file; save the full old
            # snapshot from the current session object while preserving its
            # pre-existing parent_session_id lineage.
            saved_sid = s.session_id
            saved_snapshot = bool(getattr(s, 'pre_compression_snapshot', False))
            s.session_id = old_sid
            s.pre_compression_snapshot = True
            # Stage-359 / PR #2295: clear runtime stream-state fields on the
            # archived snapshot so the sidebar does not reopen the parent as
            # a permanently-running session while the child already holds the
            # completed answer. The continuation session's live state is
            # restored from saved_* locals in the finally block.
            saved_active_stream_id = getattr(s, 'active_stream_id', None)
            saved_pending_user_message = getattr(s, 'pending_user_message', None)
            saved_pending_attachments = list(getattr(s, 'pending_attachments', []) or [])
            saved_pending_started_at = getattr(s, 'pending_started_at', None)
            s.active_stream_id = None
            s.pending_user_message = None
            s.pending_attachments = []
            s.pending_started_at = None
            try:
                # skip_index=False so the snapshot appears in _index.json with
                # the pre_compression_snapshot marker. The sidebar projection
                # (#2285) reads that marker to hide the snapshot from active
                # rows while keeping the JSON discoverable for lineage traversal.
                s.save(touch_updated_at=False, skip_index=False)
                logger.info(
                    "Preserved pre-compression session %s (%d messages) to disk",
                    old_sid, len(s.messages),
                )
            finally:
                s.session_id = saved_sid
                s.pre_compression_snapshot = saved_snapshot
                s.active_stream_id = saved_active_stream_id
                s.pending_user_message = saved_pending_user_message
                s.pending_attachments = saved_pending_attachments
                s.pending_started_at = saved_pending_started_at
            return
        # Existing file is already at least as complete as memory; stamp only
        # the snapshot marker so index/sidebar projection can hide it without
        # rewriting a shorter messages array over a fuller transcript.
        from api.models import Session
        snapshot = Session.load(old_sid)
        if snapshot:
            snapshot.pre_compression_snapshot = True
            # Stage-359 Opus SHOULD-FIX: clear runtime fields on the loaded
            # snapshot too. If the disk snapshot was last persisted while the
            # parent was live, it could carry a stale active_stream_id /
            # pending_* over to disk. The sidebar projection filters snapshot
            # rows so this is latent today, but the contract should match the
            # primary branch above so future readers can trust snapshot files
            # to never contain live runtime state.
            snapshot.active_stream_id = None
            snapshot.pending_user_message = None
            snapshot.pending_attachments = []
            snapshot.pending_started_at = None
            snapshot.save(touch_updated_at=False, skip_index=False)
            logger.info(
                "Marked pre-compression session %s as sidebar-hidden snapshot",
                old_sid,
            )
    except OSError:
        logger.debug("Could not read old session file before preservation")
    except Exception:
        logger.debug("Failed to preserve pre-compression session file", exc_info=True)


def _maybe_schedule_title_refresh(session, put_event, agent):
    """Check if the session is due for an adaptive title refresh and schedule it."""
    refresh_interval = _get_title_refresh_interval()
    if refresh_interval <= 0:
        return
    current_title = str(session.title or '').strip()
    if not current_title or current_title in ('Untitled', 'New Chat'):
        return
    if not getattr(session, 'llm_title_generated', False):
        return
    exchange_count = _count_exchanges(session.messages)
    if exchange_count <= 0 or exchange_count % refresh_interval != 0:
        return
    last_u, last_a = _latest_exchange_snippets(session.messages)
    if not last_u and not last_a:
        return
    threading.Thread(
        target=_run_background_title_refresh,
        args=(session.session_id, last_u, last_a, current_title, put_event, agent),
        daemon=True,
    ).start()


def _strip_native_image_parts_from_content(content):
    """Return provider-safe content with native image parts removed.

    Text-only provider endpoints (for example DeepSeek/OpenAI-compatible text
    models) reject historical OpenAI-style ``image_url`` parts before the agent
    can recover.  When WebUI is configured for text-mode image handling, preserve
    textual content from mixed content arrays and drop only the native image
    blocks from replayed history.
    """
    if not isinstance(content, list):
        return content
    clean_parts = []
    for part in content:
        if not isinstance(part, dict):
            continue
        if part.get('type') == 'image_url' or 'image_url' in part:
            continue
        clean_parts.append(copy.deepcopy(part))
    if not clean_parts:
        return ''
    if len(clean_parts) == 1 and clean_parts[0].get('type') == 'text':
        return str(clean_parts[0].get('text') or '')
    return clean_parts


def _content_has_reasoning_only_parts(content) -> bool:
    if not isinstance(content, list) or not content:
        return False
    saw_reasoning = False
    for part in content:
        if not isinstance(part, dict):
            continue
        part_type = part.get('type')
        if part_type in {'thinking', 'reasoning'}:
            text = part.get('thinking') or part.get('reasoning') or part.get('text') or ''
            if str(text).strip():
                saw_reasoning = True
            continue
        if part_type == 'text' and str(part.get('text') or part.get('content') or '').strip():
            return False
        if part_type not in {'text', 'thinking', 'reasoning'}:
            return False
    return saw_reasoning


def _is_reasoning_only_assistant_message(msg) -> bool:
    """Return True for display-only assistant Thinking entries.

    These entries keep partial Thinking cards visible after reload/cancel, but
    they are not API-safe history: providers only see a blank assistant turn.
    Visible assistant replies that also carry reasoning metadata are kept.
    """
    if not isinstance(msg, dict) or msg.get('role') != 'assistant':
        return False
    if msg.get('tool_calls'):
        return False
    content = msg.get('content', '')
    if _message_text(content).strip():
        return False
    if str(msg.get('reasoning') or msg.get('reasoning_content') or '').strip():
        return True
    return _content_has_reasoning_only_parts(content)


def _sanitize_messages_for_api(messages, *, cfg: dict = None):
    """Return a deep copy of messages with only API-safe fields.

    The webui stores extra metadata on messages (attachments, timestamp, _ts)
    for display purposes. Some providers (e.g. Z.AI/GLM) reject unknown fields
    instead of ignoring them, causing HTTP 400 errors on subsequent messages.

    Also strips orphaned tool-role messages whose tool_call_id cannot be linked
    to a preceding assistant message with tool_calls. Strictly-conformant providers
    (Mercury-2/Inception, newer OpenAI models) reject histories containing dangling
    tool results with a 400 error: "Message has tool role, but there was no previous
    assistant message with a tool call."

    If ``agent.image_input_mode`` resolves to ``text``, native historical
    ``image_url`` content parts are stripped too.  Current-turn uploads already
    respect text mode in ``_build_native_multimodal_message``; this closes the
    remaining replay gap where an older native image in the saved transcript kept
    causing 400s on every later text-only turn (#2297).
    """
    strip_native_images = cfg is not None and _resolve_image_input_mode(cfg) == "text"
    # First pass: collect all tool_call_ids declared by assistant messages.
    # Handles both OpenAI ('id') and Anthropic ('call_id') field names.
    valid_tool_call_ids: set = set()
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        if msg.get('role') == 'assistant':
            for tc in msg.get('tool_calls') or []:
                if isinstance(tc, dict):
                    tid = tc.get('id') or tc.get('call_id') or ''
                    if tid:
                        valid_tool_call_ids.add(tid)

    # Second pass: build the sanitized list, dropping orphaned tool messages.
    clean = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        # Skip display-only Thinking entries. They are visible transcript
        # metadata, not provider-facing assistant turns.
        if _is_reasoning_only_assistant_message(msg):
            continue
        # Skip persisted error markers — never send them to the LLM as prior context.
        if msg.get('_error'):
            continue
        # Skip _partial markers with no visible content. Partial messages that
        # carry actual text (e.g. "Python is a high-level…") are kept so the
        # model can continue from the cut-off point (#893). But empty partials
        # (reasoning-only or tool-only cancellations where thinking markup was
        # stripped) have nothing for the model to continue from and cause
        # API 400 errors on strict providers (empty assistant content).
        if msg.get('_partial') and not str(msg.get('content') or '').strip():
            continue
        role = msg.get('role')
        if role == 'tool':
            tid = msg.get('tool_call_id') or ''
            if not tid or tid not in valid_tool_call_ids:
                # Orphaned tool result — skip to avoid 400 from strict providers.
                continue
        sanitized = {k: v for k, v in msg.items() if k in _API_SAFE_MSG_KEYS}
        if strip_native_images and 'content' in sanitized:
            sanitized['content'] = _strip_native_image_parts_from_content(sanitized.get('content'))
        if sanitized.get('role'):
            clean.append(sanitized)
    return clean


def _api_safe_message_positions(messages):
    """Return [(original_index, sanitized_message)] for API-safe messages."""
    valid_tool_call_ids: set = set()
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        if msg.get('role') == 'assistant':
            for tc in msg.get('tool_calls') or []:
                if isinstance(tc, dict):
                    tid = tc.get('id') or tc.get('call_id') or ''
                    if tid:
                        valid_tool_call_ids.add(tid)

    out = []
    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        if _is_reasoning_only_assistant_message(msg):
            continue
        if msg.get('_error'):
            continue
        if msg.get('_partial') and not str(msg.get('content') or '').strip():
            continue
        role = msg.get('role')
        if role == 'tool':
            tid = msg.get('tool_call_id') or ''
            if not tid or tid not in valid_tool_call_ids:
                continue
        sanitized = {k: v for k, v in msg.items() if k in _API_SAFE_MSG_KEYS}
        if sanitized.get('role'):
            out.append((idx, sanitized))
    return out


def _deduplicate_context_messages(messages):
    """Remove duplicate messages from context by identity, keeping first occurrence.

    Prevents the agent from seeing the same message twice in conversation_history
    when result_messages contain duplicates that weren't caught by display-merge.
    """
    if not messages:
        return messages
    seen = set()
    deduped = []
    for msg in messages:
        key = _message_identity(msg)
        if key is not None and key in seen:
            continue
        if key is not None:
            seen.add(key)
        deduped.append(msg)
    return deduped


def _restore_reasoning_metadata(previous_messages, updated_messages):
    """Carry forward display-only metadata lost during API-safe history sanitization.

    The provider-facing history strips WebUI-only fields like `reasoning`. When the
    agent returns its new full message history, prior assistant messages come back
    without that metadata unless we merge it back in by API-history position.

    This also preserves existing timestamps for unchanged historical messages.
    Without that, older turns that come back from the agent without `_ts` /
    `timestamp` can be re-stamped with the current time on every new assistant
    response, making prior messages appear to "move" in time.
    """
    if not previous_messages or not updated_messages:
        return updated_messages
    updated_messages = list(updated_messages)
    prev_safe = _api_safe_message_positions(previous_messages)

    def _safe_projection(msg):
        if not isinstance(msg, dict):
            return None
        return {k: v for k, v in msg.items() if k in _API_SAFE_MSG_KEYS and msg.get('role')}

    safe_pos = 0
    while safe_pos < len(prev_safe):
        prev_idx, _ = prev_safe[safe_pos]
        prev_msg = previous_messages[prev_idx]
        cur_msg = updated_messages[safe_pos] if safe_pos < len(updated_messages) else None

        if isinstance(prev_msg, dict) and isinstance(cur_msg, dict) and _safe_projection(prev_msg) == _safe_projection(cur_msg):
            if prev_msg.get('role') == 'assistant' and prev_msg.get('reasoning') and not cur_msg.get('reasoning'):
                cur_msg['reasoning'] = prev_msg['reasoning']
            if prev_msg.get('timestamp') and not cur_msg.get('timestamp'):
                cur_msg['timestamp'] = prev_msg['timestamp']
            elif prev_msg.get('_ts') and not cur_msg.get('_ts') and not cur_msg.get('timestamp'):
                cur_msg['_ts'] = prev_msg['_ts']
            safe_pos += 1
            continue

        safe_pos += 1

    return updated_messages


def _restore_display_reasoning_metadata(previous_messages, updated_messages):
    """Restore display-only thinking rows for visible transcript persistence."""
    updated_messages = _restore_reasoning_metadata(previous_messages, updated_messages)
    if not previous_messages or not updated_messages:
        return updated_messages
    prev_safe = _api_safe_message_positions(previous_messages)
    safe_indices = {idx for idx, _ in prev_safe}
    inserted_reasoning_only = 0
    for prev_idx, prev_msg in enumerate(previous_messages):
        if prev_idx in safe_indices or not _is_reasoning_only_assistant_message(prev_msg):
            continue
        safe_pos = sum(1 for idx, _ in prev_safe if idx < prev_idx) + inserted_reasoning_only
        existing = updated_messages[safe_pos] if safe_pos < len(updated_messages) else None
        if isinstance(existing, dict) and _is_reasoning_only_assistant_message(existing):
            continue
        updated_messages.insert(safe_pos, copy.deepcopy(prev_msg))
        inserted_reasoning_only += 1
    return updated_messages


def _session_context_messages(session):
    """Return model-facing history without assuming it matches the UI transcript."""
    context_messages = getattr(session, 'context_messages', None)
    if isinstance(context_messages, list) and context_messages:
        return context_messages
    return session.messages or []


def _message_identity(msg):
    if not isinstance(msg, dict):
        return None
    role = str(msg.get('role') or '')
    content = msg.get('content', '')
    text = _message_text(content)
    if role == 'user':
        # WebUI sends the model a workspace-prefixed user_message while the
        # visible optimistic bubble contains only the human text. Treat them as
        # the same turn for merge/dedup purposes; otherwise compaction results
        # render two adjacent user bubbles ("Ok" and "[Workspace...]\nOk").
        text = _strip_workspace_prefix(text, include_legacy=True)
    if not text and not msg.get('tool_call_id') and not msg.get('tool_calls'):
        # Empty assistant messages (e.g. _partial markers with no visible
        # content) previously returned None, making them invisible to the
        # merge dedup in _merge_display_messages_after_agent_result. This
        # caused exponential accumulation: each turn's merge copied ALL
        # prior _partial messages because they had no identity to track.
        # Now, _partial messages with empty text get a stable identity
        # keyed on their role + _partial flag + reasoning/tool metadata,
        # so the merge can dedup identical empty partials.
        if msg.get('_partial'):
            reasoning_key = " ".join(str(msg.get('reasoning') or '').split())[:200]
            return (
                role,
                '',  # empty text
                '',  # no tool_call_id
                '__partial__' + reasoning_key,
            )
        return None
    return (
        role,
        " ".join(str(text or '').split())[:500],
        str(msg.get('tool_call_id') or ''),
        json.dumps(msg.get('tool_calls') or [], sort_keys=True, ensure_ascii=False),
    )


def _messages_have_prefix(messages, prefix):
    if len(messages or []) < len(prefix or []):
        return False
    for idx, expected in enumerate(prefix or []):
        if _message_identity((messages or [])[idx]) != _message_identity(expected):
            return False
    return True


def _message_replay_key(msg):
    """Return a stable comparison key for replay/overlap de-duplication."""
    identity = _message_identity(msg)
    if identity is not None:
        return identity
    if not isinstance(msg, dict):
        return None
    return (
        str(msg.get('role') or ''),
        _message_text(msg.get('content', '')),
        str(msg.get('tool_call_id') or ''),
        json.dumps(msg.get('tool_calls') or [], sort_keys=True, ensure_ascii=False),
    )


def _strip_replayed_prefix(existing_messages, candidates):
    """Drop a candidate prefix that is already the suffix of existing_messages.

    Compression/continuation can replay the active tail from the session store after the
    previous WebUI context/display already contains it. Prefix-only merge logic
    then treats that replayed tail as a fresh delta and duplicates a whole turn.
    Strip the largest exact suffix/prefix overlap before appending.
    """
    existing_messages = list(existing_messages or [])
    candidates = list(candidates or [])
    max_overlap = min(len(existing_messages), len(candidates))
    for overlap in range(max_overlap, 0, -1):
        left = [_message_replay_key(m) for m in existing_messages[-overlap:]]
        right = [_message_replay_key(m) for m in candidates[:overlap]]
        if left == right:
            return candidates[overlap:]
    return candidates


def _looks_like_replayed_session_arc_summary(previous_msg, candidate_msg):
    """Return True for repeated LCM/session summaries with refreshed hints.

    LCM summary cards can be re-injected with the same long recovered context
    and a different tail such as an expand hint. Exact identity misses those,
    but appending both copies bloats every later model prompt.
    """
    if not isinstance(previous_msg, dict) or not isinstance(candidate_msg, dict):
        return False
    if previous_msg.get('role') != candidate_msg.get('role'):
        return False
    previous_text = " ".join(_message_text(previous_msg.get('content', '')).split())
    candidate_text = " ".join(_message_text(candidate_msg.get('content', '')).split())
    if len(previous_text) < 2000 or len(candidate_text) < 2000:
        return False
    marker = '[Session Arc Summary'
    if not previous_text.startswith(marker) or not candidate_text.startswith(marker):
        return False
    return previous_text[:1500] == candidate_text[:1500]


def _strip_replayed_context_items(existing_messages, candidates):
    """Drop replayed non-adjacent context blocks before persisting context."""
    existing_messages = list(existing_messages or [])
    candidates = list(candidates or [])
    if not existing_messages or not candidates:
        return candidates

    existing_keys = [_message_replay_key(m) for m in existing_messages]
    candidate_keys = [_message_replay_key(m) for m in candidates]
    existing_large = [m for m in existing_messages if isinstance(m, dict)]
    cleaned = []
    idx = 0
    min_block = 3
    while idx < len(candidates):
        msg = candidates[idx]
        if any(_looks_like_replayed_session_arc_summary(prev, msg) for prev in existing_large):
            idx += 1
            continue

        best = 0
        for start in range(len(existing_keys)):
            length = 0
            while (
                idx + length < len(candidate_keys)
                and start + length < len(existing_keys)
                and candidate_keys[idx + length] == existing_keys[start + length]
            ):
                length += 1
            if length > best:
                best = length
        if best >= min_block:
            idx += best
            continue

        cleaned.append(msg)
        idx += 1
    return cleaned


def _dedupe_replayed_context_messages(previous_context, result_messages):
    """Keep model context append-only without replayed blocks/summaries."""
    previous_context = list(previous_context or [])
    result_messages = list(result_messages or [])
    if not previous_context or not result_messages:
        return result_messages
    if not _messages_have_prefix(result_messages, previous_context):
        return result_messages
    candidates = result_messages[len(previous_context):]
    candidates = _strip_replayed_prefix(previous_context, candidates)
    if candidates:
        candidates = _strip_replayed_context_items(previous_context, candidates)
    return previous_context + candidates


def _dedupe_replayed_active_context(previous_context, result_messages):
    """Keep model context append-only without re-appending a replayed tail."""
    return _dedupe_replayed_context_messages(previous_context, result_messages)


def _is_context_compression_marker(msg):
    return is_context_compression_marker(msg)


def _compact_summary_text(raw_text: str | None, limit: int = 320) -> str | None:
    """Normalize a text blob used in compression summary cards."""
    if not isinstance(raw_text, str):
        return None
    txt = raw_text.strip()
    if not txt:
        return None
    txt = re.sub(r"\s+", " ", txt).strip()
    if len(txt) > limit:
        txt = f"{txt[: limit - 6]}…"
    return txt


def _compression_anchor_message_key(message):
    if not isinstance(message, dict):
        return None
    role = str(message.get('role') or '')
    if not role or role == 'tool':
        return None
    content = message.get('content', '')
    text = _message_text(content)
    if len(text) > 160:
        text = text[:160]
    ts = message.get('_ts') or message.get('timestamp')
    attachments = message.get('attachments')
    attach_count = len(attachments) if isinstance(attachments, list) else 0
    if not text and not attach_count and not ts:
        return None
    return {'role': role, 'ts': ts, 'text': text, 'attachments': attach_count}


def _compression_summary_from_messages(messages):
    for m in reversed(messages or []):
        if not isinstance(m, dict):
            continue
        if not _is_context_compression_marker(m):
            continue
        text = _message_text(m.get('content'))
        if text:
            return text
    return None


def _find_current_user_turn(messages, msg_text):
    needle = " ".join(str(msg_text or '').split())
    fallback = None
    for idx, msg in enumerate(messages or []):
        if not isinstance(msg, dict) or msg.get('role') != 'user':
            continue
        fallback = idx
        if _looks_like_current_user_turn(msg, msg_text):
            return idx
        text = " ".join(
            _strip_workspace_prefix(
                _message_text(msg.get('content', '')),
                include_legacy=True,
            ).split()
        )
        if needle and (needle in text or text in needle):
            return idx
    return fallback


def _drop_checkpointed_current_user_from_context(messages, msg_text):
    """Return model history without an eager-checkpointed current user turn."""
    history = list(messages or [])
    if not history:
        return history
    current_user_key = _message_identity({'role': 'user', 'content': msg_text})
    if current_user_key and _message_identity(history[-1]) == current_user_key:
        return history[:-1]
    return history


def _save_streaming_checkpoint(session):
    """Persist a streaming checkpoint under the session's profile context."""
    from api import profiles as profiles_api

    with profiles_api.profile_env_for_background_worker(
        session,
        "streaming checkpoint",
        logger_override=logger,
    ):
        session.save(skip_index=True)


def _normalize_fresh_chat_text(text):
    text = _strip_workspace_prefix(str(text or ''), include_legacy=True)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text.strip(" \t\r\n.!?。！？,，~～")


def _is_casual_fresh_chat_message(msg_text):
    """Return True for short opener messages that should not resume old tasks."""
    text = _normalize_fresh_chat_text(msg_text)
    if not text or len(text) > 24:
        return False
    continuation_terms = (
        "continue",
        "resume",
        "carry on",
        "go on",
        # CJK continuation terms (zh-CN): jixu, jiezhe, wangxia, xiayibu.
        # Encoded as Python escape sequences (not literal CJK) so api/streaming.py
        # passes tests/test_title_sanitization.py::test_title_generation_source_has_no_cjk_literals,
        # which scans this file for any U+4E00-U+9FFF code points. Runtime
        # comparisons still use the real CJK strings — Python decodes the
        # escapes at compile time.
        "\u7ee7\u7eed",
        "\u63a5\u7740",
        "\u5f80\u4e0b",
        "\u4e0b\u4e00\u6b65",
    )
    if any(term in text for term in continuation_terms):
        return False
    return text in {
        "hi",
        "hello",
        "hey",
        "hello there",
        "hi there",
        # CJK greetings (zh-CN): nihao, ninhao, hai, haluo, zaima, zaime.
        # Same escape-sequence rationale as the continuation block above.
        "\u4f60\u597d",         # nihao
        "\u60a8\u597d",         # ninhao
        "\u55e8",               # hai (was \u5616 = "click of tongue", not a greeting)
        "\u54c8\u55bd",         # haluo (was \u54c8\u5582 = uncommon "ha-wei" variant)
        "\u5728\u5417",         # zaima
        "\u5728\u4e48",         # zaime
    }


def _has_task_resume_compaction_marker(messages):
    """Detect compacted model context that tells the agent to resume an old task."""
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        text = _message_text(msg.get('content', '')).lower()
        if not text:
            continue
        if "context compaction" not in text and "context compression" not in text:
            continue
        if (
            "active task" in text
            or "resume exactly" in text
            or "current task" in text
            or "task list was preserved" in text
            or "in_progress" in text
        ):
            return True
    return False


def _new_turn_context_from_messages(messages, msg_text):
    """Return provider-facing history for a new user turn from a message list."""
    history = _drop_checkpointed_current_user_from_context(messages, msg_text)
    if _is_casual_fresh_chat_message(msg_text) and _has_task_resume_compaction_marker(history):
        return []
    return history


def _context_messages_for_new_turn(session, msg_text):
    """Return provider-facing history for a new user turn.

    Compacted agent sessions can carry a hidden "resume the active task" summary
    in context_messages. If the user starts a fresh casual greeting in that old
    session, do not feed that stale active-task summary back to the model.
    """
    return _new_turn_context_from_messages(_session_context_messages(session), msg_text)


def _stream_writeback_is_current(session, stream_id):
    """Return True only while a worker still owns the session writeback.

    cancel_stream() intentionally clears ``active_stream_id`` early so the UI can
    accept a follow-up turn while the old worker is unwinding. That old worker
    must not later persist its stale result over the newer transcript.
    """
    return bool(stream_id) and getattr(session, 'active_stream_id', None) == stream_id


def _stream_writeback_can_supersede_recovery_marker(session, msg_text):
    """Allow a finishing worker to replace its own stale-repair marker.

    The stale-pending repair path can occasionally run while the original worker
    is still alive but temporarily missing from the in-memory stream registry. It
    clears ``active_stream_id`` and appends a "Response interrupted" marker. If
    the original worker later finishes, treating ``active_stream_id is None`` as
    stale drops the real answer and leaves the misleading marker visible.

    This is intentionally narrow: only a session with no active/pending turn and
    whose last visible row is the recovery marker for this exact user prompt may
    be superseded. If a newer turn has appended anything after the marker, the
    normal stale-writeback guard still wins.
    """
    if getattr(session, 'active_stream_id', None):
        return False
    if getattr(session, 'pending_user_message', None):
        return False
    if getattr(session, 'pending_attachments', None):
        return False
    messages = list(getattr(session, 'messages', None) or [])
    if len(messages) < 2:
        return False
    last = messages[-1]
    if not isinstance(last, dict) or not last.get('_error'):
        return False
    if last.get('type') != 'interrupted':
        return False
    content = str(last.get('content') or '')
    if 'Response interrupted' not in content or 'before this turn finished' not in content:
        return False

    expected = ' '.join(str(msg_text or '').split())
    if not expected:
        return False
    for msg in reversed(messages[:-1]):
        if not isinstance(msg, dict):
            continue
        if msg.get('_error'):
            continue
        if msg.get('role') != 'user':
            continue
        actual = ' '.join(str(msg.get('content') or '').split())
        return actual == expected
    return False


def _merge_display_messages_after_agent_result(previous_display, previous_context, result_messages, msg_text):
    """Keep UI transcript durable while allowing model context to compact.

    If Intellect Agent returns a normal append-only history, append that delta to
    the UI transcript. If the model/context history was compacted and no longer
    has the prior context as a prefix, keep the previous UI transcript and append
    only compaction marker messages plus the current user turn onward.
    """
    previous_display = list(previous_display or [])
    # Deduplicate stale _partial messages that accumulated in previous_display.
    # A bug in cancel_stream() could insert multiple identical _partial messages
    # when _stripped was empty but _has_reasoning/_has_tools was True. The
    # merge's _message_identity previously returned None for empty _partial
    # messages, so the seen-set couldn't catch them — they doubled each turn.
    # Scan backwards and keep only the LAST occurrence of each unique _partial
    # identity, then reverse back to original order.
    _partial_seen = set()
    _deduped_rev = []
    for m in reversed(previous_display):
        if isinstance(m, dict) and m.get('_partial'):
            key = _message_identity(m)
            if key is not None:
                if key in _partial_seen:
                    continue
                _partial_seen.add(key)
        _deduped_rev.append(m)
    _deduped = list(reversed(_deduped_rev))
    if len(_deduped) < len(previous_display):
        logger.debug(
            "Deduplicated %d stale _partial messages from previous_display (was %d, now %d)",
            len(previous_display) - len(_deduped), len(previous_display), len(_deduped),
        )
    previous_display = _deduped
    previous_context = list(previous_context or [])
    result_messages = list(result_messages or [])
    if not result_messages:
        return previous_display

    if _messages_have_prefix(result_messages, previous_context):
        candidates = result_messages[len(previous_context):]
        candidates = _strip_replayed_prefix(previous_display, candidates)
        candidates = _strip_replayed_prefix(previous_context, candidates)
    else:
        current_user_idx = _find_current_user_turn(result_messages, msg_text)
        marker_candidates = [
            m for m in result_messages[:current_user_idx if current_user_idx is not None else len(result_messages)]
            if _is_context_compression_marker(m)
        ]
        turn_candidates = result_messages[current_user_idx:] if current_user_idx is not None else []
        candidates = marker_candidates + turn_candidates

    merged = previous_display[:]
    seen = {_message_identity(m) for m in merged}
    current_user_key = _message_identity({'role': 'user', 'content': msg_text})
    current_user_in_candidates = any(
        _message_identity(m) == current_user_key or _looks_like_current_user_turn(m, msg_text)
        for m in candidates
    )
    current_user_already_checkpointed = bool(
        merged
        and (
            _message_identity(merged[-1]) == current_user_key
            or _looks_like_current_user_turn(merged[-1], msg_text)
        )
    )
    if (
        current_user_key is not None
        and not current_user_in_candidates
        and not current_user_already_checkpointed
        and any(
            isinstance(m, dict) and m.get('role') in ('assistant', 'tool')
            for m in candidates
        )
    ):
        # Some provider retry/fallback paths can return an assistant/tool delta
        # without echoing the current user turn. In deferred session-save mode
        # the prompt exists only in pending_user_message, so appending that delta
        # directly would make the assistant bubble appear attached to the prior
        # exchange and then clear the pending prompt. Materialize the current
        # turn at the transcript boundary before the assistant/tool response.
        current_user_msg = {'role': 'user', 'content': msg_text}
        insert_at = 0
        while insert_at < len(candidates) and _is_context_compression_marker(candidates[insert_at]):
            insert_at += 1
        candidates = candidates[:insert_at] + [current_user_msg] + candidates[insert_at:]

    for msg in candidates:
        key = _message_identity(msg)
        is_current_user_turn = _looks_like_current_user_turn(msg, msg_text)
        if (
            ((key is not None and key == current_user_key) or is_current_user_turn)
            and merged
            and (
                _message_identity(merged[-1]) == current_user_key
                or _looks_like_current_user_turn(merged[-1], msg_text)
            )
        ):
            # Eager session-save mode can checkpoint the current user turn
            # before the agent runs. When the agent returns that same user turn
            # in result_messages, keep the durable checkpoint and append only
            # the assistant/tool delta.
            continue
        if (
            key is not None
            and isinstance(msg, dict)
            and msg.get('role') == 'assistant'
            and merged
            and _message_identity(merged[-1]) == key
        ):
            # Some provider/result replay paths can include the same assistant
            # message twice in the current delta. Treat only adjacent identity
            # matches as replay duplicates so identical answers in separate
            # user turns remain visible.
            continue
        if _is_context_compression_marker(msg) and key is not None and key in seen:
            continue
        display_msg = msg
        if (
            ((key is not None and key == current_user_key) or is_current_user_turn)
            and isinstance(msg, dict)
            and msg.get('role') == 'user'
        ):
            display_msg = copy.deepcopy(msg)
            display_msg['content'] = msg_text
        merged.append(copy.deepcopy(display_msg))
        if key is not None:
            seen.add(key)
    return merged


def _assistant_reply_added_after_current_turn(result_messages, previous_context, msg_text) -> bool:
    """Return True only when the just-finished turn produced assistant text."""
    result_messages = list(result_messages or [])
    previous_context = list(previous_context or [])
    if _messages_have_prefix(result_messages, previous_context):
        candidates = result_messages[len(previous_context):]
    else:
        current_user_idx = _find_current_user_turn(result_messages, msg_text)
        candidates = result_messages[current_user_idx + 1:] if current_user_idx is not None else result_messages
    return any(
        isinstance(m, dict)
        and m.get('role') == 'assistant'
        and not m.get('_error')
        and str(m.get('content') or '').strip()
        for m in candidates
    )


_TOOL_RESULT_SNIPPET_MAX = 4000


_LIVE_TOOL_PROMPT_DELTA_MAX = 12_000
_LIVE_TOOL_PROMPT_TURN_MAX = 24_000


def _bounded_live_tool_prompt_delta(messages, *, cap: int = _LIVE_TOOL_PROMPT_DELTA_MAX) -> int:
    """Return a bounded rough token delta for live tool metering.

    Tool-result callbacks can fire before the agent's next exact prompt accounting
    is available. The live usage ring should show a conservative in-flight hint,
    not replay a full large tool payload into `last_prompt_tokens`.
    """
    if not messages:
        return 0
    try:
        from agent.model_metadata import estimate_messages_tokens_rough
        delta = int(estimate_messages_tokens_rough(messages) or 0)
    except Exception:
        delta = 0
    if delta <= 0:
        return 0
    return min(delta, int(cap or 0))


def live_usage_prompt_estimate_after_tool_delta(
    *,
    base_prompt_tokens: int,
    exact_prompt_tokens: int = 0,
    messages=None,
    cap: int = _LIVE_TOOL_PROMPT_DELTA_MAX,
    turn_tool_prompt_tokens: int = 0,
    turn_cap: int = _LIVE_TOOL_PROMPT_TURN_MAX,
) -> dict:
    """Compute the live `last_prompt_tokens` estimate after a tool update.

    Exact compressor/provider prompt accounting wins. When no newer exact prompt
    is available, add only bounded live tool deltas to the persisted base.
    """
    base = int(base_prompt_tokens or 0)
    exact = int(exact_prompt_tokens or 0)
    if exact and exact != base:
        return {
            'last_prompt_tokens': exact,
            'estimated': False,
            'turn_tool_prompt_tokens': 0,
        }
    prior_turn_delta = max(0, int(turn_tool_prompt_tokens or 0))
    turn_ceiling = max(0, int(turn_cap or 0))
    next_turn_delta = min(
        prior_turn_delta + _bounded_live_tool_prompt_delta(messages, cap=cap),
        turn_ceiling,
    )
    return {
        'last_prompt_tokens': base + next_turn_delta,
        'estimated': True,
        'turn_tool_prompt_tokens': next_turn_delta,
    }


def _tool_result_snippet(raw, limit: int = _TOOL_RESULT_SNIPPET_MAX) -> str:
    """Extract a bounded result preview from a stored tool message payload."""
    if limit <= 0:
        return ''
    text = str(raw or '')
    try:
        data = raw if isinstance(raw, dict) else json.loads(text)
        if isinstance(data, dict):
            preview = data.get('output') or data.get('result') or data.get('error') or text
            text = str(preview)
    except Exception:
        pass
    return text[:limit]


def _truncate_tool_args(args, limit: int = 6) -> dict:
    """Truncate tool args for compact session persistence."""
    out = {}
    if not isinstance(args, dict):
        return out
    for k, v in list(args.items())[:limit]:
        s = str(v)
        out[k] = s[:120] + ('...' if len(s) > 120 else '')
    return out


def _nearest_assistant_msg_idx(messages, msg_idx: int) -> int:
    """Find the closest preceding assistant message index for a tool result."""
    for idx in range(msg_idx - 1, -1, -1):
        msg = messages[idx]
        if isinstance(msg, dict) and msg.get('role') == 'assistant':
            return idx
    return -1


def _extract_tool_calls_from_messages(messages, live_tool_calls=None):
    """Build persisted tool-call summaries from final messages plus live progress fallback."""
    tool_calls = []
    pending_names = {}
    pending_args = {}
    pending_asst_idx = {}
    tool_msg_sequence = []

    for msg_idx, m in enumerate(messages or []):
        if not isinstance(m, dict):
            continue
        role = m.get('role')
        if role == 'assistant':
            content = m.get('content', '')
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get('type') == 'tool_use':
                        tid = part.get('id', '')
                        if tid:
                            pending_names[tid] = part.get('name', '')
                            pending_args[tid] = part.get('input', {})
                            pending_asst_idx[tid] = msg_idx
            for tc in m.get('tool_calls', []):
                if not isinstance(tc, dict):
                    continue
                tid = tc.get('id', '') or tc.get('call_id', '')
                fn = tc.get('function', {})
                name = fn.get('name', '')
                try:
                    args = json.loads(fn.get('arguments', '{}') or '{}')
                except Exception:
                    args = {}
                if tid and name:
                    pending_names[tid] = name
                    pending_args[tid] = args
                    pending_asst_idx[tid] = msg_idx
        elif role == 'tool':
            tid = m.get('tool_call_id') or m.get('tool_use_id', '')
            raw = m.get('content', '')
            seq = {'msg_idx': msg_idx, 'raw': raw, 'resolved': False}
            if tid:
                name = pending_names.get(tid, '')
                if name and name != 'tool':
                    tool_calls.append({
                        'name': name,
                        'snippet': _tool_result_snippet(raw),
                        'tid': tid,
                        'assistant_msg_idx': pending_asst_idx.get(tid, -1),
                        'args': _truncate_tool_args(pending_args.get(tid, {})),
                    })
                    seq['resolved'] = True
            tool_msg_sequence.append(seq)

    live = [tc for tc in (live_tool_calls or []) if isinstance(tc, dict) and tc.get('name') and tc.get('name') != 'clarify']
    if live:
        for seq_idx, seq in enumerate(tool_msg_sequence):
            if seq.get('resolved'):
                continue
            if seq_idx >= len(live):
                break
            live_tc = live[seq_idx]
            tool_calls.append({
                'name': live_tc.get('name', 'tool'),
                'snippet': _tool_result_snippet(seq.get('raw', '')),
                'tid': live_tc.get('tid', '') or '',
                'assistant_msg_idx': _nearest_assistant_msg_idx(messages, seq.get('msg_idx', -1)),
                'args': _truncate_tool_args(live_tc.get('args', {}), limit=4),
            })

    return tool_calls


def _partial_message_signature(message: dict) -> tuple:
    """Return a stable identity for a persisted partial assistant marker."""
    if not isinstance(message, dict):
        return ('', '', ())
    tool_sig = []
    for tool_call in message.get('_partial_tool_calls') or []:
        if not isinstance(tool_call, dict):
            continue
        try:
            args_sig = json.dumps(
                tool_call.get('args') or {},
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            )
        except Exception:
            args_sig = str(tool_call.get('args') or '')
        tool_sig.append((
            str(tool_call.get('name') or ''),
            args_sig,
            bool(tool_call.get('done', False)),
            bool(tool_call.get('is_error', False)),
            str(tool_call.get('preview') or tool_call.get('snippet') or ''),
        ))
    return (
        str(message.get('content') or '').strip(),
        str(message.get('reasoning') or '').strip(),
        tuple(tool_sig),
    )


def _partial_marker_already_present(messages, candidate: dict, *, before_idx: int | None = None) -> bool:
    """Check for an equivalent partial marker in the current user turn only."""
    if not isinstance(messages, list) or not isinstance(candidate, dict):
        return False
    end = before_idx if isinstance(before_idx, int) else len(messages)
    end = max(0, min(end, len(messages)))
    start = 0
    for idx in range(end - 1, -1, -1):
        msg = messages[idx]
        if isinstance(msg, dict) and msg.get('role') == 'user':
            start = idx + 1
            break
    candidate_sig = _partial_message_signature(candidate)
    for msg in messages[start:end]:
        if isinstance(msg, dict) and msg.get('_partial') and _partial_message_signature(msg) == candidate_sig:
            return True
    return False


def _sse(handler, event, data):
    """Write one SSE event to the response stream."""
    payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    handler.wfile.write(payload.encode('utf-8'))
    handler.wfile.flush()


def _materialize_pending_user_turn_before_error(session) -> bool:
    """Persist the pending user prompt before clearing runtime stream state.

    Error paths often clear ``pending_user_message`` before appending an assistant
    error marker. In deferred session-save mode that pending field can be the
    only durable copy of the user's current turn, so clearing it makes the user
    bubble disappear on reload/reconcile. Return True when a recovered user turn
    was appended.
    """
    pending_text = str(getattr(session, 'pending_user_message', None) or '')
    if not pending_text:
        return False
    normalized_pending = " ".join(pending_text.split())
    if normalized_pending:
        for existing in reversed(list(getattr(session, 'messages', None) or [])[-8:]):
            if not isinstance(existing, dict) or existing.get('role') != 'user':
                continue
            existing_text = " ".join(str(existing.get('content') or '').split())
            if existing_text == normalized_pending:
                return False
    recovered_ts = int(time.time())
    pending_started_at = getattr(session, 'pending_started_at', None)
    if isinstance(pending_started_at, (int, float)) and pending_started_at > 0:
        recovered_ts = int(pending_started_at)
    recovered = {
        'role': 'user',
        'content': pending_text,
        'timestamp': recovered_ts,
        '_recovered': True,
    }
    pending_attachments = getattr(session, 'pending_attachments', None)
    if pending_attachments:
        recovered['attachments'] = list(pending_attachments)
    session.messages.append(recovered)
    return True


def _last_resort_sync_from_core(session, stream_id, agent_lock):
    """Final-exit guard: if the stream exits with pending_user_message still set,
    sync messages from the core transcript or add an error marker.
    Called from the outer finally block of _run_agent_streaming.
    Must never raise.
    """
    from api.models import _get_profile_home, _apply_core_sync_or_error_marker
    try:
        # Guard: if a cancel was already requested, bail out — cancel_stream() has
        # already saved partial content and we must not double-append error markers.
        if stream_id in CANCEL_FLAGS and CANCEL_FLAGS[stream_id].is_set():
            return

        profile_home = _get_profile_home(session.profile)
        core_path = profile_home / 'sessions' / f'session_{session.session_id}.json'

        _lock_ctx = agent_lock if agent_lock is not None else contextlib.nullcontext()
        with _lock_ctx:
            _apply_core_sync_or_error_marker(
                session,
                core_path,
                stream_id_for_recheck=stream_id,
                require_stream_dead=False,
            )
    except Exception:
        logger.exception(
            "_last_resort_sync_from_core failed for session %s",
            getattr(session, 'session_id', '?'),
        )


def _attempt_credential_self_heal(
    provider_id, session_id, _agent_lock_ref,
):
    """Try to silently refresh credentials after a 401/auth error (#1401).

    Returns a new ``(agent, rt_dict)`` tuple on success so the caller can
    retry the conversation.  Returns ``None`` when self-heal is not
    applicable (e.g. auth.json unchanged, provider unresolvable).

    Steps:
    1. Re-read ``~/.intellect/auth.json`` to pick up fresh credentials that
       may have been written by a concurrent ``intellect model`` CLI invocation.
    2. Evict the session's cached agent so it is rebuilt with fresh keys.
    3. Evict the provider's credential-pool cache entry.
    4. Re-resolve the runtime provider.
    5. Return a new agent + resolved-provider dict (the caller must
       re-invoke ``run_conversation`` with these).
    """
    try:
        from api.oauth import (
            read_auth_json,
            resolve_runtime_provider_with_anthropic_env_lock,
        )
        from api.config import (
            _evict_session_agent,
            invalidate_credential_pool_cache,
        )
        from intellect_cli.runtime_provider import resolve_runtime_provider

        # 1. Re-read auth.json (triggers a fresh credential scan)
        _fresh_auth = read_auth_json()
        if not _fresh_auth:
            logger.debug('[webui] self-heal: auth.json empty or missing, skipping')
            return None

        # 2. Evict the cached agent for this session (all member-scoped keys)
        _evict_session_agent(session_id)

        # 3. Invalidate the credential pool for this provider
        invalidate_credential_pool_cache(provider_id)

        # 4. Re-resolve runtime provider with fresh credentials
        _new_rt = resolve_runtime_provider_with_anthropic_env_lock(
            resolve_runtime_provider,
            requested=provider_id,
        )

        logger.info(
            '[webui] self-heal: credential refresh succeeded for provider=%s session=%s',
            provider_id, session_id,
        )
        return _new_rt
    except Exception as _heal_err:
        logger.warning(
            '[webui] self-heal: failed for provider=%s session=%s: %s',
            provider_id, session_id, _heal_err,
        )
        return None


def _agent_cache_api_key_sig(resolved_api_key, credential_pool) -> str:
    """Return the cache-signature component for runtime credentials.

    Credential-pool providers can legitimately hand WebUI a different runtime
    token on each request (round-robin pools, OAuth refresh, auth self-heal).
    The AIAgent object is also where cross-turn memory-provider state lives, so
    using the volatile token itself in the cache signature silently defeats the
    per-session agent cache and drops warmed Hindsight prefetch results.
    """
    if credential_pool is not None:
        return 'credential-pool'
    import hashlib as _hashlib
    return _hashlib.sha256((resolved_api_key or '').encode()).hexdigest()[:16]


def _refresh_cached_agent_runtime(agent, agent_kwargs: dict) -> bool:
    """Refresh volatile runtime credentials on a reused cached AIAgent.

    The cache key intentionally ignores credential-pool token churn, but the
    cached agent's LLM client still needs the latest selected/refreshed runtime
    key. Keep long-lived provider/session state (memory prefetch, turn counters,
    tool state) while swapping only the runtime credential/client.
    """
    if agent is None or not isinstance(agent_kwargs, dict):
        return False

    new_pool = agent_kwargs.get('credential_pool')
    if new_pool is not None:
        try:
            agent._credential_pool = new_pool
        except Exception:
            pass

    new_key = agent_kwargs.get('api_key') or ''
    if not new_key:
        return True

    new_base = agent_kwargs.get('base_url') or getattr(agent, 'base_url', '') or ''
    if getattr(agent, '_fallback_activated', False):
        # Avoid mixing a refreshed primary credential into a live fallback
        # runtime. Rebuilding is safer than mutating a fallback-active agent
        # whose restore/cooldown state has not run yet for this turn.
        return False

    if new_key == (getattr(agent, 'api_key', '') or ''):
        _refresh_cached_agent_primary_runtime_snapshot(agent)
        return True

    try:
        if getattr(agent, 'api_mode', None) == 'anthropic_messages':
            # Native Anthropic-style clients have their own construction path;
            # switch_model() already handles token/client refresh there.
            if hasattr(agent, 'switch_model'):
                agent.switch_model(
                    agent_kwargs.get('model') or getattr(agent, 'model', None),
                    agent_kwargs.get('provider') or getattr(agent, 'provider', None),
                    api_key=new_key,
                    base_url=new_base,
                    api_mode=agent_kwargs.get('api_mode') or getattr(agent, 'api_mode', ''),
                )
                return True
            return False

        if not hasattr(agent, '_client_kwargs') or not hasattr(agent, '_replace_primary_openai_client'):
            # Test/fake-agent fallback: keep metadata accurate even if no real
            # OpenAI client exists to rebuild.
            agent.api_key = new_key
            if new_base:
                agent.base_url = new_base
            _refresh_cached_agent_primary_runtime_snapshot(agent)
            return True

        client_kwargs = dict(getattr(agent, '_client_kwargs', {}) or {})
        client_kwargs['api_key'] = new_key
        if new_base:
            client_kwargs['base_url'] = new_base
        agent._client_kwargs = client_kwargs
        agent.api_key = new_key
        if new_base:
            agent.base_url = new_base
        if hasattr(agent, '_apply_client_headers_for_base_url'):
            agent._apply_client_headers_for_base_url(agent.base_url)
        rebuilt = bool(agent._replace_primary_openai_client(reason='webui_credential_refresh'))
        if rebuilt:
            _refresh_cached_agent_primary_runtime_snapshot(agent)
        return rebuilt
    except Exception as _exc:
        logger.debug('[webui] Failed to refresh cached agent runtime credentials: %s', _exc)
        return False


def _refresh_cached_agent_primary_runtime_snapshot(agent) -> None:
    """Keep AIAgent's primary-runtime snapshot aligned with refreshed creds.

    Long-lived AIAgent instances use `_primary_runtime` to restore the preferred
    provider after fallback/transport recovery. If WebUI refreshes a cached
    agent's runtime token but leaves that snapshot stale, a later restore can
    resurrect the old credential and undo the refresh.
    """
    rt = getattr(agent, '_primary_runtime', None)
    if not isinstance(rt, dict):
        return

    base_url = getattr(agent, 'base_url', rt.get('base_url'))
    api_key = getattr(agent, 'api_key', rt.get('api_key', ''))
    client_kwargs = dict(getattr(agent, '_client_kwargs', None) or rt.get('client_kwargs', {}) or {})

    rt['base_url'] = base_url
    rt['api_key'] = api_key
    rt['client_kwargs'] = client_kwargs

    # The default context compressor usually tracks the primary runtime too;
    # keep both the live compressor fields and the fallback-restoration
    # snapshot aligned when those attributes exist.
    cc = getattr(agent, 'context_compressor', None)
    if cc is not None:
        if hasattr(cc, 'base_url'):
            cc.base_url = base_url
        if hasattr(cc, 'api_key'):
            cc.api_key = api_key
        if 'compressor_base_url' in rt:
            rt['compressor_base_url'] = getattr(cc, 'base_url', base_url)
        if 'compressor_api_key' in rt:
            rt['compressor_api_key'] = getattr(cc, 'api_key', api_key)
    else:
        if 'compressor_base_url' in rt:
            rt['compressor_base_url'] = base_url
        if 'compressor_api_key' in rt:
            rt['compressor_api_key'] = api_key

    if getattr(agent, 'api_mode', None) == 'anthropic_messages':
        if hasattr(agent, '_anthropic_api_key'):
            rt['anthropic_api_key'] = getattr(agent, '_anthropic_api_key')
        if hasattr(agent, '_anthropic_base_url'):
            rt['anthropic_base_url'] = getattr(agent, '_anthropic_base_url')
        if hasattr(agent, '_is_anthropic_oauth'):
            rt['is_anthropic_oauth'] = getattr(agent, '_is_anthropic_oauth')


def _resolve_runtime_credentials(model, model_provider):
    """Resolve API key and base URL for the given model/provider.

    Uses the same credential resolution pipeline as the Python AIAgent
    path (``resolve_runtime_provider_with_anthropic_env_lock``) so the
    Rust subprocess receives identical credentials.

    Falls back to provider-specific environment variables when the
    Anthropic-specific resolver returns empty (e.g. for DeepSeek,
    OpenAI, etc.).
    """
    resolved = {}
    try:
        from api.config import _thread_ctx
        _session_env = dict(getattr(_thread_ctx, "env", {}) or {})
    except Exception:
        _session_env = {}
    try:
        from intellect_cli.runtime_provider import resolve_runtime_provider
        from api.oauth import (
            resolve_runtime_provider_with_anthropic_env_lock,
        )

        resolved = resolve_runtime_provider_with_anthropic_env_lock(
            resolve_runtime_provider,
            requested=model_provider,
            target_model=model,
        )
    except Exception:
        logger.debug(
            "Runtime provider resolution failed for model=%s provider=%s, "
            "falling back to env vars",
            model, model_provider, exc_info=True,
        )

    env = {}
    # Primary: resolved credentials from the runtime provider pipeline.
    if resolved.get("api_key"):
        env["AGENT_API_KEY"] = str(resolved["api_key"])
    if resolved.get("base_url"):
        env["AGENT_BASE_URL"] = str(resolved["base_url"])
    if resolved.get("model"):
        env["AGENT_MODEL"] = str(resolved["model"])

    # Fallback: map provider-specific env vars → Rust-friendly names.
    # The Rust binary only reads AGENT_API_KEY / OPENAI_API_KEY.
    # Provider env vars (DEEPSEEK_API_KEY, etc.) are invisible to it.
    if not env.get("AGENT_API_KEY"):
        provider_env_map = {
            "deepseek": "DEEPSEEK_API_KEY",
            "openai": "OPENAI_API_KEY",
            "anthropic": "ANTHROPIC_API_KEY",
            "google": "GOOGLE_API_KEY",
            "gemini": "GEMINI_API_KEY",
            "groq": "GROQ_API_KEY",
            "xai": "XAI_API_KEY",
            "mistral": "MISTRAL_API_KEY",
            "cohere": "COHERE_API_KEY",
            # Providers added for #1507 — the Rust agent subprocess needs
            # AGENT_API_KEY set to the correct provider-specific env var
            # so its PROVIDER_REGISTRY lookup can find credentials.
            "zai": "GLM_API_KEY",
            "kimi-coding": "KIMI_API_KEY",
            "minimax": "MINIMAX_API_KEY",
            "minimax-cn": "MINIMAX_CN_API_KEY",
            "xiaomi": "XIAOMI_API_KEY",
            "volcengine": "VOLCENGINE_API_KEY",
            "volcengine-coding-plan": "VOLCENGINE_CODING_PLAN_API_KEY",
            "volcengine-agent-plan": "VOLCENGINE_AGENT_PLAN_API_KEY",
            "opencode-zen": "OPENCODE_ZEN_API_KEY",
            "opencode-go": "OPENCODE_GO_API_KEY",
            "nvidia": "NVIDIA_API_KEY",
            "lmstudio": "LM_API_KEY",
            "mistralai": "MISTRAL_API_KEY",
            "x-ai": "XAI_API_KEY",
            "openrouter": "OPENROUTER_API_KEY",
            # Model-prefix aliases — some providers use model IDs that
            # don't share the provider slug (e.g. glm-5.2 belongs to zai,
            # kimi-k2.6 belongs to kimi-coding).  The model-prefix
            # fallback in the candidate loop below splits the model name
            # on the first "-", so these entries let a model like
            # "glm-5.2" resolve to GLM_API_KEY.
            "glm": "GLM_API_KEY",
            "kimi": "KIMI_API_KEY",
            "mimo": "XIAOMI_API_KEY",
        }
        provider_key = (
            str(model_provider or "").strip().lower()
            if model_provider
            else ""
        )
        # Also try model name prefix (e.g. "deepseek-v4-pro" → "deepseek")
        model_prefix = str(model or "").split("-")[0].split("/")[0].strip().lower()
        # Fall back to config.yaml's model.provider when the session didn't
        # carry one (e.g. session created from config default before #1507).
        config_provider = ""
        if not provider_key:
            try:
                from api.config import get_config
                _cfg = get_config()
                _m = _cfg.get("model", {}) if isinstance(_cfg.get("model"), dict) else {}
                config_provider = str(_m.get("provider") or "").strip().lower()
            except Exception:
                pass

        for candidate in (provider_key, model_prefix, config_provider):
            if candidate in provider_env_map:
                env_var = provider_env_map[candidate]
                api_key = str(
                    _session_env.get(env_var) or os.environ.get(env_var, "")
                ).strip()
                if api_key:
                    env["AGENT_API_KEY"] = api_key
                    break

    if not env.get("AGENT_BASE_URL"):
        # Provider-specific base URLs.  Only set when the user has
        # explicitly configured a non-default endpoint.  The Rust binary
        # knows the correct defaults (e.g. api.deepseek.com for DeepSeek).
        provider_base_map = {
            "deepseek": ("DEEPSEEK_BASE_URL",),
            "openai": ("OPENAI_BASE_URL",),
        }
        candidates = provider_base_map.get(
            str(model_provider or "").strip().lower(), ()
        )
        for env_var in candidates:
            base = str(
                _session_env.get(env_var) or os.environ.get(env_var, "")
            ).strip()
            if base:
                env["AGENT_BASE_URL"] = base
                break

    # Propagate per-run profile/session context to subprocess backends without
    # mutating process-global os.environ.
    for _key in (
        "INTELLECT_HOME",
        "TERMINAL_CWD",
        "INTELLECT_EXEC_ASK",
        "INTELLECT_SESSION_KEY",
        "INTELLECT_SESSION_ID",
        "INTELLECT_SESSION_PLATFORM",
    ):
        _val = _session_env.get(_key)
        if _val and _key not in env:
            env[_key] = str(_val)

    return env


def _apply_member_inference_identity(env: dict, member_id) -> str | None:
    """Swap the shared static key for the member's own IdP token (B5).

    Only active when ``members.inference.identity_mode`` is ``token`` or
    ``require``.  Returns a user-facing error message when ``mode=require``
    cannot identify the member; returns ``None`` otherwise (``token`` mode
    falls back to the shared key, never silently in ``require``).
    """
    if not member_id:
        return None
    try:
        from api.members import resolve_member_inference_credentials

        result = resolve_member_inference_credentials(member_id)
    except Exception:
        logger.warning("member inference identity resolution failed", exc_info=True)
        # Fail closed in require mode: an unexpected error must not silently
        # fall back to the shared key.
        try:
            from api.members import _inference_settings

            if _inference_settings().get("mode") == "require":
                return "登录身份校验失败，请重新使用统一身份认证登录"
        except Exception:
            pass
        return None
    if result.get("use_token"):
        env["AGENT_API_KEY"] = result["access_token"]
        env["AGENT_BASE_URL"] = result["base_url"]
        return None
    mode = result.get("mode")
    status = str(result.get("status") or "")
    if mode == "require":
        return f"登录身份已失效，请重新使用统一身份认证登录（{status}）"
    if mode == "token" and status not in ("not_included", "no_login_provider"):
        logger.warning(
            "member inference identity unavailable (member=%s status=%s); "
            "falling back to the shared API key",
            member_id,
            status,
        )
    return None

# ── Persistent Rust bridge helpers ───────────────────────────────────

_RUST_BRIDGE_LOCK = threading.Lock()
_RUST_BRIDGE_CACHE: "OrderedDict[str, RustAgentBridge]" = OrderedDict()
_BRIDGE_CACHE_MAX = 8


def _rust_bridge_init_lock():
    """Return the module-level bridge lock (lazy import-safe)."""
    return _RUST_BRIDGE_LOCK


def _rust_bridge_init_cache():
    """Return the module-level bridge cache (lazy import-safe)."""
    return _RUST_BRIDGE_CACHE


def _evict_lru_bridge(cache: dict, lock, max_size: int) -> None:
    """Evict the least-recently-used bridge if cache exceeds max_size."""
    if len(cache) < max_size:
        return
    # Pop the first key (oldest insertion order — Python 3.7+ dicts are ordered)
    for key in list(cache.keys()):
        old = cache.pop(key, None)
        if old is not None:
            try:
                old.stop()
            except Exception:
                pass
        break  # only evict one


def _evict_session_bridges(cache, lock, session_id) -> int:
    """Stop and drop every cached bridge belonging to *session_id*.

    Returns the number of bridges stopped.

    A bridge outlives an abandoned turn: its reader thread stays blocked in
    ``readline()`` on the shared stdout pipe until the subprocess exits.  If
    the next turn reuses that bridge, two reader threads race for the same
    lines and each delivers whatever it grabbed to its own ``on_event`` — so
    events land in the wrong run journal (observed: two turns' journals
    sharing tool ids, one holding the other's final answer).  Killing the
    subprocess is what makes the stale reader exit (stdout EOF), so a bridge
    that outlived its turn must never be reused.

    The cache and lock are passed in rather than read from module globals so
    callers can use the handles they already resolved (and tests can inject
    a fake cache).
    """
    stopped = 0
    with lock:
        for key in list(cache.keys()):
            if key.startswith(str(session_id) + ":"):
                old = cache.pop(key, None)
                if old is not None:
                    stopped += 1
                    try:
                        old.stop()
                    except Exception:
                        pass
    return stopped


def cleanup_rust_bridge(session_id: str) -> None:
    """Stop and remove persistent Rust bridges for a session.

    Called when a session is deleted or closed.  Removes all cache
    entries whose key starts with the given session_id (handles
    model-switch entries).
    """
    _evict_session_bridges(_RUST_BRIDGE_CACHE, _RUST_BRIDGE_LOCK, session_id)


def _resolve_rag_service_credentials() -> tuple[str, str, str]:
    """Resolve direct intellect-rag service credentials for the Rust subprocess."""
    base_url = str(os.environ.get("INTELLECT_RAG_SERVICE_URL") or os.environ.get("RAG_SERVICE_URL") or "").strip()
    api_key = str(os.environ.get("INTELLECT_RAG_API_KEY") or "").strip()
    tenant_id = str(os.environ.get("INTELLECT_TENANT_ID") or "").strip()
    try:
        from api.intellect_home import resolve_active_intellect_home
        from importlib import import_module

        home = resolve_active_intellect_home()
        cfg_mod = import_module("plugins.rag.intellect-rag.config")
        cfg = cfg_mod.load_config(home)
        server = cfg.get("server", {}) if isinstance(cfg, dict) else {}
        base_url = (
            str(server.get("base_url") or "").strip()
            or base_url
        )
        api_key = (
            str(server.get("api_key") or "").strip()
            or api_key
        )
        tenant_id = (
            str(cfg.get("tenant_id") or "").strip()
            or tenant_id
        )
    except Exception:
        logger.debug("Failed to resolve RAG service credentials", exc_info=True)
    return base_url, api_key, tenant_id


# ── Persistent Python-agent bridge (方案 A) helpers ───────────────────
# The compiled `intellect-agent` binary runs a stdio JSON-RPC service that
# mirrors the Rust protocol.  We cache these bridges per (session, model,
# provider) exactly like the Rust ones, in a separate cache so a python
# backend never collides with a rust backend on the same session key.

_PYTHON_BRIDGE_LOCK = threading.Lock()
_PYTHON_BRIDGE_CACHE: "OrderedDict[str, object]" = OrderedDict()


def _python_bridge_init_lock():
    return _PYTHON_BRIDGE_LOCK


def _python_bridge_init_cache():
    return _PYTHON_BRIDGE_CACHE


def cleanup_python_bridge(session_id: str) -> None:
    """Stop and remove persistent Python-agent bridges for a session."""
    _evict_session_bridges(_PYTHON_BRIDGE_CACHE, _PYTHON_BRIDGE_LOCK, session_id)


# ── Timed-out turn recovery ────────────────────────────────────────────
# A stalled stream used to end with a bare "backend did not respond" marker,
# discarding everything the turn had already produced.  In observed runs the
# run journal held thousands of streamed tokens and tool cards by that point
# — and in at least one case a *complete* answer that the backend emitted
# moments after the WebUI gave up.  So salvage the visible output first, then
# label the turn with the timeout reason plus the evidence needed to tell
# "backend hung" apart from "backend is still working, it is just silent".
_TIMEOUT_CAUSE_HINTS = {
    'idle': (
        'The backend emitted no events for the whole idle window. Long '
        'silences here are expected while the model composes large '
        'tool-call arguments or reasons internally, because those deltas '
        'are not forwarded as stream events.'
    ),
    'total': (
        'The turn hit the absolute wall-clock cap and was abandoned even '
        'though events were still arriving.'
    ),
}


def _salvage_partial_output_for_timeout(session, stream_id) -> bool:
    """Append journaled visible output for a timed-out stream. Best effort.

    Reuses the same run-journal recovery path used for interrupted turns, so
    recovered rows are tagged ``_recovered_from_run_journal`` and carry the
    stream id they came from.
    """
    if session is None or not stream_id:
        return False
    try:
        from api.models import _append_journaled_partial_output
        # dedupe_existing mirrors the lazy-retry path: if a repair pass already
        # materialized these rows, reuse them instead of appending a duplicate
        # copy of the partial output.
        return bool(_append_journaled_partial_output(
            session, stream_id, dedupe_existing=True,
        ))
    except Exception:
        logger.debug(
            "Timeout salvage failed for stream %s", stream_id, exc_info=True,
        )
        return False


def _timeout_marker_content(
    *,
    agent_label: str,
    reason: str,
    salvaged: bool,
    last_event_type: str,
    last_event_age,
    elapsed_total,
    backend_alive,
) -> str:
    """Build the assistant marker for a timed-out turn.

    Keeps the original headline and reason sentence intact (frontends and
    logs key off them) and appends the diagnostics that make the timeout
    actionable.
    """
    parts = [
        f"**{agent_label} timed out.**\n\n",
        f"The backend did not respond within the time limit ({reason}).",
    ]
    if salvaged:
        parts.append(
            "\n\nThe output above was recovered from the run journal — it is "
            "everything this turn had streamed before the timeout, so it may "
            "be incomplete."
        )
    hint = _TIMEOUT_CAUSE_HINTS.get(
        'total' if 'wall-clock' in reason else 'idle',
    )
    if hint:
        parts.append(f"\n\n{hint}")

    details = []
    if last_event_type:
        if isinstance(last_event_age, (int, float)):
            details.append(
                f"last event was `{last_event_type}` {last_event_age:.0f}s ago"
            )
        else:
            details.append(f"last event was `{last_event_type}`")
    else:
        details.append("no events arrived at all for this turn")
    if isinstance(elapsed_total, (int, float)):
        details.append(f"turn had been running {elapsed_total:.0f}s")
    details.append(
        "backend process is still running"
        if backend_alive
        else "backend process is no longer running"
    )
    parts.append("\n\nDiagnostics: " + "; ".join(details) + ".")
    if backend_alive:
        parts.append(
            " The turn was cancelled, but a silent backend can still be "
            "working — re-running the request may duplicate its side effects."
        )
    return "".join(parts)


def _run_agent_streaming_rust(
    session_id,
    msg_text,
    model,
    model_provider,
    stream_id,
    q,
    member_id=None,
    member_team_id=None,
    member_project_id=None,
    ephemeral=False,
    workspace=None,
    attachments=None,
    extra_context="",
    knowledge_base_ids=None,
):
    """Run agent via Rust backend (intellect-agent-rust), SSE events to *q*.

    Each turn spawns a fresh Rust subprocess.  Multi-turn conversation
    history is passed via ``session.create`` ``messages`` so the Rust
    backend can restore previous context.

    .. note::

       *workspace* and *attachments* are accepted for signature parity
       with ``_run_agent_streaming_remote`` but not yet consumed in the
       Rust path.  The Rust backend does not currently support multimodal
       image attachments or workspace-context prefix injection.
    """
    from api.agent_bridge import RustAgentBridge

    import sys as _sys
    _sys.stderr.write(f"[rust-stream] _run_agent_streaming_rust START session={session_id} stream={stream_id}\n")
    _sys.stderr.flush()

    # ── Persistent bridge cache ──────────────────────────────────────
    # Reuse the Rust binary + MCP server across turns.  Keyed by
    # (session_id, model, provider) so model switches get fresh creds.
    # Capped at 8 bridges with LRU eviction to bound memory.
    _RUST_BRIDGE_LOCK = _rust_bridge_init_lock()
    _bridge_cache = _rust_bridge_init_cache()

    # Resolve runtime credentials from webui config for the Rust subprocess.
    try:
        extra_env = _resolve_runtime_credentials(model, model_provider)
    except Exception:
        logger.exception(
            "_resolve_runtime_credentials failed for model=%s provider=%s",
            model, model_provider,
        )
        extra_env = {}
    identity_error = _apply_member_inference_identity(extra_env, member_id)
    if identity_error:
        _write_to_queue(q, {"type": "error", "message": identity_error})
        _write_to_queue(q, {"type": "done", "text": ""})
        return

    # ── Python 源码根由 Rust agent 自行解析（分离原则）──────────────────
    # 工具层包的位置属于 Rust agent 的运行时契约，由
    # `intellect_config::find_python_src_root()` 负责：先读
    # INTELLECT_PYTHON_SRC_ROOT，再回退镜像内路径。WebUI 不再探测另一仓的
    # 源码树，也不注入该变量；算子显式配置的环境变量会经
    # RustAgentBridge.start() 的 os.environ 继承原样传下去。

    # Get or create a persistent bridge, keyed by session+model+provider.
    _bridge_key = f"{session_id}:{model or ''}:{model_provider or ''}"
    with _RUST_BRIDGE_LOCK:
        bridge = _bridge_cache.get(_bridge_key)
        if bridge is not None and bridge.is_running:
            _bridge_cache.move_to_end(_bridge_key)  # bump LRU position
            _sys.stderr.write(f"[rust-stream] reusing persistent bridge key={_bridge_key[:40]}\n")
            _sys.stderr.flush()
        else:
            # Dead bridge or first use — create fresh one, evict if full.
            if bridge is not None:
                try: bridge.stop()
                except Exception: pass
            bridge = RustAgentBridge()
            _evict_lru_bridge(_bridge_cache, _RUST_BRIDGE_LOCK, max_size=_BRIDGE_CACHE_MAX)
            _bridge_cache[_bridge_key] = bridge

    # Start if needed (first use or dead bridge restart).
    if not bridge.is_running:
        try:
            bridge.start(extra_env=extra_env or None)
        except RuntimeError as e:
            _write_to_queue(q, {"type": "error", "message": f"Rust agent start failed: {e}"})
            _write_to_queue(q, {"type": "done", "text": ""})
            with _RUST_BRIDGE_LOCK:
                _bridge_cache.pop(_bridge_key, None)
            # Clean up session state so the frontend doesn't stay stuck
            # on "Waiting on model" after a bridge start failure.
            if not ephemeral and session_id:
                try:
                    from api.models import get_session as _get_session
                    _s = _get_session(session_id)
                    _s.active_stream_id = None
                    _s.pending_user_message = None
                    _s.pending_attachments = []
                    _s.pending_started_at = None
                    _s.save()
                except Exception:
                    pass
            return

    # ── Run journal ────────────────────────────────────────────────────
    # Mirrors the Python path (L3854): records every SSE event so the
    # frontend can replay after reconnect and detect terminal state.
    try:
        run_journal = RunJournalWriter(session_id, stream_id)
    except Exception:
        logger.debug(
            "Failed to initialize run journal for stream %s", stream_id,
            exc_info=True,
        )
        run_journal = None

    def _put(event_name: str, data: dict) -> None:
        """Write an SSE event to the queue *and* the run journal."""
        if run_journal is not None:
            try:
                journaled = run_journal.append_sse_event(event_name, data)
                event_id = (
                    (journaled or {}).get("event_id")
                    if isinstance(journaled, dict)
                    else None
                )
                if event_id:
                    STREAM_LAST_EVENT_ID[stream_id] = event_id
            except Exception:
                logger.debug(
                    "Failed to append run journal event %s for stream %s",
                    event_name, stream_id, exc_info=True,
                )
        # Ensure the data dict has a "type" field so _write_to_queue
        # emits the correct SSE event name.  Some callers (done event)
        # pass data without a "type" key.
        if "type" not in data:
            data = dict(data, type=event_name)
        _write_to_queue(q, data)

    # Used to block until the reader daemon thread processes the final
    # response line, so we don't kill the subprocess mid-stream.
    streaming_done = threading.Event()
    # Collect the raw message.complete event for session persistence.
    _completed: dict = {}
    # Last backend error text (from "error" events), so the persisted error
    # marker can carry the real cause instead of a generic placeholder.
    _backend_error: list = [""]

    try:
        mc = _build_member_context(member_id, member_team_id, member_project_id)

        create_params: dict = {
            "session_id": session_id,
            "model": model,
            "source": "webui",
        }
        if mc is not None:
            create_params["member_context"] = mc
        # PR-5(D1):恒发 rag 对象(与 remote 路径一致);直连凭据仅在
        # 配置可用时携带,Rust 侧有自己的凭据解析链兜底。
        rag_scope = _resolve_session_rag_scope(session_id)
        rag_service_url, rag_api_key, rag_tenant_id = _resolve_rag_service_credentials()
        create_params["rag"] = {
            "enabled": True,
            "knowledge_base_ids": list(knowledge_base_ids or []),
            "service_url": rag_service_url,
            "api_key": rag_api_key,
            "tenant_id": rag_tenant_id,
        }
        if rag_scope:
            create_params["rag"]["scope"] = rag_scope

        # Pass resolved credentials to the Rust `session.create` handler.
        # This takes highest priority in Rust's credential resolution chain
        # (above config.yaml and PROVIDER_REGISTRY env vars).
        if extra_env:
            if "AGENT_API_KEY" in extra_env:
                create_params["api_key"] = extra_env["AGENT_API_KEY"]
            if "AGENT_BASE_URL" in extra_env:
                create_params["base_url"] = extra_env["AGENT_BASE_URL"]
            if "AGENT_MODEL" in extra_env:
                create_params["model"] = extra_env["AGENT_MODEL"]

        # Pass previous-turn history so multi-turn context survives
        # across ephemeral Rust processes.
        if not ephemeral:
            from api.models import get_session as _get_session
            s = _get_session(session_id)
            history = list(s.messages) if s.messages else []
            if history:
                create_params["messages"] = history

            # Persist the user message NOW — before streaming starts.
            # If we wait, the session recovery mechanism (which runs on
            # any concurrent get_session call) sees an empty session
            # with run journal events and appends _recovered_from_run_journal
            # duplicates that corrupt the message order.
            pending = getattr(s, "pending_user_message", None)
            if pending:
                already = any(
                    isinstance(m, dict) and m.get("role") == "user"
                    and m.get("content") == pending
                    for m in s.messages[-8:]
                )
                if not already:
                    s.messages.append(
                        {"role": "user", "content": pending}
                    )
                s.pending_user_message = None
                s.pending_attachments = []
                s.pending_started_at = None
                s.save()
        else:
            s = None

        _sys.stderr.write(f"[rust-stream] calling session.create session={session_id}\n")
        _sys.stderr.flush()
        bridge.get_result("session.create", create_params)
        _sys.stderr.write(f"[rust-stream] session.create OK, starting run_turn session={session_id}\n")
        _sys.stderr.flush()

        run_turn_params: dict = {
            "session_id": session_id,
            "message": (extra_context + "\n\n" if extra_context else "") + msg_text,
        }
        if mc is not None:
            run_turn_params["member_context"] = mc

        # ── Liveness-based timeout tracking ──────────────────────────
        # Instead of a single hardcoded 300s timeout that kills long
        # agent runs (e.g. delegate_task chains taking 6+ min), use
        # an idle-timeout: reset the deadline every time we receive an
        # event from the Rust side.  The total wall-clock is also
        # capped to prevent runaway loops.
        _last_event_time = [time.time()]  # mutable so on_event can write
        # Last event kind, so a timeout can say what the run was doing
        # instead of only how long it had been quiet.
        _last_event_kind = [""]
        # Read idle timeout from config, with bounded fallback.
        # Mirrors _clarify_timeout_seconds() pattern.
        # 0 or negative disables the idle timeout (only total cap applies).
        try:
            from api.config import get_config
            _IDLE_TIMEOUT = int(get_config().get("agent", {}).get(
                "rust_streaming_idle_timeout", 300))
        except Exception:
            _IDLE_TIMEOUT = 300
        _TOTAL_TIMEOUT = 1800     # absolute wall-clock cap (30 min)
        _start_time = time.time()

        def on_event(raw_event: dict) -> None:
            _sys.stderr.write(f"[rust-stream] on_event type={raw_event.get('type')} sess={session_id[:12]}\n")
            _sys.stderr.flush()
            # Bump the liveness deadline on every event
            _last_event_time[0] = time.time()
            _last_event_kind[0] = str(raw_event.get("type") or "")
            if raw_event.get("type") == "message.complete":
                _completed["raw"] = raw_event
                # Build done event matching Python path format (L6323):
                #   put('done', {'session': redact_session_data(raw_session), 'usage': usage})
                if s is not None:
                    try:
                        display = list(s.messages) if s.messages else []
                        assistant = raw_event.get("text", "")
                        if assistant:
                            display = display + [
                                {"role": "assistant", "content": assistant}
                            ]
                        _saved = s.messages
                        s.messages = display
                        try:
                            done_data = {
                                "session": s.compact() | {"messages": display},
                                "usage": {
                                    "input": raw_event.get("usage", {}).get("input", 0),
                                    "output": raw_event.get("usage", {}).get("output", 0),
                                },
                            }
                        finally:
                            s.messages = _saved
                        _put("done", done_data)
                        return
                    except Exception:
                        logger.exception(
                            "RustAgentBridge: failed to build done event "
                            "for stream=%s", stream_id,
                        )
            if raw_event.get("type") == "error":
                # 评审 P2-5:该文本会持久化进 session 文件,而
                # redact_session_data 只作用于响应层 —— 落盘前先脱敏。
                _backend_error[0] = _redact_text(str(raw_event.get("message") or ""))
            # Non-complete events: forward via SSE
            sse = _to_sse_event(raw_event)
            logger.debug(
                "RustAgentBridge: SSE event type=%s -> queue=%s",
                sse.get("type", "?"), stream_id,
            )
            _put(sse.get("type", "message"), sse)

        def on_done() -> None:
            _sys.stderr.write(f"[rust-stream] on_done called session={session_id[:12]}\n")
            _sys.stderr.flush()
            streaming_done.set()

        # ── Wire up clarify handler ──────────────────────────────────
        # When the Rust agent calls the clarify tool, it sends a
        # clarify_request event on stdout.  The bridge intercepts it,
        # calls this handler (which blocks for user input), and writes
        # the response back to stdin.
        def _clarify_bridge_handler(clarify_id, question, choices):
            from api.clarify import submit_pending, clear_pending
            timeout = _clarify_timeout_seconds()
            data = {
                "question": str(question or ""),
                "choices_offered": [str(c) for c in (choices or [])],
                "session_id": session_id,
                "kind": "clarify",
                "requested_at": time.time(),
                "timeout_seconds": timeout,
            }
            entry = submit_pending(session_id, data)
            _put("clarify", data)
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    clear_pending(session_id)
                    return (
                        "The user did not provide a response within the time limit. "
                        "Use your best judgement to make the choice and proceed."
                    )
                if entry.event.wait(timeout=min(1.0, remaining)):
                    return str(entry.result or "").strip()

        bridge.set_clarify_handler(_clarify_bridge_handler)

        _sys.stderr.write(f"[rust-stream] calling start_streaming session={session_id[:12]}\n")
        _sys.stderr.flush()
        bridge.start_streaming(
            "run_turn",
            params=run_turn_params,
            on_event=on_event,
            on_done=on_done,
        )
        _sys.stderr.write(f"[rust-stream] start_streaming returned, waiting for streaming_done session={session_id[:12]}\n")
        _sys.stderr.flush()

        # ── Wait with liveness-based timeout ─────────────────────────
        # Poll streaming_done every 5s.  If no event arrives for
        # _IDLE_TIMEOUT seconds, or total wall-clock exceeds
        # _TOTAL_TIMEOUT, treat it as a timeout.
        _timed_out = False
        _timeout_reason = ""
        while not streaming_done.is_set():
            elapsed_total = time.time() - _start_time
            idle_since = time.time() - _last_event_time[0]

            if elapsed_total > _TOTAL_TIMEOUT:
                _timed_out = True
                _timeout_reason = f"total wall-clock exceeded {_TOTAL_TIMEOUT}s"
                break
            if idle_since > _IDLE_TIMEOUT and _IDLE_TIMEOUT > 0:
                _timed_out = True
                _timeout_reason = f"no event for {_IDLE_TIMEOUT}s (idle timeout)"
                break

            # Wait in small increments so we can check liveness frequently
            _wait = 5
            if _IDLE_TIMEOUT > 0:
                _wait = min(_wait, _IDLE_TIMEOUT - idle_since)
            _wait = min(_wait, _TOTAL_TIMEOUT - elapsed_total)
            streaming_done.wait(timeout=max(_wait, 1))

        if _timed_out:
            _sys.stderr.write(f"[rust-stream] TIMEOUT {_timeout_reason} session={session_id[:12]}\n")
            _sys.stderr.flush()
            logger.warning(
                "RustAgentBridge: run_turn timed out for stream=%s: %s",
                stream_id, _timeout_reason,
            )
            # Capture liveness *before* we tear the bridge down: whether the
            # backend was still alive when we gave up is what tells the user
            # this turn may have had side effects.  After the eviction below
            # the process is dead by our own hand, and reporting that as
            # "no longer running" would read like it crashed on its own.
            _backend_alive_at_timeout = bridge.is_running
            # Cancel the Rust-side streaming so it doesn't keep running.
            try:
                bridge.cancel_streaming(session_id)
            except Exception:
                logger.debug("RustAgentBridge: cancel_streaming failed for %s", stream_id, exc_info=True)
            # Cancel is best-effort (a backend busy inside a long tool call
            # may not notice for a long time), and this bridge is now
            # poisoned: its reader thread is still blocked in readline() on
            # the shared stdout pipe.  Reusing it next turn would let two
            # readers race and cross-write events into each other's run
            # journals, so drop it and force a fresh process instead.
            try:
                _evict_session_bridges(_bridge_cache, _RUST_BRIDGE_LOCK, session_id)
            except Exception:
                logger.debug(
                    "RustAgentBridge: bridge eviction failed for %s",
                    session_id, exc_info=True,
                )
            # Salvage whatever this turn already streamed, so the partial
            # output is shown before the timeout marker instead of being lost.
            _salvaged = False
            if not ephemeral and s is not None:
                _salvaged = _salvage_partial_output_for_timeout(s, stream_id)
            # Persist error marker so the session shows a failure message
            if not ephemeral and s is not None:
                try:
                    from api.helpers import redact_session_data
                    s.active_stream_id = None
                    s.messages.append({
                        "role": "assistant",
                        "content": _timeout_marker_content(
                            agent_label="Rust agent",
                            reason=_timeout_reason,
                            salvaged=_salvaged,
                            last_event_type=_last_event_kind[0],
                            last_event_age=time.time() - _last_event_time[0],
                            elapsed_total=time.time() - _start_time,
                            backend_alive=_backend_alive_at_timeout,
                        ),
                        "_error": True,
                        "type": "timeout",
                    })
                    s.save()
                    display = list(s.messages)
                    raw_session = s.compact() | {"messages": display}
                    done_data = {
                        "session": redact_session_data(raw_session),
                        "usage": {},
                    }
                    _put("done", done_data)
                except Exception:
                    logger.exception(
                        "RustAgentBridge: session persistence failed for %s",
                        session_id,
                    )
                    _put("done", {"type": "done", "text": ""})
            else:
                _put("done", {"type": "done", "text": ""})
            _put("error", {"type": "error", "message": f"Rust agent timed out: {_timeout_reason}"})
            _put("stream_end", {"type": "stream_end"})
        else:
            _sys.stderr.write(f"[rust-stream] streaming_done OK session={session_id[:12]}\n")
            _sys.stderr.flush()
            # ── Persist turn ────────────────────────────────────────────
            # User message was already persisted before streaming started.
            if not ephemeral and s is not None:
                try:
                    s.active_stream_id = None

                    if _completed.get("raw"):
                        assistant_text = _completed["raw"].get("text", "")
                        if assistant_text:
                            s.messages.append(
                                {"role": "assistant", "content": assistant_text}
                            )
                    else:
                        # streaming completed but no message.complete reached
                        # (e.g. second LLM call returned error after tools).
                        # Save an error marker so the session shows feedback.
                        # Append the backend's own error text when captured
                        # (e.g. "budget exhausted: 90 iterations reached") —
                        # otherwise the real cause only lives in the journal.
                        _content = ("**Rust agent error.**\n\n"
                                    "The backend encountered an error after executing tools.")
                        if _backend_error[0]:
                            _content += f"\n\n> Backend error: {_backend_error[0]}"
                        s.messages.append({
                            "role": "assistant",
                            "content": _content,
                            "_error": True,
                        })
                    s.save()
                except Exception:
                    logger.exception(
                        "RustAgentBridge: session persistence failed for %s",
                        session_id,
                    )

            _put("stream_end", {"type": "stream_end"})
    except Exception as e:
        logger.exception("RustAgentBridge: run_turn failed for stream=%s", stream_id)
        # Unrecoverable error — clean up bridge so next turn gets a fresh one
        _evict_session_bridges(_bridge_cache, _RUST_BRIDGE_LOCK, session_id)
        if not ephemeral and 's' in locals() and s is not None:
            try:
                from api.helpers import redact_session_data
                s.active_stream_id = None
                s.messages.append({
                    "role": "assistant",
                    "content": f"**Rust agent error.**\n\n{e}",
                    "_error": True,
                })
                s.save()
                display = list(s.messages)
                raw_session = s.compact() | {"messages": display}
                done_data = {
                    "session": redact_session_data(raw_session),
                    "usage": {},
                }
                _put("done", done_data)
            except Exception:
                _put("done", {"type": "done", "text": ""})
        else:
            _put("done", {"type": "done", "text": ""})
        _put("error", {"type": "error", "message": f"Rust agent error: {e}"})
        _put("stream_end", {"type": "stream_end"})
    finally:
        # Keep the bridge alive for reuse across turns.  Only stop on
        # unrecoverable errors or when the session is explicitly closed.
        # bridge.stop() is called by handle_session_close when needed.
        # Clean up run journal side-channel (stage-364)
        STREAM_LAST_EVENT_ID.pop(stream_id, None)
        with STREAMS_LOCK:
            STREAMS.pop(stream_id, None)
            CANCEL_FLAGS.pop(stream_id, None)
        unregister_active_run(stream_id)

def _run_agent_streaming_python_binary(
    session_id,
    msg_text,
    model,
    model_provider,
    stream_id,
    q,
    member_id=None,
    member_team_id=None,
    member_project_id=None,
    ephemeral=False,
    workspace=None,
    attachments=None,
):
    """Run agent via the compiled Python binary (方案 A), SSE events to *q*.

    Spawns the Nuitka-compiled ``intellect-agent`` binary in stdio bridge
    service mode (INTELLECT_AGENT_BRIDGE=stdio) and drives it over the same
    JSON-RPC protocol as the Rust backend.  This keeps python-mode
    self-contained: the WebUI never imports run_agent.py source — it talks
    to the compiled binary, so customer images carry no proprietary source.

    Multi-turn history is restored by the binary's ``session.create``
    ``messages`` (the bridge keeps a persistent AIAgent per session) and
    via the per-turn ``run_turn`` call.
    """
    from api.agent_bridge import PythonAgentBridge

    import sys as _sys
    _sys.stderr.write(f"[pybin-stream] _run_agent_streaming_python_binary START session={session_id} stream={stream_id}\n")
    _sys.stderr.flush()

    # ── Persistent bridge cache ──────────────────────────────────────
    _PYB_LOCK = _python_bridge_init_lock()
    _bridge_cache = _python_bridge_init_cache()

    extra_env = {}
    try:
        extra_env = _resolve_runtime_credentials(model, model_provider)
    except Exception:
        logger.exception(
            "_resolve_runtime_credentials failed for model=%s provider=%s",
            model, model_provider,
        )
        extra_env = {}
    identity_error = _apply_member_inference_identity(extra_env, member_id)
    if identity_error:
        _write_to_queue(q, {"type": "error", "message": identity_error})
        _write_to_queue(q, {"type": "done", "text": ""})
        return

    # The compiled binary reads config from INTELLECT_HOME / config.yaml.
    # Credentials resolved above are passed through AGENT_* env vars and
    # session.create params (which the bridge forwards to the AIAgent).

    _bridge_key = f"{session_id}:{model or ''}:{model_provider or ''}"
    with _PYB_LOCK:
        bridge = _bridge_cache.get(_bridge_key)
        if bridge is not None and bridge.is_running:
            _bridge_cache.move_to_end(_bridge_key)  # bump LRU position
            _sys.stderr.write(f"[pybin-stream] reusing persistent bridge key={_bridge_key[:40]}\n")
            _sys.stderr.flush()
        else:
            if bridge is not None:
                try: bridge.stop()
                except Exception: pass
            bridge = PythonAgentBridge()
            _evict_lru_bridge(_bridge_cache, _PYB_LOCK, max_size=_BRIDGE_CACHE_MAX)
            _bridge_cache[_bridge_key] = bridge

    if not bridge.is_running:
        try:
            bridge.start(extra_env=extra_env or None)
        except RuntimeError as e:
            _write_to_queue(q, {"type": "error", "message": f"Python agent start failed: {e}"})
            _write_to_queue(q, {"type": "done", "text": ""})
            with _PYB_LOCK:
                _bridge_cache.pop(_bridge_key, None)
            if not ephemeral and session_id:
                try:
                    from api.models import get_session as _get_session
                    _s = _get_session(session_id)
                    _s.active_stream_id = None
                    _s.pending_user_message = None
                    _s.pending_attachments = []
                    _s.pending_started_at = None
                    _s.save()
                except Exception:
                    pass
            return

    # ── Run journal ────────────────────────────────────────────────────
    try:
        run_journal = RunJournalWriter(session_id, stream_id)
    except Exception:
        logger.debug(
            "Failed to initialize run journal for stream %s", stream_id,
            exc_info=True,
        )
        run_journal = None

    def _put(event_name: str, data: dict) -> None:
        if run_journal is not None:
            try:
                journaled = run_journal.append_sse_event(event_name, data)
                event_id = (
                    (journaled or {}).get("event_id")
                    if isinstance(journaled, dict)
                    else None
                )
                if event_id:
                    STREAM_LAST_EVENT_ID[stream_id] = event_id
            except Exception:
                logger.debug(
                    "Failed to append run journal event %s for stream %s",
                    event_name, stream_id, exc_info=True,
                )
        if "type" not in data:
            data = dict(data, type=event_name)
        _write_to_queue(q, data)

    streaming_done = threading.Event()
    _completed: dict = {}
    # Last backend error text (from "error" events), so the persisted error
    # marker can carry the real cause instead of a generic placeholder.
    _backend_error: list = [""]

    try:
        mc = _build_member_context(member_id, member_team_id, member_project_id)

        create_params: dict = {
            "session_id": session_id,
            "model": model,
            "source": "webui",
        }
        if mc is not None:
            create_params["member_context"] = mc

        # Pass resolved credentials through session.create so the bridge
        # AIAgent is configured with the runtime-selected model/creds.
        if extra_env:
            if "AGENT_API_KEY" in extra_env:
                create_params["api_key"] = extra_env["AGENT_API_KEY"]
            if "AGENT_BASE_URL" in extra_env:
                create_params["base_url"] = extra_env["AGENT_BASE_URL"]
            if "AGENT_MODEL" in extra_env:
                create_params["model"] = extra_env["AGENT_MODEL"]

        if not ephemeral:
            from api.models import get_session as _get_session
            s = _get_session(session_id)
            pending = getattr(s, "pending_user_message", None)
            if pending:
                already = any(
                    isinstance(m, dict) and m.get("role") == "user"
                    and m.get("content") == pending
                    for m in s.messages[-8:]
                )
                if not already:
                    s.messages.append(
                        {"role": "user", "content": pending}
                    )
                s.pending_user_message = None
                s.pending_attachments = []
                s.pending_started_at = None
                s.save()
        else:
            s = None

        _sys.stderr.write(f"[pybin-stream] calling session.create session={session_id}\n")
        _sys.stderr.flush()
        bridge.get_result("session.create", create_params)
        _sys.stderr.write(f"[pybin-stream] session.create OK, starting run_turn session={session_id}\n")
        _sys.stderr.flush()

        run_turn_params: dict = {
            "session_id": session_id,
            "message": msg_text,
        }
        if mc is not None:
            run_turn_params["member_context"] = mc

        _last_event_time = [time.time()]
        _last_event_kind = [""]
        try:
            from api.config import get_config
            _IDLE_TIMEOUT = int(get_config().get("agent", {}).get(
                "rust_streaming_idle_timeout", 300))
        except Exception:
            _IDLE_TIMEOUT = 300
        _TOTAL_TIMEOUT = 1800
        _start_time = time.time()

        def on_event(raw_event: dict) -> None:
            _sys.stderr.write(f"[pybin-stream] on_event type={raw_event.get('type')} sess={session_id[:12]}\n")
            _sys.stderr.flush()
            _last_event_time[0] = time.time()
            _last_event_kind[0] = str(raw_event.get("type") or "")
            if raw_event.get("type") == "message.complete":
                _completed["raw"] = raw_event
                if s is not None:
                    try:
                        display = list(s.messages) if s.messages else []
                        assistant = raw_event.get("text", "")
                        if assistant:
                            display = display + [
                                {"role": "assistant", "content": assistant}
                            ]
                        _saved = s.messages
                        s.messages = display
                        try:
                            done_data = {
                                "session": s.compact() | {"messages": display},
                                "usage": {
                                    "input": raw_event.get("usage", {}).get("input", 0),
                                    "output": raw_event.get("usage", {}).get("output", 0),
                                },
                            }
                        finally:
                            s.messages = _saved
                        _put("done", done_data)
                        return
                    except Exception:
                        logger.exception(
                            "PythonAgentBridge: failed to build done event "
                            "for stream=%s", stream_id,
                        )
            if raw_event.get("type") == "error":
                # 评审 P2-5:该文本会持久化进 session 文件,而
                # redact_session_data 只作用于响应层 —— 落盘前先脱敏。
                _backend_error[0] = _redact_text(str(raw_event.get("message") or ""))
            sse = _to_sse_event(raw_event)
            logger.debug(
                "PythonAgentBridge: SSE event type=%s -> queue=%s",
                sse.get("type", "?"), stream_id,
            )
            _put(sse.get("type", "message"), sse)

        def on_done() -> None:
            _sys.stderr.write(f"[pybin-stream] on_done called session={session_id[:12]}\n")
            _sys.stderr.flush()
            streaming_done.set()

        # ── Wire up clarify handler ──────────────────────────────────
        def _clarify_bridge_handler(clarify_id, question, choices):
            from api.clarify import submit_pending, clear_pending
            timeout = _clarify_timeout_seconds()
            data = {
                "question": str(question or ""),
                "choices_offered": [str(c) for c in (choices or [])],
                "session_id": session_id,
                "kind": "clarify",
                "requested_at": time.time(),
                "timeout_seconds": timeout,
            }
            entry = submit_pending(session_id, data)
            _put("clarify", data)
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    clear_pending(session_id)
                    return (
                        "The user did not provide a response within the time limit. "
                        "Use your best judgement to make the choice and proceed."
                    )
                if entry.event.wait(timeout=min(1.0, remaining)):
                    return str(entry.result or "").strip()

        bridge.set_clarify_handler(_clarify_bridge_handler)

        _sys.stderr.write(f"[pybin-stream] calling start_streaming session={session_id[:12]}\n")
        _sys.stderr.flush()
        bridge.start_streaming(
            "run_turn",
            params=run_turn_params,
            on_event=on_event,
            on_done=on_done,
        )
        _sys.stderr.write(f"[pybin-stream] start_streaming returned, waiting for streaming_done session={session_id[:12]}\n")
        _sys.stderr.flush()

        _timed_out = False
        _timeout_reason = ""
        while not streaming_done.is_set():
            elapsed_total = time.time() - _start_time
            idle_since = time.time() - _last_event_time[0]

            if elapsed_total > _TOTAL_TIMEOUT:
                _timed_out = True
                _timeout_reason = f"total wall-clock exceeded {_TOTAL_TIMEOUT}s"
                break
            if idle_since > _IDLE_TIMEOUT and _IDLE_TIMEOUT > 0:
                _timed_out = True
                _timeout_reason = f"no event for {_IDLE_TIMEOUT}s (idle timeout)"
                break

            _wait = 5
            if _IDLE_TIMEOUT > 0:
                _wait = min(_wait, _IDLE_TIMEOUT - idle_since)
            _wait = min(_wait, _TOTAL_TIMEOUT - elapsed_total)
            streaming_done.wait(timeout=max(_wait, 1))

        if _timed_out:
            _sys.stderr.write(f"[pybin-stream] TIMEOUT {_timeout_reason} session={session_id[:12]}\n")
            _sys.stderr.flush()
            logger.warning(
                "PythonAgentBridge: run_turn timed out for stream=%s: %s",
                stream_id, _timeout_reason,
            )
            # Capture liveness before teardown (see the Rust path above):
            # "still running when we gave up" is what warns about side effects.
            _backend_alive_at_timeout = bridge.is_running
            try:
                bridge.cancel_streaming(session_id)
            except Exception:
                logger.debug("PythonAgentBridge: cancel_streaming failed for %s", stream_id, exc_info=True)
            # See the Rust path: a timed-out bridge must not be reused, or
            # the stale reader races the next turn's reader on the shared
            # stdout pipe and cross-writes events between run journals.
            try:
                _evict_session_bridges(_bridge_cache, _PYB_LOCK, session_id)
            except Exception:
                logger.debug(
                    "PythonAgentBridge: bridge eviction failed for %s",
                    session_id, exc_info=True,
                )
            # Salvage whatever this turn already streamed, so the partial
            # output is shown before the timeout marker instead of being lost.
            _salvaged = False
            if not ephemeral and s is not None:
                _salvaged = _salvage_partial_output_for_timeout(s, stream_id)
            if not ephemeral and s is not None:
                try:
                    from api.helpers import redact_session_data
                    s.active_stream_id = None
                    s.messages.append({
                        "role": "assistant",
                        "content": _timeout_marker_content(
                            agent_label="Python agent",
                            reason=_timeout_reason,
                            salvaged=_salvaged,
                            last_event_type=_last_event_kind[0],
                            last_event_age=time.time() - _last_event_time[0],
                            elapsed_total=time.time() - _start_time,
                            backend_alive=_backend_alive_at_timeout,
                        ),
                        "_error": True,
                        "type": "timeout",
                    })
                    s.save()
                    display = list(s.messages)
                    raw_session = s.compact() | {"messages": display}
                    done_data = {
                        "session": redact_session_data(raw_session),
                        "usage": {},
                    }
                    _put("done", done_data)
                except Exception:
                    logger.exception(
                        "PythonAgentBridge: session persistence failed for %s",
                        session_id,
                    )
                    _put("done", {"type": "done", "text": ""})
            else:
                _put("done", {"type": "done", "text": ""})
            _put("error", {"type": "error", "message": f"Python agent timed out: {_timeout_reason}"})
            _put("stream_end", {"type": "stream_end"})
        else:
            _sys.stderr.write(f"[pybin-stream] streaming_done OK session={session_id[:12]}\n")
            _sys.stderr.flush()
            if not ephemeral and s is not None:
                try:
                    s.active_stream_id = None
                    if _completed.get("raw"):
                        assistant_text = _completed["raw"].get("text", "")
                        if assistant_text:
                            s.messages.append(
                                {"role": "assistant", "content": assistant_text}
                            )
                    else:
                        _content = ("**Python agent error.**\n\n"
                                    "The backend encountered an error after executing tools.")
                        if _backend_error[0]:
                            _content += f"\n\n> Backend error: {_backend_error[0]}"
                        s.messages.append({
                            "role": "assistant",
                            "content": _content,
                            "_error": True,
                        })
                    s.save()
                except Exception:
                    logger.exception(
                        "PythonAgentBridge: session persistence failed for %s",
                        session_id,
                    )
            _put("stream_end", {"type": "stream_end"})
    except Exception as e:
        logger.exception("PythonAgentBridge: run_turn failed for stream=%s", stream_id)
        _evict_session_bridges(_bridge_cache, _PYB_LOCK, session_id)
        if not ephemeral and 's' in locals() and s is not None:
            try:
                from api.helpers import redact_session_data
                s.active_stream_id = None
                s.messages.append({
                    "role": "assistant",
                    "content": f"**Python agent error.**\n\n{e}",
                    "_error": True,
                })
                s.save()
                display = list(s.messages)
                raw_session = s.compact() | {"messages": display}
                done_data = {
                    "session": redact_session_data(raw_session),
                    "usage": {},
                }
                _put("done", done_data)
            except Exception:
                _put("done", {"type": "done", "text": ""})
        else:
            _put("done", {"type": "done", "text": ""})
        _put("error", {"type": "error", "message": f"Python agent error: {e}"})
        _put("stream_end", {"type": "stream_end"})
    finally:
        STREAM_LAST_EVENT_ID.pop(stream_id, None)
        with STREAMS_LOCK:
            STREAMS.pop(stream_id, None)
            CANCEL_FLAGS.pop(stream_id, None)
        unregister_active_run(stream_id)




def _run_agent_streaming_llm_service(
    session_id,
    msg_text,
    model,
    model_provider,
    stream_id,
    q,
    member_id=None,
    member_team_id=None,
    member_project_id=None,
    ephemeral=False,
    workspace=None,
    attachments=None,
    extra_context="",
    knowledge_base_ids=None,
):
    """Run agent via Intellect Gateway LLM Service (Phase 3).

    This is the thinnest backend — it delegates chat completions directly
    to the Gateway's ``/v1/chat/completions`` endpoint and forwards SSE
    chunks to the client.  No agent loop, no tool orchestration — pure
    LLM passthrough.
    """
    import asyncio as _asyncio
    from api.llm_bridge import LlmServiceBridge

    bridge = LlmServiceBridge()

    # ── Run journal ────────────────────────────────────────────────────
    # Mirror the rust/remote paths: record every SSE event so the frontend
    # can replay after reconnect and detect terminal state.
    try:
        run_journal = RunJournalWriter(session_id, stream_id)
    except Exception:
        logger.debug(
            "Failed to initialize run journal for stream %s", stream_id,
            exc_info=True,
        )
        run_journal = None

    def _put(event_name: str, data: dict) -> None:
        """Write an SSE event to the queue *and* the run journal."""
        if run_journal is not None:
            try:
                journaled = run_journal.append_sse_event(event_name, data)
                event_id = (
                    (journaled or {}).get("event_id")
                    if isinstance(journaled, dict)
                    else None
                )
                if event_id:
                    STREAM_LAST_EVENT_ID[stream_id] = event_id
            except Exception:
                logger.debug(
                    "Failed to append run journal event %s for stream %s",
                    event_name, stream_id, exc_info=True,
                )
        if "type" not in data:
            data = dict(data, type=event_name)
        _write_to_queue(q, data)

    # ── Build multimodal message content ───────────────────────────────
    _workspace_ctx = ""
    if workspace:
        _workspace_ctx = _workspace_context_prefix(str(workspace))
    _msg_for_model = (extra_context + "\n\n" if extra_context else "") + msg_text
    _content: str | list = _workspace_ctx + _msg_for_model
    if attachments and workspace:
        _multimodal = _build_native_multimodal_message(
            _workspace_ctx, _msg_for_model, attachments, str(workspace),
        )
        _content = _multimodal  # plain text string or list of content parts

    messages = [{"role": "user", "content": _content}]

    async def _consume_async():
        full_text = ""
        async for chunk in bridge.chat_stream(messages=messages, model=model):
            if chunk.delta_content:
                full_text += chunk.delta_content
                _put("text", {"text": chunk.delta_content})
            if chunk.tool_call_delta:
                _put("tool", {"tool_call": chunk.tool_call_delta})
        if full_text:
            _put("message", {"text": full_text, "model": model})
        _put("done", {})
        _put("stream_end", {})

    def _consume():
        loop = _asyncio.new_event_loop()
        try:
            loop.run_until_complete(_consume_async())
        except Exception as e:
            logger.error(f"llm-service chat_stream error: {e}")
            _put("error", {"message": str(e)})
            _put("done", {})
            _put("stream_end", {})
        finally:
            loop.close()
            # Clean up run journal side-channel
            STREAM_LAST_EVENT_ID.pop(stream_id, None)

    # Use shared pool to avoid thread-creation overhead per chat turn.
    # Copy the current ContextVar context (profile/session scope) into the
    # shared worker thread so config/profile lookups resolve the right profile.
    import contextvars as _contextvars
    _LLM_SERVICE_POOL.submit(_contextvars.copy_context().run, _consume)


_REMOTE_WORKER_POLL_INTERVAL = 2.0
_REMOTE_WORKER_QUEUE_NOTICE_AFTER = 10.0
_REMOTE_WORKER_TOKEN_CHUNK = 400
_REMOTE_WORKER_TOKEN_DELAY = 0.015


def _run_agent_streaming_remote_worker(
    session_id,
    msg_text,
    model,
    workspace,
    stream_id,
    q,
    attachments=None,
    *,
    ephemeral=False,
    member_id=None,
    member_team_id=None,
    member_project_id=None,
    extra_context="",
    worker=None,
):
    """Run the turn on a remote Intellect worker via the kanban bridge.

    The turn is submitted as a kanban task (board + assignee = worker) on
    the upstream gateway; an intranet ``team_bridge`` gateway claims and
    executes it with its local agent. The WebUI streams progress cards and
    then the task result as a token replay — same SSE contract as the
    other backends, so the frontend needs no changes.

    v1 scope: text-only (attachments/knowledge bases are rejected with a
    clear error); the remote worker's model/toolset config applies — the
    session's model/provider settings do not travel with the task.
    """
    from api import remote_worker_bridge as rwb

    try:
        run_journal = RunJournalWriter(session_id, stream_id)
    except Exception:
        logger.debug(
            "Failed to initialize run journal for stream %s", stream_id,
            exc_info=True,
        )
        run_journal = None

    def _put(event_name: str, data: dict) -> None:
        if run_journal is not None:
            try:
                journaled = run_journal.append_sse_event(event_name, data)
                event_id = (
                    (journaled or {}).get("event_id")
                    if isinstance(journaled, dict)
                    else None
                )
                if event_id:
                    STREAM_LAST_EVENT_ID[stream_id] = event_id
            except Exception:
                logger.debug(
                    "Failed to append run journal event %s for stream %s",
                    event_name, stream_id, exc_info=True,
                )
        if "type" not in data:
            data = dict(data, type=event_name)
        _write_to_queue(q, data)

    def _persist_and_finish(assistant_content: str, *, is_error: bool = False) -> None:
        """Persist the turn and emit the terminal done/stream_end events."""
        try:
            from api.models import get_session as _get_session

            s = _get_session(session_id)
            s.active_stream_id = None
            entry: dict = {"role": "assistant", "content": assistant_content}
            if is_error:
                entry["_error"] = True
            s.messages.append(entry)
            s.save()
            display = list(s.messages)
            raw_session = s.compact() | {"messages": display}
            _put("done", {
                "session": redact_session_data(raw_session),
                "usage": {},
            })
        except Exception:
            logger.exception(
                "remote-worker turn persistence failed for %s", session_id,
            )
            _put("done", {"type": "done", "text": ""})
        _put("stream_end", {"type": "stream_end"})

    def _fail_user_visible(message: str) -> None:
        _put("error", {"message": message})
        _persist_and_finish(f"**Remote worker error.**\n\n{message}", is_error=True)

    # ── v1 scope guard: text-only ──────────────────────────────────────
    if attachments:
        _fail_user_visible(
            "远程 worker 会话暂不支持附件 — 请移除附件后重试，或切回本地执行。"
        )
        STREAM_LAST_EVENT_ID.pop(stream_id, None)
        return

    _msg_for_model = (extra_context + "\n\n" if extra_context else "") + msg_text

    # ── Persist the user message BEFORE the task leaves this host ──────
    # (same ordering rationale as the rust backend: the session-recovery
    # replay must not see a run journal without the user turn).
    try:
        from api.models import get_session as _get_session

        s = _get_session(session_id)
        pending = getattr(s, "pending_user_message", None)
        content_to_persist = pending or msg_text
        already = any(
            isinstance(m, dict) and m.get("role") == "user"
            and m.get("content") == content_to_persist
            for m in s.messages[-8:]
        )
        if not already:
            s.messages.append({"role": "user", "content": content_to_persist})
        s.pending_user_message = None
        s.pending_attachments = []
        s.pending_started_at = None
        s.save()
    except Exception:
        logger.exception(
            "remote-worker user-message persistence failed for %s", session_id,
        )

    # ── Submit the kanban task ─────────────────────────────────────────
    try:
        task = rwb.create_chat_task(
            session_id=session_id,
            message=_msg_for_model,
            worker=worker,
            member_id=member_id,
            team_id=member_team_id,
            project_id=member_project_id,
        )
    except Exception as e:
        logger.error("remote-worker task creation failed: %s", e)
        _fail_user_visible(f"任务提交失败：{e}")
        STREAM_LAST_EVENT_ID.pop(stream_id, None)
        return

    task_id = task["task_id"]
    tid = f"rw-{task_id}"
    _put("tool", {
        "name": "remote_worker",
        "preview": f"任务已提交给内网 worker「{worker}」，等待认领…",
        "tid": tid,
    })

    # ── Poll until the worker completes the task ───────────────────────
    started_at = time.time()
    deadline = started_at + 1800.0 + 60.0
    poll_member = dict(
        member_id=member_id, team_id=member_team_id, project_id=member_project_id,
    )
    saw_running = False
    queue_notice_sent = False
    last_error = ""
    result_text = ""
    terminal_status = ""

    while time.time() < deadline:
        time.sleep(_REMOTE_WORKER_POLL_INTERVAL)
        if STREAMS.get(stream_id) is None:
            # client went away; the task keeps running remotely and its
            # result remains queryable on the board
            STREAM_LAST_EVENT_ID.pop(stream_id, None)
            return
        try:
            t = rwb.get_task(task_id, **poll_member)
        except Exception as e:
            last_error = str(e)
            continue
        if not t:
            continue
        status = str(t.get("status") or "")
        if status == "running":
            if not saw_running:
                saw_running = True
                _put("tool_progress", {
                    "tool": "remote_worker",
                    "preview": "内网 worker 已认领，执行中…",
                })
            continue
        if status == "ready" and saw_running:
            # claim expired / worker crashed and the board reclaimed it
            last_error = "内网 worker 的认领已过期（任务被回收），请重试"
            break
        if status in ("blocked",):
            last_error = (
                "内网 worker 将任务标记为 blocked："
                f"{str(t.get('last_failure_error') or '未知原因')[:300]}"
            )
            terminal_status = status
            break
        if status == "done":
            result_text = str(t.get("result") or "")
            terminal_status = "done"
            break
        if status == "ready" and not saw_running and not queue_notice_sent:
            if time.time() - started_at > _REMOTE_WORKER_QUEUE_NOTICE_AFTER:
                queue_notice_sent = True
                _put("tool_progress", {
                    "tool": "remote_worker",
                    "preview": "仍在排队等待内网 worker 认领…",
                })

    if terminal_status != "done":
        _put("tool_complete", {"name": "remote_worker", "tid": tid, "ok": False})
        _fail_user_visible(last_error or "远程 worker 执行超时（30 分钟），任务仍在看板上可查")
        STREAM_LAST_EVENT_ID.pop(stream_id, None)
        return

    _put("tool_complete", {"name": "remote_worker", "tid": tid, "ok": True})

    # ── Stream the result as tokens (typewriter) ────────────────────────
    text = result_text or (
        "（内网 worker 已完成任务，但未返回结果文本。）"
    )
    for i in range(0, len(text), _REMOTE_WORKER_TOKEN_CHUNK):
        _put("token", {"text": text[i:i + _REMOTE_WORKER_TOKEN_CHUNK]})
        if _REMOTE_WORKER_TOKEN_DELAY:
            time.sleep(_REMOTE_WORKER_TOKEN_DELAY)

    _persist_and_finish(text)
    STREAM_LAST_EVENT_ID.pop(stream_id, None)


def _run_agent_streaming_remote(
    session_id,
    msg_text,
    model,
    model_provider,
    stream_id,
    q,
    member_id=None,
    member_team_id=None,
    member_project_id=None,
    ephemeral=False,
    workspace=None,
    attachments=None,
    extra_context="",
    knowledge_base_ids=None,
):
    """Run agent via remote Intellect Agent (Gateway) over HTTP/SSE.

    Each turn sends an HTTP POST to the Gateway's ``/v1/agent/run_turn``
    endpoint and reads NDJSON events from the response body.  Multi-turn
    conversation history is passed via ``session.create`` ``messages``
    so the Gateway can restore previous context.

    Mirrors ``_run_agent_streaming_rust`` structure for consistency.
    """
    from api.remote_agent_client import (
        RemoteAgentClient,
        RemoteAgentError,
        RemoteAgentConnectionError,
    )
    from api.config import remote_agent_url

    import sys as _sys
    _sys.stderr.write(
        f"[remote-stream] _run_agent_streaming_remote START "
        f"session={session_id} stream={stream_id}\n"
    )
    _sys.stderr.flush()

    remote_url = remote_agent_url()
    if not remote_url:
        _write_to_queue(q, {
            "type": "error",
            "message": "Remote agent URL not configured. Set INTELLECT_REMOTE_AGENT_URL.",
        })
        _write_to_queue(q, {"type": "done", "text": ""})
        _write_to_queue(q, {"type": "stream_end"})
        return

    # Resolve runtime credentials — same pipeline as the Python path.
    try:
        extra_env = _resolve_runtime_credentials(model, model_provider)
    except Exception:
        logger.exception(
            "_resolve_runtime_credentials failed for model=%s provider=%s",
            model, model_provider,
        )
        extra_env = {}
    identity_error = _apply_member_inference_identity(extra_env, member_id)
    if identity_error:
        _write_to_queue(q, {"type": "error", "message": identity_error})
        _write_to_queue(q, {"type": "done", "text": ""})
        _write_to_queue(q, {"type": "stream_end"})
        return

    client = RemoteAgentClient(
        remote_url,
        api_token=_remote_agent_api_token(member_id),
    )

    # ── Run journal ────────────────────────────────────────────────────
    try:
        run_journal = RunJournalWriter(session_id, stream_id)
    except Exception:
        logger.debug(
            "Failed to initialize run journal for stream %s", stream_id,
            exc_info=True,
        )
        run_journal = None

    def _put(event_name: str, data: dict, sse_event_name: str | None = None) -> None:
        """Write an SSE event to the queue *and* the run journal."""
        if run_journal is not None:
            try:
                journaled = run_journal.append_sse_event(event_name, data)
                event_id = (
                    (journaled or {}).get("event_id")
                    if isinstance(journaled, dict)
                    else None
                )
                if event_id:
                    STREAM_LAST_EVENT_ID[stream_id] = event_id
            except Exception:
                logger.debug(
                    "Failed to append run journal event %s for stream %s",
                    event_name, stream_id, exc_info=True,
                )
        if sse_event_name is not None:
            # Transport-level SSE event name distinct from payload inner "type"
            # (e.g. event=subagent_trace with type=subagent.tool).
            _write_named_to_queue(q, sse_event_name, data)
            return
        if "type" not in data:
            data = dict(data, type=event_name)
        _write_to_queue(q, data)

    streaming_done = threading.Event()
    _completed: dict = {}

    # Register client for cancel support — cancel_stream() checks
    # AGENT_INSTANCES for an object with a ``cancel()`` method.
    AGENT_INSTANCES[stream_id] = client

    # ── Metering ────────────────────────────────────────────────────
    # Register with the global streaming meter so the frontend can
    # show active-session counts.  The Gateway is expected to emit
    # ``metering`` events with ``input_tokens``, ``output_tokens``,
    # ``context_length`` etc. for the per-session usage panel.
    meter().begin_session(stream_id)

    try:
        mc = _build_member_context(member_id, member_team_id, member_project_id)

        # ── Resolve config-level agent params for the Gateway ──────────
        # Shared helper returns toolsets, reasoning_config, max_iterations,
        # max_tokens, and fallback_chain from the active profile.
        # prefill_messages uses the streaming-local helper (already shared
        # with the Python AIAgent path via _load_webui_prefill_context).
        from api.config import resolve_agent_config_params, get_config
        _cfg = get_config()
        _params = resolve_agent_config_params(_cfg, session_id=session_id)
        try:
            from api.models import get_session as _get_session_for_effort
            _sess_effort_raw = getattr(_get_session_for_effort(session_id), "reasoning_effort", None)
            if _sess_effort_raw:
                from api.config import parse_reasoning_effort as _parse_sess_effort

                _sess_reasoning = _parse_sess_effort(_sess_effort_raw)
                if _sess_reasoning is not None:
                    _params["reasoning_config"] = _sess_reasoning
        except Exception:
            logger.debug("Session reasoning_effort override failed", exc_info=True)
        if knowledge_base_ids is not None and "rag" not in _params["toolsets"]:
            _params["toolsets"] = list(_params["toolsets"]) + ["rag"]

        _prefill_messages = None
        try:
            _prefill_ctx = _load_webui_prefill_context(_cfg)
            _prefill_msgs = _prefill_ctx.get("messages") or []
            if _prefill_msgs:
                _prefill_messages = _prefill_msgs
        except Exception:
            _prefill_messages = None

        # Build session.create params.
        api_key = extra_env.get("AGENT_API_KEY") if extra_env else None
        base_url = extra_env.get("AGENT_BASE_URL") if extra_env else None
        create_params: dict = {
            "session_id": session_id,
            "model": model,
            "provider": model_provider or "",
            "base_url": base_url,
            "api_key": api_key,
            "platform": "webui",
            "source": "webui",
            "enabled_toolsets": _params["toolsets"],
            "reasoning_config": _params["reasoning_config"],
            "max_iterations": _params["max_iterations"],
            "max_tokens": _params["max_tokens"],
            "fallback_model": _params["fallback_chain"],
            "prefill_messages": _prefill_messages,
        }
        if mc is not None:
            create_params["member_context"] = mc
        # PR-5(D1)/评审F2:恒发 rag 对象——webui 的 RAG 恒开(无总开关),
        # 不再依赖调用方传 None 的缺省链;scope 取会话持久化的显式选择。
        rag_scope = _resolve_session_rag_scope(session_id)
        create_params["rag"] = {
            "enabled": True,
            "knowledge_base_ids": list(knowledge_base_ids or []),
        }
        if rag_scope:
            create_params["rag"]["scope"] = rag_scope

        # Pass previous-turn history so multi-turn context survives.
        if not ephemeral:
            from api.models import get_session as _get_session
            s = _get_session(session_id)
            history = list(s.messages) if s.messages else []
            if history:
                create_params["messages"] = history

            # Persist the user message NOW — before streaming starts.
            pending = getattr(s, "pending_user_message", None)
            if pending:
                already = any(
                    isinstance(m, dict) and m.get("role") == "user"
                    and m.get("content") == pending
                    for m in s.messages[-8:]
                )
                if not already:
                    s.messages.append(
                        {"role": "user", "content": pending}
                    )
                s.pending_user_message = None
                s.pending_attachments = []
                s.pending_started_at = None
                s.save()
        else:
            s = None

        _sys.stderr.write(
            f"[remote-stream] calling session.create session={session_id}\n"
        )
        _sys.stderr.flush()
        client.session_create(**create_params)
        _sys.stderr.write(
            f"[remote-stream] session.create OK, starting run_turn session={session_id}\n"
        )
        _sys.stderr.flush()

        def on_event(raw_event: dict) -> None:
            """Handle an NDJSON event from the Gateway.

            Gateway events are already WebUI-compatible SSE dicts (same format
            as the Python/Rust backends emit).  No ``_to_sse_event`` conversion
            is needed — just forward to the queue.
            """
            event_type = raw_event.get("type", "message")
            _sys.stderr.write(
                f"[remote-stream] on_event type={event_type} sess={session_id[:12]}\n"
            )
            _sys.stderr.flush()

            # ── P0: message.complete (Gateway) replaces "done" ──────────
            # The Gateway forwarder skips StreamEvent::Done and emits a
            # synthetic "message.complete" from the ConversationResult.
            # Capture it so session persistence (below) can extract the
            # assistant text and usage stats.
            if event_type == "message.complete":
                _completed["done"] = {
                    "text": raw_event.get("text", ""),
                    "usage": raw_event.get("usage", {}),
                }
            elif event_type == "done":
                # Backward compat: future Gateway versions may restore this.
                _completed["done"] = raw_event
            elif event_type == "stream_end":
                _completed["_stream_end_seen"] = True
            elif event_type == "subagent.progress":
                # OPT-2 / R6-09: normalize the Gateway's structured sub-agent
                # lifecycle frames into the `subagent_trace` SSE event the
                # browser listens for. Only ids/counts/timing/tool names are
                # forwarded (never prompts or tool arguments).
                status = str(raw_event.get("status") or "")
                tool_name = str(raw_event.get("tool_name") or "")
                if status in ("completed", "failed", "incomplete"):
                    inner_type = "subagent.complete"
                elif tool_name:
                    inner_type = "subagent.tool"
                else:
                    inner_type = "subagent.start"
                trace_payload = {
                    "event": inner_type,
                    "type": inner_type,
                    "subagent_id": raw_event.get("subagent_id") or "",
                    "task_index": raw_event.get("task_index"),
                    "task_count": raw_event.get("task_count"),
                    "depth": raw_event.get("depth"),
                    "status": status or None,
                    "duration_ms": raw_event.get("duration_ms"),
                    "tool_name": tool_name,
                    "preview": str(raw_event.get("text") or "")[:120],
                }
                _put("subagent_trace", trace_payload, sse_event_name="subagent_trace")
                return

            # ── P0: detect Gateway-side cancellation ────────────────────
            # Cancellation (user cancel, client disconnect, orphan sweep)
            # arrives as an error event with an "interrupted:…" message.
            # Emit a synthetic "cancel" event so the frontend can
            # distinguish cancel from a genuine agent error.
            if event_type == "error":
                msg = raw_event.get("message", "")
                if msg.startswith("interrupted") or "interrupt" in msg.lower():
                    _put("cancel", {
                        "type": "cancel",
                        "session_id": session_id,
                        "reason": msg,
                    })

            # Forward the event as-is.  The Gateway emits the same SSE
            # event types the frontend expects.
            _put(event_type, raw_event)

        def on_done() -> None:
            _sys.stderr.write(
                f"[remote-stream] on_done called session={session_id[:12]}\n"
            )
            _sys.stderr.flush()
            streaming_done.set()

        # ── Build multimodal content for the Gateway ──────────────────
        # Mirror the Python AIAgent path: prepend workspace context and
        # embed image attachments as base64 data URLs when available.
        _eff_workspace = (
            str(workspace) if workspace
            else str(s.workspace) if (s is not None and hasattr(s, 'workspace') and s.workspace)
            else None
        )
        if _eff_workspace:
            _workspace_ctx = _workspace_context_prefix(str(_eff_workspace))
        else:
            _workspace_ctx = ""

        _content_for_gateway: list | None = None
        _msg_for_turn = (
            _workspace_ctx
            + (extra_context + "\n\n" if extra_context else "")
            + msg_text
        )

        if attachments and _eff_workspace:
            _multimodal = _build_native_multimodal_message(
                _workspace_ctx,
                (extra_context + "\n\n" if extra_context else "") + msg_text,
                attachments,
                str(_eff_workspace),
                cfg=_cfg,
            )
            if isinstance(_multimodal, list):
                # Multimodal content parts (text + image_url)
                _content_for_gateway = _multimodal
            else:
                # Plain text (no images embedded, or text-only mode)
                _msg_for_turn = _multimodal

        # ── P3: pre-turn compression check ────────────────────────────
        # When the accumulated token count exceeds the threshold, compress
        # the conversation history before sending it to the Gateway.  This
        # avoids hitting the model's context window limit mid-turn.
        # Mid-turn compression (like the Python AIAgent path) requires
        # Gateway-side support (compressing/compressed events) — not yet
        # available (Gateway stub, P5).
        if not ephemeral and s is not None:
            _threshold = getattr(s, "threshold_tokens", None) or 160000
            _last = getattr(s, "last_prompt_tokens", None) or 0
            if _last > 0 and _last >= _threshold:
                _sys.stderr.write(
                    f"[remote-stream] compression needed: "
                    f"last_prompt={_last} >= threshold={_threshold} "
                    f"session={session_id[:12]}\n"
                )
                _sys.stderr.flush()
                try:
                    # Resolve compression model from config or env var
                    from api.config import get_auxiliary_models
                    _aux = get_auxiliary_models()
                    _comp_model = model  # fallback to main model
                    _comp_provider = model_provider or ""
                    _comp_base_url = base_url
                    _comp_api_key = api_key
                    for _t in _aux.get("tasks", []):
                        if _t.get("task") == "compression":
                            if _t.get("model"):
                                _comp_model = _t["model"]
                            if _t.get("provider") and _t["provider"] != "auto":
                                _comp_provider = _t["provider"]
                            if _t.get("base_url"):
                                _comp_base_url = _t["base_url"]
                            break
                    _messages = list(s.messages) if s.messages else []
                    if _messages:
                        _topic = msg_text[:200] if msg_text else ""
                        _result = client.compress(
                            session_id=session_id,
                            messages=_messages,
                            current_tokens=_last,
                            focus_topic=_topic,
                            model=_comp_model,
                            provider=_comp_provider or "",
                            base_url=_comp_base_url or "",
                            api_key=_comp_api_key or "",
                        )
                        _compressed = _result.get("compressed_messages")
                        if _compressed:
                            s.messages = list(_compressed)
                            s.last_prompt_tokens = _result.get(
                                "compressed_tokens", _last
                            )
                            s.save()
                            _put("compressing", {
                                "type": "compressing",
                                "session_id": session_id,
                                "message": "Auto-compressing context...",
                            })
                            _put("compressed", {
                                "type": "compressed",
                                "session_id": session_id,
                                "original_tokens": _result.get("original_tokens", _last),
                                "compressed_tokens": _result.get("compressed_tokens", 0),
                            })
                            _sys.stderr.write(
                                f"[remote-stream] compressed: "
                                f"{_result.get('original_tokens')} → "
                                f"{_result.get('compressed_tokens')} tokens "
                                f"session={session_id[:12]}\n"
                            )
                            _sys.stderr.flush()
                except Exception:
                    logger.exception(
                        "RemoteAgentClient: pre-turn compression failed for %s",
                        session_id,
                    )

        # ── T6: pass active goal state to Gateway GoalTracker ──────────
        _goal_state = None
        if not ephemeral and s is not None:
            try:
                from api.goals import goal_state_snapshot
                from api.profiles import get_intellect_home_for_profile
                _profile_home = get_intellect_home_for_profile(
                    getattr(s, "profile", None)
                )
                _goal_snap = goal_state_snapshot(
                    session_id, profile_home=_profile_home
                )
                if _goal_snap is not None:
                    _goal_state = {
                        "goal": getattr(_goal_snap, "goal", ""),
                        "status": str(getattr(_goal_snap, "status", "") or ""),
                        "turns_used": getattr(_goal_snap, "turns_used", 0),
                        "max_turns": getattr(_goal_snap, "max_turns", 20),
                    }
            except Exception:
                logger.debug(
                    "Failed to fetch goal state for %s", session_id,
                    exc_info=True,
                )

        _sys.stderr.write(
            f"[remote-stream] calling run_turn_streaming session={session_id[:12]}\n"
        )
        _sys.stderr.flush()
        client.run_turn_streaming(
            session_id=session_id,
            message=_msg_for_turn,
            content=_content_for_gateway,
            member_context=mc,
            ephemeral=ephemeral,
            goal_state=_goal_state,
            on_event=on_event,
            on_done=on_done,
        )
        _sys.stderr.write(
            f"[remote-stream] run_turn_streaming returned, "
            f"waiting for streaming_done session={session_id[:12]}\n"
        )
        _sys.stderr.flush()

        if not streaming_done.wait(timeout=300):
            _sys.stderr.write(
                f"[remote-stream] TIMEOUT after 300s session={session_id[:12]}\n"
            )
            _sys.stderr.flush()
            logger.warning(
                "RemoteAgentClient: run_turn timed out for stream=%s",
                stream_id,
            )
            if not ephemeral and s is not None:
                try:
                    from api.helpers import redact_session_data
                    s.active_stream_id = None
                    s.messages.append({
                        "role": "assistant",
                        "content": (
                            "**Remote agent timed out.**\n\n"
                            "The backend did not respond within 300 seconds."
                        ),
                        "_error": True,
                    })
                    s.save()
                    display = list(s.messages)
                    raw_session = s.compact() | {"messages": display}
                    _put("done", {
                        "session": redact_session_data(raw_session),
                        "usage": {},
                    })
                except Exception:
                    logger.exception(
                        "RemoteAgentClient: session persistence failed for %s",
                        session_id,
                    )
                    _put("done", {"type": "done", "text": ""})
            else:
                _put("done", {"type": "done", "text": ""})
            _put("error", {
                "type": "error",
                "message": "Remote agent timed out",
            })
            _put("stream_end", {"type": "stream_end"})
        else:
            _sys.stderr.write(
                f"[remote-stream] streaming_done OK session={session_id[:12]}\n"
            )
            _sys.stderr.flush()
            # Persist turn — user message was already persisted.
            if not ephemeral and s is not None:
                try:
                    s.active_stream_id = None
                    done_event = _completed.get("done", {})
                    assistant_text = done_event.get("text", "")
                    if assistant_text:
                        s.messages.append(
                            {"role": "assistant", "content": assistant_text}
                        )
                    else:
                        s.messages.append({
                            "role": "assistant",
                            "content": (
                                "**Remote agent error.**\n\n"
                                "The backend completed without a response."
                            ),
                            "_error": True,
                        })
                    s.save()
                    # ── P3: persist Gateway token counts ────────────────
                    # The Gateway's message.complete event includes actual
                    # token counts (not estimates).  Persist them so the
                    # pre-turn compression check can use accurate data.
                    _usage = done_event.get("usage", {})
                    if _usage:
                        _inp = _usage.get("input", 0)
                        _out = _usage.get("output", 0)
                        _total = _usage.get("total", _inp + _out)
                        if _inp > 0:
                            s.input_tokens = (s.input_tokens or 0) + _inp
                        if _out > 0:
                            s.output_tokens = (s.output_tokens or 0) + _out
                        s.last_prompt_tokens = _total
                        # Derive threshold from output or use sensible default
                        if s.threshold_tokens is None:
                            s.threshold_tokens = max(
                                int((s.context_length or 200000) * 0.8),
                                10000,
                            )
                        s.save()
                except Exception:
                    logger.exception(
                        "RemoteAgentClient: session persistence failed for %s",
                        session_id,
                    )
                # ── Remote session memory commit ──────────────────────
                # Trigger memory extraction (Honcho/OpenViking/
                # Holographic) on the Gateway side at the end of each
                # completed turn, mirroring the CLI boundary semantics
                # (AIAgent.commit_memory_session).
                #
                # Use commit_session_memory() rather than calling
                # client.session_commit() directly so the committed
                # generation counter is properly tracked — this
                # prevents duplicate commits from drain_all_on_shutdown
                # and /api/session/new prev_session_id boundaries.
                try:
                    from api.session_lifecycle import (
                        mark_turn_completed,
                        commit_session_memory,
                    )
                    mark_turn_completed(session_id)
                    commit_session_memory(session_id)
                except Exception:
                    logger.warning(
                        "RemoteAgentClient: session memory commit failed for %s",
                        session_id, exc_info=True,
                    )
            # stream_end is emitted by the Gateway as part of the event
            # stream; if it wasn't, emit it now.
            if not _completed.get("_stream_end_seen"):
                _put("stream_end", {"type": "stream_end"})

    except RemoteAgentConnectionError as e:
        logger.exception(
            "RemoteAgentClient: connection failed for stream=%s", stream_id,
        )
        # ── P1: classify disconnect reason ──────────────────────────
        err_str = str(e)
        if "Cannot reach" in err_str:
            disconnect_reason = "gateway_unreachable"
        elif "refused" in err_str.lower():
            disconnect_reason = "gateway_down"
        elif "timeout" in err_str.lower() or "timed out" in err_str.lower():
            disconnect_reason = "timeout"
        else:
            disconnect_reason = "network"

        # User-friendly message per reason
        reason_messages = {
            "gateway_unreachable": (
                "The Gateway could not be reached. Please verify the "
                "Gateway is running and INTELLECT_REMOTE_AGENT_URL is correct."
            ),
            "gateway_down": (
                "The Gateway refused the connection. The service may be "
                "starting up or temporarily unavailable."
            ),
            "timeout": (
                "The connection to the Gateway timed out. The request "
                "may still be processing on the server."
            ),
            "network": (
                "The connection to the Gateway was lost due to a network error."
            ),
        }
        user_msg = reason_messages.get(
            disconnect_reason,
            f"Remote agent unreachable: {err_str}",
        )

        if not ephemeral and 's' in locals() and s is not None:
            try:
                from api.helpers import redact_session_data
                s.active_stream_id = None
                s.messages.append({
                    "role": "assistant",
                    "content": f"**Remote agent disconnected.**\n\n{user_msg}",
                    "_error": True,
                    "_disconnect_reason": disconnect_reason,
                })
                s.save()
                display = list(s.messages)
                raw_session = s.compact() | {"messages": display}
                _put("done", {
                    "session": redact_session_data(raw_session),
                    "usage": {},
                })
            except Exception:
                _put("done", {"type": "done", "text": ""})
        else:
            _put("done", {"type": "done", "text": ""})
        _put("error", {
            "type": "error",
            "message": f"Remote agent disconnected: {disconnect_reason}",
            "disconnect_reason": disconnect_reason,
            "detail": err_str,
        })
        _put("stream_end", {"type": "stream_end"})
    except RemoteAgentError as e:
        logger.exception(
            "RemoteAgentClient: agent error for stream=%s", stream_id,
        )
        if not ephemeral and 's' in locals() and s is not None:
            try:
                from api.helpers import redact_session_data
                s.active_stream_id = None
                s.messages.append({
                    "role": "assistant",
                    "content": f"**Remote agent error.**\n\n{e}",
                    "_error": True,
                })
                s.save()
                display = list(s.messages)
                raw_session = s.compact() | {"messages": display}
                _put("done", {
                    "session": redact_session_data(raw_session),
                    "usage": {},
                })
            except Exception:
                _put("done", {"type": "done", "text": ""})
        else:
            _put("done", {"type": "done", "text": ""})
        _put("error", {
            "type": "error",
            "message": f"Remote agent error: {e}",
        })
        _put("stream_end", {"type": "stream_end"})
    except Exception as e:
        logger.exception(
            "RemoteAgentClient: unexpected error for stream=%s", stream_id,
        )
        if not ephemeral and 's' in locals() and s is not None:
            try:
                from api.helpers import redact_session_data
                s.active_stream_id = None
                s.messages.append({
                    "role": "assistant",
                    "content": f"**Remote agent error.**\n\n{e}",
                    "_error": True,
                })
                s.save()
                display = list(s.messages)
                raw_session = s.compact() | {"messages": display}
                _put("done", {
                    "session": redact_session_data(raw_session),
                    "usage": {},
                })
            except Exception:
                _put("done", {"type": "done", "text": ""})
        else:
            _put("done", {"type": "done", "text": ""})
        _put("error", {
            "type": "error",
            "message": f"Remote agent error: {e}",
        })
        _put("stream_end", {"type": "stream_end"})
    finally:
        client.close()
        STREAM_LAST_EVENT_ID.pop(stream_id, None)
        AGENT_INSTANCES.pop(stream_id, None)
        with STREAMS_LOCK:
            STREAMS.pop(stream_id, None)
            CANCEL_FLAGS.pop(stream_id, None)
        unregister_active_run(stream_id)


def _build_member_context(member_id, team_id=None, project_id=None) -> dict | None:
    """Build a member_context dict for Rust JSON-RPC params."""
    if not member_id:
        return None
    ctx = {"member_id": member_id, "role": "member"}
    if team_id:
        ctx["team_id"] = team_id
    if project_id:
        ctx["project_id"] = project_id
    return ctx


def _to_sse_event(raw: dict) -> dict:
    """Convert a Rust stdout JSON event to WebUI SSE format.

    Mirrors the conversion in :mod:`api.agent_bridge` but operates on
    the raw dict instead of JSON string, suitable for direct use in
    the streaming module.
    """
    # Lightweight inline conversion — reuses the bridge module's mapping.
    from api.agent_bridge import _to_sse_event as _bridge_convert
    return _bridge_convert(raw)


def _write_named_to_queue(q, event_name: str, event: dict) -> None:
    """Write an SSE event whose transport event name differs from ``event["type"]``.

    ``StreamChannel.put_nowait`` accepts ``(event_type, data)`` so the browser
    gets ``event: <event_name>`` while ``data`` keeps its own inner ``type``.
    """
    try:
        if hasattr(q, "put_nowait"):
            q.put_nowait((event_name, event))
        else:
            q.put(json.dumps(dict(event, type=event_name)) + "\n")
    except Exception:
        logger.exception("Failed to write named SSE event to queue")


def _write_to_queue(q, event: dict) -> None:
    """Write a dict as an SSE event to a stream.

    Supports both ``StreamChannel`` (modern SSE broadcast) and legacy
    ``queue.Queue`` objects.

    .. note::

        ``StreamChannel.put_nowait`` receives the raw Python dict as the
        ``data`` half of its ``(event_type, data)`` tuple.  The downstream
        SSE handler (``_sse``) calls ``json.dumps(data)`` internally —
        pre-serializing here would produce **double-encoded** JSON, causing
        the browser to see ``\"{\\"...\\"}\"`` strings and field access to
        return ``undefined``.
    """
    try:
        if hasattr(q, "put_nowait"):
            q.put_nowait((event.get("type", "message"), event))
        else:
            q.put(json.dumps(event) + "\n")
    except Exception:
        logger.exception("Failed to write SSE event to queue")


_RETRIEVAL_CONTEXT_CACHE: dict[tuple, tuple] = {}
_RETRIEVAL_CONTEXT_LOCK = threading.Lock()
_RETRIEVAL_CACHE_TTL = 30.0


def _resolve_session_rag_scope(session_id) -> str:
    """PR-5(D1):读取会话持久化的显式检索 scope(空 = 缺省 auto)。

    以会话记录为单一事实源,避免 rag_scope 在
    chat/start → streaming → 各 backend 函数之间的长链路透传。
    /btw 临时会话创建时已拷贝父会话的 rag_scope(方案B,评审报告 §8.4),
    故不再对 ephemeral 短路——读记录对持久/临时会话语义一致,且是 agent 腿
    scope 跟随父选择的前提(create_params 的 `if rag_scope:` 写入依赖真实值,
    短路会让 rust 直连在 kb=[]+scope=None 下退化 no-op,「跟随」失效)。
    """
    if not session_id:
        return ""
    try:
        from api.models import get_session as _get_session
        return str(getattr(_get_session(session_id), "rag_scope", "") or "")
    except Exception:
        return ""


def _retrieval_cache_key(session_id, workspace, kb_ids, scope: str = "") -> tuple:
    """Return the M1 prefetch cache key for a session + KB selection + scope."""
    return (
        str(session_id or ""),
        str(workspace or ""),
        tuple(sorted({str(x) for x in (kb_ids or [])})),
        str(scope or ""),
    )


def _get_cached_chat_context(session_id, workspace, kb_ids, scope: str = ""):
    """Return ``(context, rag_count, mem_count, kb_ids)`` from the M1 cache or None."""
    key = _retrieval_cache_key(session_id, workspace, kb_ids, scope)
    with _RETRIEVAL_CONTEXT_LOCK:
        entry = _RETRIEVAL_CONTEXT_CACHE.get(key)
        if not entry:
            return None
        ts, context, rag_count, mem_count, cached_kb_ids = entry
        if time.monotonic() - ts > _RETRIEVAL_CACHE_TTL:
            _RETRIEVAL_CONTEXT_CACHE.pop(key, None)
            return None
        return context, rag_count, mem_count, cached_kb_ids


def _store_cached_chat_context(
    session_id,
    workspace,
    kb_ids,
    context: str,
    rag_count,
    mem_count,
    scope: str = "",
    hit_kb_ids=None,
) -> None:
    """Store a completed retrieval in the M1 cache for the next turn."""
    key = _retrieval_cache_key(session_id, workspace, kb_ids, scope)
    with _RETRIEVAL_CONTEXT_LOCK:
        now = time.monotonic()
        if len(_RETRIEVAL_CONTEXT_CACHE) >= 64:
            expired = [
                k for k, v in _RETRIEVAL_CONTEXT_CACHE.items()
                if now - v[0] > _RETRIEVAL_CACHE_TTL
            ]
            for k in expired:
                _RETRIEVAL_CONTEXT_CACHE.pop(k, None)
            if len(_RETRIEVAL_CONTEXT_CACHE) >= 64:
                _RETRIEVAL_CONTEXT_CACHE.clear()
        _RETRIEVAL_CONTEXT_CACHE[key] = (
            now,
            context,
            int(rag_count or 0),
            int(mem_count or 0),
            list(hit_kb_ids or []),
        )


def _start_background_chat_context_prefetch(
    session_id,
    stream_id,
    q,
    message: str,
    kb_ids: list,
    identity_headers,
    workspace,
) -> None:
    """Run RAG/MEM retrieval on a daemon thread without blocking the LLM start."""
    def _run_prefetch():
        _scope = _begin_stream_backend_scope(session_id, workspace)
        try:
            if _scope.get("error"):
                return
            _prepare_chat_context_async(
                session_id,
                stream_id,
                q,
                message,
                kb_ids,
                identity_headers,
                workspace,
            )
        finally:
            _end_stream_backend_scope(_scope)

    thread = threading.Thread(
        target=_run_prefetch,
        daemon=True,
        name=f"ragmem-{str(stream_id)[:8]}",
    )
    thread.start()


def _prepare_chat_context_async(
    session_id,
    stream_id,
    q,
    message: str,
    kb_ids: list,
    identity_headers=None,
    workspace=None,
) -> str:
    """Run RAG/MEM retrieval on a daemon thread and emit retrieval events.

    The LLM starts immediately in the worker; this function runs concurrently
    so the first token never waits for retrieval. On success the context is
    cached (M1) for the next turn with the same KB selection.
    """
    run_journal = None
    try:
        run_journal = RunJournalWriter(session_id, stream_id)
    except Exception:
        logger.debug("Failed to init retrieval run journal", exc_info=True)

    def _emit(payload: dict) -> None:
        event = dict(payload)
        event.setdefault("session_id", session_id)
        event.setdefault("stream_id", stream_id)
        event["type"] = "retrieval"
        if run_journal is not None:
            try:
                run_journal.append_sse_event("retrieval", event)
            except Exception:
                logger.debug("Failed to journal retrieval event", exc_info=True)
        _write_to_queue(q, event)

    started = time.monotonic()
    rag_scope = _resolve_session_rag_scope(session_id)
    _emit({
        "state": "start",
        "sources": ["rag", "mem"],
    })
    try:
        from api.routes import _aggregate_chat_context_with_stats
        context, rag_count, mem_count, rag_kb_ids, denied_kb_ids = _aggregate_chat_context_with_stats(
            None,
            message,
            kb_ids,
            identity_headers=identity_headers,
            scope=rag_scope or None,
        )
        if kb_ids:
            try:
                from api.config import agent_backend
                _backend = agent_backend()
            except Exception:
                _backend = ""
            # llm-service is a thin chat passthrough with no tool registry; do
            # not instruct the model to call search_knowledge there.
            if _backend != "llm-service":
                kb_hint = (
                    "\n\nUse the search_knowledge tool with kb_ids: "
                    + json.dumps(kb_ids)
                    + " when you need to retrieve from the selected knowledge bases."
                )
                context = (context + kb_hint) if context else kb_hint.strip()
        _store_cached_chat_context(
            session_id,
            workspace,
            kb_ids,
            context,
            rag_count,
            mem_count,
            scope=rag_scope,
            hit_kb_ids=rag_kb_ids,
        )
        _emit({
            "state": "done",
            "rag_chunks": int(rag_count or 0),
            "mem_items": int(mem_count or 0),
            "duration_ms": int((time.monotonic() - started) * 1000),
            # PR-5(D2):命中的知识库归因(由引擎 dataset_aggs 回传),
            # 前端用 catalog 做 id→名称映射后展示。
            "kb_ids": list(rag_kb_ids or []),
            # P3:显式勾选但被引擎越权剔除的 id,前端提示"已跳过 N 个"。
            "denied_kb_ids": list(denied_kb_ids or []),
        })
        return context
    except Exception as exc:
        logger.debug("Async RAG/MEM context retrieval failed", exc_info=True)
        _emit({
            "state": "error",
            "error": str(exc)[:300],
        })
        return ""


_BACKEND_MEMORY_REASONS = {
    "remote_worker": "backend_external",
    "rust": "backend_external",
    "remote": "backend_external",
    "llm-service": "backend_passthrough",
    "python_binary": "backend_external",
}


class _StreamProfileScopeError(RuntimeError):
    """Raised when a stream's profile scope cannot be resolved safely."""


def _resolve_stream_scope_profile(session_id):
    """Resolve the session's profile home and runtime env (any backend).

    Fail-closed: if the session (and therefore its profile) cannot be read,
    raising is preferred over silently running under the root profile.
    """
    from api.models import get_session as _get_session_profile

    try:
        _rec = _get_session_profile(session_id)
    except Exception as exc:
        raise _StreamProfileScopeError(
            "session profile scope could not be resolved"
        ) from exc
    profile_name = getattr(_rec, "profile", None)
    from api.profiles import (
        get_intellect_home_for_profile,
        get_profile_runtime_env,
    )

    home_path = get_intellect_home_for_profile(profile_name)
    runtime_env = get_profile_runtime_env(home_path)
    return home_path, str(home_path), runtime_env


def _begin_stream_backend_scope(session_id, workspace):
    """Establish profile scope + session context for non-Python backends."""
    state = {"profile_state": None, "session_ctx": None, "error": None}
    try:
        home_path, home_str, runtime_env = _resolve_stream_scope_profile(session_id)
        if home_str:
            # Prewarm BEFORE snapshotting so restore does not unload cached
            # skill modules at the end of the run (review C5).
            _prewarm_skill_tool_modules()
            state["profile_state"] = begin_profile_run_scope(home_path)
        try:
            _set_thread_env(
                **_build_agent_thread_env(
                    runtime_env, str(workspace), session_id, home_str,
                )
            )
        except Exception:
            logger.debug("Failed to set stream thread env", exc_info=True)
        state["session_ctx"] = begin_stream_session_context(
            session_id, str(workspace),
        )
    except Exception:
        logger.warning(
            "Failed to resolve stream profile scope for session %s; refusing to run under default profile",
            session_id,
            exc_info=True,
        )
        state["error"] = "profile_scope_unavailable"
    return state


def _end_stream_backend_scope(state):
    if not state:
        return
    try:
        end_stream_session_context(state.get("session_ctx"))
    finally:
        try:
            end_profile_run_scope(state.get("profile_state"))
        finally:
            try:
                _clear_thread_env()
            except Exception:
                pass


def _project_backend_memory_status(session_id, q, backend, *, ephemeral=False):
    """Emit/persist fail-closed memory_status for backends whose agent loop
    runs outside this WebUI process (remote, rust, llm-service, binary)."""
    reason = _BACKEND_MEMORY_REASONS.get(backend, "memory_disabled")
    status = {"enabled": False, "reason": reason}
    try:
        _s = get_session(session_id)
    except Exception:
        _s = None
    if _s is not None:
        try:
            _s.memory_status = status
        except Exception:
            pass
        if not ephemeral:
            try:
                _s.save()
            except Exception:
                logger.debug("Failed to persist backend memory_status", exc_info=True)
    try:
        _write_to_queue(q, {
            "type": "memory_status",
            "session_id": session_id,
            "enabled": False,
            "reason": reason,
        })
    except Exception:
        logger.debug("Failed to emit backend memory_status", exc_info=True)


def _run_early_backend_with_scope(
    session_id,
    workspace,
    backend,
    q,
    runner,
    *,
    ephemeral=False,
    stream_id=None,
):
    state = _begin_stream_backend_scope(session_id, workspace)
    try:
        if state.get("error"):
            # Fail-closed: never execute a non-default-profile session under
            # the root profile when scope resolution failed.
            try:
                _write_to_queue(q, {
                    "type": "error",
                    "code": state["error"],
                    "session_id": session_id,
                    "stream_id": stream_id,
                    "message": "Unable to resolve the session profile scope; the run was aborted.",
                })
                _write_to_queue(q, {"type": "done", "text": ""})
                _write_to_queue(q, {"type": "stream_end"})
            except Exception:
                logger.debug("Failed to emit profile scope error event", exc_info=True)
            if stream_id:
                try:
                    unregister_active_run(stream_id)
                except Exception:
                    pass
                try:
                    with STREAMS_LOCK:
                        STREAMS.pop(stream_id, None)
                        CANCEL_FLAGS.pop(stream_id, None)
                        AGENT_INSTANCES.pop(stream_id, None)
                except Exception:
                    pass
            return
        _project_backend_memory_status(
            session_id, q, backend, ephemeral=ephemeral,
        )
        runner()
    finally:
        _end_stream_backend_scope(state)


def _run_agent_streaming(
    session_id,
    msg_text,
    model,
    workspace,
    stream_id,
    attachments=None,
    *,
    ephemeral=False,
    model_provider=None,
    goal_related=False,
    member_id=None,
    member_team_id=None,
    member_project_id=None,
    session_scope=None,
    extra_context="",
    knowledge_base_ids=None,
    retrieval_identity_headers=None,
):
    """Run agent in background thread, writing SSE events to STREAMS[stream_id].

    When ephemeral=True, session mutations are skipped — used by /btw to get
    a streaming answer without persisting to the parent session.
    """
    q = STREAMS.get(stream_id)
    if q is None:
        return
    register_active_run(
        stream_id,
        session_id=session_id,
        started_at=time.time(),
        phase="starting",
        workspace=str(workspace),
        model=model,
        provider=model_provider,
        ephemeral=bool(ephemeral),
    )
    # Bind the worker member/session scope before any backend branch resolves
    # the session (early backends return before the Python path below). Without
    # this, member-mode get_session() raises and could fall back to root profile.
    try:
        from api.members import bind_worker_session_scope
        from api.session_visibility import capture_worker_session_scope

        bind_worker_session_scope(
            session_scope
            or capture_worker_session_scope(member_id=member_id)
        )
    except Exception:
        logger.debug("Failed to bind worker session scope", exc_info=True)
    # ── Async RAG/MEM context prefetch (non-blocking chat start) ─────────
    # Retrieval runs whenever the chat request carried a knowledge-base
    # selection; an empty selection means "no restriction (all knowledge
    # bases)" and resolves via scope=auto on the RAG service.  It only runs
    # against the remote gateway; local-mode chats have no /v1/rag/retrieval
    # and must not emit misleading 0-chunk retrieval status.
    # On cache hit, the LLM starts with context immediately. On miss, retrieval
    # runs in a daemon thread while the agent starts right away; its result is
    # cached for the next turn (M1). True mid-turn injection / refinement (M2)
    # is not implemented yet.
    from api.config import remote_agent_url
    if (
        knowledge_base_ids is not None
        # 方案B(评审报告 §8.4):ephemeral(/btw)是一次性会话——M1 只服务下
        # 一轮,结果随会话丢弃(缓存键里的 ephemeral sid 永远等不到第二轮),
        # 且 btw 未带 retrieval_identity_headers;旁问的知识注入由 agent 腿
        # (继承的 kb/scope)完成,这里显式排除避免徒增一次引擎查询。
        and not ephemeral
        and not extra_context
        and remote_agent_url()
    ):
        cached = _get_cached_chat_context(
            session_id, workspace, knowledge_base_ids,
            scope=_resolve_session_rag_scope(session_id),
        )
        if cached is not None:
            extra_context, _cached_rag, _cached_mem, _cached_kb_ids = cached
            try:
                _write_to_queue(q, {
                    "type": "retrieval",
                    "state": "cache_hit",
                    "session_id": session_id,
                    "stream_id": stream_id,
                    "rag_chunks": int(_cached_rag or 0),
                    "mem_items": int(_cached_mem or 0),
                    # PR-5(D2) review follow-up:命中归因在缓存命中时同样回传。
                    "kb_ids": list(_cached_kb_ids or []),
                })
            except Exception:
                logger.debug("Failed to emit retrieval cache_hit event", exc_info=True)
        else:
            _start_background_chat_context_prefetch(
                session_id,
                stream_id,
                q,
                msg_text,
                knowledge_base_ids,
                retrieval_identity_headers,
                workspace,
            )
    # ── Agent backend selection ──────────────────────────────────────────
    # Route to Rust or remote backend when configured.
    # Early return avoids the ~1800 lines of Python AIAgent setup below.
    from api.config import agent_backend

    # ── Remote-worker routing (session.remote_worker) ────────────────────
    # An explicitly routed session always goes to its worker, regardless
    # of the deployment's agent_backend — the worker executes on its own
    # gateway with its own model config.
    if not ephemeral:
        _routed_worker = ""
        try:
            from api.models import get_session as _get_session_rw

            _rw_session = _get_session_rw(session_id, metadata_only=True)
            _routed_worker = (
                str(getattr(_rw_session, "remote_worker", "") or "").strip()
            )
        except Exception:
            logger.debug(
                "remote-worker routing lookup failed for %s", session_id,
                exc_info=True,
            )
        if _routed_worker:
            _run_early_backend_with_scope(
                session_id, workspace, "remote_worker", q,
                lambda: _run_agent_streaming_remote_worker(
                    session_id=session_id,
                    msg_text=msg_text,
                    model=model,
                    workspace=workspace,
                    stream_id=stream_id,
                    q=q,
                    attachments=attachments,
                    member_id=member_id,
                    member_team_id=member_team_id,
                    member_project_id=member_project_id,
                    extra_context=extra_context,
                    worker=_routed_worker,
                ),
                stream_id=stream_id,
            )
            return

    _ab = agent_backend()
    if _ab == "rust":
        _run_early_backend_with_scope(
            session_id, workspace, "rust", q,
            lambda: _run_agent_streaming_rust(
                session_id=session_id,
                msg_text=msg_text,
                model=model,
                model_provider=model_provider,
                stream_id=stream_id,
                q=q,
                member_id=member_id,
                member_team_id=member_team_id,
                member_project_id=member_project_id,
                ephemeral=bool(ephemeral),
                workspace=workspace,
                attachments=attachments,
                extra_context=extra_context,
                knowledge_base_ids=knowledge_base_ids,
            ),
            ephemeral=bool(ephemeral),
            stream_id=stream_id,
        )
        return

    if _ab == "remote":
        _run_early_backend_with_scope(
            session_id, workspace, "remote", q,
            lambda: _run_agent_streaming_remote(
                session_id=session_id,
                msg_text=msg_text,
                model=model,
                model_provider=model_provider,
                stream_id=stream_id,
                q=q,
                member_id=member_id,
                member_team_id=member_team_id,
                member_project_id=member_project_id,
                ephemeral=bool(ephemeral),
                workspace=workspace,
                attachments=attachments,
                extra_context=extra_context,
                knowledge_base_ids=knowledge_base_ids,
            ),
            ephemeral=bool(ephemeral),
            stream_id=stream_id,
        )
        return

    if _ab == "llm-service":
        _run_early_backend_with_scope(
            session_id, workspace, "llm-service", q,
            lambda: _run_agent_streaming_llm_service(
                session_id=session_id,
                msg_text=msg_text,
                model=model,
                model_provider=model_provider,
                stream_id=stream_id,
                q=q,
                member_id=member_id,
                member_team_id=member_team_id,
                member_project_id=member_project_id,
                ephemeral=bool(ephemeral),
                workspace=workspace,
                attachments=attachments,
                extra_context=extra_context,
                knowledge_base_ids=knowledge_base_ids,
            ),
            ephemeral=bool(ephemeral),
            stream_id=stream_id,
        )
        return

    # ── Python compiled-binary path (方案 A) ───────────────────────────
    # When python mode AND a compiled `intellect-agent` binary is available
    # (self-contained customer image), drive the compiled binary over stdio
    # instead of importing run_agent.py source.  This keeps the image free
    # of proprietary source while keeping python-mode agent fully functional.
def _handle_chat_steer(handler, body: dict) -> bool:
    """Inject a /steer payload into the active agent for a session.

    Mirrors the CLI's `/steer <text>` command (cli.py:6140-6155):
      - Look up the cached AIAgent for the session (PR #1051's
        SESSION_AGENT_CACHE).
      - Verify a stream is currently active for this session.
      - Call agent.steer(text) — thread-safe, stashes text in
        _pending_steer for application at the next tool-result boundary.

    The agent's loop calls _apply_pending_steer_to_tool_results() at the
    end of every tool batch and appends the steer text to the last tool
    result's content with a marker, so the model sees the steer as part
    of the tool output on its next iteration. The user's stream is NOT
    interrupted.

    If no agent is cached, the agent is too old to support steer, or no
    stream is active, return {"accepted": False, "fallback": "<reason>"}
    so the frontend can fall back to interrupt or queue mode. The
    fallback path is the existing behaviour from PR #1062.

    Returns 200 with {"accepted": bool, "fallback": str|None,
    "stream_id": str|None}.
    """
    from api.helpers import j, bad
    from api import config as _cfg

    sid = str((body or {}).get("session_id", "") or "").strip()
    text = str((body or {}).get("text", "") or "").strip()
    if not sid:
        return bad(handler, "session_id required")
    if not text:
        return bad(handler, "text required")

    try:
        s_meta = get_session(sid, metadata_only=True)
    except KeyError:
        return j(handler, {"accepted": False, "fallback": "session_not_found",
                           "stream_id": None})
    from api.config import session_agent_cache_key

    _steer_key = session_agent_cache_key(sid, getattr(s_meta, "member_id", None))
    with _cfg.SESSION_AGENT_CACHE_LOCK:
        cached = _cfg.SESSION_AGENT_CACHE.get(_steer_key)
        if not cached:
            cached = _cfg.SESSION_AGENT_CACHE.get(sid)
    if not cached:
        # No active agent for this session — caller falls back to interrupt
        return j(handler, {"accepted": False, "fallback": "no_cached_agent",
                           "stream_id": None})
    agent = cached[0]
    if not hasattr(agent, "steer"):
        # Older intellect-team that pre-dates the steer() method
        return j(handler, {"accepted": False, "fallback": "agent_lacks_steer",
                           "stream_id": None})

    # Verify the agent is currently running. Use the session's
    # active_stream_id rather than calling load_session_locked() which
    # would block on the streaming thread's lock.
    s = s_meta
    active_stream_id = getattr(s, "active_stream_id", None) or None
    if not active_stream_id:
        return j(handler, {"accepted": False, "fallback": "not_running",
                           "stream_id": None})
    with _cfg.STREAMS_LOCK:
        stream_alive = active_stream_id in _cfg.STREAMS
    if not stream_alive:
        # Active stream id is stale — stream has ended; caller falls back
        return j(handler, {"accepted": False, "fallback": "stream_dead",
                           "stream_id": None})

    try:
        accepted = bool(agent.steer(text))
    except Exception as exc:
        logger.debug("agent.steer() raised for session=%s: %s", sid, exc)
        return j(handler, {"accepted": False, "fallback": "steer_error",
                           "stream_id": active_stream_id})

    return j(handler, {"accepted": accepted, "fallback": None,
                       "stream_id": active_stream_id})


def cancel_stream(stream_id: str) -> bool:
    """Signal an in-flight stream to cancel. Returns True if the stream existed.

    Eagerly releases the session lock (pops STREAMS/CANCEL_FLAGS/AGENT_INSTANCES
    and clears session.active_stream_id) so new /api/chat/start requests succeed
    immediately after cancel, even if the agent thread is still blocked.

    The worker thread's finally block uses .pop(key, None), so the double-pop is
    a safe no-op. Session cleanup runs outside STREAMS_LOCK to preserve lock
    ordering (streaming thread does LOCK → STREAMS_LOCK; inverting would deadlock).
    """
    from api import config as _live_config

    # Use module-level aliases (imported from api.config at startup).
    # In production these are always the same objects as api.config.STREAMS etc.
    # The fallback below handles a hypothetical future case where api.config's
    # state dicts are replaced at runtime (e.g. a future profile-reload path).
    # No production code currently does this; the fallback is defensive only.
    streams = STREAMS
    cancel_flags = CANCEL_FLAGS
    agent_instances = AGENT_INSTANCES
    partial_texts = STREAM_PARTIAL_TEXT
    streams_lock = STREAMS_LOCK
    if stream_id not in streams and getattr(_live_config, 'STREAMS', streams) is not streams:
        streams = _live_config.STREAMS
        cancel_flags = _live_config.CANCEL_FLAGS
        agent_instances = _live_config.AGENT_INSTANCES
        partial_texts = _live_config.STREAM_PARTIAL_TEXT
        streams_lock = _live_config.STREAMS_LOCK

    with streams_lock:
        if stream_id not in streams:
            return False

        # Set WebUI layer cancel flag
        flag = cancel_flags.get(stream_id)
        if flag:
            flag.set()

        # Interrupt the agent instance to stop tool execution.
        # Supports both in-process AIAgent (interrupt method) and
        # RemoteAgentClient (cancel method).
        agent = agent_instances.get(stream_id)
        if agent:
            try:
                if hasattr(agent, 'interrupt'):
                    agent.interrupt("Cancelled by user")
                elif hasattr(agent, 'cancel'):
                    agent.cancel(stream_id, "Cancelled by user")
            except Exception as e:
                # Log but don't block the cancel flow
                import logging
                logging.getLogger(__name__).debug(
                    f"Failed to interrupt agent for stream {stream_id}: {e}"
                )
        else:
            # Agent not yet stored - cancel_event flag will be checked by agent thread
            import logging
            logging.getLogger(__name__).debug(
                f"Cancel requested for stream {stream_id} before agent ready - "
                f"cancel_event flag set, will be checked on agent startup"
            )

        # Clear any pending clarify prompt so the blocked tool call can unwind.
        try:
            from api.clarify import clear_pending as _clear_clarify_pending

            if agent and getattr(agent, "session_id", None):
                _clear_clarify_pending(agent.session_id)
        except Exception:
            logger.debug("Failed to clear clarify prompt during cancel")

        # Capture the queue while the stream still exists, but do not emit the
        # terminal cancel event until the session cleanup below confirms the turn
        # is still active. Otherwise a late Stop click can race with a successful
        # worker save and show cancel in the client while persistence says done.
        q = streams.get(stream_id)
        _emit_cancel_event = True

        # ── Eager session lock release (fixes #653) ──────────────────────────
        # Pop stream state now so the 409 guard in routes.py sees the session
        # as idle and allows new /api/chat/start immediately after cancel,
        # even if the agent thread is still blocked in a C-level syscall.
        # The worker thread's finally block uses .pop(key, None) too, so a
        # double-pop here is safe (no-op).
        streams.pop(stream_id, None)
        cancel_flags.pop(stream_id, None)
        agent_instances.pop(stream_id, None)
        # STREAM_PARTIAL_TEXT is intentionally NOT popped here — the agent thread may
        # still be appending tokens. We capture the snapshot two lines below; the
        # streaming finally block handles the cleanup when the thread exits.

        # Capture partial text and session_id while holding STREAMS_LOCK (avoids a
        # race where the agent thread deallocates the agent object or clears the
        # partial text after we release).
        # Session cleanup (get_session + save) must happen OUTSIDE the lock —
        # get_session() acquires LOCK, and the streaming thread does LOCK first
        # then STREAMS_LOCK, so inverting the order here would cause deadlock.
        _cancel_session_id = getattr(agent, 'session_id', None) if agent else None
        _cancel_partial_text = partial_texts.get(stream_id, '')
        # Fallback: check the live config's partial text map if we used an alias
        # and the text wasn't found in the alias (defensive, matches streams fallback above).
        if not _cancel_partial_text:
            live_partials = getattr(_live_config, 'STREAM_PARTIAL_TEXT', partial_texts)
            if live_partials is not partial_texts:
                _cancel_partial_text = live_partials.get(stream_id, '')
        # Capture reasoning trace and live tool calls (#1361 §A + §B)
        _cancel_reasoning = STREAM_REASONING_TEXT.get(stream_id, '')
        if not _cancel_reasoning:
            live_reasoning = getattr(_live_config, 'STREAM_REASONING_TEXT', STREAM_REASONING_TEXT)
            if live_reasoning is not STREAM_REASONING_TEXT:
                _cancel_reasoning = live_reasoning.get(stream_id, '')
        _cancel_tool_calls = STREAM_LIVE_TOOL_CALLS.get(stream_id, [])
        if not _cancel_tool_calls:
            live_tools = getattr(_live_config, 'STREAM_LIVE_TOOL_CALLS', STREAM_LIVE_TOOL_CALLS)
            if live_tools is not STREAM_LIVE_TOOL_CALLS:
                _cancel_tool_calls = live_tools.get(stream_id, [])

    # Session cleanup outside STREAMS_LOCK to preserve lock ordering.
    # Acquire the per-session _agent_lock too, mirroring every other session
    # writer (streaming success/error paths, periodic checkpoint, POST endpoints)
    # so the cancel-path mutation races neither the checkpoint thread nor
    # concurrent undo/retry calls.
    if _cancel_session_id:
        with _get_session_agent_lock(_cancel_session_id):
            try:
                _cs = get_session(_cancel_session_id)
                if not isinstance(getattr(_cs, 'messages', None), list):
                    _cs.messages = []
                if not _stream_writeback_is_current(_cs, stream_id):
                    # The stream has rotated to a different stream id (newer
                    # turn started, or the worker already finalized this one).
                    # Skip the cancel-marker append AND suppress the terminal
                    # cancel event so we don't contradict a possibly-already-
                    # delivered done payload (#2151 + #2154 / PR #2136).
                    logger.info(
                        "Skipping stale cancel writeback for session %s stream %s; active_stream_id=%s",
                        _cancel_session_id,
                        stream_id,
                        getattr(_cs, 'active_stream_id', None),
                    )
                    _emit_cancel_event = False
                    return True
                # ── Preserve the user's typed message before clearing pending state (#1298) ──
                # The agent's internal messages list (where the user message was appended at
                # the start of run_conversation()) may not have been merged back into
                # _cs.messages yet — cancel_stream() races with the streaming thread's final
                # _merge_display_messages_after_agent_result() call. Without this guard, the
                # user's message is lost: pending_user_message gets cleared below, and
                # _cs.messages still only contains messages from prior turns. The reporter
                # of #1298 sees their typed text vanish from chat after clicking Stop.
                #
                # Recovery rule: if pending_user_message is set AND the latest message in
                # _cs.messages isn't already a matching user turn, synthesize one. The
                # match check guards against double-append when the streaming thread DID
                # reach its merge step before cancel_stream() got the session lock.
                #
                # Wrapped in its own try/except so an unexpected _cs.messages shape (e.g.
                # in unit tests using Mock sessions) cannot escape and skip the rest of
                # the cleanup.
                try:
                    _pending_user = getattr(_cs, 'pending_user_message', None)
                    _pending_atts_raw = getattr(_cs, 'pending_attachments', None)
                    _pending_atts = list(_pending_atts_raw) if isinstance(_pending_atts_raw, (list, tuple)) else []
                    _pending_started = getattr(_cs, 'pending_started_at', None) or 0
                    _msgs_for_recovery = _cs.messages if isinstance(_cs.messages, list) else None
                    if _pending_user and _msgs_for_recovery is not None:
                        _last_user = None
                        for _m in reversed(_msgs_for_recovery):
                            if isinstance(_m, dict) and _m.get('role') == 'user':
                                _last_user = _m
                                break
                        _already_persisted = False
                        if _last_user is not None:
                            _last_content = _last_user.get('content')
                            _last_ts = _last_user.get('timestamp') or 0
                            # Only treat as already-persisted if the latest user turn
                            # was created AT OR AFTER the current turn's pending_started_at.
                            # An earlier turn whose content happens to be a substring
                            # (e.g. prior reply was "ok", user now types "ok please continue")
                            # must NOT short-circuit synthesis — that would re-introduce
                            # the data-loss bug this guard is supposed to prevent.
                            if isinstance(_last_content, str) and _last_ts >= _pending_started:
                                # Tolerate the workspace prefix the streaming thread prepends.
                                if _pending_user == _last_content or _pending_user in _last_content:
                                    _already_persisted = True
                        if not _already_persisted:
                            _user_turn: dict = {
                                'role': 'user',
                                'content': _pending_user,
                                'timestamp': int(time.time()),
                            }
                            if _pending_atts:
                                _user_turn['attachments'] = _pending_atts
                            _msgs_for_recovery.append(_user_turn)
                except Exception:
                    logger.debug(
                        "Failed to recover pending user message on cancel for %s",
                        _cancel_session_id,
                    )
                _cs.active_stream_id = None
                _cs.pending_user_message = None
                _cs.pending_attachments = []
                _cs.pending_started_at = None
                # Persist any partial assistant text that was streamed before cancel (#893).
                # Preserving partial content means the user sees what the agent had
                # produced rather than losing it entirely.  The marker is _partial=True
                # (for session/UI identification only) — NOT _error=True — so the partial
                # content IS kept in the history sent to the agent on the next user
                # message, letting the model continue from where it was cut off.
                # See the inner comment on the append call below for the rationale.
                #
                # #1361: Also persist reasoning trace and live tool calls that were
                # accumulated in thread-local variables but invisible to the cancel path.
                # This prevents paid-token data loss when cancelling mid-reasoning or
                # mid-tool-execution.
                partial_text = _cancel_partial_text.strip() if _cancel_partial_text else ''
                _stripped = ''
                if partial_text:
                    import re as _re
                    # Strip thinking/reasoning markup from partial content before saving.
                    # First pass: remove complete <thinking>...</thinking> blocks.
                    _stripped = _re.sub(r'<think(?:ing)?\b[^>]*>.*?</think(?:ing)?>',
                                        '', partial_text,
                                        flags=_re.DOTALL | _re.IGNORECASE).strip()
                    # Second pass: strip trailing UNCLOSED think/thinking block (the common
                    # cancel case — user stops mid-reasoning before the close tag appears).
                    _stripped = _re.sub(r'<think(?:ing)?\b[^>]*>.*',
                                        '', _stripped,
                                        flags=_re.DOTALL | _re.IGNORECASE).strip()
                # Determine whether there is anything to preserve beyond just the
                # cancel marker.  Content text, reasoning trace, or tool calls all
                # count (#1361 §C — previously only _stripped was checked, so a
                # reasoning-only or tool-only stream produced NO partial message).
                _has_reasoning = bool(_cancel_reasoning and _cancel_reasoning.strip())
                _has_tools = bool(_cancel_tool_calls)
                _cancel_marker_exists = _session_has_cancel_marker(_cs)
                _cancel_marker_idx = len(_cs.messages)
                if _cancel_marker_exists:
                    for _idx in range(len(_cs.messages) - 1, -1, -1):
                        _m = _cs.messages[_idx]
                        if not isinstance(_m, dict) or _m.get('role') != 'assistant':
                            continue
                        _content = str(_m.get('content') or '').strip().lower()
                        if any(pattern in _content for pattern in _CANCEL_MARKER_PATTERNS):
                            _cancel_marker_idx = _idx
                            break
                if _stripped or _has_reasoning or _has_tools:
                    _partial_msg: dict = {
                        'role': 'assistant',
                        'content': _stripped,  # may be empty for reasoning/tool-only turns
                        '_partial': True,
                        'timestamp': int(time.time()),
                    }
                    if _has_reasoning:
                        _partial_msg['reasoning'] = _cancel_reasoning.strip()
                    if _has_tools:
                        # NOTE: store under the private '_partial_tool_calls' key
                        # (NOT 'tool_calls'). The captured entries use the WebUI
                        # internal shape {name, args, done, duration, is_error}
                        # — they do NOT carry the OpenAI/Anthropic API id +
                        # function: {name, arguments} envelope. If we put them
                        # under 'tool_calls', `_sanitize_messages_for_api`
                        # (which whitelists 'tool_calls' via _API_SAFE_MSG_KEYS)
                        # would forward them to the next-turn LLM call and
                        # strict providers (OpenAI, Anthropic, Z.AI/GLM) would
                        # 400 on the malformed entries — turning a "data lost
                        # on cancel" bug into a "next message returns 400"
                        # bug, which is worse. The underscore-prefixed key is
                        # not in the whitelist, so sanitize strips it. The UI
                        # reads it via static/messages.js and renders it
                        # alongside the regular tool_calls path.
                        # (Opus pre-release review pass 2 of v0.50.251.)
                        _partial_msg['_partial_tool_calls'] = list(_cancel_tool_calls)
                    # Deduplicate against the full partial payload, not just
                    # non-empty content. Tool-only/reasoning-only partials have
                    # empty content, so a content-gated check can append the same
                    # failed turn repeatedly during cancel/replay recovery (#2592).
                    if not _partial_marker_already_present(
                        _cs.messages,
                        _partial_msg,
                        before_idx=_cancel_marker_idx,
                    ):
                        _cs.messages.insert(_cancel_marker_idx, _partial_msg)
                # Cancel marker — flagged _error=True so it is stripped from conversation
                # history on the next turn (prevents model from seeing "Task cancelled."
                # as a prior assistant reply).
                if not _cancel_marker_exists:
                    _cs.messages.append({
                        'role': 'assistant',
                        'content': _cancelled_turn_content(
                            'Task cancelled.',
                            _preferred_agent_display_name_for_session(_cs),
                        ),
                        '_error': True,
                        'provider_details': 'Task cancelled.',
                        'provider_details_label': 'Cancellation details',
                        'timestamp': int(time.time()),
                    })
                _cs.save()
            except Exception:
                logger.debug("Failed to clear session state on cancel for %s", _cancel_session_id)

    if _emit_cancel_event and q:
        try:
            q.put_nowait(('cancel', {'message': 'Cancelled by user'}))
        except Exception:
            logger.debug("Failed to put cancel event to queue")

    return True
