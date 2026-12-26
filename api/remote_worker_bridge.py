"""remote_worker_bridge — submit WebUI chat turns as kanban tasks for a
remote Intellect worker (team_bridge gateway plugin).

The WebUI-side half of the remote-worker bridge: a routed session's chat
turn is submitted as a kanban task (board + assignee = worker id) on the
Intellect Team gateway's kanban HTTP API, and the turn result is read
back from the task's ``result`` field once the remote worker completes
it. All calls are outbound HTTP to the gateway — the BFF needs no
PostgreSQL credentials for this path.

Task authenticity: bodies carry an HMAC-SHA256 signature appended as a
final ``sig: <hex>`` line, computed over
``"{session_id}|{title}|{len(message)}|{message}"``. The worker plugin
(``plugins/platforms/team_bridge`` in intellect-team) verifies the
signature before executing, so only tasks produced by this BFF (holding
``INTELLECT_REMOTE_TASK_SIGNING_KEY``) can drive the intranet agent.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Optional
from urllib.parse import urlencode

from api.helpers import is_http_url

logger = logging.getLogger(__name__)


class RemoteWorkerError(Exception):
    """Raised when the gateway kanban API cannot be reached or rejects a call."""


# ── Configuration ─────────────────────────────────────────────────────────────


def remote_workers() -> list[str]:
    """Configured remote worker ids (``INTELLECT_REMOTE_WORKERS``, comma-separated).

    Empty list = the remote-worker feature is not exposed in the UI.
    """
    raw = os.environ.get("INTELLECT_REMOTE_WORKERS", "").strip()
    return [w.strip() for w in raw.split(",") if w.strip()]


def remote_task_board() -> str:
    """Board slug tasks are submitted to (default: ``webui``)."""
    return os.environ.get("INTELLECT_REMOTE_TASK_BOARD", "webui").strip() or "webui"


def remote_task_signing_key() -> str:
    """HMAC key shared with the worker bridge. Empty = tasks are unsigned
    (the worker then accepts them only when ITS key is unset too)."""
    return os.environ.get("INTELLECT_REMOTE_TASK_SIGNING_KEY", "").strip()


def bridge_base_url() -> str:
    """Gateway base URL for kanban API calls.

    The remote-agent URL wins (it is already BASE_PATH-normalized by
    :func:`api.config.remote_agent_url`); plain gateway URLs are the
    fallback for non-remote deployments.
    """
    try:
        from api.config import remote_agent_url

        url = remote_agent_url()
        if url:
            return url.rstrip("/")
    except Exception:
        pass
    return os.environ.get(
        "INTELLECT_LLM_SERVICE_URL",
        os.environ.get("INTELLECT_GATEWAY_URL", "http://localhost:9091"),
    ).rstrip("/")


def bridge_token() -> Optional[str]:
    """Bearer token for kanban API calls (member ``imt_`` token preferred)."""
    try:
        from api.config import _resolve_remote_token

        return _resolve_remote_token()
    except Exception:
        return os.environ.get("API_SERVER_KEY", "").strip() or None


def bridge_tenant_id() -> str:
    """Tenant header value — same source as the RAG upload path."""
    return os.environ.get("INTELLECT_TENANT_ID", "").strip()


# ── Signature (mirrors the team_bridge adapter) ───────────────────────────────


def compute_task_signature(signing_key: str, session_id: str, title: str, body: str) -> str:
    """HMAC-SHA256 over ``"{session_id}|{title}|{len(body)}|{body}"`` — hex digest.

    The body length is bound so a message whose own last line happens to
    look like a ``sig:`` line (stripped by the verifier) fails length
    verification instead of colliding. Must stay byte-identical to
    ``plugins/platforms/team_bridge/adapter.py::compute_task_signature``.
    """
    payload = f"{session_id or ''}|{title or ''}|{len(body or '')}|{body or ''}"
    return hmac.new(
        signing_key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def sign_task_body(signing_key: str, session_id: str, title: str, message: str) -> str:
    """Append the ``sig:`` line to a task body."""
    if not signing_key:
        return message
    sig = compute_task_signature(signing_key, session_id, title, message)
    return f"{message}\n\nsig: {sig}"


# ── HTTP helpers ──────────────────────────────────────────────────────────────


def _identity_headers(
    member_id: Optional[str] = None,
    team_id: Optional[str] = None,
    project_id: Optional[str] = None,
) -> Dict[str, str]:
    headers: Dict[str, str] = {}
    tenant = bridge_tenant_id()
    if tenant:
        headers["X-Intellect-Tenant"] = tenant
    if member_id:
        headers["X-Intellect-User"] = member_id
    if team_id:
        headers["X-Intellect-Team"] = team_id
    if project_id:
        headers["X-Intellect-Project"] = project_id
    return headers


def _request(
    method: str,
    path: str,
    *,
    body: Optional[Dict[str, Any]] = None,
    query: Optional[Dict[str, str]] = None,
    member_id: Optional[str] = None,
    team_id: Optional[str] = None,
    project_id: Optional[str] = None,
    timeout: float = 15.0,
) -> Any:
    url = f"{bridge_base_url()}{path}"
    if query:
        url = f"{url}?{urlencode(query)}"
    if not is_http_url(url):
        raise RemoteWorkerError("gateway URL must use http or https")

    headers = {"Content-Type": "application/json"}
    token = bridge_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    headers.update(_identity_headers(member_id, team_id, project_id))

    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            payload = resp.read()
            return json.loads(payload) if payload else None
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise RemoteWorkerError(f"gateway kanban HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise RemoteWorkerError(f"gateway kanban unreachable: {e.reason}") from e
    except Exception as e:
        raise RemoteWorkerError(f"gateway kanban call failed: {e}") from e


# ── Public API ────────────────────────────────────────────────────────────────


def create_chat_task(
    *,
    session_id: str,
    message: str,
    worker: str,
    member_id: Optional[str] = None,
    team_id: Optional[str] = None,
    project_id: Optional[str] = None,
    max_runtime_seconds: int = 1800,
) -> Dict[str, Any]:
    """Submit one chat turn as a kanban task; returns ``{"task_id", ...}``.

    The task body is HMAC-signed when ``INTELLECT_REMOTE_TASK_SIGNING_KEY``
    is configured — the remote worker refuses unsigned tasks.
    """
    title = f"[chat] {message.strip()[:40]}"
    body = sign_task_body(remote_task_signing_key(), session_id, title, message)
    idempotency_key = (
        f"webui-chat:{session_id}:"
        f"{hashlib.sha1(message.encode('utf-8', 'replace'), usedforsecurity=False).hexdigest()[:12]}"
    )

    payload: Dict[str, Any] = {
        "title": title,
        "body": body,
        "assignee": worker,
        "created_by": member_id or "webui",
        "board": remote_task_board(),
        "session_id": session_id,
        "max_runtime_seconds": max_runtime_seconds,
        "idempotency_key": idempotency_key,
        # Both gateway HTTP layers default to "running" when this is
        # omitted — the worker bridge only pulls "ready" tasks, so an
        # omitted status would strand the task forever.
        "initial_status": "ready",
    }
    result = _request(
        "POST", "/api/kanban/tasks",
        body=payload,
        member_id=member_id, team_id=team_id, project_id=project_id,
    )
    task_id = (result or {}).get("task_id")
    if not task_id:
        raise RemoteWorkerError(f"gateway returned no task_id: {result!r}")
    return {"task_id": task_id, "idempotency_key": idempotency_key}


def get_task(
    task_id: str,
    *,
    member_id: Optional[str] = None,
    team_id: Optional[str] = None,
    project_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Fetch one task (status/result/claim fields); ``None`` when missing."""
    try:
        return _request(
            "GET", f"/api/kanban/tasks/{task_id}",
            member_id=member_id, team_id=team_id, project_id=project_id,
        )
    except RemoteWorkerError as e:
        if "HTTP 404" in str(e):
            return None
        raise


def check_board_reachable() -> tuple[bool, str]:
    """Cheap connectivity preflight for the session-settings UI."""
    try:
        _request("GET", "/api/kanban/boards", timeout=8.0)
        return True, ""
    except RemoteWorkerError as e:
        return False, str(e)
