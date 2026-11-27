"""Intellect Web UI -- first-run onboarding helpers."""

from __future__ import annotations

import base64
import json
import logging
import os
import secrets
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote_plus, unquote, urlparse

from api.auth import is_auth_enabled
from api.config import (
    DEFAULT_MODEL,
    DEFAULT_WORKSPACE,
    PROVIDER_DEFAULTS,
    _FALLBACK_MODELS,
    _INTELLECT_FOUND,
    _PROVIDER_DISPLAY,
    _catalog_id_key,
    _get_config_path,
    _static_models_for_provider,
    get_available_models,
    get_config,
    load_settings,
    reload_config,
    save_settings,
    verify_intellect_imports,
)
from api.providers import _write_env_file  # shared impl with _ENV_LOCK (#1164)
from api.workspace import get_last_workspace, load_workspaces

logger = logging.getLogger(__name__)


def _catalog_models(provider_id: str) -> list[dict]:
    """Wizard model list for *provider_id* — static catalog minus retired ids."""
    return _static_models_for_provider(provider_id)


def _catalog_default(provider_id: str, hand_pick: str) -> str:
    """Wizard default model: keep the hand-picked *hand_pick* while the catalog
    still offers it, otherwise follow the agent catalog's default so a retired
    model can never become the applied default again."""
    offered = {
        _catalog_id_key(m.get("id")): str(m.get("id"))
        for m in _catalog_models(provider_id)
    }
    key = _catalog_id_key(hand_pick)
    if not hand_pick or not offered:
        return hand_pick
    if key in offered:
        return offered[key]
    return PROVIDER_DEFAULTS.get(provider_id, hand_pick)


_SUPPORTED_PROVIDER_SETUPS = {
    # ── Easy start ──────────────────────────────────────────────────────
    "openrouter": {
        "label": "OpenRouter",
        "env_var": "OPENROUTER_API_KEY",
        "default_model": "anthropic/claude-sonnet-4.6",
        "requires_base_url": False,
        "models": [
            {"id": model["id"], "label": model["label"]} for model in _FALLBACK_MODELS
        ],
        "category": "easy_start",
        "quick": True,
    },
    "anthropic": {
        "label": "Anthropic",
        "env_var": "ANTHROPIC_API_KEY",
        "default_model": _catalog_default("anthropic", "claude-sonnet-4.6"),
        "requires_base_url": False,
        "models": _catalog_models("anthropic"),
        "category": "easy_start",
        "oauth_provider": "anthropic",
        "oauth_label": "Claude Code OAuth",
    },
    "openai": {
        "label": "OpenAI",
        "env_var": "OPENAI_API_KEY",
        "default_model": _catalog_default("openai", "gpt-4o"),
        "default_base_url": "https://api.openai.com/v1",
        "requires_base_url": False,
        "models": _catalog_models("openai"),
        "category": "easy_start",
    },
    # ── Open / self-hosted ─────────────────────────────────────────────
    "ollama": {
        "label": "Ollama",
        "env_var": "OLLAMA_API_KEY",
        "default_model": "qwen3:32b",
        "default_base_url": "http://localhost:11434/v1",
        "requires_base_url": True,
        # Local Ollama runs keyless by default — only Ollama Cloud requires
        # OLLAMA_API_KEY.  The wizard accepts an empty api_key for this
        # provider; users with auth enabled can still type one.  See #1499.
        "key_optional": True,
        "models": [],
        "category": "self_hosted",
    },
    "lmstudio": {
        "label": "LM Studio",
        # Canonical env var matches the agent CLI runtime (intellect_cli/auth.py:182,
        # api_key_env_vars=("LM_API_KEY",)).  Onboarding writes this name so the
        # agent runtime actually picks up the key on the next chat — pre-#1499/#1500
        # the WebUI wrote LMSTUDIO_API_KEY which the agent runtime ignored, masked
        # in practice by the LMSTUDIO_NOAUTH_PLACEHOLDER fallback for keyless installs.
        "env_var": "LM_API_KEY",
        # Legacy env var written by older WebUI builds (≤ v0.50.272).  Detection
        # paths (_provider_api_key_present here, _provider_has_key in providers.py)
        # also read this name so existing users with the old key in their .env
        # don't flip to "no key" in Settings → Providers after upgrading.
        # Onboarding only writes the canonical name going forward.
        "env_var_aliases": ["LMSTUDIO_API_KEY"],
        "default_model": "gpt-4o-mini",
        "default_base_url": "http://localhost:1234/v1",
        "requires_base_url": True,
        # Most LM Studio installs run keyless (LMSTUDIO_NOAUTH_PLACEHOLDER on the
        # agent side handles this).  The wizard accepts an empty api_key; auth-
        # enabled servers still need one but the user types it in the same field.
        # See #1499 (third sub-bug from #1420).
        "key_optional": True,
        "models": [],
        "category": "self_hosted",
    },
    "custom": {
        "label": "Custom OpenAI-compatible",
        "env_var": "OPENAI_API_KEY",
        "default_model": "gpt-4o-mini",
        "requires_base_url": True,
        # Many self-hosted OpenAI-compatible servers (vLLM, llama-server,
        # TabbyAPI, etc.) run keyless behind a private network.  The wizard
        # accepts an empty api_key — auth-protected endpoints can still
        # supply one.  See #1499.
        "key_optional": True,
        "models": [],
        "category": "self_hosted",
    },
    # ── Specialized / extended ──────────────────────────────────────────
    "gemini": {
        "label": "Google Gemini",
        "env_var": "GOOGLE_API_KEY",
        "default_model": _catalog_default("gemini", "gemini-3.1-pro-preview"),
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "requires_base_url": False,
        # The agent catalog is keyed "gemini" (its alias map normalizes
        # "google" → "gemini"), so the wizard reads that key.
        "models": _catalog_models("gemini"),
        "category": "specialized",
    },
    "deepseek": {
        "label": "DeepSeek",
        "env_var": "DEEPSEEK_API_KEY",
        "default_model": _catalog_default("deepseek", "deepseek-flash"),
        "default_base_url": "https://api.deepseek.com",
        "requires_base_url": False,
        "models": _catalog_models("deepseek"),
        "category": "specialized",
    },
    "xiaomi": {
        "label": "Xiaomi MiMo",
        "env_var": "XIAOMI_API_KEY",
        "default_model": _catalog_default("xiaomi", "mimo-v2.6-pro"),
        "default_base_url": "https://api.xiaomimimo.com/v1",
        "requires_base_url": False,
        "models": _catalog_models("xiaomi"),
        "category": "specialized",
    },
    "volcengine": {
        "label": "Volcano Engine",
        "env_var": "VOLCENGINE_API_KEY",
        "default_model": "",
        "default_base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "requires_base_url": False,
        "models": _catalog_models("volcengine"),
        "category": "specialized",
    },
    "volcengine-coding-plan": {
        "label": "Volcano Engine Coding",
        "env_var": "VOLCENGINE_CODING_PLAN_API_KEY",
        "default_model": "",
        "default_base_url": "https://ark.cn-beijing.volces.com/api/coding/v3",
        "requires_base_url": False,
        "models": _catalog_models("volcengine-coding-plan"),
        "category": "specialized",
    },
    "volcengine-agent-plan": {
        "label": "Volcano Engine Agent Plan",
        "env_var": "VOLCENGINE_AGENT_PLAN_API_KEY",
        "default_model": "",
        "default_base_url": "https://ark.cn-beijing.volces.com/api/plan",
        "requires_base_url": False,
        "models": _catalog_models("volcengine-agent-plan"),
        "category": "specialized",
    },
    "zai": {
        "label": "Z.AI / GLM (智谱)",
        "env_var": "GLM_API_KEY",
        "default_model": _catalog_default("zai", "glm-5.2"),
        "default_base_url": "https://open.bigmodel.cn/api/paas/v4",
        "requires_base_url": False,
        "models": _catalog_models("zai"),
        "category": "specialized",
    },
    "nvidia": {
        "label": "NVIDIA NIM",
        "env_var": "NVIDIA_API_KEY",
        "default_model": _catalog_default("nvidia", "nvidia/llama-3.3-nemotron-super-49b-v1.5"),
        "default_base_url": "https://integrate.api.nvidia.com/v1",
        "requires_base_url": False,
        "models": _catalog_models("nvidia"),
        "category": "specialized",
    },
    "mistralai": {
        "label": "Mistral",
        "env_var": "MISTRAL_API_KEY",
        "default_model": _catalog_default("mistralai", "mistral-large-latest"),
        "default_base_url": "https://api.mistral.ai/v1",
        "requires_base_url": False,
        # mistralai is not in the generated catalog (no agent plugin), so this
        # still comes from the WebUI hand table.
        "models": _catalog_models("mistralai"),
        "category": "specialized",
    },
    "x-ai": {
        "label": "xAI (Grok)",
        "env_var": "XAI_API_KEY",
        "default_model": _catalog_default("xai", "grok-4.20"),
        "default_base_url": "https://api.x.ai/v1",
        "requires_base_url": False,
        # Agent normalizes "x-ai" → "xai"; the catalog is keyed "xai".
        "models": _catalog_models("xai"),
        "category": "specialized",
    },
}

_PROVIDER_CATEGORIES = [
    {"id": "easy_start", "label": "Easy start", "order": 0},
    {"id": "self_hosted", "label": "Open / self-hosted", "order": 1},
    {"id": "specialized", "label": "Specialized", "order": 2},
]

_UNSUPPORTED_PROVIDER_NOTE = (
    "Advanced provider flows such as GitHub Copilot are still "
    "terminal-first. OpenAI Codex and Anthropic Claude Code can be authenticated in this onboarding flow "
    "when your Intellect config selects the corresponding provider."
)


def _get_active_intellect_home() -> Path:
    from api.intellect_home import resolve_active_intellect_home

    return resolve_active_intellect_home()


def _load_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    except Exception:
        return {}
    return values



def _load_yaml_config(config_path: Path) -> dict:
    try:
        import yaml as _yaml
    except ImportError:
        return {}

    if not config_path.exists():
        return {}
    try:
        loaded = _yaml.safe_load(config_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def _save_yaml_config(config_path: Path, config: dict) -> None:
    try:
        import yaml as _yaml
    except ImportError as exc:
        raise RuntimeError("PyYAML is required to write Intellect config.yaml") from exc

    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        _yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def _normalize_model_for_provider(provider: str, model: str) -> str:
    clean = (model or "").strip()
    if not clean:
        return ""
    if provider in {"anthropic", "openai"} and clean.startswith(provider + "/"):
        return clean.split("/", 1)[1]
    return clean


def _normalize_base_url(base_url: str) -> str:
    return (base_url or "").strip().rstrip("/")


# ── Provider endpoint probe (#1499) ─────────────────────────────────────────

# Probe error codes — stable strings the frontend can switch on for inline
# error rendering.  Add new codes only by extending this set; never reuse.
PROBE_ERROR_CODES = (
    "invalid_url",       # base_url failed urlparse / scheme / host check
    "dns",               # hostname did not resolve
    "connect_refused",   # TCP RST on connect (server not listening)
    "timeout",           # exceeded probe timeout
    "http_4xx",          # endpoint returned 4xx (auth required, wrong path, …)
    "http_5xx",          # endpoint returned 5xx (server-side fault)
    "parse",             # body not JSON or not the OpenAI /models shape
    "unreachable",       # other network / SSL / unknown error
)

PROBE_TIMEOUT_SECONDS = 5.0
# OpenAI /models response can list dozens of entries on Ollama / LM Studio.
# 256 KB is more than enough for any realistic catalog and bounds the worst
# case for a hostile / mis-pointed endpoint that streams forever.
PROBE_MAX_BYTES = 256 * 1024


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse to follow HTTP redirects on the probe path.

    `urllib.request.urlopen` follows redirects by default — without this
    handler, a probe at `http://example.com/v1/models` could be redirected
    to `http://internal-service:8080/admin`, surfacing internal HTTP services
    to whatever the probe targets next.  The probe is already gated behind
    WebUI auth and the local-network check, so the threat model is
    "authenticated user enumerating internal services" — same as `curl`
    from their browser DevTools.  Disabling redirects tightens defaults
    without breaking any legitimate use case (a self-hosted /models endpoint
    that 3xx-redirects is itself misconfigured).  Redirects surface to the
    caller as `unreachable` (mapped from `HTTPError(3xx)` in the probe).
    Reviewer-flagged in PR #1501 (#1499 + #1500).
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # tell urllib to NOT follow; raises HTTPError(3xx) instead


_PROBE_OPENER = urllib.request.build_opener(_NoRedirectHandler())
_DNS_ONLY_TEST_TLDS = frozenset({"invalid", "test", "example"})


def _hostname_uses_reserved_dns_tld(hostname: str | None) -> bool:
    host = str(hostname or "").strip().rstrip(".").lower()
    if not host or "." not in host:
        return False
    return host.rsplit(".", 1)[-1] in _DNS_ONLY_TEST_TLDS


def _exception_chain_text(exc) -> str:
    parts: list[str] = []
    seen: set[int] = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        parts.append(str(cur))
        cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
    return " ".join(parts).lower()


def _probe_failure_is_dns(exc, hostname: str | None) -> bool:
    if isinstance(exc, socket.gaierror):
        return True
    text = _exception_chain_text(exc)
    if any(
        marker in text
        for marker in (
            "getaddrinfo",
            "gaierror",
            "name or service not known",
            "temporary failure in name resolution",
            "nodename nor servname provided",
            "no address associated with hostname",
        )
    ):
        return True
    return _hostname_uses_reserved_dns_tld(hostname)


def probe_provider_endpoint(
    provider: str,
    base_url: str,
    api_key: str | None = None,
    timeout: float = PROBE_TIMEOUT_SECONDS,
) -> dict:
    """Probe `<base_url>/models` for a self-hosted OpenAI-compatible provider.

    Used by the onboarding wizard to validate the user's configured base URL
    before persisting (#1499).  Distinguishes failure modes so the frontend
    can render a precise inline error instead of a generic "could not save."

    Returns one of:

      {"ok": True, "models": [{"id": "...", "label": "..."}, ...]}
      {"ok": False, "error": "<code>", "detail": "<human string>"}

    Where ``<code>`` is one of ``PROBE_ERROR_CODES``.

    The probe is a single HTTP GET — no retries.  The timeout is short by
    design: the wizard runs the probe synchronously on the user's submit
    click, and we'd rather report "timeout" quickly than block the UI for
    the kernel default ~75s.

    The probe response is NOT persisted.  This function returns model IDs
    so the wizard can populate its dropdown, but ``apply_onboarding_setup``
    only writes the user's typed selection — never auto-pinning a stale
    list of models to ``config.yaml``.

    SSRF: ``base_url`` is whatever the user typed in the onboarding form.
    The wizard is gated behind authentication (post-onboarding, the user
    has already authenticated to the WebUI), and the legitimate target is
    a local LM Studio / Ollama / vLLM server, so we deliberately do not
    block private-IP ranges — that would make the feature useless.  The
    risk surface is "authenticated user crafts a probe to enumerate
    internal HTTP services," which is a different threat model from
    unauthenticated SSRF.
    """
    base_url = _normalize_base_url(base_url)
    if not base_url:
        return {"ok": False, "error": "invalid_url", "detail": "base_url is required"}

    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"}:
        return {
            "ok": False,
            "error": "invalid_url",
            "detail": "base_url must start with http:// or https://",
        }
    if not parsed.hostname:
        return {"ok": False, "error": "invalid_url", "detail": "base_url has no host"}

    # Build the probe URL.  OpenAI-compatible servers expose /v1/models or
    # /models.  Most users supply a base URL ending in /v1, so we just append
    # /models to whatever they typed.  Strip the trailing slash and append
    # rather than urljoin to avoid eating the /v1 segment when there's no
    # trailing slash.
    probe_url = f"{base_url}/models"

    headers = {
        "Accept": "application/json",
        "User-Agent": "intellect-webui-onboarding-probe",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(probe_url, headers=headers, method="GET")

    try:
        with _PROBE_OPENER.open(req, timeout=timeout) as resp:
            status = resp.status
            body = resp.read(PROBE_MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        # 3xx / 4xx / 5xx with a body — categorize.  3xx happens when the
        # endpoint redirects (we refuse to follow on the probe path — see
        # _NoRedirectHandler).  Map to `unreachable` rather than introducing a
        # new error code, since a self-hosted /models endpoint that 3xx-
        # redirects is itself misconfigured.
        if 300 <= exc.code < 400:
            code = "unreachable"
            detail = (
                f"HTTP {exc.code} — endpoint returned a redirect "
                f"(probe does not follow redirects).  Point base_url at the "
                f"final URL directly."
            )
            return {"ok": False, "error": code, "detail": detail, "status": exc.code}
        code = "http_4xx" if 400 <= exc.code < 500 else "http_5xx"
        # Try to surface a useful detail (LM Studio sometimes returns text/plain).
        try:
            err_body = exc.read(2048).decode("utf-8", errors="replace").strip()
        except Exception:
            err_body = ""
        detail = f"HTTP {exc.code}"
        if err_body:
            err_first = err_body.splitlines()[0][:200]
            detail = f"{detail}: {err_first}"
        return {"ok": False, "error": code, "detail": detail, "status": exc.code}
    except urllib.error.URLError as exc:
        # Distinguish DNS / connect-refused / timeout / generic.
        reason = exc.reason
        if isinstance(reason, socket.timeout) or "timed out" in str(reason).lower():
            return {"ok": False, "error": "timeout", "detail": f"connection timed out after {timeout:g}s"}
        if _probe_failure_is_dns(reason, parsed.hostname):
            return {
                "ok": False,
                "error": "dns",
                "detail": f"could not resolve host '{parsed.hostname}'",
            }
        if isinstance(reason, ConnectionRefusedError) or "refused" in str(reason).lower():
            port_hint = parsed.port or ("443" if parsed.scheme == "https" else "80")
            return {
                "ok": False,
                "error": "connect_refused",
                "detail": f"connection refused at {parsed.hostname}:{port_hint}",
            }
        return {"ok": False, "error": "unreachable", "detail": str(reason)[:200]}
    except (TimeoutError, socket.timeout):
        return {"ok": False, "error": "timeout", "detail": f"connection timed out after {timeout:g}s"}
    except Exception as exc:  # pragma: no cover — defensive net
        if _probe_failure_is_dns(exc, parsed.hostname):
            return {
                "ok": False,
                "error": "dns",
                "detail": f"could not resolve host '{parsed.hostname}'",
            }
        logger.debug("probe_provider_endpoint unexpected error", exc_info=True)
        return {"ok": False, "error": "unreachable", "detail": str(exc)[:200]}

    # If the response was huge, refuse to parse.  256 KB cap is generous;
    # anything bigger is likely the user pointed us at the wrong service.
    if len(body) > PROBE_MAX_BYTES:
        return {
            "ok": False,
            "error": "parse",
            "detail": f"response exceeded {PROBE_MAX_BYTES // 1024} KB cap",
        }

    try:
        payload = json.loads(body.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError) as exc:
        return {
            "ok": False,
            "error": "parse",
            "detail": f"response is not JSON ({exc.__class__.__name__})",
        }

    # Accept both the OpenAI shape (`{"data": [{"id": ...}, ...]}`) and the
    # bare-list shape some self-hosted servers return (`[{"id": ...}, ...]`).
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        entries = payload["data"]
    elif isinstance(payload, list):
        entries = payload
    else:
        return {
            "ok": False,
            "error": "parse",
            "detail": "response is not in OpenAI /models shape (expected {'data': [...]} or [...])",
        }

    models = []
    for entry in entries:
        if isinstance(entry, dict) and entry.get("id"):
            mid = str(entry["id"]).strip()
            if mid:
                models.append({"id": mid, "label": mid})
        elif isinstance(entry, str) and entry.strip():
            models.append({"id": entry.strip(), "label": entry.strip()})

    return {"ok": True, "models": models, "status": status}


def _extract_current_provider(cfg: dict) -> str:
    model_cfg = cfg.get("model", {})
    if isinstance(model_cfg, dict):
        provider = str(model_cfg.get("provider") or "").strip().lower()
        if provider:
            return provider
        # Fallback: when model.default is set but model.provider is missing,
        # try to infer the provider from known model→provider mappings.
        # This handles configs written by older CLI versions or manual edits.
        default_model = str(model_cfg.get("default") or "").strip()
        if default_model:
            try:
                # Delegates to api.config's shared catalog lookup so the same
                # inference powers /api/models and /api/settings.
                from api.config import _infer_provider_from_model as _ipm

                return _ipm(default_model)
            except Exception:
                pass
    return ""


def _config_yaml_has_model_config(cfg: dict) -> bool:
    """True when an existing config.yaml carries user model configuration.

    The onboarding wizard's own database-init step writes a storage-only
    config.yaml *before* the model-setup step runs.  That boilerplate must NOT
    trip the config_exists overwrite guard — otherwise fresh installs are
    silently blocked (the frontend used to swallow the response entirely).  A
    config counts as user-configured only when it has an explicit model
    provider / default model (dict or bare-string form) or custom providers.
    """
    if not isinstance(cfg, dict):
        return False
    model_cfg = cfg.get("model", "")
    if isinstance(model_cfg, dict):
        if str(model_cfg.get("provider") or "").strip():
            return True
        if str(model_cfg.get("default") or "").strip():
            return True
        if str(model_cfg.get("base_url") or "").strip():
            # A custom endpoint base_url is real user routing config — must not
            # be silently overwritten by onboarding.
            return True
    elif isinstance(model_cfg, str) and model_cfg.strip():
        # `model: gpt-4` bare-string form — still a user model selection.
        return True
    custom = cfg.get("custom_providers")
    if isinstance(custom, (list, dict)) and custom:
        return True
    return False


def _extract_current_model(cfg: dict) -> str:
    model_cfg = cfg.get("model", {})
    if isinstance(model_cfg, str):
        return model_cfg.strip()
    if isinstance(model_cfg, dict):
        return str(model_cfg.get("default") or "").strip()
    return ""


def _extract_current_base_url(cfg: dict) -> str:
    model_cfg = cfg.get("model", {})
    if isinstance(model_cfg, dict):
        return _normalize_base_url(str(model_cfg.get("base_url") or ""))
    return ""


def _provider_api_key_present(
    provider: str, cfg: dict, env_values: dict[str, str]
) -> bool:
    provider = (provider or "").strip().lower()
    if not provider:
        return False

    env_var = _SUPPORTED_PROVIDER_SETUPS.get(provider, {}).get("env_var")
    if env_var and env_values.get(env_var):
        return True

    # Legacy env-var aliases (read-only fallback for env vars renamed in past
    # releases — e.g. lmstudio's LM_API_KEY canonical + LMSTUDIO_API_KEY legacy
    # in #1500).  Canonical name is what onboarding writes going forward;
    # aliases keep existing users' detection working without forcing an .env
    # rewrite.
    for alias in _SUPPORTED_PROVIDER_SETUPS.get(provider, {}).get("env_var_aliases", []) or []:
        if alias and env_values.get(alias):
            return True

    model_cfg = cfg.get("model", {})
    if isinstance(model_cfg, dict) and str(model_cfg.get("api_key") or "").strip():
        return True

    providers_cfg = cfg.get("providers", {})
    if isinstance(providers_cfg, dict):
        provider_cfg = providers_cfg.get(provider, {})
        if (
            isinstance(provider_cfg, dict)
            and str(provider_cfg.get("api_key") or "").strip()
        ):
            return True
        if provider == "custom":
            custom_cfg = providers_cfg.get("custom", {})
            if (
                isinstance(custom_cfg, dict)
                and str(custom_cfg.get("api_key") or "").strip()
            ):
                return True

    # For providers not in _SUPPORTED_PROVIDER_SETUPS (e.g. minimax-cn, deepseek,
    # xai, etc.), ask the intellect_cli auth registry — it knows every provider's env
    # var names and can check os.environ for a valid key.
    # Exclude known OAuth/token-flow providers — those are handled separately by
    # _provider_oauth_authenticated() and should not be short-circuited here.
    _known_oauth = {
        "openai-codex",
        "copilot",
        "copilot-acp",
        "qwen-oauth",
        "anthropic",
    }
    if provider not in _SUPPORTED_PROVIDER_SETUPS and provider not in _known_oauth:
        try:
            from intellect_cli.auth import get_auth_status as _gas
            status = _gas(provider)
            if isinstance(status, dict) and status.get("logged_in"):
                return True
        except Exception:
            pass

    return False



def _oauth_payload_has_token(payload: dict) -> bool:
    """Return True if an auth payload contains usable token material."""
    if not isinstance(payload, dict):
        return False

    token_fields = (
        payload,
        payload.get("tokens") if isinstance(payload.get("tokens"), dict) else {},
    )
    for candidate in token_fields:
        if not isinstance(candidate, dict):
            continue
        if any(
            str(candidate.get(key) or "").strip()
            for key in ("access_token", "refresh_token", "api_key")
        ):
            return True
    return False


# ═══════════════════════════════════════════════════════════════════════════════
# Database (PostgreSQL) step — connection test, schema init, OAuth seeding
# ═══════════════════════════════════════════════════════════════════════════════


def _onboarding_pg_deps_available() -> bool:
    """Return True when PostgreSQL driver dependencies are installed."""
    try:
        import sqlalchemy  # noqa: F401
        import psycopg2  # noqa: F401

        return True
    except ImportError:
        return False


def _build_onboarding_pg_dsn(body: dict) -> str:
    """Resolve a PostgreSQL DSN from the onboarding request body.

    Accepts either a full *dsn* string or individual host/port/user/password/database
    fields (the same shape as :func:`api.storage_api.build_dsn_from_body`).
    """
    dsn = str(body.get("dsn") or "").strip()
    if dsn:
        return dsn
    host = str(body.get("host") or "localhost").strip()
    port = int(body.get("port") or 5432)
    user = str(body.get("user") or "intellect").strip()
    password = str(body.get("password") or "")
    database = str(body.get("database") or "intellect").strip()
    ssl_mode = str(body.get("ssl_mode") or "prefer").strip()
    auth = quote_plus(user)
    if password:
        auth = f"{quote_plus(user)}:{quote_plus(password)}"
    base = f"postgresql://{auth}@{host}:{port}/{quote_plus(database)}"
    if ssl_mode and ssl_mode != "prefer":
        base = f"{base}?sslmode={quote_plus(ssl_mode)}"
    return base


def _pg_error_is_missing_database(exc: Exception) -> bool:
    """Return True when *exc* indicates the target database does not exist.

    Detects both the structured psycopg2 SQLSTATE ``3D000``
    (``INVALID_CATALOG_NAME``) and the human-readable message pattern
    ``database "X" does not exist`` as a fallback.
    """
    try:
        if hasattr(exc, "pgcode") and exc.pgcode == "3D000":
            return True
    except Exception:
        pass
    msg = str(exc).lower()
    return "does not exist" in msg and "database" in msg


def _build_onboarding_pg_maintenance_dsn(body: dict) -> str:
    """Build a DSN targeting the ``postgres`` maintenance database.

    Uses the same host / port / user / password from *body* but replaces
    the database name with ``postgres``.  Only works with the connection-
    fields form — raw DSN strings cannot be safely rewritten, so an empty
    string is returned for DSN mode.
    """
    dsn = str(body.get("dsn") or "").strip()
    if dsn:
        # Raw DSN strings cannot be safely parsed to swap the database name
        # in general (libpq DSN is complex).  Return empty to signal that
        # maintenance-DB probing is unavailable.
        return ""
    host = str(body.get("host") or "localhost").strip()
    port = int(body.get("port") or 5432)
    user = str(body.get("user") or "intellect").strip()
    password = str(body.get("password") or "")
    ssl_mode = str(body.get("ssl_mode") or "prefer").strip()
    auth = quote_plus(user)
    if password:
        auth = f"{quote_plus(user)}:{quote_plus(password)}"
    base = f"postgresql://{auth}@{host}:{port}/postgres"
    if ssl_mode and ssl_mode != "prefer":
        base = f"{base}?sslmode={quote_plus(ssl_mode)}"
    return base


_db_status_cache: dict | None = None
_db_status_cache_ts: float = 0.0
_db_status_cache_fp: str | None = None  # config fingerprint — invalidates on cfg change
_DB_STATUS_CACHE_TTL: float = 2.0  # seconds — short enough that stale pg_connected is brief


def _invalidate_db_status_cache() -> None:
    """Drop the cached DB status probe.

    Call this after any operation that changes the storage configuration
    (e.g. writing a new DSN, initializing the schema) so the next
    ``get_onboarding_status`` poll performs a fresh connection check.
    """
    global _db_status_cache, _db_status_cache_ts, _db_status_cache_fp
    _db_status_cache = None
    _db_status_cache_ts = 0.0
    _db_status_cache_fp = None


def _import_onboarding_provider_to_db() -> None:
    """Best-effort first-run import after the wizard writes provider files.

    The wizard itself only writes config.yaml/.env; under
    ``provider_registry_mode=db`` the chosen provider/key would otherwise be
    invisible to the runtime until the next process start (design §8 gap,
    review G3).  ``run_first_run_import`` is idempotent and no-ops when the
    registry is unavailable; any failure degrades to file-based behavior and
    never fails the wizard.
    """
    if not _configured_onboarding_pg_dsn():
        return
    try:
        from api.provider_store import run_first_run_import

        result = run_first_run_import()
        if result.get("attempted") and not result.get("ok"):
            logger.warning(
                "onboarding: provider DB import incomplete: %s",
                result.get("error"),
            )
    except Exception:
        logger.exception("onboarding: provider DB import failed")


def _cfg_fingerprint(cfg: dict) -> str:
    """Stable string fingerprint for a config dict (best-effort)."""
    try:
        return json.dumps(cfg.get("storage", {}), sort_keys=True, default=str)
    except Exception:
        return ""


def _configured_onboarding_pg_dsn(cfg: dict | None = None) -> str:
    """Return the PostgreSQL DSN already configured for this WebUI process."""
    if cfg is None:
        cfg = get_config()
    storage = cfg.get("storage") if isinstance(cfg.get("storage"), dict) else {}
    pg = storage.get("postgresql") if isinstance(storage.get("postgresql"), dict) else {}
    return str(
        pg.get("dsn")
        or os.getenv("INTELLECT_PG_DSN")
        or os.getenv("DATABASE_URL")
        or ""
    ).strip()


def _resolve_onboarding_pg_dsn(body: dict, cfg: dict | None = None) -> str:
    """Resolve either the existing server DSN or user-entered connection data."""
    if body.get("use_existing"):
        return _configured_onboarding_pg_dsn(cfg)
    return _build_onboarding_pg_dsn(body)


def _onboarding_pg_defaults(dsn: str) -> dict:
    """Return non-secret onboarding field defaults parsed from *dsn*."""
    defaults = {
        "host": "localhost",
        "port": 5432,
        "database": "intellect",
        "user": "intellect",
    }
    if not dsn:
        return defaults

    try:
        parsed = urlparse(dsn)
        if parsed.hostname:
            defaults["host"] = parsed.hostname
        if parsed.port:
            defaults["port"] = parsed.port
        if parsed.path and parsed.path != "/":
            defaults["database"] = unquote(parsed.path.lstrip("/"))
        if parsed.username:
            defaults["user"] = unquote(parsed.username)
    except (TypeError, ValueError):
        pass
    return defaults


def _get_database_status(cfg: dict | None = None) -> dict:
    """Build the ``database`` section for :func:`get_onboarding_status`.

    The PG connection probe is cached for ``_DB_STATUS_CACHE_TTL`` seconds
    so that repeated polls from the onboarding wizard don't each create a
    new ``PGStorageBackend`` → connection pool, which would exhaust
    PostgreSQL's ``max_connections`` (``pool_size + max_overflow`` per call).

    The cache is keyed on both time and a config fingerprint so that
    different ``cfg`` values (e.g. a changed DSN) always get a fresh probe.
    """
    global _db_status_cache, _db_status_cache_ts, _db_status_cache_fp

    if cfg is None:
        cfg = get_config()
    storage = cfg.get("storage") if isinstance(cfg.get("storage"), dict) else {}
    backend = str(storage.get("backend") or "postgresql").lower()
    dsn = _configured_onboarding_pg_dsn(cfg)

    fp = f"{_cfg_fingerprint(cfg)}|{dsn}"
    now = time.monotonic()
    if (
        _db_status_cache is not None
        and _db_status_cache_fp == fp
        and (now - _db_status_cache_ts) < _DB_STATUS_CACHE_TTL
    ):
        return _db_status_cache

    pg_connected = False
    if dsn:
        try:
            from agent.storage.postgres_backend import PGStorageBackend

            be = PGStorageBackend(dict(cfg))
            try:
                be.initialize()
                be.fetchone("SELECT 1")
                pg_connected = True
            finally:
                be.close()
        except Exception:
            pass

    result = {
        "pg_deps_available": _onboarding_pg_deps_available(),
        "pg_configured": bool(dsn),
        "pg_connected": pg_connected,
        "storage_backend": backend,
        "defaults": _onboarding_pg_defaults(dsn),
        # §4.4 — the wizard's database step surfaces this so an unset/invalid
        # master key (→ plaintext DB secrets) is visible before finishing.
        "secret_key_status": _master_key_status_safe(),
    }
    _db_status_cache = result
    _db_status_cache_ts = now
    _db_status_cache_fp = fp
    return result


def test_onboarding_pg_connection(body: dict) -> dict:
    """Test a PostgreSQL connection with the parameters from *body*.

    Returns ``{ok: True, message: …, server_version: …}`` on success,
    or ``{ok: False, message: …, error: …}`` on failure.
    """
    if not _onboarding_pg_deps_available():
        return {
            "ok": False,
            "message": "PostgreSQL extras not installed. Run: pip install 'intellect-team[db-postgresql]'",
            "error": "pg_deps_missing",
        }
    dsn = _build_onboarding_pg_dsn(body)
    if not dsn:
        return {"ok": False, "message": "DSN or host/database is required", "error": "dsn_required"}
    try:
        from agent.storage.postgres_backend import PGStorageBackend
        from intellect_cli.config import load_config

        cfg = load_config()
        cfg = dict(cfg)
        storage = dict(cfg.get("storage") or {})
        pg = dict(storage.get("postgresql") or {})
        pg["dsn"] = dsn
        storage["backend"] = "postgresql"
        storage["postgresql"] = pg
        cfg["storage"] = storage
        backend = PGStorageBackend(cfg)
        try:
            backend.initialize()
            row = backend.fetchone("SELECT 1 AS ok")
            version_row = None
            try:
                version_row = backend.fetchone("SELECT version() AS server_version")
            except Exception:
                pass
        finally:
            backend.close()
        _invalidate_db_status_cache()
        return {
            "ok": True,
            "message": "PostgreSQL connection successful",
            "server_version": (
                str(version_row.get("server_version") or "")
                if isinstance(version_row, dict)
                else ""
            ),
            "probe": row,
        }
    except Exception as exc:
        logger.debug("onboarding test-pg failed", exc_info=True)
        # When the error is specifically "database does not exist", probe
        # the 'postgres' maintenance database to confirm credentials are
        # correct.  If they are, return a distinct error so the frontend
        # can offer a "Create Database" button.
        if _pg_error_is_missing_database(exc):
            db_name = str(body.get("database") or "intellect").strip()
            maintenance_dsn = _build_onboarding_pg_maintenance_dsn(body)
            if maintenance_dsn:
                try:
                    import psycopg2
                    conn = psycopg2.connect(maintenance_dsn, connect_timeout=5)
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT version()")
                        ver_row = cur.fetchone()
                        server_version = str(ver_row[0]) if ver_row else ""
                        cur.close()
                    finally:
                        conn.close()
                    return {
                        "ok": False,
                        "error": "database_not_found",
                        "message": (
                            f"Database {db_name!r} does not exist. "
                            "You can create it."
                        ),
                        "can_create": True,
                        "server_version": server_version,
                    }
                except Exception:
                    # Connection to postgres DB also failed — credentials
                    # are wrong or the server is unreachable.
                    pass
        return {"ok": False, "message": f"Connection failed: {exc}", "error": "connection_failed"}


def create_onboarding_pg_database(body: dict) -> dict:
    """Create a PostgreSQL database for the onboarding wizard.

    Connects to the ``postgres`` maintenance database using the supplied
    credentials and executes ``CREATE DATABASE`` with proper identifier
    quoting.  Requires ``CREATEDB`` permission on the target server.

    Returns ``{ok: True, message: …}`` on success or
    ``{ok: False, error: …, message: …}`` on failure.
    """
    if not _onboarding_pg_deps_available():
        return {
            "ok": False,
            "error": "pg_deps_missing",
            "message": (
                "PostgreSQL extras not installed. "
                "Run: pip install 'intellect-team[db-postgresql]'"
            ),
        }
    db_name = str(body.get("database") or "intellect").strip()
    if not db_name:
        return {
            "ok": False,
            "error": "database_required",
            "message": "Database name is required",
        }
    maintenance_dsn = _build_onboarding_pg_maintenance_dsn(body)
    if not maintenance_dsn:
        return {
            "ok": False,
            "error": "dsn_required",
            "message": (
                "Cannot create database from a raw DSN string. "
                "Use the connection-fields form instead."
            ),
        }
    try:
        import psycopg2 as _psycopg2
        from psycopg2 import sql as _sql
    except ImportError:
        return {
            "ok": False,
            "error": "pg_deps_missing",
            "message": "PostgreSQL extras not installed.",
        }

    conn = None
    try:
        conn = _psycopg2.connect(maintenance_dsn, connect_timeout=5)
        conn.autocommit = True
        cur = conn.cursor()
        try:
            create_sql = _sql.SQL("CREATE DATABASE {}").format(
                _sql.Identifier(db_name)
            )
            cur.execute(create_sql)
            cur.close()
        except _psycopg2.errors.DuplicateDatabase:
            cur.close()
            return {
                "ok": True,
                "message": f"Database {db_name!r} already exists.",
            }
        except _psycopg2.errors.InsufficientPrivilege:
            cur.close()
            return {
                "ok": False,
                "error": "permission_denied",
                "message": (
                    f"User does not have permission to create databases on "
                    f"this server. The database {db_name!r} must be created "
                    f"manually."
                ),
            }
        except Exception:
            cur.close()
            raise
        return {
            "ok": True,
            "message": f"Database {db_name!r} created successfully.",
        }
    except Exception as exc:
        logger.debug("onboarding create-pg-database failed", exc_info=True)
        return {
            "ok": False,
            "error": "create_failed",
            "message": f"Failed to create database {db_name!r}: {exc}",
        }
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _seed_builtin_oauth_providers(store) -> int:
    """Import built-in OAuth providers into the database.

    Reads the built-in provider catalog from the agent package and inserts each
    provider into the ``oauth_providers`` table.  Uses ``ON CONFLICT (id) DO
    NOTHING`` (or ``INSERT OR IGNORE`` for SQLite) so repeated calls are safe.

    Returns the number of providers actually inserted.
    """
    try:
        from agent.oauth import OAuthEngine  # type: ignore[import-not-found]
        from intellect_cli.config import load_config  # type: ignore[import-not-found]
    except ImportError:
        return 0

    config = load_config()
    engine = OAuthEngine(config=config, db=store)
    try:
        providers = engine.list_providers(usage="", enabled_only=False)
    except Exception:
        logger.debug("Failed to list providers from OAuthEngine", exc_info=True)
        return 0

    inserted = 0
    now = time.time()
    for p in providers:
        if not getattr(p, "is_builtin", False):
            continue
        pid = str(getattr(p, "id", "") or "").strip()
        if not pid:
            continue
        name = str(getattr(p, "name", pid) or pid).strip()
        usage = str(getattr(p, "usage", "login") or "login").strip()
        auth_flow = str(getattr(p, "auth_flow", "pkce_loopback") or "pkce_loopback").strip()
        enabled = 1 if getattr(p, "enabled", True) else 0
        client_id = str(getattr(p, "client_id", "") or "").strip()
        client_secret_encrypted = str(getattr(p, "client_secret_encrypted", "") or "").strip()
        authorize_url = str(getattr(p, "authorize_url", "") or "").strip()
        token_url = str(getattr(p, "token_url", "") or "").strip()
        userinfo_url = str(getattr(p, "userinfo_url", "") or "").strip()
        scopes = json.dumps(getattr(p, "scopes", []) or [])
        oidc_discovery_url = str(getattr(p, "oidc_discovery_url", "") or "").strip()
        logo_svg = str(getattr(p, "logo_svg", "") or "").strip()
        logo_type = str(getattr(p, "logo_type", "") or "").strip()
        display_order = int(getattr(p, "display_order", 0) or 0)
        description = str(getattr(p, "description", "") or "").strip()
        claim_sub = str(getattr(p, "claim_sub", "") or "").strip()
        claim_email = str(getattr(p, "claim_email", "") or "").strip()
        claim_name = str(getattr(p, "claim_name", "") or "").strip()
        tenant_config = (
            json.dumps(p.tenant_config)
            if isinstance(getattr(p, "tenant_config", None), dict)
            else "{}"
        )
        device_code_url = str(getattr(p, "device_code_url", "") or "").strip()
        token_storage = str(getattr(p, "token_storage", "") or "").strip()

        try:
            # Use the store's native connection.
            conn = getattr(store, "_conn", None)
            if conn is None and hasattr(store, "conn"):
                conn = store.conn
            if conn is None:
                logger.debug("Cannot seed OAuth providers: store has no connection")
                return inserted

            from api.storage_bridge import resolve_storage_backend_name

            backend = resolve_storage_backend_name()
            if backend == "postgresql":
                conn.execute(
                    """INSERT INTO oauth_providers
                       (id, name, usage, auth_flow, enabled, client_id,
                        client_secret_encrypted, authorize_url, token_url,
                        userinfo_url, scopes, oidc_discovery_url, is_builtin,
                        logo_svg, logo_type, display_order, description,
                        claim_sub, claim_email, claim_name, tenant_config,
                        device_code_url, token_storage, created_at, updated_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1,
                               %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (id) DO NOTHING""",
                    (
                        pid, name, usage, auth_flow, enabled, client_id,
                        client_secret_encrypted, authorize_url, token_url,
                        userinfo_url, scopes, oidc_discovery_url,
                        logo_svg, logo_type, display_order, description,
                        claim_sub, claim_email, claim_name, tenant_config,
                        device_code_url, token_storage, now, now,
                    ),
                )
            else:
                # SQLite path
                conn.execute(
                    """INSERT OR IGNORE INTO oauth_providers
                       (id, name, usage, auth_flow, enabled, client_id,
                        client_secret_encrypted, authorize_url, token_url,
                        userinfo_url, scopes, oidc_discovery_url, is_builtin,
                        logo_svg, logo_type, display_order, description,
                        claim_sub, claim_email, claim_name, tenant_config,
                        device_code_url, token_storage, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1,
                               ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        pid, name, usage, auth_flow, enabled, client_id,
                        client_secret_encrypted, authorize_url, token_url,
                        userinfo_url, scopes, oidc_discovery_url,
                        logo_svg, logo_type, display_order, description,
                        claim_sub, claim_email, claim_name, tenant_config,
                        device_code_url, token_storage, now, now,
                    ),
                )
        except Exception:
            logger.debug("Failed to seed OAuth provider %s", pid, exc_info=True)
            continue
        inserted += 1

    if inserted:
        try:
            conn.commit()
        except Exception:
            logger.debug("Failed to commit seeded OAuth providers", exc_info=True)

    return inserted


# ── §4.4 master key generation ──────────────────────────────────────────────

_MASTER_KEY_ENV_VAR = "INTELLECT_SECRET_KEY"


def _master_key_status_safe() -> str:
    """``ok`` | ``unset`` | ``invalid`` | ``unavailable`` — never raises.

    Deliberately reads the process env only (via the team module): that is
    exactly what the in-process DB writer (facade upsert) will see, so the
    status the wizard displays matches the encryption behavior that applies.
    """
    try:
        from intellect_cli.secret_crypto import master_key_status

        return master_key_status()
    except ImportError:
        return "unavailable"
    except Exception:
        return "unavailable"


def ensure_master_key(env_path: Path | None = None) -> dict:
    """Ensure ``INTELLECT_SECRET_KEY`` exists, generating one when absent.

    §4.4 (full version): the shared inference DB encrypts provider API keys
    and OAuth client secrets with this master key; without it they are stored
    in PLAINTEXT.  Onboarding is the one moment we can provision the key
    before the first secret write, so the very first row is encrypted.

    Resolution order: process env → ``.env`` file (the process may predate
    the write) → generate.  An existing key is NEVER overwritten — rotating
    or replacing it would orphan every ``enc:v1:`` row already in the DB.
    An operator-set but malformed key is reported, not clobbered.

    The key material itself is never logged, returned, or included in the
    result.  Returns ``{"status": …, "generated": bool, "source": …}`` where
    status is one of ``ok`` / ``invalid`` / ``unavailable`` (team crypto
    module missing) / ``error``.
    """
    try:
        from intellect_cli.secret_crypto import master_key_status
    except ImportError:
        return {"status": "unavailable", "generated": False}

    status = master_key_status()
    if status == "ok":
        return {"status": "ok", "generated": False, "source": "env"}
    if status == "invalid":
        # Operator-set but malformed (not 32-byte base64).  Surfacing beats
        # silently replacing: the old value may already have been used to
        # encrypt rows, and an automatic swap would make them unreadable.
        logger.warning(
            "onboarding: %s is set but invalid (need 32-byte base64) — "
            "leaving it untouched; fix it manually",
            _MASTER_KEY_ENV_VAR,
        )
        return {"status": "invalid", "generated": False}

    # Unset in the process env — the .env file may still carry one written
    # after this process started (or by a sibling process).
    env_path = env_path or _get_active_intellect_home() / ".env"
    existing = _load_env_file(env_path).get(_MASTER_KEY_ENV_VAR, "")
    if existing:
        os.environ[_MASTER_KEY_ENV_VAR] = existing
        status = master_key_status()
        if status == "invalid":
            logger.warning(
                "onboarding: %s in .env is invalid — leaving it untouched",
                _MASTER_KEY_ENV_VAR,
            )
        return {"status": status, "generated": False, "source": "dotenv"}

    # Generate: 32 random bytes, base64 URL_SAFE_NO_PAD — the first alphabet
    # in the Rust/Python decode order, so both sides accept it verbatim.
    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    try:
        _write_env_file(env_path, {_MASTER_KEY_ENV_VAR: key})
    except Exception as exc:
        # _write_env_file rolls back the env vars it activated when the
        # atomic write fails (providers.py), so no ghost key survives here —
        # and no pop is done in this scope, which would race concurrent
        # writers outside _ENV_LOCK (a failed request must not erase the key
        # a concurrent successful request just persisted).
        logger.warning("onboarding: failed to persist %s: %s", _MASTER_KEY_ENV_VAR, exc)
        return {"status": "error", "generated": False}
    # Belt-and-braces: make the key effective for THIS process immediately
    # (the same pattern apply_onboarding_setup uses for provider keys), so
    # secrets written before the next restart are encrypted too.
    os.environ[_MASTER_KEY_ENV_VAR] = key
    logger.info("onboarding: generated %s (32-byte, urlsafe-b64) into .env", _MASTER_KEY_ENV_VAR)
    return {"status": "ok", "generated": True, "source": "generated"}


def _normalize_table_entry(t) -> dict:
    """Normalize a table entry from ``init_postgresql_schema`` into ``{name: str}``.
    Accepts both ``{"name": "members"}`` (preferred) and bare ``"members"`` strings.
    """
    if isinstance(t, dict):
        return {"name": t.get("name", "")}
    if isinstance(t, str):
        return {"name": t}
    return {"name": str(t)}


def _is_pg_permission_denied(exc_or_msg) -> bool:
    """Return True when the error indicates PG15+ 'permission denied for schema public'.

    Checks both the English error string (covers all locales in psycopg2's
    ``pgerror`` field which is always server-native, plus common wrapper
    messages) and the psycopg2 error code ``42501`` (insufficient_privilege)
    when available.
    """
    # psycopg2 raises ProgrammingError with pgcode set to '42501' for
    # insufficient privilege — locale-independent.
    try:
        import psycopg2  # type: ignore[import-not-found]
        if isinstance(exc_or_msg, psycopg2.errors.InsufficientPrivilege):
            return True
    except Exception:
        pass
    # Fallback: substring match (covers wrapped exceptions and non-psycopg2 drivers).
    text = str(getattr(exc_or_msg, "pgerror", None) or exc_or_msg or "").lower()
    return "permission denied for schema public" in text


def _pg_permission_denied_response(body: dict) -> dict:
    """Build the standard error response for PG15+ public-schema permission denial."""
    db_name = str(body.get("database") or "intellect").strip()
    user = str(body.get("user") or "intellect").strip()
    return {
        "ok": False,
        "error": "public_schema_no_create",
        "message": (
            f"Permission denied for schema public in database {db_name!r}. "
            f"PostgreSQL 15+ requires explicit CREATE permission. "
            f"Run as superuser: GRANT CREATE ON SCHEMA public TO {user}"
        ),
    }


def _try_run_db_migration(dsn: str) -> bool:
    """Run pending PostgreSQL schema migrations via the ``intellect-migrate`` binary.

    Returns True on success (exit code 0), False otherwise.
    This mirrors the auto-migration logic in ``intellect_cli.setup._run_db_migration``.
    """
    import shutil
    import subprocess

    # Locate the binary — same resolution order as _find_migrate_binary in db_cmd.py.
    binary = os.environ.get("INTELLECT_MIGRATE_BIN", "").strip()
    if binary and Path(binary).is_file():
        pass
    else:
        binary = shutil.which("intellect-migrate") or ""
    if not binary:
        # Resolve the intellect-team directory from the already-importable
        # `agent` package, NOT from this file's location (this file lives in
        # intellect-webui/, a separate repo from intellect-team/).
        try:
            import agent

            _agent_dir = Path(agent.__path__[0]).resolve().parent
        except Exception:
            _agent_dir = None
        if _agent_dir is not None:
            for suffix in (
                "target/release/intellect-migrate",
                "target/debug/intellect-migrate",
            ):
                p = _agent_dir / suffix
                if p.is_file():
                    binary = str(p)
                    break
    if not binary:
        logger.warning("onboarding: intellect-migrate binary not found")
        return False

    logger.info("onboarding: running %s --dsn <masked>", binary)
    try:
        result = subprocess.run(
            [binary, "--dsn", dsn],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode == 0:
            logger.info("onboarding: migration completed successfully")
            return True
        else:
            logger.warning(
                "onboarding: migration exited with code %d: %s",
                result.returncode,
                (result.stderr or "").strip()[-500:],
            )
            return False
    except subprocess.TimeoutExpired:
        logger.warning("onboarding: migration timed out after 120 s")
        return False
    except Exception:
        logger.debug("onboarding: migration failed", exc_info=True)
        return False


def init_onboarding_pg_database(body: dict) -> dict:
    """Initialize PostgreSQL schema and seed built-in OAuth providers.

    1. Creates tables via ``init_postgresql_schema`` (W2 + OAuth tables).
    2. Seeds built-in OAuth providers from the agent catalog.
    3. Persists newly entered DSNs; existing server DSNs remain environment-managed.

    Returns ``{ok: True, message: …, tables: […], oauth_providers_seeded: N}``
    or ``{ok: False, error: …}``.
    """
    if not _onboarding_pg_deps_available():
        return {
            "ok": False,
            "error": "pg_deps_missing",
            "message": "PostgreSQL extras not installed. Run: pip install 'intellect-team[db-postgresql]'",
        }
    use_existing = bool(body.get("use_existing"))
    dsn = _resolve_onboarding_pg_dsn(body)
    if not dsn:
        message = (
            "No configured PostgreSQL DSN is available"
            if use_existing
            else "DSN or host/database is required"
        )
        return {"ok": False, "error": "dsn_required", "message": message}
    verify_only = bool(body.get("verify_only"))

    # Schema init — creates tables and, when update_config=True, persists the DSN
    # into config.yaml (storage.backend + storage.postgresql.dsn).
    try:
        from agent.storage.postgres_backend import init_postgresql_schema
        from intellect_cli.config import load_config

        schema_result = init_postgresql_schema(
            dsn=dsn,
            config=load_config(),
            update_config=not use_existing,
            enable_redis=False,
            verify_only=verify_only,
        )
    except ImportError:
        return {
            "ok": False,
            "error": "agent_import_failed",
            "message": "intellect-team package not found",
        }
    except Exception as exc:
        logger.debug("init-pg-schema failed", exc_info=True)
        if _is_pg_permission_denied(exc):
            return _pg_permission_denied_response(body)
        return {"ok": False, "error": "schema_init_failed", "message": str(exc)}

    # Bail out on any failure — verify_only failure, or real init failure.
    if not schema_result.get("ok"):
        msg = schema_result.get("message", "Schema initialization failed")
        agent_err = str(schema_result.get("error") or "")
        if agent_err == "public_schema_no_create" or _is_pg_permission_denied(msg):
            return _pg_permission_denied_response(body)

        # ── auto-migration: if the oauth_providers table is missing because
        # the Rust migration runner hasn't been applied yet, try running it
        # now so the onboarding wizard doesn't dead-end with a cryptic error.
        if agent_err == "migration_not_run":
            logger.info("onboarding: migration_not_run — attempting auto-migration")
            migration_ok = _try_run_db_migration(dsn)
            if migration_ok:
                logger.info("onboarding: migration succeeded — retrying schema init")
                try:
                    schema_result = init_postgresql_schema(
                        dsn=dsn,
                        config=load_config(),
                        update_config=not use_existing,
                        enable_redis=False,
                        verify_only=False,
                    )
                except Exception:
                    logger.debug("init-pg-schema retry failed", exc_info=True)
                    schema_result = {"ok": False, "error": "retry_failed"}

                if schema_result.get("ok"):
                    # Fall through to the success path below.
                    pass
                else:
                    return {
                        "ok": False,
                        "error": "migration_applied_but_schema_init_failed",
                        "message": (
                            "Database migration completed, but the schema "
                            "check still failed.  Try re-running the "
                            "onboarding wizard or contact support."
                        ),
                        "schema_result": schema_result,
                    }
            else:
                return {
                    "ok": False,
                    "error": "migration_not_run",
                    "message": (
                        "Database migration has not been applied and "
                        "could not be run automatically.  Run "
                        "'intellect db migrate' manually (or ensure the "
                        "K8S db-migrate init container has executed) "
                        "before re-running the onboarding wizard."
                    ),
                }
        else:
            return {
                "ok": False,
                "error": "schema_init_failed",
                "message": msg,
                "schema_result": schema_result,
            }

    # Reload config so the newly-persisted PG DSN is visible to downstream code
    # (same pattern as apply_onboarding_setup).
    try:
        from intellect_cli.config import reload as _cli_reload

        _cli_reload()
    except Exception:
        logger.debug("Failed to reload intellect_cli config after PG init")

    reload_config()
    _invalidate_db_status_cache()
    try:
        from api.auth import _invalidate_storage_config_cache

        _invalidate_storage_config_cache()
    except Exception:
        pass
    _invalidate_owner_status_cache()

    # Seed built-in OAuth providers.
    oauth_seeded = 0
    try:
        from agent.membership import MembershipStore  # type: ignore[import-not-found]

        store = MembershipStore(config=load_config())
        try:
            oauth_seeded = _seed_builtin_oauth_providers(store)
        finally:
            store.close()
    except Exception:
        logger.debug("OAuth seeding skipped — membership unavailable", exc_info=True)

    tables = schema_result.get("tables") or []

    # §4.4: the DB backend encrypts provider/OAuth secrets with a master
    # key.  Provision it now — before the first secret write — so the very
    # first provider_api_keys row is encrypted, not plaintext.  Best-effort:
    # a read-only .env must not fail an otherwise-successful DB step.
    try:
        secret_key = ensure_master_key()
    except Exception:
        logger.exception("onboarding: master key provisioning failed")
        secret_key = {"status": "error", "generated": False}

    return {
        "ok": True,
        "message": "PostgreSQL schema initialized and OAuth providers seeded",
        "tables": [_normalize_table_entry(t) for t in tables] if isinstance(tables, list) else [],
        "oauth_providers_seeded": oauth_seeded,
        "secret_key": secret_key,
        "schema_result": schema_result,
    }


_owner_status_cache: dict | None = None
_owner_status_cache_ts: float = 0.0
_OWNER_STATUS_CACHE_TTL: float = 2.0  # seconds


def _invalidate_owner_status_cache() -> None:
    """Drop the cached owner status probe."""
    global _owner_status_cache, _owner_status_cache_ts
    _owner_status_cache = None
    _owner_status_cache_ts = 0.0


def _get_owner_status(cfg: dict | None = None) -> dict:
    """Build the ``owner`` section for :func:`get_onboarding_status`.

    Cached for ``_OWNER_STATUS_CACHE_TTL`` seconds to avoid creating a new
    ``MembershipDB`` → connection pool on every poll.
    """
    global _owner_status_cache, _owner_status_cache_ts

    now = time.monotonic()
    if _owner_status_cache is not None and (now - _owner_status_cache_ts) < _OWNER_STATUS_CACHE_TTL:
        return _owner_status_cache
    owner_exists = False
    members_enabled = False
    members_table_exists = False
    try:
        from api.members import _store as _member_store

        store = _member_store()
        try:
            # Check if the members table exists (SQLite: table exists in schema;
            # PG: we rely on schema being created by database step).
            conn = getattr(store, "_conn", None)
            if conn is None and hasattr(store, "conn"):
                conn = store.conn
            if conn is not None:
                try:
                    conn.execute("SELECT 1 FROM members LIMIT 1")
                    members_table_exists = True
                except Exception:
                    members_table_exists = False
            # Check if any owner exists
            members_list = store.list_members(enabled_only=False)
            # A successful store-level query is the portable table-existence
            # check. PostgreSQL connections do not expose SQLite's
            # ``conn.execute(...)`` convenience method.
            members_table_exists = True
            owner_exists = any(
                m.get("role") == "owner" for m in (members_list or [])
            )
            # Check config state
            from agent.membership import is_members_enabled
            from intellect_cli.config import load_config as _load_cfg

            members_enabled = is_members_enabled(cfg if cfg is not None else _load_cfg())
        finally:
            store.close()
    except Exception:
        logger.debug("owner status probe failed", exc_info=True)

    # Check if the first owner has been provisioned (has a password).
    # The automatic bootstrap owner has no password — the onboarding
    # wizard must still run to set credentials.
    owner_provisioned = False
    if owner_exists:
        try:
            from agent.membership import MembershipDB
            from intellect_cli.config import load_config

            mdb = MembershipDB(config=load_config())
            try:
                for m in (mdb.list_members(enabled_only=False) or []):
                    if m.get("role") == "owner" and m.get("password_hash"):
                        owner_provisioned = True
                        break
            finally:
                mdb.close()
        except Exception:
            # Can't determine — assume not provisioned so onboarding shows
            pass

    result = {
        "members_table_exists": members_table_exists,
        "owner_exists": owner_exists,
        "owner_provisioned": owner_provisioned,
        "members_enabled": members_enabled,
        "min_password_length": 8,
        "display_name_rules": {
            "max_length": 128,
            "pattern_description": (
                "Letters, numbers, spaces, dots, hyphens, at-signs, apostrophes, "
                "parentheses, and Unicode script characters (CJK, Devanagari, "
                "Thai, Hangul, etc.)"
            ),
        },
    }
    _owner_status_cache = result
    _owner_status_cache_ts = now
    return result


def create_onboarding_owner(body: dict) -> dict:
    """Create the initial owner (super-user) account during onboarding.

    Accepts ``display_name``, ``password``, and ``password_confirm`` from the
    wizard form.  Enables the multi-user membership system, creates the first
    member with role ``owner``, sets the password, and creates member directories.

    Returns ``{ok: True, member_id: …, display_name: …}`` on success.
    """
    display_name = str(body.get("display_name") or "").strip()
    password = str(body.get("password") or "")
    password_confirm = str(body.get("password_confirm") or "")

    # Validate display_name
    if not display_name:
        return {"ok": False, "error": "display_name_required", "message": "Display name is required"}
    try:
        from api.members import _validate_display_name

        _validate_display_name(display_name)
    except ImportError:
        return {
            "ok": False,
            "error": "agent_not_available",
            "message": "intellect-team package not found",
        }
    except ValueError as exc:
        return {"ok": False, "error": "invalid_display_name", "message": str(exc)}

    # Validate password
    from api.members import _MIN_PASSWORD_LENGTH

    if len(password) < _MIN_PASSWORD_LENGTH:
        return {
            "ok": False,
            "error": "password_too_short",
            "message": f"Password must be at least {_MIN_PASSWORD_LENGTH} characters",
        }
    if password != password_confirm:
        return {"ok": False, "error": "password_mismatch", "message": "Passwords do not match"}

    # ── Create owner in the database FIRST, then enable members ──────────
    # Order matters: if we write members.enabled=true to config.yaml before
    # the database operations succeed, a DB connection failure (e.g.
    # PostgreSQL not running, role not created) leaves the config in a
    # broken state where every request tries — and fails — to open the
    # member store.  The rollback path was a best-effort write that could
    # be skipped by a process kill or catastrophic error.
    #
    # Instead, perform ALL database work first.  Only persist
    # members.enabled=true AFTER the owner row, role, and password are
    # committed.  If anything fails before that point, config.yaml stays
    # unchanged and the system remains in the safe first-run onboarding
    # state.
    try:
        from intellect_cli.config import set_config_value
    except ImportError:
        return {
            "ok": False,
            "error": "agent_not_available",
            "message": "intellect-team package not found",
        }

    from api.members import _store as _member_store

    # ── Pre-flight: verify DB is reachable before attempting writes ──────
    # If the connection pool is cold (first request after pod restart),
    # get_member_by_login() and create_member() both fail silently below,
    # returning {"ok": False} with no actionable message.  A quick liveness
    # check here lets us tell the user to retry instead of burning attempts.
    try:
        _test_store = _member_store()
        # Lightweight probe — use get_member_by_login with a nonexistent
        # name so the store opens a connection and fails fast if the DB is
        # unreachable.  _ensure_schema() did not exist on MembershipStore
        # (AttributeError swallowed below), so every onboarding owner
        # creation attempt returned "database_unavailable" — #1507.
        _test_store.get_member_by_login("__onboarding_probe_nonexistent__")
    except Exception as _db_err:
        logger.warning("create_onboarding_owner: DB not reachable (%s)", _db_err)
        return {
            "ok": False,
            "error": "database_unavailable",
            "message": (
                "Database is not ready yet. This can happen right after "
                "server startup while the connection pool warms up. "
                "Please wait a few seconds and try again."
            ),
        }

    store = _member_store()
    try:
        # Check for duplicates
        try:
            if store.get_member_by_login(display_name):
                return {
                    "ok": False,
                    "error": "duplicate_member",
                    "message": f"Member {display_name!r} already exists",
                }
        except Exception:
            pass  # table may not exist yet — handled below

        # Guard against concurrent owner creation.  After the first owner is
        # created the auth first-run cache takes up to 5 s to expire; a second
        # tab or concurrent request could slip through the auth gate before
        # complete_onboarding() invalidates it.  Check for *any* provisioned
        # owner (not just a name collision) and reject if one already exists.
        try:
            _invalidate_owner_provisioned_cache()
            if _is_owner_provisioned():
                return {
                    "ok": False,
                    "error": "owner_already_exists",
                    "message": "An owner account already exists. Refresh the page to continue.",
                }
        except Exception:
            pass  # best-effort; create_member below will catch table errors

        mid = store.create_member(
            display_name=display_name,
            login_name=display_name,
            platform="webui",
        )
        if not mid:
            return {
                "ok": False,
                "error": "create_failed",
                "message": "Failed to create member",
            }

        store.set_member_role(mid, "owner")
        store.set_member_password(mid, password)

        try:
            from agent.membership import ensure_member_dirs

            ensure_member_dirs(mid)
        except Exception:
            logger.debug("ensure_member_dirs failed", exc_info=True)
            # Non-fatal — member dirs are lazily created on first chat

        # ── All DB operations succeeded — now safely enable members ────
        set_config_value("members.enabled", "true")
        reload_config()

        # NOTE: do NOT invalidate the auth first-run owner cache here.
        # The client still needs to call /api/onboarding/status,
        # /api/onboarding/setup, and /api/onboarding/complete in the
        # same wizard flow — all of which require the first-run window
        # to remain open.  The cache is invalidated in complete_onboarding()
        # instead, which is the definitive "onboarding is done" signal.
    except Exception as exc:
        logger.debug("create_onboarding_owner failed", exc_info=True)
        return {"ok": False, "error": "create_failed", "message": str(exc)}
    finally:
        store.close()

    _invalidate_owner_status_cache()
    _invalidate_owner_provisioned_cache()
    # Refresh the auth first-run cache timestamp so the window stays open
    # for another TTL period while the user completes remaining wizard steps.
    try:
        from api.auth import _refresh_owner_cache_ttl
        _refresh_owner_cache_ttl()
    except Exception:
        pass
    return {"ok": True, "member_id": mid, "display_name": display_name}


def _provider_oauth_authenticated(provider: str, intellect_home: "Path") -> bool:
    """Return True if the provider has valid OAuth credentials.

    Reads the profile-scoped auth.json directly so onboarding respects the
    requested Intellect home. Known OAuth providers may store auth either in the
    legacy providers[provider_id] singleton state or in credential_pool entries
    used by current Intellect runtime auth resolution.
    """
    provider = (provider or "").strip().lower()
    provider = {"claude": "anthropic", "claude-code": "anthropic"}.get(provider, provider)
    if not provider:
        return False

    _known_oauth_providers = {
        "openai-codex",
        "copilot",
        "copilot-acp",
        "qwen-oauth",
        "anthropic",
    }
    if provider not in _known_oauth_providers:
        return False

    try:
        from api.storage_bridge import state_storage_available  # type: ignore[import-not-found]

        if state_storage_available():
            from agent.membership import MembershipStore  # type: ignore[import-not-found]
            from agent.oauth.model_tokens import provider_has_db_token  # type: ignore[import-not-found]
            from agent.oauth.pool_storage import read_pool_entries  # type: ignore[import-not-found]
            from intellect_cli.config import load_config  # type: ignore[import-not-found]

            store = MembershipStore(config=load_config())
            try:
                if provider_has_db_token(store, provider):
                    return True
                for entry in read_pool_entries(store, provider):
                    if _oauth_payload_has_token(entry):
                        return True
                    if (
                        provider == "anthropic"
                        and isinstance(entry, dict)
                        and entry.get("auth_type") == "oauth"
                        and entry.get("source") == "claude_code_linked"
                    ):
                        return True
            finally:
                store.close()
    except Exception:
        pass

    try:
        from agent.oauth.runtime_settings import should_read_auth_json  # type: ignore[import-not-found]

        if not should_read_auth_json():
            return False
    except Exception:
        pass

    try:
        import json as _j

        auth_path = intellect_home / "auth.json"
        if not auth_path.exists():
            return False
        store = _j.loads(auth_path.read_text(encoding="utf-8"))

        providers_store = store.get("providers")
        if isinstance(providers_store, dict):
            state = providers_store.get(provider)
            if _oauth_payload_has_token(state):
                return True

        pool_store = store.get("credential_pool")
        if isinstance(pool_store, dict):
            entries = pool_store.get(provider)
            if isinstance(entries, list):
                for entry in entries:
                    if _oauth_payload_has_token(entry):
                        return True
                    if (
                        provider == "anthropic"
                        and isinstance(entry, dict)
                        and entry.get("auth_type") == "oauth"
                        and entry.get("source") == "claude_code_linked"
                    ):
                        return True

        return False
    except Exception:
        return False


def _status_from_runtime(cfg: dict, imports_ok: bool) -> dict:
    provider = _extract_current_provider(cfg)
    model = _extract_current_model(cfg)
    base_url = _extract_current_base_url(cfg)
    env_values = _load_env_file(_get_active_intellect_home() / ".env")

    provider_configured = bool(provider and model)
    provider_ready = False

    if provider_configured:
        meta = _SUPPORTED_PROVIDER_SETUPS.get(provider, {})
        if provider in _SUPPORTED_PROVIDER_SETUPS:
            # key_optional providers (lmstudio, ollama, custom) are ready as
            # soon as the user has saved a provider+model+base_url; an api_key
            # is allowed but not required.  The agent runtime substitutes a
            # placeholder for keyless local servers (LMSTUDIO_NOAUTH_PLACEHOLDER
            # for lmstudio, equivalent paths for ollama / custom).  See #1499
            # third sub-bug from #1420.
            if meta.get("key_optional"):
                if meta.get("requires_base_url"):
                    provider_ready = bool(base_url)
                else:
                    provider_ready = True
            else:
                # Standard wizard provider (openrouter, anthropic, openai, gemini,
                # deepseek, zai, …) — needs an api_key.  Custom historically also
                # took this branch, but is now key_optional via the meta flag.
                if meta.get("requires_base_url"):
                    provider_ready = bool(
                        base_url
                        and _provider_api_key_present(provider, cfg, env_values)
                    )
                else:
                    provider_ready = _provider_api_key_present(provider, cfg, env_values)
                if not provider_ready and meta.get("oauth_provider"):
                    provider_ready = _provider_oauth_authenticated(
                        str(meta.get("oauth_provider")), _get_active_intellect_home()
                    )
        else:
            # Unknown provider — may be an OAuth flow (openai-codex, copilot, etc.)
            # OR an API-key provider not in the quick-setup list (minimax-cn, deepseek,
            # xai, etc.).  Check both: api key presence first (covers the majority of
            # third-party providers), then OAuth auth.json.
            provider_ready = (
                _provider_api_key_present(provider, cfg, env_values)
                or _provider_oauth_authenticated(provider, _get_active_intellect_home())
            )

    chat_ready = bool(_INTELLECT_FOUND and imports_ok and provider_ready)

    if not _INTELLECT_FOUND or not imports_ok:
        state = "agent_unavailable"
        note = (
            "Intellect is not fully importable from the Web UI yet. Finish bootstrap or fix the "
            "agent install before provider setup will work."
        )
    elif chat_ready:
        state = "ready"
        provider_name = _PROVIDER_DISPLAY.get(
            provider, provider.title() if provider else "Intellect"
        )
        note = f"Intellect is minimally configured and ready to chat via {provider_name}."
    elif provider_configured:
        state = "provider_incomplete"
        if provider == "custom" and not base_url:
            note = (
                "Intellect has a saved provider/model selection but still needs the "
                "base URL and API key required to chat."
            )
        elif provider not in _SUPPORTED_PROVIDER_SETUPS:
            # OAuth / unsupported provider: avoid misleading "API key" wording.
            note = (
                f"Provider '{provider}' is configured but not yet authenticated. "
                "Run 'intellect auth' or 'intellect model' in a terminal to complete "
                "setup, then reload the Web UI."
            )
        else:
            note = (
                "Intellect has a saved provider/model selection but still needs the "
                "API key required to chat."
            )
    else:
        state = "needs_provider"
        note = "Intellect is installed, but you still need to choose a provider and save working credentials."

    return {
        "provider_configured": provider_configured,
        "provider_ready": provider_ready,
        "chat_ready": chat_ready,
        "setup_state": state,
        "provider_note": note,
        "current_provider": provider or None,
        "current_model": model or None,
        "current_base_url": base_url or None,
        "env_path": str(_get_active_intellect_home() / ".env"),
    }


def _build_setup_catalog(cfg: dict) -> dict:
    current_provider = _extract_current_provider(cfg) or "openrouter"
    current_model = _extract_current_model(cfg)
    current_base_url = _extract_current_base_url(cfg)

    providers = []
    for provider_id, meta in _SUPPORTED_PROVIDER_SETUPS.items():
        providers.append(
            {
                "id": provider_id,
                "label": meta["label"],
                "env_var": meta["env_var"],
                "default_model": meta["default_model"],
                "default_base_url": meta.get("default_base_url") or "",
                "requires_base_url": bool(meta.get("requires_base_url")),
                # #1499 (third sub-bug from #1420) — providers that may run
                # keyless (lmstudio, ollama, custom).  Frontend uses this to
                # show a "(optional)" hint and allow Continue without a key.
                "key_optional": bool(meta.get("key_optional")),
                "models": list(meta.get("models", [])),
                "category": meta.get("category", "easy_start"),
                "quick": meta.get("quick", False),
                "oauth_provider": meta.get("oauth_provider") or "",
                "oauth_label": meta.get("oauth_label") or "",
            }
        )

    # Sort providers by category order, then alphabetically within each category.
    cat_order = {c["id"]: c["order"] for c in _PROVIDER_CATEGORIES}
    providers.sort(key=lambda p: (cat_order.get(p["category"], 99), p["label"]))

    # Group providers by category for the frontend.
    categories = []
    for cat in sorted(_PROVIDER_CATEGORIES, key=lambda c: c["order"]):
        categories.append({
            "id": cat["id"],
            "label": cat["label"],
            "providers": [p["id"] for p in providers if p["category"] == cat["id"]],
        })

    # Flag whether the currently-configured provider is OAuth-based (not in the
    # API-key flow).  The frontend uses this to show a confirmation card instead
    # of a key input when the user has already authenticated via 'intellect auth'.
    current_is_oauth = (
        current_provider not in _SUPPORTED_PROVIDER_SETUPS and bool(current_provider)
    ) or _provider_oauth_authenticated(current_provider, _get_active_intellect_home())

    return {
        "providers": providers,
        "categories": categories,
        "unsupported_note": _UNSUPPORTED_PROVIDER_NOTE,
        "current_is_oauth": current_is_oauth,
        "current": {
            "provider": current_provider,
            "model": current_model
            or _SUPPORTED_PROVIDER_SETUPS.get(current_provider, {}).get(
                "default_model", ""
            ),
            "base_url": current_base_url,
        },
    }


def _invalidate_owner_provisioned_cache() -> None:
    """Drop the cached owner-provisioned probe so the next call re-queries."""
    global _owner_provisioned_cache
    _owner_provisioned_cache = None


def _is_owner_provisioned() -> bool:
    """Return True if a provisioned owner (with password) exists, using a
    short-lived cache to avoid repeated DB queries."""
    global _owner_provisioned_cache
    now = time.time()
    if _owner_provisioned_cache and (now - _owner_provisioned_cache[0]) < 5.0:
        return bool(_owner_provisioned_cache[1])
    try:
        from agent.membership import MembershipDB
        from intellect_cli.config import load_config

        store = MembershipDB(config=load_config())
        try:
            for m in (store.list_members(enabled_only=False) or []):
                if m.get("role") == "owner" and m.get("password_hash"):
                    _owner_provisioned_cache = (now, True)
                    return True
        finally:
            store.close()
    except Exception:
        pass
    _owner_provisioned_cache = (now, False)
    return False


_owner_provisioned_cache = None


def get_onboarding_status() -> dict:
    settings = load_settings()
    cfg = get_config()
    imports_ok, missing, errors = verify_intellect_imports()
    runtime = _status_from_runtime(cfg, imports_ok)
    workspaces = load_workspaces()
    last_workspace = get_last_workspace()
    available_models = get_available_models()

    # Multi-user owner gate: when members.enabled is set in config.yaml but no
    # *provisioned* owner (owner with a password) exists yet, the auth layer's
    # first-run window is still open — check_auth() 302s /login back to / and
    # 401s most APIs.  In that state onboarding is NOT complete: the wizard must
    # stay visible so the user can create the owner.  If we report completed=True
    # here (e.g. because config.yaml exists and chat_ready), the frontend hides
    # the wizard AND its 401 handler stops suppressing /login redirects, producing
    # the /login ⇄ / flashing loop.  Mirror the same rule complete_onboarding()
    # enforces.  Reuse _get_owner_status() (cached, already emitted below) so the
    # gate and the "owner" payload are always consistent.
    _owner_status = _get_owner_status(cfg)
    _members_owner_pending = bool(_owner_status.get("members_enabled")) and not bool(
        _owner_status.get("owner_provisioned")
    )

    # INTELLECT_WEBUI_SKIP_ONBOARDING=1 lets hosting providers (e.g. Agent37) ship
    # a pre-configured instance without the wizard blocking the first load.
    # This is an operator-level override and is honoured unconditionally —
    # the operator knows their deployment is configured; we must not second-guess
    # it by requiring chat_ready to also be true.
    skip_env = os.environ.get("INTELLECT_WEBUI_SKIP_ONBOARDING", "").strip()
    skip_requested = skip_env in {"1", "true", "yes"}
    auto_completed = skip_requested  # unconditional: operator says skip, we skip

    # Auto-complete for existing Intellect users: if config.yaml already exists
    # AND the provider is configured (or the system is chat_ready), treat onboarding
    # as done.  These users configured Intellect via the CLI before the Web UI existed;
    # they must never be shown the first-run wizard — it would silently overwrite their
    # config.  We use provider_configured (not chat_ready) so that users with
    # non-wizard providers (ollama-cloud, deepseek, xai, kimi, etc.) are not forced
    # through the wizard just because their provider doesn't have a detectable API key
    # — the wizard cannot represent their provider and would overwrite their config
    # with whichever wizard-supported provider they accidentally select.
    config_exists = Path(_get_config_path()).exists()

    # For providers not in the wizard's quick-setup list (e.g. ollama-cloud, deepseek,
    # xai, kimi-k2.6), the wizard can never help — it only knows how to configure
    # openrouter/anthropic/openai/google/custom.  If such a user has a configured
    # provider + model in config.yaml, showing the wizard would only confuse them
    # (or worse, let them accidentally overwrite their config with gpt-5.4-mini).
    _current_provider = str(
        (cfg.get("model", {}) or {}).get("provider", "") if isinstance(cfg.get("model"), dict)
        else ""
    ).strip().lower()
    _is_non_wizard_provider = bool(
        _current_provider and _current_provider not in _SUPPORTED_PROVIDER_SETUPS
    )

    config_auto_completed = config_exists and not _members_owner_pending and (
        bool(runtime.get("chat_ready"))
        or (_is_non_wizard_provider and bool(runtime.get("provider_configured")))
        or _is_owner_provisioned()
    )

    # Persist the flag so it survives future transient import failures (e.g. after
    # a git branch switch in the intellect-team repo).  Without this, a CLI-configured
    # user who never ran the wizard has no onboarding_completed flag — any momentary
    # imports_ok=False during restart makes chat_ready=False, config_auto_completed=False,
    # and the wizard reappears with a broken dropdown that clobbers their config.
    #
    # Best-effort: if save_settings raises (read-only FS, disk full, permission error),
    # log and continue.  The `config_auto_completed` branch of `completed=` below still
    # returns True for this request, so the user sees the correct state — only the
    # persistence-across-restart guarantee is degraded.  Raising here would turn every
    # /api/onboarding/status call into a 500 until disk was writable, which is worse UX
    # than losing the next-restart protection.
    if config_auto_completed and not settings.get("onboarding_completed"):
        try:
            save_settings({"onboarding_completed": True})
            settings["onboarding_completed"] = True
        except Exception:
            logger.debug("Failed to persist onboarding_completed", exc_info=True)

    # Clear a stale onboarding_completed flag when config.yaml no longer
    # exists.  Without this, the settings.json value survives config.yaml
    # deletion and the frontend gate in boot.js (which checks the flag
    # directly) would skip the wizard on the next page load.  Belt-and-
    # suspenders with the completed= gate above that also ignores the
    # stored flag when config_exists is False.
    if not config_exists and settings.get("onboarding_completed"):
        try:
            save_settings({"onboarding_completed": False})
            settings["onboarding_completed"] = False
        except Exception:
            logger.debug("Failed to clear stale onboarding_completed", exc_info=True)

    # Clear a stale onboarding_completed flag when multi-user members are
    # enabled but no provisioned owner exists — the auth first-run window is
    # still open, so the wizard must run its owner step.  Without this, a flag
    # persisted by an earlier config_auto_completed run (or complete_onboarding
    # before members were enabled) would keep completed=True and re-trigger the
    # /login ⇄ / loop.  The operator SKIP_ONBOARDING override is exempt — in
    # that mode /login is not bounced and the operator owns provisioning.
    if _members_owner_pending and not auto_completed and settings.get("onboarding_completed"):
        try:
            save_settings({"onboarding_completed": False})
            settings["onboarding_completed"] = False
        except Exception:
            logger.debug("Failed to clear stale onboarding_completed (members owner pending)", exc_info=True)

    return {
        "completed": auto_completed or (
            (not _members_owner_pending)
            and (bool(settings.get("onboarding_completed")) or config_auto_completed)
        ),
        "settings": {
            "default_model": settings.get("default_model") or DEFAULT_MODEL,
            "default_workspace": settings.get("default_workspace")
            or str(DEFAULT_WORKSPACE),
            "password_enabled": is_auth_enabled(),
            "bot_name": settings.get("bot_name") or "Intellect",
        },
        "system": {
            "intellect_found": bool(_INTELLECT_FOUND),
            "imports_ok": bool(imports_ok),
            "missing_modules": missing,
            "import_errors": errors,
            "config_path": str(_get_config_path()),
            "config_exists": Path(_get_config_path()).exists(),
            **runtime,
        },
        "database": _get_database_status(cfg),
        "owner": _owner_status,
        "setup": _build_setup_catalog(cfg),
        "workspaces": {
            "items": workspaces,
            "last": last_workspace,
        },
        "models": available_models,
    }


def apply_onboarding_setup(body: dict) -> dict:
    # Hard guard: if the operator set SKIP_ONBOARDING, the wizard should never
    # have appeared.  Even if the frontend somehow calls this endpoint anyway
    # (e.g. a stale JS bundle or a curious user), we must not overwrite the
    # operator's config.yaml or .env files.  Just mark onboarding complete and
    # return the current status — no file writes.
    skip_env = os.environ.get("INTELLECT_WEBUI_SKIP_ONBOARDING", "").strip()
    if skip_env in {"1", "true", "yes"}:
        save_settings({"onboarding_completed": True})
        return get_onboarding_status()

    provider = str(body.get("provider") or "").strip().lower()
    model = str(body.get("model") or "").strip()
    api_key = str(body.get("api_key") or "").strip()
    base_url = _normalize_base_url(str(body.get("base_url") or ""))

    if provider not in _SUPPORTED_PROVIDER_SETUPS:
        # Unsupported providers (openai-codex, copilot, etc.) are already
        # configured via the CLI. Just mark onboarding as complete and let the
        # user through — the agent is already set up, no further setup needed.
        save_settings({"onboarding_completed": True})
        return get_onboarding_status()
    if not model:
        raise ValueError("model is required")

    provider_meta = _SUPPORTED_PROVIDER_SETUPS[provider]
    if provider_meta.get("requires_base_url"):
        if not base_url:
            raise ValueError("base_url is required for custom endpoints")
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("base_url must start with http:// or https://")

    config_path = _get_config_path()
    # Read the existing config once and classify it for the overwrite guard.
    # Three cases:
    #   - real user model config (model.provider/default/base_url, bare-string
    #     model, or custom_providers) → block without confirm_overwrite;
    #   - unreadable/corrupt YAML or a non-dict root → block (never silently
    #     overwrite a file we cannot parse);
    #   - empty / whitespace / comments-only, or the wizard's own storage-only
    #     boilerplate → no user config to protect, proceed.
    raw_text = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
    cfg = {}
    _corrupt_or_nondict = False
    if raw_text.strip():
        try:
            import yaml as _yaml
            _parsed = _yaml.safe_load(raw_text)
            if isinstance(_parsed, dict):
                cfg = _parsed
            elif _parsed is not None:
                # Parses to a non-dict root (bare string/list) — not boilerplate.
                _corrupt_or_nondict = True
        except ImportError:
            pass  # yaml unavailable — nothing to protect, treat as empty
        except Exception:
            _corrupt_or_nondict = True
    existing_cfg_is_meaningful = _config_yaml_has_model_config(cfg) or _corrupt_or_nondict
    # Guard: if config.yaml already exists with real user configuration and the
    # caller did not explicitly acknowledge the overwrite, refuse to proceed.
    # The frontend passes confirm_overwrite=True after showing the user a
    # confirmation step.  Configs that only carry onboarding-written boilerplate
    # (e.g. the storage section created by the wizard's own database-init step)
    # do NOT trip the guard — blocking on those made fresh installs silently
    # skip the model write.
    if (
        config_path.exists()
        and existing_cfg_is_meaningful
        and not body.get("confirm_overwrite")
    ):
        return {
            "error": "config_exists",
            "message": (
                "Intellect is already configured (config.yaml exists). "
                "Pass confirm_overwrite=true to overwrite it."
            ),
            "requires_confirm": True,
        }

    env_path = _get_active_intellect_home() / ".env"
    env_values = _load_env_file(env_path)

    if not api_key and not _provider_api_key_present(provider, cfg, env_values):
        # Providers that may run keyless (lmstudio, ollama, custom — gated by
        # `key_optional` in _SUPPORTED_PROVIDER_SETUPS) are allowed to onboard
        # with no api_key. OAuth-capable wizard providers (currently Anthropic
        # via Claude Code) are also allowed once their server-side OAuth/link
        # marker is present.
        oauth_ready = bool(provider_meta.get("oauth_provider")) and _provider_oauth_authenticated(
            str(provider_meta.get("oauth_provider")), _get_active_intellect_home()
        )
        if not provider_meta.get("key_optional") and not oauth_ready:
            raise ValueError(f"{provider_meta['env_var']} is required")

    model_cfg = cfg.get("model", {})
    if not isinstance(model_cfg, dict):
        model_cfg = {}

    model_cfg["provider"] = provider
    model_cfg["default"] = _normalize_model_for_provider(provider, model)

    if provider_meta.get("requires_base_url"):
        model_cfg["base_url"] = base_url
    elif provider_meta.get("default_base_url"):
        model_cfg["base_url"] = provider_meta["default_base_url"]
    else:
        model_cfg.pop("base_url", None)

    cfg["model"] = model_cfg
    _save_yaml_config(config_path, cfg)

    if api_key:
        _write_env_file(env_path, {provider_meta["env_var"]: api_key})

    # Reload the intellect_cli provider/config cache so the next streaming call
    # picks up the new key without requiring a server restart.
    try:
        from api.profiles import _reload_dotenv
        _reload_dotenv(_get_active_intellect_home())
    except Exception:
        logger.debug("Failed to reload dotenv")

    # Belt-and-braces: set directly on os.environ AFTER _reload_dotenv so the
    # value survives even if _reload_dotenv cleared it (e.g. when _write_env_file
    # wrote to disk but the profile isolation tracking hasn't seen it yet).
    if api_key:
        os.environ[provider_meta["env_var"]] = api_key

    try:
        # intellect_cli may cache config at import time; ask it to reload if possible.
        from intellect_cli.config import reload as _cli_reload
        _cli_reload()
    except Exception:
        logger.debug("Failed to reload intellect_cli config")

    reload_config()

    # §4.4: when PostgreSQL is the storage backend, provision the master key
    # before the first provider secret can be written to the DB.  This is the
    # fallback hook for flows that skipped the database-init step (e.g.
    # dbUseExisting — operator-managed DSN).  No-op for SQLite installs.
    if _configured_onboarding_pg_dsn():
        try:
            key_result = ensure_master_key()
            if key_result.get("status") == "invalid":
                logger.warning(
                    "onboarding: master key invalid — DB secrets will be "
                    "stored in plaintext until INTELLECT_SECRET_KEY is fixed"
                )
        except Exception:
            logger.exception("onboarding: master key provisioning failed")

    # The master key may have just been generated — drop the DB-status cache
    # so the status returned below (and the next poll) reports the fresh
    # secret_key_status instead of a stale "unset" (same pattern as
    # init_onboarding_pg_database).
    _invalidate_db_status_cache()

    # §8 first-run import: mirror the just-written config.yaml/.env into the
    # shared inference DB within this process, so db-mode runtime resolution
    # sees the wizard's provider immediately (review G3).
    _import_onboarding_provider_to_db()

    # Invalidate the in-memory /api/models cache so the next poll picks up
    # the provider + model just written to config.yaml / .env.  Without this
    # the frontend model dropdowns render stale (empty) until the 24 h TTL
    # expires or the server restarts (#1507).
    try:
        from api.config import invalidate_models_cache

        invalidate_models_cache()
    except Exception:
        pass
    return get_onboarding_status()


def complete_onboarding() -> dict:
    # Refuse to complete onboarding when multi-user members are enabled in
    # config.yaml but no provisioned owner exists.  This state would create
    # a redirect loop: the wizard is hidden (onboarding_completed=true) but
    # the first-run auth window is open (no owner to authenticate), so /login
    # redirects to / and API calls that need auth trigger an infinite cycle.
    # Reject the completion so the wizard stays visible and the user can
    # either create an owner or disable members.
    try:
        from api.auth import _multi_user_members_enabled as _mume
    except ImportError:
        _mume = None  # type: ignore[assignment]
    if _mume:
        try:
            owner_status = _get_owner_status()
            if _mume() and not owner_status.get("owner_provisioned"):
                return {
                    "ok": False,
                    "error": "owner_required",
                    "message": (
                        "Multi-user members are enabled in config.yaml but no "
                        "provisioned owner exists.  Create an owner account "
                        "before completing onboarding, or set members.enabled "
                        "to false in config.yaml."
                    ),
                }
        except Exception:
            pass  # best-effort guard; allow completion on transient errors

    save_settings({"onboarding_completed": True})
    # Close the first-run window now that onboarding is definitively
    # complete.  The cache was deliberately NOT invalidated in
    # create_onboarding_owner() so the window stays open while the
    # client finishes the remaining wizard steps (status poll, setup
    # save, etc.).
    try:
        from api.auth import _invalidate_owner_cache

        _invalidate_owner_cache()
    except Exception:
        pass
    return get_onboarding_status()
