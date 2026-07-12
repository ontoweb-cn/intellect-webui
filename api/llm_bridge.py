"""
Phase 3: LlmServiceBridge — HTTP bridge to Intellect Gateway.

Provides async chat, embedding, and model catalog access via the
gateway's /v1/* endpoints.  Activated by setting the environment
variable INTELLECT_WEBUI_AGENT_BACKEND=llm-service.
"""

import os
from intellect_llm import LlmClient


class LlmServiceBridge:
    """Async HTTP client for Intellect Gateway LLM API."""

    def __init__(self):
        url = os.environ.get(
            "INTELLECT_LLM_SERVICE_URL", "http://localhost:8642"
        )
        token = os.environ.get("INTELLECT_LLM_API_KEY", "")
        self.client = LlmClient(base_url=url, api_key=token)

    async def chat(self, messages, model=None, **kwargs):
        return await self.client.chat(messages, model=model, **kwargs)

    async def chat_stream(self, messages, model=None, **kwargs):
        async for chunk in self.client.chat_stream(messages, model=model, **kwargs):
            yield chunk

    def get_models(self):
        """Fetch model catalog from gateway (synchronous cache check)."""
        return self.client.admin.list_models()


class LlmModelCatalog:
    """Cached model catalog synced from gateway /v1/models."""

    def __init__(self, url=None, token=None):
        url = url or os.environ.get("INTELLECT_LLM_SERVICE_URL", "http://localhost:8642")
        token = token or os.environ.get("INTELLECT_LLM_API_KEY", "")
        self._client = LlmClient(base_url=url, api_key=token)
        self._cache = []
        self._cache_ts = 0

    def get_models(self):
        import time
        if not self._cache or time.time() - self._cache_ts > 300:
            try:
                providers = self._client.admin.list_providers()
                models = []
                if providers:
                    for p in providers:
                        models += self._client.admin.list_models(p["id"])
                if not models:
                    return []  # empty: caller should fall back to hardcoded catalog
                self._cache = models
                self._cache_ts = time.time()
            except Exception:
                if not self._cache:
                    return []
        return self._cache


class LlmProviderManager:
    """Provider key management via gateway Admin API."""

    def __init__(self, url=None, token=None):
        url = url or os.environ.get("INTELLECT_LLM_SERVICE_URL", "http://localhost:8642")
        token = token or os.environ.get("INTELLECT_LLM_API_KEY", "")
        from intellect_llm import LlmClient
        self._admin = LlmClient(base_url=url, api_key=token).admin

    def save_key(self, provider, api_key, label="default"):
        return self._admin.set_key(provider, api_key, label)

    def delete_key(self, provider, key_id):
        return self._admin.delete_key(provider, key_id)

    def list_providers(self):
        return self._admin.list_providers()

    def verify(self, provider):
        return self._admin.verify(provider)

    def create_provider(self, id, **kwargs):
        return self._admin.create_provider(id, **kwargs)

    def delete_provider(self, id):
        return self._admin.delete_provider(id)
