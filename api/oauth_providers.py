"""OAuth provider management API — CRUD for login OAuth providers.

Uses the unified OAuthEngine (agent/oauth) for provider resolution and
falls back to config.yaml + builtins when the engine is not available.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.parse
from typing import Any

from api.helpers import bad, j as json_response, read_body
from api.members import _load_config, agent_membership_available, resolve_member_id


def _store():
    """Return a fresh MembershipStore instance.

    Callers MUST close it after use.  A shared singleton cannot be used here:
    every handler closes the store in ``finally``, which would leave the cached
    instance with ``_db = None`` and make the next request fail with
    ``AttributeError: 'NoneType' object has no attribute '_conn'``.
    """
    from agent.membership import MembershipStore
    return MembershipStore(config=_load_config())


def _require_admin(handler, parsed) -> str | None:
    """Resolve the actor and require Action.ADMIN. Returns actor id or sends error."""
    from agent.membership import Action, authorize
    actor = resolve_member_id(handler, parsed)
    if not actor:
        bad(handler, "Member login required", status=401)
        return None
    store = _store()
    try:
        row = store.get_member(actor) if actor else None
        role = str(row.get("role") or "member") if row else "member"
        if not authorize(role, Action.ADMIN):
            bad(handler, "Only the profile owner can manage OAuth providers", status=403)
            return None
    finally:
        store.close()
    return actor

logger = logging.getLogger(__name__)


def yaml_oauth_migration_notice(config: dict[str, Any] | None) -> dict[str, Any]:
    """Surface legacy ``members.oauth.providers`` YAML for Settings migration UI."""
    empty = {
        "deprecated": False,
        "yaml_provider_count": 0,
        "migration_marker": False,
        "cli_command": "",
    }
    if not isinstance(config, dict):
        return empty
    try:
        from agent.oauth.migrate_from_config import (  # type: ignore[import-not-found]
            migration_marker_exists,
            yaml_providers_from_config,
        )
    except ImportError:
        return empty

    entries = yaml_providers_from_config(config)
    if not entries:
        oauth = config.get("members", {}).get("oauth", {})
        if isinstance(oauth, dict):
            raw = oauth.get("providers")
            if isinstance(raw, dict):
                entries = []
                for pid, entry in raw.items():
                    if isinstance(entry, dict):
                        row = dict(entry)
                        row.setdefault("id", str(pid))
                        if row.get("id"):
                            entries.append(row)
    if not entries:
        return empty

    migrated = migration_marker_exists()
    cli = "intellect oauth migrate-from-config --write-config"
    if migrated:
        cli = (
            "intellect oauth migrate-from-config --write-config "
            "(or remove members.oauth.providers from config.yaml)"
        )
    return {
        "deprecated": True,
        "yaml_provider_count": len(entries),
        "migration_marker": migrated,
        "cli_command": cli,
    }


# ── Engine helpers ────────────────────────────────────────────────────────────

def _get_engine_with_store():
    """Return (OAuthEngine, store) tuple, or (None, None) if unavailable.
    Caller MUST close the store after use."""
    if not agent_membership_available():
        return None, None
    try:
        from agent.oauth import OAuthEngine  # type: ignore[import-not-found]
        config = _load_config()
        store = _store()
        return OAuthEngine(config=config, db=store), store
    except Exception:
        return None, None


# ── Provider listing ─────────────────────────────────────────────────────────

_OIDC_ID_RE = None


def _valid_oidc_id(provider_id: str) -> bool:
    import re

    global _OIDC_ID_RE
    if _OIDC_ID_RE is None:
        _OIDC_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
    return bool(_OIDC_ID_RE.match(provider_id or ""))


def _tenant_dict(p) -> dict[str, Any]:
    tenant = getattr(p, "tenant_config", None)
    return dict(tenant) if isinstance(tenant, dict) else {}


def _discovery_result(
    body: dict[str, Any],
    *,
    existing_tenant: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Resolve discovery for a preview/save request.

    Returns ``(discovery, error_code)``. Never raises.
    """
    from agent.oauth.oidc_discovery import OIDCDiscoveryError, resolve_discovery

    tenant = dict(existing_tenant or {})
    issuer = str(body.get("issuer") or tenant.get("issuer") or "").strip()
    discovery_url = str(body.get("discovery_url") or "").strip()
    allow_private = body.get(
        "allow_private_network", tenant.get("allow_private_network", False)
    )
    verify_tls = body.get("verify_tls", tenant.get("verify_tls", True))
    ca_bundle = str(body.get("ca_bundle") or tenant.get("ca_bundle") or "")
    try:
        return (
            resolve_discovery(
                discovery_url,
                issuer=issuer,
                allow_private_network=bool(allow_private),
                verify_tls=bool(verify_tls),
                ca_bundle=ca_bundle,
            ),
            None,
        )
    except OIDCDiscoveryError as exc:
        return None, exc.code
    except Exception:
        logger.exception("Unexpected OIDC discovery failure")
        return None, "discovery_failed"


def _discovery_public_payload(discovery: dict[str, Any]) -> dict[str, Any]:
    return {
        "issuer": discovery.get("issuer", ""),
        "endpoints": {
            "authorization_endpoint": discovery.get("authorization_endpoint", ""),
            "token_endpoint": discovery.get("token_endpoint", ""),
            "userinfo_endpoint": discovery.get("userinfo_endpoint", ""),
            "jwks_uri": discovery.get("jwks_uri", ""),
            "revocation_endpoint": discovery.get("revocation_endpoint", ""),
            "end_session_endpoint": discovery.get("end_session_endpoint", ""),
            "registration_endpoint": discovery.get("registration_endpoint", ""),
        },
        "capabilities": {
            "pkce_s256": "S256"
            in (discovery.get("code_challenge_methods_supported") or []),
            "id_token_signing": list(
                discovery.get("id_token_signing_alg_values_supported") or []
            ),
            "scopes_supported": list(discovery.get("scopes_supported") or []),
            "claims_supported": list(discovery.get("claims_supported") or []),
        },
    }


def _validate_redirect_uris(raw: Any) -> tuple[list[str] | None, str | None]:
    """校验 OAuth 回调白名单（``extra_metadata.redirect_uris``）。

    - ``None`` / 缺省 → 返回 ``(None, None)``，调用方保持原值不变；
    - 列表 → 逐项校验必须是 http(s) 绝对 URL，返回清洗后的列表；
    - 其它形态 / 非法 URL → 返回错误码（调用方 400）。

    网关按**精确字符串**匹配该名单，因此这里只做「宽松清理」（去空白、丢空项），
    不做任何 URL 规范化，避免写进去的值与实际回调不一致。
    """
    if raw is None:
        return None, None
    if not isinstance(raw, list):
        return None, "invalid_redirect_uris"
    cleaned: list[str] = []
    for item in raw:
        uri = str(item or "").strip()
        if not uri:
            continue
        parsed = urllib.parse.urlsplit(uri)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return None, "invalid_redirect_uri"
        cleaned.append(uri)
    return cleaned, None


def _validate_oidc_body(
    body: dict[str, Any],
    *,
    existing=None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate a create/update body for an ``oidc_discovery`` provider.

    Returns ``(updates, error_code)``. ``updates`` contains DB column updates
    plus ``tenant_config``/``extra_metadata`` dicts.
    """
    provider_id = str(body.get("id") or getattr(existing, "id", "") or "").strip()
    if not existing and not _valid_oidc_id(provider_id):
        return None, "invalid_id"

    tenant = _tenant_dict(existing) | {
        "issuer": str(body.get("issuer") or _tenant_dict(existing).get("issuer") or "").strip(),
    }
    for key in (
        "allow_private_network",
        "verify_tls",
        "ca_bundle",
        "token_endpoint_auth_method",
        "claim_username",
        "claim_groups",
        "client_source",
        "role_mapping",
    ):
        if key in body:
            tenant[key] = body[key]

    # RFC 8707 资源指示器：仅接受绝对 URI（与 IdP 校验口径一致）。
    if "resource" in body:
        resource = str(body.get("resource") or "").strip()
        if resource:
            parsed = urllib.parse.urlsplit(resource)
            if not parsed.scheme:
                return None, "invalid_resource"
        tenant["resource"] = resource

    role_mapping = tenant.get("role_mapping")
    if role_mapping is not None:
        if not isinstance(role_mapping, dict):
            return None, "invalid_role_mapping"
        for rule in role_mapping.get("rules") or []:
            if not isinstance(rule, dict):
                return None, "invalid_role_mapping"
            if not str(rule.get("group") or "").strip():
                return None, "invalid_role_mapping"
            if str(rule.get("role") or "").strip().lower() not in {
                "owner", "admin", "member", "guest"
            }:
                return None, "invalid_role_mapping"

    discovery, err = _discovery_result(body, existing_tenant=tenant)
    if err:
        return None, err
    if discovery and discovery.get("issuer"):
        tenant["issuer"] = discovery["issuer"]
    if discovery and discovery.get("jwks_uri"):
        tenant["jwks_uri"] = discovery["jwks_uri"]

    scopes = body.get("scopes")
    if scopes is None:
        scopes = list(getattr(existing, "scopes", []) or [])
    if not isinstance(scopes, list):
        return None, "invalid_scopes"
    scopes = [str(s).strip() for s in scopes if str(s).strip()]
    if "openid" not in scopes:
        return None, "missing_openid_scope"

    client_id = str(body.get("client_id") or getattr(existing, "client_id", "") or "").strip()
    has_existing_secret = bool(
        getattr(existing, "client_secret_encrypted", "") if existing else ""
    )
    new_secret = str(body.get("client_secret") or "").strip()
    enabled = bool(body.get("enabled", getattr(existing, "enabled", False)))
    if enabled and not client_id:
        return None, "missing_client_id"
    if enabled and not (new_secret or has_existing_secret):
        return None, "missing_client_secret"

    extra_metadata: dict[str, Any] = {
        "oidc": {
            "jwks_uri": discovery.get("jwks_uri", ""),
            "verified_at": time.time(),
            "issuer_checked": True,
            "id_token_alg": "RS256",
        }
    }
    redirect_uris, redirect_err = _validate_redirect_uris(body.get("redirect_uris"))
    if redirect_err:
        return None, redirect_err
    if redirect_uris is not None:
        extra_metadata["redirect_uris"] = redirect_uris

    updates: dict[str, Any] = {
        "client_id": client_id,
        "authorize_url": discovery.get("authorization_endpoint", ""),
        "token_url": discovery.get("token_endpoint", ""),
        "userinfo_url": discovery.get("userinfo_endpoint", ""),
        "oidc_discovery_url": discovery.get("discovery_url", ""),
        "scopes": json.dumps(scopes),
        "pkce": 1 if body.get("pkce", getattr(existing, "pkce", True)) else 0,
        "claim_sub": str(body.get("claim_sub") or getattr(existing, "claim_sub", "sub") or "sub"),
        "claim_email": str(
            body.get("claim_email") or getattr(existing, "claim_email", "email") or "email"
        ),
        "claim_name": str(
            body.get("claim_name") or getattr(existing, "claim_name", "name") or "name"
        ),
        "tenant_config": tenant,
        "extra_metadata": extra_metadata,
    }
    if new_secret:
        updates["client_secret_encrypted"] = _persist_client_secret(new_secret)
    return updates, None


def _catalog_credential_fields(provider_id: str) -> list[dict[str, Any]]:
    try:
        from agent.oauth.builtin_catalog import credential_fields_for  # type: ignore[import-not-found]

        return credential_fields_for(provider_id)
    except Exception:
        return []


def _attach_redirect_uris(providers: list[dict[str, Any]], store: Any = None) -> None:
    """回填 ``extra_metadata.redirect_uris``，供「OIDC Provider」编辑页预填。

    PUT 是整体替换，若不回显当前值，管理员一保存就会把既有白名单清空。
    远端模式（Gateway 列表）已带该字段，跳过覆盖。
    """
    read_meta = None
    if store is not None:
        try:
            from agent.oauth.model_tokens import read_provider_extra_metadata  # type: ignore[import-not-found]

            read_meta = read_provider_extra_metadata
        except Exception:
            read_meta = None
    for provider in providers:
        if "redirect_uris" in provider:
            continue
        meta: dict[str, Any] = {}
        if read_meta is not None:
            try:
                meta = read_meta(str(provider.get("id") or ""), store) or {}
            except Exception:
                meta = {}
        uris = meta.get("redirect_uris") if isinstance(meta, dict) else None
        provider["redirect_uris"] = [str(u) for u in uris] if isinstance(uris, list) else []


def _provider_to_public_dict(p, *, has_token: bool = False) -> dict:
    """Convert an OAuthProviderConfig to the public API dict shape."""
    tenant = p.tenant_config if isinstance(getattr(p, "tenant_config", None), dict) else {}
    cred_fields = _catalog_credential_fields(p.id)
    return {
        "id": p.id,
        "name": p.name,
        "usage": p.usage,
        "auth_flow": p.auth_flow,
        "enabled": p.enabled,
        "is_builtin": p.is_builtin,
        "logo_svg": p.logo_svg,
        "logo_type": p.logo_type,
        "client_id": p.client_id[:8] + "…" if p.client_id else "",
        "has_client_id": bool(p.client_id),
        "has_client_secret": bool(getattr(p, "client_secret_encrypted", "") or ""),
        "has_token": has_token,
        "scopes": p.scopes,
        # RFC 8707 资源指示器（绝对 URI），供编辑页回显与部署核对。
        "resource": str(tenant.get("resource") or ""),
        "authorize_url": p.authorize_url,
        "token_url": p.token_url,
        "userinfo_url": p.userinfo_url,
        "device_code_url": p.device_code_url,
        "oidc_discovery_url": p.oidc_discovery_url,
        "token_storage": p.token_storage,
        "display_order": p.display_order,
        "description": p.description,
        "claim_sub": p.claim_sub,
        "claim_email": p.claim_email,
        "claim_name": p.claim_name,
        "claim_username": str(tenant.get("claim_username") or "unified_id"),
        "claim_groups": str(tenant.get("claim_groups") or "groups"),
        "issuer": str(tenant.get("issuer") or ""),
        "allow_private_network": bool(tenant.get("allow_private_network", False)),
        "verify_tls": bool(tenant.get("verify_tls", True)),
        "ca_bundle": str(tenant.get("ca_bundle") or ""),
        "token_endpoint_auth_method": str(
            tenant.get("token_endpoint_auth_method") or "client_secret_basic"
        ),
        "client_source": str(tenant.get("client_source") or "manual"),
        "role_mapping": tenant.get("role_mapping") or {},
        "tenant_config": dict(tenant),
        "credential_fields": cred_fields,
    }


def _oauth_providers_payload(providers: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        config = _load_config()
        yaml_migration = yaml_oauth_migration_notice(config)
    except Exception:
        config = {}
        yaml_migration = {"deprecated": False, "yaml_provider_count": 0, "migration_marker": False, "cli_command": ""}
    return {
        "providers": providers,
        "yaml_migration": yaml_migration,
    }


def _list_oauth_providers(handler) -> None:
    """GET /api/oauth/providers — list all login OAuth providers."""
    # ── T8: remote mode — proxy to Gateway ──────────────────────────────
    from api.config import is_remote_mode_safe
    if is_remote_mode_safe():
        from api.config import get_remote_client
        rc = get_remote_client()
        if rc is not None:
            try:
                from api.remote_agent_client import (
                    RemoteAgentError,
                    RemoteAgentConnectionError,
                )
                providers = rc.raw_get("/oauth/providers")
                # Gateway returns a list of OAuthProviderInfo; if wrapped in
                # an object, unwrap it.
                if isinstance(providers, dict):
                    providers = providers.get("providers", providers.get("data", []))
                if not isinstance(providers, list):
                    providers = []
                json_response(handler, _oauth_providers_payload(providers))
            except (RemoteAgentError, RemoteAgentConnectionError):
                logger.exception("Gateway OAuth providers failed")
                bad(handler, "Gateway OAuth providers unavailable", status=502)
            return
        # Remote client not configured — fall through to local store

    engine, store = _get_engine_with_store()

    if engine:
        try:
            providers = engine.list_providers(usage="", enabled_only=False)
            result = [_provider_to_public_dict(p) for p in providers]
            _attach_redirect_uris(result, store)
            if store:
                try:
                    from agent.oauth.model_tokens import enrich_providers_with_token_status  # type: ignore[import-not-found]

                    enrich_providers_with_token_status(result, store)
                except Exception:
                    pass
            json_response(handler, _oauth_providers_payload(result))
            return
        except Exception:
            pass
        finally:
            if store:
                store.close()

    # Fallback: use old members_oauth API
    try:
        from agent.members_oauth import list_enabled_providers
        config = _load_config()
        providers = list_enabled_providers(config)
        result = [{"id": p.get("id", ""), "name": p.get("display_name", ""),
                    "enabled": True, "is_builtin": True} for p in providers]
        _attach_redirect_uris(result)
        json_response(handler, _oauth_providers_payload(result))
    except Exception:
        json_response(handler, _oauth_providers_payload([]))


# ── Provider CRUD ────────────────────────────────────────────────────────────

# ── Secret 加密（必须与 Rust gateway 兼容）────────────────────────────────────
#
# gateway 用 intellect-storage::secret_crypto 解密 provider 的
# client_secret（OAuthProvider::get_client_secret()）：
#   enc:v1:{base64url-nopad(nonce ‖ ciphertext‖tag)}，AES-256-GCM，
#   密钥来自 INTELLECT_SECRET_KEY（32 字节 base64）。
#
# 而 agent.oauth.storage.encrypt_token 是 Fernet 格式、密钥来自
# INTELLECT_MASTER_KEY / ~/.intellect/.oauth-key —— **两者不通用**。
# Rust 的 decrypt_secret 对无 enc:v1: 前缀的值会当明文原样返回，
# 于是 IdP 收到 Fernet 密文 → invalid_client。
#
# WebUI 与 gateway 共用同一个数据库，格式必须一致，故此处内联实现
# （webui 是独立镜像，不含 team 仓的 intellect_cli 包）。
_SECRET_ENC_PREFIX = "enc:v1:"
_SECRET_PLAIN_PREFIX = "plain:v1:"
_SECRET_KEY_ENV = "INTELLECT_SECRET_KEY"
_SECRET_KEY_SIZE = 32
_SECRET_NONCE_SIZE = 12


class _SecretCryptoError(Exception):
    """加密/解密失败。"""


def _secret_master_key() -> bytes | None:
    """读 INTELLECT_SECRET_KEY（32 字节 base64，标准或 url-safe，可无 pad）。"""
    import base64
    import binascii
    import os

    raw = (os.environ.get(_SECRET_KEY_ENV) or "").strip()
    if not raw:
        return None

    def _try(fn):
        padded = raw + "=" * (-len(raw) % 4)
        return fn(padded.encode("ascii"))

    decoded = None
    for fn in (
        base64.urlsafe_b64decode,
        base64.b64decode,
    ):
        try:
            decoded = _try(fn)
            break
        except (binascii.Error, ValueError):
            continue
    if decoded is None:
        raise _SecretCryptoError("master key base64 decode failed")
    if len(decoded) != _SECRET_KEY_SIZE:
        raise _SecretCryptoError(
            f"invalid master key: expected {_SECRET_KEY_SIZE} bytes, got {len(decoded)}"
        )
    return decoded


def _secret_allow_plaintext() -> bool:
    import os

    return (os.environ.get("INTELLECT_ALLOW_PLAINTEXT_SECRETS") or "").strip().lower() in (
        "1",
        "true",
        "yes",
    )


def _secret_encrypt(plaintext: str) -> str:
    """AES-256-GCM → ``enc:v1:<b64url-nopad(nonce‖ct)>``；无密钥则 fail-closed。"""
    import base64
    import os

    if plaintext.startswith(_SECRET_ENC_PREFIX):
        return plaintext  # 幂等

    key = _secret_master_key()
    if key is None:
        if _secret_allow_plaintext():
            return plaintext
        raise _SecretCryptoError("master key not configured")

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(_SECRET_NONCE_SIZE)
    ct = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return _SECRET_ENC_PREFIX + base64.urlsafe_b64encode(nonce + ct).decode("ascii").rstrip("=")


def _secret_decrypt(stored: str) -> str:
    """解密；``enc:v1:`` 用主密钥，``plain:v1:`` 去前缀，其余原样（同 Rust）。"""
    import base64

    if stored.startswith(_SECRET_PLAIN_PREFIX):
        return stored[len(_SECRET_PLAIN_PREFIX):]
    if not stored.startswith(_SECRET_ENC_PREFIX):
        return stored

    key = _secret_master_key()
    if key is None:
        raise _SecretCryptoError("master key not configured")

    encoded = stored[len(_SECRET_ENC_PREFIX):]
    padded = encoded + "=" * (-len(encoded) % 4)
    combined = base64.urlsafe_b64decode(padded.encode("ascii"))
    if len(combined) < _SECRET_NONCE_SIZE:
        raise _SecretCryptoError("invalid encrypted value format")

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce, ct = combined[:_SECRET_NONCE_SIZE], combined[_SECRET_NONCE_SIZE:]
    try:
        return AESGCM(key).decrypt(nonce, ct, None).decode("utf-8")
    except Exception as exc:
        raise _SecretCryptoError(f"decryption failed: {exc}") from exc


# ── Provider CRUD ────────────────────────────────────────────────────────────

def _persist_client_secret(raw: str) -> str:
    """加密 client secret，格式与 Rust gateway 一致（见上方说明）。

    失败时**不回退明文**——Rust 会把明文当 secret 直接用，等于凭据落库成明文。
    """
    secret = str(raw or "").strip()
    if not secret:
        return ""
    try:
        return _secret_encrypt(secret)
    except Exception:
        logger.exception("Failed to encrypt OAuth client secret")
        raise


def _add_oauth_provider(handler, parsed, body: dict[str, Any]) -> None:
    """POST /api/oauth/providers — add a custom OAuth provider."""
    if not _require_admin(handler, parsed):
        return
    provider_id = str(body.get("id") or "").strip()
    if not provider_id:
        bad(handler, "Provider id is required")
        return

    store = _store()
    try:
        existing = store._conn.execute(
            "SELECT id FROM oauth_providers WHERE id = ?", (provider_id,)
        ).fetchone()
        if existing:
            bad(handler, f"Provider {provider_id} already exists", status=409)
            return

        name = str(body.get("name") or provider_id).strip()
        auth_flow = str(body.get("auth_flow") or "pkce_loopback").strip()
        enabled = 1 if body.get("enabled", True) else 0
        now = time.time()

        if auth_flow == "oidc_discovery":
            updates, err = _validate_oidc_body(body)
            if err:
                bad(handler, err, status=400)
                return
            record = {
                "id": provider_id,
                "name": name,
                "usage": "login",
                "auth_flow": auth_flow,
                "enabled": enabled,
                "client_id": updates.get("client_id", ""),
                "client_secret_encrypted": updates.get("client_secret_encrypted", ""),
                "authorize_url": updates.get("authorize_url", ""),
                "token_url": updates.get("token_url", ""),
                "userinfo_url": updates.get("userinfo_url", ""),
                "scopes": updates.get("scopes", json.dumps(["openid"])),
                "oidc_discovery_url": updates.get("oidc_discovery_url", ""),
                "pkce": updates.get("pkce", 1),
                "claim_sub": updates.get("claim_sub", "sub"),
                "claim_email": updates.get("claim_email", "email"),
                "claim_name": updates.get("claim_name", "name"),
                "tenant_config": json.dumps(updates.get("tenant_config") or {}),
                "extra_metadata": json.dumps(updates.get("extra_metadata") or {}),
                "is_builtin": 0,
                "created_at": now,
                "updated_at": now,
            }
            columns = ", ".join(record.keys())
            placeholders = ", ".join("?" for _ in record)
            store._conn.execute(
                f"INSERT INTO oauth_providers ({columns}) VALUES ({placeholders})",  # nosec B608
                list(record.values()),
            )
        else:
            scopes = json.dumps(body.get("scopes") or ["openid", "profile", "email"])
            store._conn.execute(
                """INSERT INTO oauth_providers (id, name, usage, auth_flow, enabled,
                   client_id, client_secret_encrypted, authorize_url, token_url,
                   userinfo_url, scopes, oidc_discovery_url, pkce,
                   claim_sub, claim_email, claim_name, is_builtin,
                   created_at, updated_at)
                   VALUES (?, ?, 'login', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    provider_id, name, auth_flow, enabled,
                    str(body.get("client_id") or "").strip(),
                    _persist_client_secret(str(body.get("client_secret") or "")),
                    str(body.get("authorize_url") or "").strip(),
                    str(body.get("token_url") or "").strip(),
                    str(body.get("userinfo_url") or "").strip(),
                    scopes,
                    str(body.get("oidc_discovery_url") or "").strip(),
                    1 if body.get("pkce", True) else 0,
                    str(body.get("claim_sub") or "sub"),
                    str(body.get("claim_email") or "email"),
                    str(body.get("claim_name") or "name"),
                    now, now,
                ),
            )
        store._conn.commit()
        json_response(handler, {"ok": True, "provider_id": provider_id})
    except Exception as exc:
        logger.exception("Failed to add OAuth provider")
        bad(handler, str(exc))
    finally:
        store.close()


def _update_oauth_provider(handler, parsed, provider_id: str, body: dict[str, Any]) -> None:
    """PUT /api/oauth/providers/{id} — update an OAuth provider."""
    if not _require_admin(handler, parsed):
        return
    store = _store()
    try:
        row = store._conn.execute(
            "SELECT * FROM oauth_providers WHERE id = ?", (provider_id,)
        ).fetchone()
        if not row:
            bad(handler, f"Provider {provider_id} not found", status=404)
            return
        if "auth_flow" in body and str(body.get("auth_flow") or "").strip() != row["auth_flow"]:
            bad(handler, "auth_flow is immutable", status=400)
            return
        if row["auth_flow"] == "oidc_discovery" and body.get("enabled"):
            if not row["client_id"] or not row["client_secret_encrypted"]:
                bad(handler, "incomplete_credentials", status=400)
                return
            if not (row["authorize_url"] and row["token_url"]):
                bad(handler, "provider_not_ready", status=400)
                return

        updates = {}
        for field in (
            "name",
            "client_id",
            "client_secret_encrypted",
            "authorize_url",
            "token_url",
            "userinfo_url",
            "device_code_url",
            "revoke_url",
            "oidc_discovery_url",
            "auth_flow",
            "claim_sub",
            "claim_email",
            "claim_name",
        ):
            if field in body:
                updates[field] = str(body[field] or "").strip()
        if "client_secret" in body and "client_secret_encrypted" not in updates:
            secret_raw = str(body["client_secret"] or "").strip()
            if secret_raw:
                updates["client_secret_encrypted"] = _persist_client_secret(secret_raw)

        if "scopes" in body:
            updates["scopes"] = json.dumps(body["scopes"])
        if "pkce" in body:
            updates["pkce"] = 1 if body["pkce"] else 0
        if "enabled" in body:
            updates["enabled"] = 1 if body["enabled"] else 0
        if "display_order" in body:
            updates["display_order"] = int(body["display_order"])

        # OIDC rows go through discovery validation when connection fields change.
        oidc_fields = {
            "issuer",
            "discovery_url",
            "scopes",
            "client_id",
            "client_secret",
            "claim_sub",
            "claim_email",
            "claim_name",
            "allow_private_network",
            "verify_tls",
            "ca_bundle",
            "token_endpoint_auth_method",
            "claim_username",
            "claim_groups",
            "role_mapping",
        }
        if row["auth_flow"] == "oidc_discovery" and oidc_fields.intersection(body.keys()):
            from types import SimpleNamespace

            tenant_existing = {}
            try:
                tenant_existing = json.loads(row["tenant_config"] or "{}")
            except json.JSONDecodeError:
                tenant_existing = {}
            try:
                scopes_existing = json.loads(row["scopes"] or "[]")
            except json.JSONDecodeError:
                scopes_existing = []
            existing_cfg = SimpleNamespace(
                id=row["id"],
                client_id=row["client_id"],
                client_secret_encrypted=row["client_secret_encrypted"],
                scopes=scopes_existing,
                pkce=bool(row["pkce"]),
                claim_sub=row["claim_sub"],
                claim_email=row["claim_email"],
                claim_name=row["claim_name"],
                tenant_config=tenant_existing,
            )
            validated, err = _validate_oidc_body(body, existing=existing_cfg)
            if err:
                bad(handler, err, status=400)
                return
            meta_update = validated.pop("extra_metadata", None)
            tenant_update = validated.pop("tenant_config", None)
            updates.update(validated)
            if tenant_update is not None:
                merged = dict(tenant_existing)
                merged.update(tenant_update)
                updates["tenant_config"] = json.dumps(merged)
            if meta_update is not None:
                try:
                    merged_meta = json.loads(row["extra_metadata"] or "{}")
                except json.JSONDecodeError:
                    merged_meta = {}
                merged_meta.update(meta_update)
                updates["extra_metadata"] = json.dumps(merged_meta)

        if "tenant_config" in body and isinstance(body["tenant_config"], dict):
            existing_raw = row["tenant_config"] if row["tenant_config"] else "{}"
            try:
                existing = (
                    json.loads(existing_raw)
                    if isinstance(existing_raw, str)
                    else dict(existing_raw or {})
                )
            except json.JSONDecodeError:
                existing = {}
            if not isinstance(existing, dict):
                existing = {}
            merged = dict(existing)
            for key, value in body["tenant_config"].items():
                if value is None:
                    merged.pop(str(key), None)
                elif isinstance(value, (dict, list, bool, int, float)):
                    merged[str(key)] = value
                else:
                    merged[str(key)] = str(value).strip() if value != "" else ""
            updates["tenant_config"] = json.dumps(merged)

        # 回调白名单：与 OIDC discovery 解耦，只改白名单时不应触发一次发现校验。
        # 若本次同时带了 OIDC 连接字段，上面分支已把 redirect_uris 合并进 extra_metadata。
        if "redirect_uris" in body and "extra_metadata" not in updates:
            cleaned, err = _validate_redirect_uris(body.get("redirect_uris"))
            if err:
                bad(handler, err, status=400)
                return
            try:
                merged_meta = json.loads(row["extra_metadata"] or "{}")
            except json.JSONDecodeError:
                merged_meta = {}
            if not isinstance(merged_meta, dict):
                merged_meta = {}
            merged_meta["redirect_uris"] = cleaned or []
            updates["extra_metadata"] = json.dumps(merged_meta)

        now = time.time()
        if updates:
            updates["updated_at"] = now
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            values = list(updates.values()) + [provider_id]
            store._conn.execute(
                f"UPDATE oauth_providers SET {set_clause} WHERE id = ?", values  # nosec B608
            )
            store._conn.commit()

        json_response(handler, {"ok": True, "provider_id": provider_id})
    except Exception as exc:
        logger.exception("Failed to update OAuth provider")
        bad(handler, str(exc))
    finally:
        store.close()


def _delete_oauth_provider(handler, parsed, provider_id: str) -> None:
    """DELETE /api/oauth/providers/{id} — delete a custom OAuth provider."""
    if not _require_admin(handler, parsed):
        return
    store = _store()
    try:
        row = store._conn.execute(
            "SELECT is_builtin FROM oauth_providers WHERE id = ?", (provider_id,)
        ).fetchone()
        if not row:
            bad(handler, f"Provider {provider_id} not found", status=404)
            return
        if row["is_builtin"]:
            bad(handler, "Cannot delete a built-in provider", status=403)
            return

        store._conn.execute("DELETE FROM oauth_providers WHERE id = ?", (provider_id,))
        store._conn.commit()
        json_response(handler, {"ok": True})
    except Exception as exc:
        logger.exception("Failed to delete OAuth provider")
        bad(handler, str(exc))
    finally:
        store.close()


# ── Logo upload ──────────────────────────────────────────────────────────────

def _upload_logo(handler, parsed, provider_id: str, body: dict[str, Any]) -> None:
    """PUT /api/oauth/providers/{id}/logo — upload a logo for a provider."""
    if not _require_admin(handler, parsed):
        return
    logo_svg = str(body.get("logo_svg") or "").strip()
    logo_data = str(body.get("logo_data") or "").strip()  # base64 PNG
    if not logo_svg and not logo_data:
        bad(handler, "logo_svg or logo_data is required")
        return
    store = _store()
    try:
        row = store._conn.execute(
            "SELECT id FROM oauth_providers WHERE id = ?", (provider_id,)
        ).fetchone()
        if not row:
            bad(handler, f"Provider {provider_id} not found", status=404)
            return
        if logo_svg:
            store._conn.execute(
                "UPDATE oauth_providers SET logo_svg = ?, logo_type = 'svg', updated_at = ? WHERE id = ?",
                (logo_svg, time.time(), provider_id),
            )
        elif logo_data:
            store._conn.execute(
                "UPDATE oauth_providers SET logo_svg = ?, logo_type = 'png', updated_at = ? WHERE id = ?",
                (logo_data, time.time(), provider_id),
            )
        store._conn.commit()
        json_response(handler, {"ok": True, "provider_id": provider_id})
    except Exception as exc:
        logger.exception("Failed to upload logo")
        bad(handler, str(exc))
    finally:
        store.close()


# ── Discovery preview / resolve / DCR ────────────────────────────────────────

def _discovery_preview(handler, parsed, body: dict[str, Any]) -> None:
    if not _require_admin(handler, parsed):
        return
    discovery, err = _discovery_result(body)
    if err:
        bad(handler, err, status=400)
        return
    payload = {"ok": True, "issuer_checked": True, "warnings": []}
    payload.update(_discovery_public_payload(discovery or {}))
    caps = payload.get("capabilities") or {}
    if not caps.get("pkce_s256"):
        payload["warnings"].append("missing_s256")
    if not (payload.get("endpoints") or {}).get("jwks_uri"):
        payload["warnings"].append("missing_jwks_uri")
    if not (payload.get("endpoints") or {}).get("userinfo_endpoint"):
        payload["warnings"].append("missing_userinfo")
    json_response(handler, payload)


def _resolve_provider(handler, parsed, provider_id: str) -> None:
    if not _require_admin(handler, parsed):
        return
    store = _store()
    try:
        row = store._conn.execute(
            "SELECT * FROM oauth_providers WHERE id = ?", (provider_id,)
        ).fetchone()
        if not row:
            bad(handler, f"Provider {provider_id} not found", status=404)
            return
        if row["auth_flow"] != "oidc_discovery":
            bad(handler, "Provider is not an OIDC discovery provider", status=400)
            return
        try:
            tenant = json.loads(row["tenant_config"] or "{}")
        except json.JSONDecodeError:
            tenant = {}
        discovery, err = _discovery_result(
            {
                "issuer": tenant.get("issuer", ""),
                "discovery_url": row["oidc_discovery_url"],
                "allow_private_network": tenant.get("allow_private_network", False),
                "verify_tls": tenant.get("verify_tls", True),
                "ca_bundle": tenant.get("ca_bundle", ""),
            }
        )
        if err:
            bad(handler, err, status=400)
            return
        try:
            meta = json.loads(row["extra_metadata"] or "{}")
        except json.JSONDecodeError:
            meta = {}
        meta["oidc"] = {
            "jwks_uri": (discovery or {}).get("jwks_uri", ""),
            "verified_at": time.time(),
            "issuer_checked": True,
        }
        store._conn.execute(
            """UPDATE oauth_providers
               SET authorize_url = ?, token_url = ?, userinfo_url = ?,
                   oidc_discovery_url = ?, extra_metadata = ?, updated_at = ?
               WHERE id = ?""",
            (
                (discovery or {}).get("authorization_endpoint", ""),
                (discovery or {}).get("token_endpoint", ""),
                (discovery or {}).get("userinfo_endpoint", ""),
                (discovery or {}).get("discovery_url", row["oidc_discovery_url"]),
                json.dumps(meta),
                time.time(),
                provider_id,
            ),
        )
        store._conn.commit()
        payload = {"ok": True, "provider_id": provider_id, "warnings": []}
        payload.update(_discovery_public_payload(discovery or {}))
        json_response(handler, payload)
    except Exception as exc:
        logger.exception("Failed to resolve OIDC provider")
        bad(handler, str(exc), status=500)
    finally:
        store.close()


def _dcr_register(handler, parsed, body: dict[str, Any]) -> None:
    if not _require_admin(handler, parsed):
        return
    import base64
    import ssl
    import urllib.error
    import urllib.parse
    import urllib.request

    from agent.oauth.oidc_discovery import OIDCDiscoveryError, resolve_discovery

    issuer = str(body.get("issuer") or "").strip()
    discovery_url = str(body.get("discovery_url") or "").strip()
    requested_id = str(body.get("id") or "").strip()
    if requested_id:
        if not _valid_oidc_id(requested_id):
            bad(handler, "invalid_id", status=400)
            return
        pre_store = _store()
        try:
            if pre_store._conn.execute(
                "SELECT id FROM oauth_providers WHERE id = ?", (requested_id,)
            ).fetchone():
                bad(handler, f"Provider {requested_id} already exists", status=409)
                return
        finally:
            pre_store.close()
    allow_private = bool(body.get("allow_private_network", False))
    verify_tls = bool(body.get("verify_tls", True))
    ca_bundle = str(body.get("ca_bundle") or "")
    try:
        discovery = resolve_discovery(
            discovery_url,
            issuer=issuer,
            allow_private_network=allow_private,
            verify_tls=verify_tls,
            ca_bundle=ca_bundle,
        )
    except OIDCDiscoveryError as exc:
        bad(handler, exc.code, status=400)
        return
    registration_endpoint = str(discovery.get("registration_endpoint") or "")
    if not registration_endpoint:
        bad(handler, "dcr_not_supported", status=400)
        return
    parsed_registration = urllib.parse.urlsplit(registration_endpoint)
    if parsed_registration.scheme not in ("http", "https") or not parsed_registration.hostname:
        bad(handler, "invalid_registration_endpoint", status=400)
        return
    redirect_uris = body.get("redirect_uris")
    if not redirect_uris or not isinstance(redirect_uris, list):
        bad(handler, "redirect_uris_required", status=400)
        return
    clean_redirects = []
    for raw_uri in redirect_uris:
        parsed_uri = urllib.parse.urlsplit(str(raw_uri or "").strip())
        if parsed_uri.scheme not in ("http", "https") or not parsed_uri.hostname:
            bad(handler, "invalid_redirect_uri", status=400)
            return
        clean_redirects.append(str(raw_uri).strip())
    org = str(body.get("organization") or "").strip()
    url = registration_endpoint
    if org:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}{urllib.parse.urlencode({'organization': org})}"
    payload = {
        "client_name": str(body.get("client_name") or "Intellect WebUI"),
        "redirect_uris": clean_redirects,
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "client_secret_basic",
        "application_type": "web",
        "scope": str(body.get("scope") or "openid profile email"),
    }
    class _DcrRedirect(Exception):
        pass

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
            raise _DcrRedirect(newurl)

    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "Intellect-WebUI-OIDC",
            },
            method="POST",
        )
        if verify_tls:
            context = ssl.create_default_context(cafile=ca_bundle or None)
        else:
            # Explicit admin opt-in for local self-signed IdPs.
            context = ssl._create_unverified_context()  # noqa: SLF001  # nosec B323
        opener = urllib.request.build_opener(
            _NoRedirect(), urllib.request.HTTPSHandler(context=context)
        )
        with opener.open(req, timeout=10) as resp:
            raw = resp.read()
            status = getattr(resp, "status", 201)
        if status not in (200, 201):
            bad(handler, f"dcr_http_{status}", status=400)
            return
        dcr = json.loads(raw.decode("utf-8"))
    except _DcrRedirect:
        bad(handler, "dcr_redirect_not_allowed", status=400)
        return
    except urllib.error.HTTPError as exc:
        detail = q = ""
        try:
            detail = exc.read().decode("utf-8", "replace")
            q = json.loads(detail).get("error", "")
        except Exception:
            pass
        bad(handler, q or f"dcr_http_{exc.code}", status=400)
        return
    except Exception as exc:
        logger.exception("DCR request failed")
        bad(handler, str(exc), status=502)
        return
    if not isinstance(dcr, dict) or not dcr.get("client_id") or not dcr.get("client_secret"):
        bad(handler, "dcr_invalid_response", status=502)
        return

    provider_id = requested_id
    if not provider_id:
        suffix = "".join(ch for ch in str(dcr["client_id"]) if ch.isalnum())[:12].lower()
        provider_id = f"dcr-{suffix}" if suffix else "dcr-client"
    if not _valid_oidc_id(provider_id):
        bad(handler, "invalid_id", status=400)
        return

    store = _store()
    try:
        if store._conn.execute(
            "SELECT id FROM oauth_providers WHERE id = ?", (provider_id,)
        ).fetchone():
            bad(handler, f"Provider {provider_id} already exists", status=409)
            return
        now = time.time()
        tenant = {
            "issuer": discovery.get("issuer", ""),
            "allow_private_network": allow_private,
            "verify_tls": verify_tls,
            "ca_bundle": ca_bundle,
            "client_source": "dcr",
        }
        meta = {
            "oidc": {
                "jwks_uri": discovery.get("jwks_uri", ""),
                "verified_at": now,
                "issuer_checked": True,
            },
            "dcr": {
                "registration_client_uri": str(dcr.get("registration_client_uri") or ""),
                "registration_access_token_encrypted": _persist_client_secret(
                    str(dcr.get("registration_access_token") or "")
                ),
            },
        }
        store._conn.execute(
            """INSERT INTO oauth_providers
               (id, name, usage, auth_flow, enabled, client_id,
                client_secret_encrypted, authorize_url, token_url, userinfo_url,
                scopes, oidc_discovery_url, pkce, claim_sub, claim_email, claim_name,
                tenant_config, extra_metadata, is_builtin, created_at, updated_at)
               VALUES (?, ?, 'login', 'oidc_discovery', 0, ?, ?, ?, ?, ?, ?, ?, 1,
                       'sub', 'email', 'name', ?, ?, 0, ?, ?)""",
            (
                provider_id,
                str(body.get("name") or payload["client_name"]).strip(),
                str(dcr["client_id"]),
                _persist_client_secret(str(dcr["client_secret"])),
                discovery.get("authorization_endpoint", ""),
                discovery.get("token_endpoint", ""),
                discovery.get("userinfo_endpoint", ""),
                json.dumps(["openid", "profile", "email"]),
                discovery.get("discovery_url", ""),
                json.dumps(tenant),
                json.dumps(meta),
                now,
                now,
            ),
        )
        store._conn.commit()
        json_response(
            handler,
            {
                "ok": True,
                "provider_id": provider_id,
                "client_id": str(dcr["client_id"]),
                "has_client_secret": True,
                "registration_client_uri": str(
                    dcr.get("registration_client_uri") or ""
                ),
                "warnings": ["dcr_scopes_unrestricted"],
            },
        )
    except Exception:
        logger.exception("Failed to persist DCR provider; rolling back remote client")
        _dcr_delete_remote(
            str(dcr.get("registration_client_uri") or ""),
            str(dcr.get("registration_access_token") or ""),
            verify_tls=verify_tls,
            ca_bundle=ca_bundle,
        )
        bad(handler, "dcr_store_failed", status=500)
    finally:
        store.close()


def _dcr_delete_remote(
    registration_client_uri: str,
    registration_access_token: str,
    *,
    verify_tls: bool = True,
    ca_bundle: str = "",
) -> None:
    """Best-effort RFC 7592 delete after a local persistence failure."""
    import ssl
    import urllib.parse
    import urllib.request

    if not registration_client_uri or not registration_access_token:
        return
    parsed = urllib.parse.urlsplit(registration_client_uri)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return
    try:
        req = urllib.request.Request(
            registration_client_uri,
            method="DELETE",
            headers={
                "Authorization": f"Bearer {registration_access_token}",
                "Accept": "application/json",
            },
        )
        # verify_tls=False is an explicit admin opt-in for local self-signed IdPs.
        context = (
            ssl.create_default_context(cafile=ca_bundle or None)
            if verify_tls
            else ssl._create_unverified_context()  # noqa: SLF001  # nosec B323
        )
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=context)
        )
        with opener.open(req, timeout=5):
            pass
    except Exception:
        logger.warning("DCR remote rollback failed", exc_info=True)


# ── Route handlers for api/routes.py ──────────────────────────────────────────

def handle_get(handler, parsed) -> bool:
    """Handle GET /api/oauth/providers"""
    if parsed.path == "/api/oauth/providers":
        _list_oauth_providers(handler)
        return True
    return False


def handle_post(handler, parsed, body) -> bool:
    """Handle POST /api/oauth/providers and OIDC helper endpoints."""
    path = parsed.path
    if path == "/api/oauth/providers":
        _add_oauth_provider(handler, parsed, body)
        return True
    if path == "/api/oauth/providers/discovery-preview":
        _discovery_preview(handler, parsed, body)
        return True
    if path == "/api/oauth/providers/dcr-register":
        _dcr_register(handler, parsed, body)
        return True
    prefix = "/api/oauth/providers/"
    if path.startswith(prefix) and path.endswith("/resolve"):
        provider_id = path[len(prefix):-len("/resolve")].strip("/")
        if provider_id:
            _resolve_provider(handler, parsed, provider_id)
            return True
    return False


def handle_put(handler, parsed, body) -> bool:
    """Handle PUT /api/oauth/providers/{id} and /api/oauth/providers/{id}/logo"""
    path = parsed.path
    if path.startswith("/api/oauth/providers/"):
        rest = path[len("/api/oauth/providers/"):].strip("/")
        if rest.endswith("/logo"):
            provider_id = rest[:-len("/logo")].strip("/")
            if provider_id:
                _upload_logo(handler, parsed, provider_id, body)
                return True
        elif rest:
            _update_oauth_provider(handler, parsed, rest, body)
            return True
    return False


def handle_delete(handler, parsed) -> bool:
    """Handle DELETE /api/oauth/providers/{id}"""
    path = parsed.path
    if path.startswith("/api/oauth/providers/"):
        provider_id = path[len("/api/oauth/providers/"):].strip("/")
        if provider_id:
            _delete_oauth_provider(handler, parsed, provider_id)
            return True
    return False
