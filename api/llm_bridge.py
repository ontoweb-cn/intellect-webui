"""
Phase 3: LlmServiceBridge — HTTP bridge to Intellect Gateway.

Provides async chat, embedding, and model catalog access via the
gateway's /v1/* endpoints.  Activated by setting the environment
variable INTELLECT_WEBUI_AGENT_BACKEND=llm-service.
"""

import asyncio
import os
from intellect_llm import LlmClient


def _gateway_url() -> str:
    """Shared Gateway base URL with two-tier env-var fallback.

    Tries INTELLECT_LLM_SERVICE_URL first, then INTELLECT_GATEWAY_URL,
    falling back to ``http://localhost:9091``.  All Gateway consumers
    MUST use this helper so the URL is resolved consistently.
    """
    return os.environ.get(
        "INTELLECT_LLM_SERVICE_URL",
        os.environ.get("INTELLECT_GATEWAY_URL", "http://localhost:9091"),
    ).rstrip("/")


class LlmServiceBridge:
    """Async HTTP client for Intellect Gateway LLM API."""

    def __init__(self):
        url = _gateway_url()
        token = os.environ.get("INTELLECT_LLM_API_KEY", "")
        self.client = LlmClient(base_url=url, api_key=token)

    @staticmethod
    def _coerce_messages(messages):
        """intellect_llm.client calls ``.to_dict()`` on each message, so it
        only accepts ChatMessage objects. Callers across this repo (streaming,
        suggestions, ask-hint) naturally hold plain OpenAI-shaped dicts —
        coerce them here so both shapes work (found via Track-B QA)."""
        if not messages:
            return messages
        try:
            from intellect_llm import ChatMessage
        except Exception:
            return messages
        out = []
        for m in messages:
            if isinstance(m, ChatMessage):
                out.append(m)
            elif isinstance(m, dict):
                try:
                    out.append(ChatMessage(
                        role=str(m.get("role") or "user"),
                        content=m.get("content"),
                    ))
                except Exception:
                    out.append(m)
            else:
                out.append(m)
        return out

    async def chat(self, messages, model=None, **kwargs):
        return await self.client.chat(self._coerce_messages(messages), model=model, **kwargs)

    async def chat_stream(self, messages, model=None, **kwargs):
        async for chunk in self.client.chat_stream(self._coerce_messages(messages), model=model, **kwargs):
            yield chunk

    def get_models(self):
        """Fetch model catalog from gateway (synchronous bridge over async API)."""
        return asyncio.run(self.client.admin.list_models())


class LlmModelCatalog:
    """Cached model catalog synced from gateway /v1/models."""

    def __init__(self, url=None, token=None):
        url = url or _gateway_url()
        token = token or os.environ.get("INTELLECT_LLM_API_KEY", "")
        self._client = LlmClient(base_url=url, api_key=token)
        self._cache = []
        self._cache_ts = 0

    def get_models(self):
        import time
        if not self._cache or time.time() - self._cache_ts > 300:
            try:
                providers = asyncio.run(self._client.admin.list_providers())
                models = []
                if providers:
                    for p in providers:
                        models += asyncio.run(self._client.admin.list_models(p["id"]))
                if not models:
                    return []  # empty: caller should fall back to hardcoded catalog
                self._cache = models
                self._cache_ts = time.time()
            except Exception:
                if not self._cache:
                    return []
        return self._cache


class LlmProviderManager:
    """Provider key management via gateway Admin API.

    All methods are synchronous (bridging to the async AdminClient via
    ``asyncio.run()``) so they can be called directly from HTTP route
    handlers.
    """

    def __init__(self, url=None, token=None):
        url = url or _gateway_url()
        token = token or os.environ.get("INTELLECT_LLM_API_KEY", "")
        from intellect_llm import LlmClient
        self._admin = LlmClient(base_url=url, api_key=token).admin

    def save_key(self, provider, api_key, label="default"):
        return asyncio.run(self._admin.set_key(provider, api_key, label))

    def delete_key(self, provider, key_id):
        return asyncio.run(self._admin.delete_key(provider, key_id))

    def list_providers(self):
        return asyncio.run(self._admin.list_providers())

    def verify(self, provider):
        return asyncio.run(self._admin.verify(provider))

    def create_provider(self, id, **kwargs):
        return asyncio.run(self._admin.create_provider(id, **kwargs))

    def delete_provider(self, id):
        return asyncio.run(self._admin.delete_provider(id))
