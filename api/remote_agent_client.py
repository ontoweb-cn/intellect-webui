"""RemoteAgentClient — HTTP/SSE client for a remote Intellect Agent (Gateway).

Connects to a remote Intellect Agent service (typically the Intellect Gateway)
over HTTP, providing the same conversational AI capabilities as the in-process
``AIAgent`` — but over the network.

Protocol: JSON-RPC over HTTP POST for synchronous calls, NDJSON streaming
(``Content-Type: application/x-ndjson``) for streaming calls.

Usage::

    client = RemoteAgentClient("http://gateway:9091")
    client.session_create(session_id="s1", model="claude-sonnet-4-6", ...)
    client.run_turn_streaming(
        session_id="s1",
        message="Hello",
        on_event=lambda ev: print(ev),
        on_done=lambda: print("done"),
    )
    client.close()

Environment variables:
    INTELLECT_REMOTE_AGENT_URL           — Base URL (required in remote mode)
    INTELLECT_REMOTE_AGENT_TOKEN         — Bearer token (optional)
    INTELLECT_REMOTE_AGENT_TIMEOUT       — Default timeout seconds (default: 300)
    INTELLECT_REMOTE_AGENT_CONNECT_TIMEOUT — TCP connect timeout (default: 10)
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Callable
from urllib import request, error as urllib_error

from api.helpers import is_http_url

logger = logging.getLogger(__name__)


def _record_stream_rate_limit_headers(headers: Any, params: dict[str, Any]) -> None:
    """Capture provider rate-limit headers forwarded on a streaming response."""
    try:
        if not headers:
            return
        header_keys = {str(k).lower() for k in headers.keys()}
        if not any(
            key.startswith(("x-ratelimit-", "anthropic-ratelimit-")) or key == "retry-after"
            for key in header_keys
        ):
            return
        provider = ""
        session_id = params.get("session_id") if isinstance(params, dict) else None
        if session_id:
            try:
                from api.models import get_session

                sess = get_session(str(session_id))
                provider = str(
                    getattr(sess, "model_provider", "")
                    or getattr(sess, "provider", "")
                    or ""
                ).strip().lower()
            except Exception:
                provider = ""
        if not provider:
            try:
                from api.config import get_config

                provider = str(get_config().get("model", {}).get("provider") or "").strip().lower()
            except Exception:
                provider = ""
        if not provider:
            return
        credential = None
        try:
            from api.providers import _get_provider_api_key

            credential = _get_provider_api_key(provider) or None
        except Exception:
            credential = None
        from api.rate_limits import record_provider_rate_limit_headers

        record_provider_rate_limit_headers(provider, headers, credential=credential)
    except Exception:
        logger.debug("Failed to capture stream rate-limit headers", exc_info=True)


# ── Constants ──────────────────────────────────────────────────────────────────

_REMOTE_AGENT_URL_ENV = "INTELLECT_REMOTE_AGENT_URL"
_REMOTE_AGENT_TOKEN_ENV = "INTELLECT_REMOTE_AGENT_TOKEN"
_DEFAULT_TIMEOUT = int(os.environ.get("INTELLECT_REMOTE_AGENT_TIMEOUT", "300"))
_DEFAULT_CONNECT_TIMEOUT = int(os.environ.get("INTELLECT_REMOTE_AGENT_CONNECT_TIMEOUT", "10"))
_MAX_RETRIES = int(os.environ.get("INTELLECT_REMOTE_AGENT_RETRIES", "3"))

# Known NDJSON event types from Gateway (pass-through — already WebUI-compatible).
#
# Core events (from StreamEvent mapping):
#   token, reasoning, status, tool, tool_complete
#
# Gateway-synthesized events:
#   tool_progress     — emitted after ToolCallStart, before tool execution
#   approval          — emitted when a tool requires user approval
#   approval_responded — emitted after approval is resolved
#   stream_end        — marks end of streaming phase (before terminal events)
#   message.complete  — final assistant message with usage (replaces "done")
#   metering          — token/cost summary at turn completion
#   error             — error message (also used for cancel: message starts with
#                       "interrupted")
#
# Stub events (Gateway emits empty placeholders, future P5):
#   interim_assistant, clarify, compressing, compressed, goal, goal_continue
#
# Important notes for consumers:
#   - Gateway does NOT emit "done" — listen for "message.complete" instead.
#   - Gateway does NOT emit a dedicated "cancel" — cancel is conveyed via
#     error events whose "message" starts with "interrupted".
#   - Since Gateway events are already WebUI-compatible, we pass them through
#     as-is. The _to_sse_event conversion that Rust bridge needs is NOT needed
#     here.

# ── Error classes ──────────────────────────────────────────────────────────────


class RemoteAgentError(Exception):
    """Raised when the remote agent returns an error response."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        self.code = code
        self.message = message
        self.data = data
        super().__init__(f"[{code}] {message}")


class RemoteAgentTimeoutError(RemoteAgentError):
    """Raised when a remote call times out."""

    def __init__(self, message: str = "Remote agent call timed out") -> None:
        super().__init__(-32000, message)


class RemoteAgentConnectionError(RemoteAgentError):
    """Raised when the remote agent is unreachable."""

    def __init__(self, message: str = "Remote agent unreachable") -> None:
        super().__init__(-32001, message)


# ── Client class ───────────────────────────────────────────────────────────────


class RemoteAgentClient:
    """HTTP client for a remote Intellect Agent service (Gateway).

    Manages HTTP connections, sends JSON-RPC requests, and reads
    NDJSON streaming responses.  Designed to be used per-turn (stateless
    HTTP) with an optional persistent connection pool for reuse.

    Thread-safe for synchronous calls.  Streaming calls spawn a daemon
    reader thread and return immediately; the caller is responsible for
    synchronisation via *on_event* / *on_done* callbacks.
    """

    def __init__(
        self,
        base_url: str,
        *,
        api_token: str | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
        connect_timeout: float = _DEFAULT_CONNECT_TIMEOUT,
        identity_headers: dict[str, str] | None = None,
    ) -> None:
        """
        Args:
            base_url: Remote agent base URL (e.g. ``http://gateway:9091``).
            api_token: Optional Bearer token for ``Authorization`` header.
            timeout: Default timeout for synchronous calls (seconds).
            connect_timeout: TCP connection timeout (seconds).
            identity_headers: Optional per-request identity headers forwarded
                to the Gateway (``X-Intellect-User/Team/Project/Tenant``).
        """
        self._base_url = str(base_url).rstrip("/")
        if not is_http_url(self._base_url):
            raise ValueError(
                f"RemoteAgentClient base_url must use http or https: {base_url!r}"
            )
        self._api_token = api_token
        self._timeout = timeout
        self._connect_timeout = connect_timeout
        self._identity_headers = dict(identity_headers or {})
        self._seq = 0
        self._lock = threading.Lock()
        self._opener = request.OpenerDirector()
        # Keep-Alive handler for connection reuse
        self._opener.add_handler(request.HTTPHandler())
        self._opener.add_handler(request.HTTPSHandler())
        # Manual OpenerDirector() does not include urllib's default handlers;
        # without HTTPErrorProcessor non-2xx responses are returned as normal
        # responses and every `except HTTPError` branch below is dead code.
        self._opener.add_handler(request.HTTPErrorProcessor())
        self._opener.add_handler(request.HTTPDefaultErrorHandler())

    # ── Public API ───────────────────────────────────────────────────────

    # ── Lifecycle ──────────────────────────────────────────────────────

    def health_check(self) -> dict:
        """GET /health — return status and capabilities dict.

        Returns the parsed JSON response from the remote agent's health
        endpoint.  Example::

            {"status": "ok", "version": "v2026.6.0", "capabilities": {...}}
        """
        return self._get("/health")

    def get_version(self) -> dict:
        """GET /version — return version info dict.

        Example::

            {"version": "v2026.6.0", "git_describe": "v2026.6.0-3-gabc1234"}
        """
        return self._get("/version")

    # ── Multi-user (P4) ──────────────────────────────────────────────────

    def get_teams(self) -> list[dict]:
        """GET /api/teams — list teams from the Gateway.

        Returns a list of team objects.  Requires a member token (``imt_*``)
        for authentication; with a global token the Gateway returns teams
        visible to the authenticated principal.

        Example::

            [{"id": "team_abc", "slug": "engineering", "display_name": "Engineering"}]
        """
        result = self._get("/api/teams")
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            return result.get("teams", result.get("data", []))
        return []

    def get_projects(self, team_id: str | None = None) -> list[dict]:
        """GET /api/projects — list projects from the Gateway.

        Args:
            team_id: Optionally filter projects by team.

        Returns a list of project objects.

        Example::

            [{"id": "proj_1", "slug": "webui", "display_name": "WebUI"}]
        """
        path = "/api/projects"
        if team_id:
            from urllib.parse import urlencode
            path = f"/api/projects?{urlencode({'team_id': team_id})}"
        result = self._get(path)
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            return result.get("projects", result.get("data", []))
        return []

    # ── OAuth login (T8b) ────────────────────────────────────────────────

    def oauth_login(self, provider_id: str) -> dict:
        """POST /oauth/login — start an OAuth login flow via the Gateway.

        Args:
            provider_id: The OAuth provider ID to authenticate with.

        Returns the Gateway's login response dict.
        """
        return self.raw_post("/oauth/login", {"provider_id": provider_id})

    def close(self) -> None:
        """Release the HTTP connection pool.

        After calling this, the client should not be reused.  Create a new
        instance for subsequent requests.
        """
        try:
            self._opener.close()
        except Exception:
            pass

    # ── Session management ─────────────────────────────────────────────

    def session_create(
        self,
        session_id: str,
        model: str,
        provider: str,
        base_url: str | None,
        api_key: str | None,
        *,
        platform: str = "webui",
        source: str = "webui",
        quiet_mode: bool = True,
        enabled_toolsets: list[str] | None = None,
        fallback_model: list[dict] | str | None = None,
        prefill_messages: list[dict] | None = None,
        reasoning_config: dict | None = None,
        max_iterations: int | None = None,
        max_tokens: int | None = None,
        api_mode: str | None = None,
        credential_pool: list[dict] | None = None,
        member_context: dict | None = None,
        messages: list[dict] | None = None,
        rag: dict | None = None,
    ) -> dict:
        """POST /v1/agent/session.create — create or restore an agent session.

        The remote agent creates a runtime session handle.  All durable
        state lives on the WebUI side; the *messages* list carries full
        conversation history for multi-turn contexts.

        Returns the ``result`` dict, e.g.:
        ``{"session_id": "...", "created": true, "message_count": 2}``.
        """
        params: dict[str, Any] = {
            "session_id": session_id,
            "model": model,
            "provider": provider,
            "base_url": base_url,
            "api_key": api_key,
            "platform": platform,
            "source": source,
            "quiet_mode": quiet_mode,
        }
        if enabled_toolsets is not None:
            params["enabled_toolsets"] = enabled_toolsets
        if fallback_model is not None:
            params["fallback_model"] = fallback_model
        if prefill_messages is not None:
            params["prefill_messages"] = prefill_messages
        if reasoning_config is not None:
            params["reasoning_config"] = reasoning_config
        if max_iterations is not None:
            params["max_iterations"] = max_iterations
        if max_tokens is not None:
            params["max_tokens"] = max_tokens
        if api_mode is not None:
            params["api_mode"] = api_mode
        if credential_pool is not None:
            params["credential_pool"] = credential_pool
        if member_context is not None:
            params["member_context"] = member_context
        if messages is not None:
            params["messages"] = messages
        if rag is not None:
            params["rag"] = rag
        return self.get_result("session.create", params)

    def session_close(self, session_id: str) -> dict:
        """POST /v1/agent/session.close — close a session."""
        return self.get_result("session.close", {"session_id": session_id})

    def session_delete(self, session_id: str, *, timeout: float | None = None) -> dict:
        """DELETE /api/sessions/{id} — purge the session on the Gateway side.

        Uses the REST endpoint rather than a JSON-RPC method: it already owns
        the visibility/owner check and the storage cascade.

        A 404 means the Gateway never persisted this session (e.g. it was
        created locally but no turn ran yet), so it is treated as success —
        deletion is idempotent from the caller's point of view.
        """
        from urllib.parse import quote

        use_timeout = timeout if timeout is not None else self._timeout
        url = f"{self._base_url}/api/sessions/{quote(session_id, safe='')}"
        headers: dict[str, str] = {"Accept": "application/json"}
        if self._api_token:
            headers["Authorization"] = f"Bearer {self._api_token}"

        req = request.Request(url, headers=headers, method="DELETE")
        try:
            with request.urlopen(req, timeout=use_timeout) as resp:  # nosec B310
                raw = resp.read()
            return json.loads(raw) if raw else {"ok": True}
        except urllib_error.HTTPError as e:
            if e.code == 404:
                return {"ok": True, "deleted": False}
            raise RemoteAgentError(
                e.code, f"session_delete failed: HTTP {e.code}"
            ) from e
        except urllib_error.URLError as e:
            raise RemoteAgentConnectionError(
                f"session_delete unreachable: {e.reason}"
            ) from e

    def session_commit(self, session_id: str, messages: list[dict] | None = None) -> dict:
        """POST /v1/agent/session.commit — commit session memory.

        ``messages``: WebUI 持有的会话历史（[{role, content}, …]）。gateway
        合约要求 ≥2 条（user+assistant with content）；缺省时网关自 v0.8.24
        起返回 400（远端形态下网关不持久化 user 消息，DB 回退不可用）。
        """
        params: dict[str, Any] = {"session_id": session_id}
        if messages:
            params["messages"] = messages
        return self.get_result("session.commit", params)

    def session_get_usage(self, session_id: str) -> dict:
        """POST /v1/agent/session.get_usage — get session token usage."""
        return self.get_result("session.get_usage", {"session_id": session_id})

    def session_rewind(
        self,
        session_id: str,
        *,
        user_ordinal: int | None = None,
        message_uid: str | None = None,
        mode: str = "truncate",
        dry_run: bool = False,
        fork_id: str | None = None,
        fork_title: str | None = None,
        timeout: float | None = None,
    ) -> dict:
        """POST /api/sessions/{id}/rewind — durable truncate / fork_before.

        This is the *authoritative* history mutation (team PG).  The WebUI
        sidecar transcript is only a mirror and must be truncated by the
        caller afterwards.  A 404 means the Gateway has not persisted this
        session (pure-local WebUI session), so callers may fall back to the
        legacy local truncation.

        ``user_ordinal`` counts user turns from 1 (negative counts from the
        tail: ``-1`` = last).  Exactly one of ``user_ordinal`` /
        ``message_uid`` is required.

        Rewind is not idempotent for negative ordinals (a retried ``-1``
        would delete the *next* turn), so there is no retry loop here.
        """
        from urllib.parse import quote

        if (user_ordinal is None) == (message_uid is None):
            raise ValueError(
                "session_rewind requires exactly one of user_ordinal/message_uid"
            )

        payload: dict[str, Any] = {
            "target": (
                {"user_ordinal": int(user_ordinal)}
                if user_ordinal is not None
                else {"message_uid": str(message_uid)}
            ),
            "mode": mode,
            "dry_run": bool(dry_run),
        }
        if fork_id or fork_title:
            fork: dict[str, Any] = {}
            if fork_id:
                fork["id"] = str(fork_id)
            if fork_title:
                fork["title"] = str(fork_title)
            payload["fork"] = fork

        url = f"{self._base_url}/api/sessions/{quote(session_id, safe='')}/rewind"
        body = json.dumps(payload).encode("utf-8")
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._api_token:
            headers["Authorization"] = f"Bearer {self._api_token}"
        if self._identity_headers:
            headers.update(self._identity_headers)

        use_timeout = timeout if timeout is not None else min(self._timeout, 60.0)
        req = request.Request(url, data=body, headers=headers, method="POST")
        try:
            with request.urlopen(req, timeout=use_timeout) as resp:  # nosec B310
                raw = resp.read()
            return json.loads(raw) if raw else {}
        except urllib_error.HTTPError as e:
            detail: Any = None
            message = f"session_rewind failed: HTTP {e.code}"
            try:
                detail = json.loads(e.read() or b"{}")
                err = detail.get("error") if isinstance(detail, dict) else None
                if isinstance(err, dict):
                    message = str(err.get("message") or err.get("code") or message)
                elif isinstance(err, str):
                    message = err
            except Exception:
                pass
            raise RemoteAgentError(e.code, message, detail) from e
        except urllib_error.URLError as e:
            raise RemoteAgentConnectionError(
                f"session_rewind unreachable: {e.reason}"
            ) from e

    # ── Streaming ──────────────────────────────────────────────────────

    def run_turn_streaming(
        self,
        session_id: str,
        message: str = "",
        *,
        system_message: str | None = None,
        conversation_history: list[dict] | None = None,
        task_id: str | None = None,
        persist_user_message: bool = True,
        ephemeral: bool = False,
        member_context: dict | None = None,
        content: list[dict] | None = None,
        goal_state: dict | None = None,
        on_event: Callable[[dict], None],
        on_done: Callable[[], None],
    ) -> None:
        """POST /v1/agent/run_turn — streaming turn with callbacks.

        Sends the request, spawns a daemon reader thread that parses NDJSON
        event lines from the response body, and calls *on_event* for each.
        Calls *on_done* when the final JSON-RPC response line arrives (or
        on error / EOF).

        The caller must supply thread-safe *on_event* and *on_done*.

        When *content* is provided (a list of OpenAI-format content parts
        with ``type``: ``text`` / ``image_url``), it is sent as the
        ``content`` field to the Gateway.  Otherwise *message* is sent as
        a plain-text ``message`` field for backward compatibility.
        """
        params: dict[str, Any] = {
            "session_id": session_id,
            "persist_user_message": persist_user_message,
            "ephemeral": ephemeral,
        }
        # Prefer content (multimodal) over message (plain text).  The
        # Gateway should accept either.
        if content is not None:
            params["content"] = content
        else:
            params["message"] = message
        if system_message is not None:
            params["system_message"] = system_message
        if conversation_history is not None:
            params["conversation_history"] = conversation_history
        if task_id is not None:
            params["task_id"] = task_id
        if member_context is not None:
            params["member_context"] = member_context
        if goal_state is not None:
            params["goal_state"] = goal_state

        self._stream_request("run_turn", params, on_event, on_done)

    # ── Synchronous completion ─────────────────────────────────────────

    def run_turn_sync(
        self,
        session_id: str,
        message: str = "",
        *,
        system_message: str | None = None,
        conversation_history: list[dict] | None = None,
        task_id: str | None = None,
        max_tokens: int = 700,
        temperature: float = 0.2,
        timeout: float = 30.0,
        reasoning_config: dict | None = None,
        ephemeral: bool = True,
        content: list[dict] | None = None,
    ) -> dict:
        """POST /v1/agent/run_turn/sync — synchronous single-turn completion.

        Returns: ``{"text": "...", "finish_reason": "stop", "usage": {...}}``.

        When *content* is provided (OpenAI-format content parts), it is
        sent as the ``content`` field instead of the plain-text ``message``.
        """
        params: dict[str, Any] = {
            "session_id": session_id,
            "persist_user_message": False,
            "ephemeral": ephemeral,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "timeout": timeout,
        }
        if content is not None:
            params["content"] = content
        else:
            params["message"] = message
        if system_message is not None:
            params["system_message"] = system_message
        if conversation_history is not None:
            params["conversation_history"] = conversation_history
        if task_id is not None:
            params["task_id"] = task_id
        if reasoning_config is not None:
            params["reasoning_config"] = reasoning_config
        return self.get_result("run_turn/sync", params, timeout=timeout)

    # ── Control ────────────────────────────────────────────────────────

    def cancel(self, session_id: str, reason: str = "Cancelled by user") -> dict:
        """POST /v1/agent/cancel — interrupt an active turn.

        Returns: ``{"cancelled": true}``.
        """
        return self.get_result("cancel", {
            "session_id": session_id,
            "reason": reason,
        })

    def steer(self, session_id: str, text: str) -> dict:
        """POST /v1/agent/steer — inject steer text into an active turn.

        Returns: ``{"accepted": true, "applied": false, "note": "..."}``.

        Note: the method name ``steer`` intentionally mirrors ``AIAgent.steer()``
        so that ``hasattr(agent, 'steer')`` dispatch works for both in-process
        and remote agents in ``_handle_chat_steer()``.
        """
        return self.get_result("steer", {
            "session_id": session_id,
            "text": text,
        })

    def resolve_approval(
        self,
        session_id: str,
        choice: str = "once",
        *,
        all_pending: bool = False,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Resolve a pending tool approval via the Gateway.

        The Gateway (agent_api.rs:335) registers ``session_id`` as both the
        run_id and approval_key, so the URL is ``/v1/runs/{session_id}/approval``
        — NOT under ``/v1/agent/`` like the other methods.

        Implements 1 automatic retry on connection errors — approval is a
        user-initiated action and should tolerate transient network issues.

        Args:
            session_id: The session ID (also the run_id on Gateway).
            choice: ``"once"``, ``"session"``, ``"always"``, or ``"deny"``.
                The Gateway also accepts ``"approve"``/``"approved"``/``"allow"``
                (→ once) and ``"denied"``/``"reject"`` (→ deny).
            all_pending: If True, resolve ALL pending approvals at once.
            timeout: Override the default HTTP timeout (seconds).

        Returns:
            Gateway response::

                {"object": "intellect.run.approval_response",
                 "run_id": "...", "choice": "once", "resolved": 1}

        Raises:
            RemoteAgentError: On HTTP 4xx/5xx with structured error body.
            RemoteAgentConnectionError: On connection failure (after 1 retry).
        """
        url = f"{self._base_url}/v1/runs/{session_id}/approval"
        body: dict[str, Any] = {"choice": choice}
        if all_pending:
            body["all"] = True

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._api_token:
            headers["Authorization"] = f"Bearer {self._api_token}"

        req_timeout = timeout if timeout is not None else self._timeout
        last_error: Exception | None = None

        for attempt in range(2):  # 1 initial + 1 retry
            try:
                req = request.Request(
                    url,
                    data=json.dumps(body).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with self._opener.open(req, timeout=req_timeout) as resp:
                    resp_body = resp.read().decode("utf-8", errors="replace")
            except urllib_error.HTTPError as e:
                try:
                    err_body = e.read().decode("utf-8", errors="replace")
                    err_data = json.loads(err_body)
                    if isinstance(err_data, dict) and "error" in err_data:
                        err_msg = err_data["error"].get("message", str(e))
                    else:
                        err_msg = str(e)
                except Exception:
                    err_msg = str(e)
                # 4xx errors are not retried (client mistake)
                raise RemoteAgentError(e.code or -32603, err_msg) from e
            except urllib_error.URLError as e:
                last_error = RemoteAgentConnectionError(
                    f"Cannot reach remote agent at {self._base_url}: {e.reason}"
                )
                if attempt == 0:
                    continue  # retry once
                raise last_error from e
            except (ConnectionError, OSError, TimeoutError) as e:
                last_error = RemoteAgentConnectionError(
                    f"Cannot connect to remote agent at {self._base_url}: {e}"
                )
                if attempt == 0:
                    continue
                raise last_error from e

            # Parse response
            try:
                data = json.loads(resp_body)
            except json.JSONDecodeError as e:
                raise RemoteAgentError(
                    -32700,
                    f"Invalid JSON response from remote agent: {resp_body[:200]}"
                ) from e

            if isinstance(data, dict) and "error" in data:
                err = data["error"]
                raise RemoteAgentError(
                    err.get("code", -32603),
                    err.get("message", "Unknown remote error"),
                    err.get("data"),
                )
            return data

        # Should not reach here — safety net
        if last_error is not None:
            raise last_error
        raise RemoteAgentError(-32603, "Unknown error")

    # ── Compression ────────────────────────────────────────────────────

    def compress(
        self,
        session_id: str,
        messages: list[dict],
        current_tokens: int,
        focus_topic: str,
        *,
        model: str,
        provider: str,
        base_url: str,
        api_key: str,
    ) -> dict:
        """POST /v1/agent/compress — compress conversation context.

        Returns: ``{"compressed_messages": [...], "original_tokens": ..., "compressed_tokens": ...}``.
        """
        return self.get_result("compress", {
            "session_id": session_id,
            "messages": messages,
            "current_tokens": current_tokens,
            "focus_topic": focus_topic,
            "model": model,
            "provider": provider,
            "base_url": base_url,
            "api_key": api_key,
        })

    # ── Model catalog ──────────────────────────────────────────────────

    def get_model_catalog(self, provider_filter: str | None = None) -> dict:
        """POST /v1/agent/model.catalog — return model listing.

        Args:
            provider_filter: Optional provider ID to filter results.

        Returns the ``result`` dict with a ``providers`` key.

        Normalizes the Gateway response to always use a consistent list
        format for ``providers`` regardless of whether the Gateway returns
        a dict (legacy) or list (Track B+).
        """
        params: dict[str, Any] = {}
        if provider_filter:
            params["provider_filter"] = provider_filter
        result = self.get_result("model.catalog", params)
        # T10: normalize Gateway response — accept both dict (legacy) and
        # list (Track B+) formats, always return a list for callers.
        raw = result.get("providers", [])
        if isinstance(raw, dict):
            # Legacy: {"pid": {"models": [...], "display_name": ...}}
            result["providers"] = [
                dict(v, id=str(k)) for k, v in raw.items() if isinstance(v, dict)
            ]
        elif not isinstance(raw, list):
            result["providers"] = []
        return result

    # ── Internal: synchronous RPC ───────────────────────────────────────

    def _request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict:
        """Send a JSON-RPC request and return the parsed response dict.

        Raises:
            RemoteAgentConnectionError: on network failure after retries.
            RemoteAgentTimeoutError: on timeout.
            RemoteAgentError: on JSON-RPC error response.
        """
        use_timeout = timeout if timeout is not None else self._timeout
        last_error: Exception | None = None

        for attempt in range(_MAX_RETRIES):
            try:
                return self._do_request(method, params, use_timeout)
            except RemoteAgentTimeoutError:
                raise  # never retry timeouts
            except RemoteAgentConnectionError as e:
                last_error = e
                if attempt < _MAX_RETRIES - 1:
                    backoff = 2 ** attempt
                    logger.debug(
                        "RemoteAgentClient: retry %d/%d in %ds for %s",
                        attempt + 1, _MAX_RETRIES, backoff, method,
                    )
                    time.sleep(backoff)
                else:
                    raise
            except RemoteAgentError:
                raise  # application errors are not retried

        # Should not reach here, but defensively re-raise
        if last_error is not None:
            raise last_error
        raise RemoteAgentError(-32603, "Unknown error")

    def _do_request(
        self,
        method: str,
        params: dict[str, Any] | None,
        timeout: float,
    ) -> dict:
        """Single HTTP request attempt (no retry logic)."""
        url = f"{self._base_url}/v1/agent/{method}"
        body = json.dumps({
            "id": uuid.uuid4().hex,
            "params": params or {},
        }).encode("utf-8")

        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            # P5: Idempotency-Key enables safe retries — the Gateway
            # deduplicates requests with the same key within a window.
            "Idempotency-Key": uuid.uuid4().hex,
        }
        if self._api_token:
            headers["Authorization"] = f"Bearer {self._api_token}"
        if self._identity_headers:
            headers.update(self._identity_headers)

        req = request.Request(
            url,
            data=body,
            headers=headers,
            method="POST",
        )

        try:
            with self._opener.open(req, timeout=timeout) as resp:
                resp_body = resp.read().decode("utf-8", errors="replace")
        except urllib_error.HTTPError as e:
            # Try to parse error body for a structured message
            try:
                err_body = e.read().decode("utf-8", errors="replace")
                err_data = json.loads(err_body)
                _err = err_data.get("error") if isinstance(err_data, dict) else None
                if isinstance(_err, dict):
                    err_msg = str(_err.get("message") or e)
                elif isinstance(_err, str) and _err:
                    err_msg = _err
                else:
                    err_msg = str(e)
            except Exception:
                err_msg = str(e)
            if e.code in (500, 502, 503, 504):
                raise RemoteAgentConnectionError(
                    f"Remote agent server error ({e.code}): {err_msg}"
                ) from e
            raise RemoteAgentError(
                e.code or -32603, err_msg
            ) from e
        except urllib_error.URLError as e:
            raise RemoteAgentConnectionError(
                f"Cannot reach remote agent at {self._base_url}: {e.reason}"
            ) from e
        except (ConnectionError, OSError, TimeoutError) as e:
            raise RemoteAgentConnectionError(
                f"Cannot connect to remote agent at {self._base_url}: {e}"
            ) from e

        try:
            data = json.loads(resp_body)
        except json.JSONDecodeError as e:
            raise RemoteAgentError(
                -32700,
                f"Invalid JSON response from remote agent: {resp_body[:200]}"
            ) from e

        if isinstance(data, dict) and "error" in data:
            err = data["error"]
            if isinstance(err, dict):
                raise RemoteAgentError(
                    err.get("code", -32603),
                    err.get("message", "Unknown remote error"),
                    err.get("data"),
                )
            raise RemoteAgentError(-32603, str(err) or "Unknown remote error")

        return data

    def _get(self, path: str) -> dict:
        """GET request to a path on the remote agent."""
        url = f"{self._base_url}{path}"
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Idempotency-Key": uuid.uuid4().hex,
        }
        if self._api_token:
            headers["Authorization"] = f"Bearer {self._api_token}"

        req = request.Request(url, headers=headers, method="GET")

        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                resp_body = resp.read().decode("utf-8", errors="replace")
        except urllib_error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")
                err_data = json.loads(err_body)
                _err = err_data.get("error") if isinstance(err_data, dict) else None
                if isinstance(_err, dict):
                    err_msg = str(_err.get("message") or e)
                elif isinstance(_err, str) and _err:
                    err_msg = _err
                else:
                    err_msg = str(e)
            except Exception:
                err_msg = str(e)
            raise RemoteAgentError(
                e.code or -32603,
                f"Gateway {path} failed ({e.code}): {err_msg}"
            ) from e
        except urllib_error.URLError as e:
            raise RemoteAgentConnectionError(
                f"Cannot reach remote agent at {self._base_url}: {e.reason}"
            ) from e
        except (ConnectionError, OSError) as e:
            raise RemoteAgentConnectionError(
                f"Cannot connect to remote agent: {e}"
            ) from e

        try:
            return json.loads(resp_body)
        except json.JSONDecodeError as e:
            raise RemoteAgentError(
                -32700,
                f"Invalid JSON from {path}: {resp_body[:200]}"
            ) from e

    # ── T8: raw HTTP methods for non-agent endpoints ─────────────────────
    # The Gateway also serves endpoints outside /v1/agent/ (e.g. /oauth/*,
    # /health, /version).  These methods send requests to the base URL
    # without prepending the /v1/agent/ prefix used by _get / _request.

    def raw_get(self, path: str, extra_headers: dict[str, str] | None = None) -> Any:
        """GET request to an arbitrary path on the remote Gateway.

        Unlike :meth:`_get`, this does NOT prepend ``/v1/agent/``.
        Use this for Gateway endpoints like ``/oauth/providers``,
        ``/health``, ``/version``, etc.

        ``extra_headers`` are merged into the request headers (e.g. the
        ``X-Intellect-User`` identity header for KB proxy calls).

        Returns the parsed JSON body (may be a list or dict).
        """
        url = f"{self._base_url}{path}"
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Idempotency-Key": uuid.uuid4().hex,
        }
        if self._api_token:
            headers["Authorization"] = f"Bearer {self._api_token}"
        if extra_headers:
            headers.update(extra_headers)

        req = request.Request(url, headers=headers, method="GET")

        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                resp_body = resp.read().decode("utf-8", errors="replace")
        except urllib_error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")
                err_data = json.loads(err_body)
                _err = err_data.get("error") if isinstance(err_data, dict) else None
                if isinstance(_err, dict):
                    err_msg = str(_err.get("message") or e)
                elif isinstance(_err, str) and _err:
                    err_msg = _err
                else:
                    err_msg = str(e)
            except Exception:
                err_msg = str(e)
            raise RemoteAgentError(
                e.code or -32603,
                f"Gateway {path} failed ({e.code}): {err_msg}"
            ) from e
        except urllib_error.URLError as e:
            raise RemoteAgentConnectionError(
                f"Cannot reach remote agent at {self._base_url}: {e.reason}"
            ) from e
        except (ConnectionError, OSError) as e:
            raise RemoteAgentConnectionError(
                f"Cannot connect to remote agent: {e}"
            ) from e

        try:
            return json.loads(resp_body)
        except json.JSONDecodeError as e:
            raise RemoteAgentError(
                -32700,
                f"Invalid JSON from {path}: {resp_body[:200]}"
            ) from e

    def raw_post(
        self,
        path: str,
        body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        """POST request to an arbitrary path on the remote Gateway.

        Unlike :meth:`_request`, this does NOT prepend ``/v1/agent/`` and
        does NOT wrap the body in ``{"params": ...}`` JSON-RPC envelope.
        Use this for Gateway endpoints like ``/oauth/login``.

        ``extra_headers`` are merged into the request headers (e.g. the
        ``X-Intellect-User`` identity header for KB proxy calls).

        Returns the parsed JSON body.
        """
        url = f"{self._base_url}{path}"
        data = json.dumps(body or {}).encode("utf-8")
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Idempotency-Key": uuid.uuid4().hex,
        }
        if self._api_token:
            headers["Authorization"] = f"Bearer {self._api_token}"
        if extra_headers:
            headers.update(extra_headers)

        req = request.Request(url, data=data, headers=headers, method="POST")

        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                resp_body = resp.read().decode("utf-8", errors="replace")
        except urllib_error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")
                err_data = json.loads(err_body)
                _err = err_data.get("error") if isinstance(err_data, dict) else None
                if isinstance(_err, dict):
                    err_msg = str(_err.get("message") or e)
                elif isinstance(_err, str) and _err:
                    err_msg = _err
                else:
                    err_msg = str(e)
            except Exception:
                err_msg = str(e)
            raise RemoteAgentError(
                e.code or -32603,
                f"Gateway {path} failed ({e.code}): {err_msg}"
            ) from e
        except urllib_error.URLError as e:
            raise RemoteAgentConnectionError(
                f"Cannot reach remote agent at {self._base_url}: {e.reason}"
            ) from e
        except (ConnectionError, OSError) as e:
            raise RemoteAgentConnectionError(
                f"Cannot connect to remote agent: {e}"
            ) from e

        try:
            return json.loads(resp_body)
        except json.JSONDecodeError as e:
            raise RemoteAgentError(
                -32700,
                f"Invalid JSON from {path}: {resp_body[:200]}"
            ) from e

    def raw_put(
        self,
        path: str,
        body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        """PUT request to an arbitrary path on the remote Gateway."""
        return self._raw_request(
            "PUT",
            path,
            data=json.dumps(body or {}).encode("utf-8"),
            content_type="application/json",
            extra_headers=extra_headers,
        )

    def raw_delete(self, path: str, extra_headers: dict[str, str] | None = None) -> Any:
        """DELETE request to an arbitrary path on the remote Gateway."""
        return self._raw_request("DELETE", path, extra_headers=extra_headers)

    def raw_post_bytes(
        self,
        path: str,
        data: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        """POST raw bytes (e.g. multipart upload) to the remote Gateway."""
        return self._raw_request(
            "POST",
            path,
            data=data,
            content_type=content_type,
            extra_headers=extra_headers,
        )

    def _raw_request(
        self,
        method: str,
        path: str,
        *,
        data: bytes | None = None,
        content_type: str = "application/json",
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        """Shared raw HTTP helper for PUT/DELETE/multipart gateway calls."""
        url = f"{self._base_url}{path}"
        headers: dict[str, str] = {
            "Accept": "application/json",
            "Idempotency-Key": uuid.uuid4().hex,
        }
        if data is not None:
            headers["Content-Type"] = content_type
        if self._api_token:
            headers["Authorization"] = f"Bearer {self._api_token}"
        if extra_headers:
            headers.update(extra_headers)

        req = request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self._timeout) as resp:
                resp_body = resp.read().decode("utf-8", errors="replace")
        except urllib_error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")
                err_data = json.loads(err_body)
                _err = err_data.get("error") if isinstance(err_data, dict) else None
                if isinstance(_err, dict):
                    err_msg = str(_err.get("message") or e)
                elif isinstance(_err, str) and _err:
                    err_msg = _err
                else:
                    err_msg = str(e)
            except Exception:
                err_msg = str(e)
            raise RemoteAgentError(
                e.code or -32603,
                f"Gateway {path} failed ({e.code}): {err_msg}",
            ) from e
        except urllib_error.URLError as e:
            raise RemoteAgentConnectionError(
                f"Cannot reach remote agent at {self._base_url}: {e.reason}",
            ) from e
        except (ConnectionError, OSError) as e:
            raise RemoteAgentConnectionError(
                f"Cannot connect to remote agent: {e}",
            ) from e

        try:
            return json.loads(resp_body)
        except json.JSONDecodeError as e:
            raise RemoteAgentError(
                -32700,
                f"Invalid JSON from {path}: {resp_body[:200]}",
            ) from e

    def get_result(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> dict:
        """Call method and return just the ``result`` dict.

        Raises ``RemoteAgentError`` on error responses.
        """
        resp = self._request(method, params, timeout=timeout)
        if isinstance(resp, dict) and "result" in resp:
            result = resp["result"]
            if isinstance(result, dict):
                return result
        # Some endpoints return the data directly (e.g. /health, /version)
        if isinstance(resp, dict) and "error" not in resp:
            return resp
        raise RemoteAgentError(-32603, f"Unexpected response format from {method}")

    # ── Internal: streaming RPC ─────────────────────────────────────────

    def _stream_request(
        self,
        method: str,
        params: dict[str, Any],
        on_event: Callable[[dict], None],
        on_done: Callable[[], None],
    ) -> None:
        """Send a streaming request and spawn a daemon reader thread.

        The reader parses NDJSON lines from the response body:
        - Lines with a ``"type"`` key are events → dispatched to *on_event*.
        - Lines without a ``"type"`` key are the terminal response → *on_done*.
        - Connection drops, timeouts, or parse errors also trigger *on_done*.
        """

        def _reader() -> None:
            try:
                lines = self._do_stream_request(method, params)
                for line in lines:
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        logger.debug(
                            "RemoteAgentClient: unparseable stream line: %.200s", line
                        )
                        continue

                    # Event line: has "type" key → dispatch
                    if "type" in msg:
                        try:
                            on_event(msg)
                        except Exception:
                            logger.exception(
                                "RemoteAgentClient: on_event failed for type=%s",
                                msg.get("type", "?"),
                            )
                        continue

                    # Non-event line: terminal response (no "type" key)
                    try:
                        on_done()
                    except Exception:
                        logger.exception("RemoteAgentClient: on_done failed")
                    return

                # EOF without terminal response → call on_done anyway
                try:
                    on_done()
                except Exception:
                    logger.exception("RemoteAgentClient: on_done failed on EOF")

            except RemoteAgentTimeoutError:
                logger.warning("RemoteAgentClient: streaming timed out for %s", method)
                try:
                    on_done()
                except Exception:
                    logger.exception("RemoteAgentClient: on_done failed on timeout")
            except RemoteAgentConnectionError as e:
                logger.warning("RemoteAgentClient: connection lost during streaming: %s", e)
                try:
                    on_done()
                except Exception:
                    logger.exception("RemoteAgentClient: on_done failed on connection error")
            except Exception:
                logger.exception("RemoteAgentClient: stream reader died")
                try:
                    on_done()
                except Exception:
                    logger.exception("RemoteAgentClient: on_done failed on exception")

        reader_thread = threading.Thread(
            target=_reader,
            name=f"remote-stream-{method}",
            daemon=True,
        )
        reader_thread.start()

    def _do_stream_request(self, method: str, params: dict[str, Any]):
        """Execute a streaming HTTP POST and yield NDJSON lines.

        Uses a dedicated connection (not the persistent opener) so the
        streaming response reader can iterate line-by-line without
        blocking other requests.
        """
        url = f"{self._base_url}/v1/agent/{method}"
        body = json.dumps({
            "id": uuid.uuid4().hex,
            "params": params,
        }).encode("utf-8")

        # W-5: gateway 拒绝流式请求携带 Idempotency-Key（流式无法安全去重，
        # 见 gateway idempotency.rs STREAM_UNSUPPORTED_*）；非流式 JSON-RPC 仍携带。
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/x-ndjson",
        }
        if self._api_token:
            headers["Authorization"] = f"Bearer {self._api_token}"
        if self._identity_headers:
            headers.update(self._identity_headers)

        req = request.Request(url, data=body, headers=headers, method="POST")

        try:
            # Use a raw urlopen with a fresh connection for streaming —
            # the persistent opener's keep-alive pool can interfere with
            # long-lived streaming responses.
            resp = request.urlopen(req, timeout=self._timeout)  # nosec B310
            _record_stream_rate_limit_headers(getattr(resp, "headers", None), params)
        except urllib_error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")
                err_data = json.loads(err_body)
                _err = err_data.get("error") if isinstance(err_data, dict) else None
                if isinstance(_err, dict):
                    err_msg = str(_err.get("message") or e)
                elif isinstance(_err, str) and _err:
                    err_msg = _err
                else:
                    err_msg = str(e)
            except Exception:
                err_msg = str(e)
            raise RemoteAgentError(
                e.code or -32603, f"Streaming request failed: {err_msg}"
            ) from e
        except urllib_error.URLError as e:
            raise RemoteAgentConnectionError(
                f"Cannot reach remote agent at {self._base_url}: {e.reason}"
            ) from e

        try:
            # Read line by line — each line is a JSON object terminated by \n
            for line_bytes in resp:
                line = line_bytes.decode("utf-8", errors="replace").rstrip("\n").rstrip("\r")
                yield line
        finally:
            try:
                resp.close()
            except Exception:
                pass
