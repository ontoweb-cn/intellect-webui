"""Stdlib HTTP client for the Intellect Gateway LLM API.

Used by optional WebUI helpers (starter suggestions / ask hint).  The former
``llm-service`` agent backend and its Python ``intellect_llm`` SDK dependency
were retired; WebUI chat now uses ``rust`` (Rust agent binary) or ``remote``
(Gateway agent API) only.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


def _gateway_url() -> str:
    """Return the Gateway base URL for direct chat-completion helper calls."""
    return os.environ.get(
        "INTELLECT_LLM_SERVICE_URL",
        os.environ.get("INTELLECT_GATEWAY_URL", "http://localhost:9091"),
    ).rstrip("/")


def _gateway_api_key() -> str:
    return os.environ.get("INTELLECT_LLM_API_KEY", "")


def chat_completion(
    messages: list[dict[str, Any]],
    *,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """POST /v1/chat/completions to the Gateway and return the JSON response."""
    payload: dict[str, Any] = {
        "messages": messages,
        "stream": False,
    }
    if model:
        payload["model"] = model
    if temperature is not None:
        payload["temperature"] = temperature
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens

    url = f"{_gateway_url()}/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    token = _gateway_api_key()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(
            f"Gateway chat completion failed: HTTP {exc.code}: {detail}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Gateway chat completion failed: {exc.reason}") from exc
    except OSError as exc:
        raise RuntimeError(f"Gateway chat completion failed: {exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError("Gateway chat completion returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Gateway chat completion returned unexpected payload")
    return data
