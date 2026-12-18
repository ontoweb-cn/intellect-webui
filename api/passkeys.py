"""Passkey/WebAuthn helpers for Intellect WebUI.

Default-off: passkeys are only advertised after an authenticated user registers
one from Settings. Password auth remains the bootstrap/recovery mechanism.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

from api.config import STATE_DIR

try:  # optional at import-time; endpoints return a clear error if unavailable
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
except Exception:  # pragma: no cover - exercised by source tests instead
    InvalidSignature = Exception  # type: ignore[assignment]
    hashes = serialization = ec = None  # type: ignore[assignment]

_CREDENTIALS_FILE = STATE_DIR / "passkeys.json"
_CHALLENGES_FILE = STATE_DIR / ".passkey_challenges.json"
_CHALLENGE_TTL = 300
_RP_NAME = "Intellect WebUI"
_MAX_WEBAUTHN_B64_LEN = 128 * 1024
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)
_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.-]+(?::\d{1,5})?$")


class PasskeyError(ValueError):
    """Raised for user-correctable WebAuthn failures.

    ``status`` is the HTTP status the passkey endpoints should return
    (400 for malformed registration/option input, 401 for failed login
    assertions) — never 500 for client-supplied malformed data (SEC-3).
    """

    def __init__(self, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.status = int(status)


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(value: str | bytes) -> bytes:
    if isinstance(value, bytes):
        value = value.decode("ascii")
    value = str(value).strip()
    value += "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value.encode("ascii"))


def _json_load(path: Path, default: Any) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default
    return default


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load_credentials() -> list[dict[str, Any]]:
    data = _json_load(_CREDENTIALS_FILE, [])
    if not isinstance(data, list):
        return []
    return [c for c in data if isinstance(c, dict) and isinstance(c.get("id"), str)]


def _save_credentials(creds: list[dict[str, Any]]) -> None:
    _atomic_write_json(_CREDENTIALS_FILE, creds)


def registered_credentials(member_id: str | None = None, *, scoped: bool = False) -> list[dict[str, Any]]:
    """Return public credential metadata only; never expose public keys.

    ``member_id``/``scoped`` filter credentials for the member-mode UI:
    ``scoped=True, member_id="m1"`` returns only that member's credentials,
    ``scoped=True, member_id=None`` returns legacy unbound credentials.
    """
    out = []
    for c in _load_credentials():
        owner = c.get("member_id") or None
        if scoped and owner != (member_id or None):
            continue
        item = {
            "id": c.get("id"),
            "label": c.get("label") or "Passkey",
            "created_at": c.get("created_at"),
            "last_used_at": c.get("last_used_at"),
            "sign_count": c.get("sign_count", 0),
        }
        if owner:
            item["member_id"] = owner
        out.append(item)
    return out


def passkeys_available() -> bool:
    return bool(_load_credentials())


def _load_challenges() -> dict[str, dict[str, Any]]:
    raw = _json_load(_CHALLENGES_FILE, {})
    if not isinstance(raw, dict):
        return {}
    now = time.time()
    clean = {
        k: v for k, v in raw.items()
        if isinstance(k, str) and isinstance(v, dict) and now - float(v.get("ts", 0)) < _CHALLENGE_TTL
    }
    if clean != raw:
        _atomic_write_json(_CHALLENGES_FILE, clean)
    return clean


def _store_challenge(challenge: str, kind: str, rp_id: str, origin: str) -> None:
    data = _load_challenges()
    data[challenge] = {"kind": kind, "rp_id": rp_id, "origin": origin, "ts": time.time()}
    _atomic_write_json(_CHALLENGES_FILE, data)


def _consume_challenge(challenge: str, kind: str) -> dict[str, Any]:
    data = _load_challenges()
    entry = data.pop(challenge, None)
    _atomic_write_json(_CHALLENGES_FILE, data)
    if not entry or entry.get("kind") != kind:
        raise PasskeyError("Passkey challenge expired. Try again.")
    return entry


def _host_without_port(host: str) -> str:
    host = (host or "localhost").strip().split(",", 1)[0]
    if host.startswith("[") and "]" in host:
        return host[1:host.index("]")]
    return host.rsplit(":", 1)[0] if ":" in host else host


def _peer_is_trusted_proxy(handler) -> bool:
    """True only when the direct peer is an explicit/configured proxy (SEC-3)."""
    try:
        from api.auth import _is_trusted_proxy_peer
    except Exception:
        return False
    try:
        peer = str((handler.client_address or ("", 0))[0])
    except Exception:
        return False
    if not peer:
        return False
    try:
        return bool(_is_trusted_proxy_peer(peer))
    except Exception:
        return False


def _direct_tls(handler) -> bool:
    try:
        request = getattr(handler, "request", None)
        if request is None:
            return False
        try:
            import ssl

            if isinstance(request, ssl.SSLSocket):
                return True
        except Exception:
            pass
        cert = getattr(request, "getpeercert", None)
        if not callable(cert):
            return False
        # A TLS socket exposes getpeercert() even when no client certificate
        # was requested; in that case it returns None but the connection is
        # still direct TLS.  Plain sockets have no getpeercert attribute.
        try:
            cert()
        except Exception:
            return False
        return True
    except Exception:
        return False


def _request_proto(handler) -> str:
    """Resolve request scheme without trusting forged forwarding headers."""
    env = os.getenv("INTELLECT_WEBUI_SECURE", "").strip().lower()
    if env in ("1", "true", "yes"):
        return "https"
    if env in ("0", "false", "no"):
        return "http"
    if _direct_tls(handler):
        return "https"
    if _peer_is_trusted_proxy(handler):
        headers = getattr(handler, "headers", None)
        raw = (headers.get("X-Forwarded-Proto", "") if headers is not None else "") or ""
        proto = raw.split(",", 1)[0].strip().lower()
        if proto in {"http", "https"}:
            return proto
    return "http"


def _parse_host_header(raw: Any) -> tuple[str, int | None]:
    """Parse Host header into a validated (hostname, port) pair."""
    value = str(raw or "").strip().split(",", 1)[0].strip()
    if not value:
        return "localhost", None
    if any(ch in value for ch in (" ", "\t", "\r", "\n", "/", "\\", "@", "?", "#")):
        return "localhost", None
    try:
        parsed = urlsplit("//" + value)
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return "localhost", None
    if not hostname:
        return "localhost", None
    if hostname != "localhost" and ":" not in hostname and not _HOSTNAME_RE.fullmatch(hostname):
        return "localhost", None
    if port is not None and not (1 <= int(port) <= 65535):
        return "localhost", None
    return hostname, port


def _configured_rp_id() -> str | None:
    raw = os.getenv("INTELLECT_WEBUI_PASSKEY_RP_ID", "").strip().lower()
    if not raw:
        return None
    if raw == "localhost" or (":" in raw) or _HOSTNAME_RE.fullmatch(raw):
        return raw
    logger.warning("Ignoring invalid INTELLECT_WEBUI_PASSKEY_RP_ID value")
    return None


def _allowed_origins() -> list[str] | None:
    """Return configured origin allowlist (None = not configured)."""
    raw = os.getenv("INTELLECT_WEBUI_PASSKEY_ORIGINS", "").strip()
    if not raw:
        return None
    tokens = [t for t in re.split(r"[\s,]+", raw) if t]
    valid = []
    for token in tokens:
        if _ORIGIN_RE.fullmatch(token):
            valid.append(token.rstrip("/").lower())
        else:
            logger.warning("Ignoring invalid INTELLECT_WEBUI_PASSKEY_ORIGINS entry")
    # An explicitly configured allowlist with no valid entries denies all
    # origins (fail-closed) rather than silently disabling the restriction.
    return valid


def rp_context(handler) -> tuple[str, str]:
    """Resolve (rp_id, origin) for WebAuthn options/verification.

    SEC-3 hardening:
    * Host header is sanitized/validated before deriving rp_id/origin;
    * X-Forwarded-Proto/Host are honored only when the direct peer is a
      trusted proxy (INTELLECT_WEBUI_TRUSTED_PROXIES or loopback/private
      defaults); direct TLS or INTELLECT_WEBUI_SECURE take precedence;
    * optional explicit allowlists:
      - INTELLECT_WEBUI_PASSKEY_RP_ID pins the RP ID (must be the request
        host or a registrable suffix of it);
      - INTELLECT_WEBUI_PASSKEY_ORIGINS (comma/space separated) restricts
        accepted origins; a configured list with no valid entries denies all.
    """
    headers = getattr(handler, "headers", None)
    host_raw = headers.get("Host", "localhost") if headers is not None else "localhost"
    if _peer_is_trusted_proxy(handler) and headers is not None:
        fwd_host = (headers.get("X-Forwarded-Host") or "").strip()
        if fwd_host:
            host_raw = fwd_host.split(",", 1)[0].strip()
    hostname, port = _parse_host_header(host_raw)
    proto = _request_proto(handler)
    host_fmt = f"[{hostname}]" if ":" in hostname else hostname
    origin = f"{proto}://{host_fmt}" + (f":{port}" if port else "")
    rp_id = _configured_rp_id() or hostname
    if rp_id != hostname and not hostname.endswith("." + rp_id):
        raise PasskeyError("Passkey RP ID does not match the request host", status=400)
    allowed = _allowed_origins()
    if allowed is not None and origin.lower() not in allowed:
        raise PasskeyError("Passkey origin is not allowed", status=403)
    return rp_id, origin


def _webauthn_user(rp_id: str, member_id: str | None) -> dict[str, str]:
    if member_id:
        digest = hashlib.sha256(f"{rp_id}:member:{member_id}".encode()).digest()[:16]
        return {"id": _b64u(digest), "name": str(member_id), "displayName": str(member_id)}
    return {
        "id": _b64u(hashlib.sha256(rp_id.encode()).digest()[:16]),
        "name": "Intellect WebUI",
        "displayName": "Intellect WebUI",
    }


def registration_options(handler, member_id: str | None = None) -> dict[str, Any]:
    rp_id, _origin = rp_context(handler)
    challenge = _b64u(secrets.token_bytes(32))
    _store_challenge(challenge, "register", rp_id, _origin)
    return {
        "challenge": challenge,
        "rp": {"name": _RP_NAME, "id": rp_id},
        "user": _webauthn_user(rp_id, member_id),
        "pubKeyCredParams": [{"type": "public-key", "alg": -7}],
        "authenticatorSelection": {"residentKey": "preferred", "userVerification": "preferred"},
        "timeout": 60000,
        "attestation": "none",
        "excludeCredentials": [{"type": "public-key", "id": c["id"]} for c in registered_credentials()],
    }


def authentication_options(handler) -> dict[str, Any]:
    creds = registered_credentials()
    if not creds:
        raise PasskeyError("No passkeys are registered.")
    rp_id, origin = rp_context(handler)
    challenge = _b64u(secrets.token_bytes(32))
    _store_challenge(challenge, "login", rp_id, origin)
    return {
        "challenge": challenge,
        "rpId": rp_id,
        "allowCredentials": [{"type": "public-key", "id": c["id"]} for c in creds],
        "timeout": 60000,
        "userVerification": "preferred",
    }


@dataclass
class _Cbor:
    data: bytes
    pos: int = 0

    def read(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise PasskeyError("Malformed CBOR data")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def item(self) -> Any:
        initial = self.read(1)[0]
        major, addl = initial >> 5, initial & 0x1F
        val = self._val(addl)
        if major == 0:
            return val
        if major == 1:
            return -1 - val
        if major == 2:
            return self.read(val)
        if major == 3:
            return self.read(val).decode("utf-8")
        if major == 4:
            return [self.item() for _ in range(val)]
        if major == 5:
            return {self.item(): self.item() for _ in range(val)}
        if major == 7:
            if val == 20:
                return False
            if val == 21:
                return True
            if val == 22:
                return None
        raise PasskeyError("Unsupported CBOR data")

    def _val(self, addl: int) -> int:
        if addl < 24:
            return addl
        if addl == 24:
            return self.read(1)[0]
        if addl == 25:
            return int.from_bytes(self.read(2), "big")
        if addl == 26:
            return int.from_bytes(self.read(4), "big")
        if addl == 27:
            return int.from_bytes(self.read(8), "big")
        raise PasskeyError("Indefinite CBOR values are not supported")


def _cbor_loads(data: bytes) -> Any:
    parser = _Cbor(data)
    value = parser.item()
    if parser.pos != len(data):
        raise PasskeyError("Trailing CBOR data")
    return value


def _b64u_decode_checked(value: Any, field: str) -> bytes:
    if not isinstance(value, str) or not value or len(value) > _MAX_WEBAUTHN_B64_LEN:
        raise PasskeyError(f"Missing or invalid {field}")
    try:
        return _b64u_decode(value)
    except (binascii.Error, ValueError, UnicodeError) as exc:
        raise PasskeyError(f"Malformed {field}") from exc


def _client_data(encoded: str, expected_type: str, challenge_kind: str) -> tuple[dict[str, Any], dict[str, Any], bytes]:
    raw = _b64u_decode_checked(encoded, "clientDataJSON")
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise PasskeyError("Malformed client data") from exc
    if not isinstance(data, dict):
        raise PasskeyError("Malformed client data")
    if data.get("type") != expected_type:
        raise PasskeyError("Unexpected passkey response type")
    challenge = data.get("challenge")
    if not isinstance(challenge, str):
        raise PasskeyError("Missing passkey challenge")
    entry = _consume_challenge(challenge, challenge_kind)
    if data.get("origin") != entry.get("origin"):
        raise PasskeyError("Passkey origin mismatch")
    return data, entry, raw


def _parse_auth_data(auth_data: bytes, rp_id: str) -> dict[str, Any]:
    if len(auth_data) < 37:
        raise PasskeyError("Malformed authenticator data")
    rp_hash = auth_data[:32]
    expected = hashlib.sha256(rp_id.encode("idna")).digest()
    if not hmac.compare_digest(rp_hash, expected):
        raise PasskeyError("Passkey RP ID mismatch")
    flags = auth_data[32]
    if not (flags & 0x01):
        raise PasskeyError("Passkey user presence was not verified")
    sign_count = int.from_bytes(auth_data[33:37], "big")
    return {"flags": flags, "sign_count": sign_count, "rest": auth_data[37:]}


def _public_key_from_cose(cose: dict[Any, Any]):
    if ec is None or serialization is None:
        raise PasskeyError("Passkey support requires the cryptography package")
    if not isinstance(cose, dict):
        raise PasskeyError("Malformed credential public key")
    alg = cose.get(3)
    kty = cose.get(1)
    crv = cose.get(-1)
    x = cose.get(-2)
    y = cose.get(-3)
    if alg != -7 or kty != 2 or crv != 1 or not isinstance(x, bytes) or not isinstance(y, bytes):
        raise PasskeyError("Only ES256 passkeys are supported")
    try:
        numbers = ec.EllipticCurvePublicNumbers(int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1())
        return numbers.public_key()
    except Exception as exc:
        raise PasskeyError("Malformed credential public key") from exc


def _require_payload_dict(payload: Any, message: str = "Malformed passkey payload") -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise PasskeyError(message)
    return payload


def _require_response_dict(payload: dict[str, Any]) -> dict[str, Any]:
    response = payload.get("response")
    if not isinstance(response, dict):
        raise PasskeyError("Malformed passkey response")
    return response


def finish_registration(payload: dict[str, Any], handler, member_id: str | None = None) -> dict[str, Any]:
    payload = _require_payload_dict(payload)
    response = _require_response_dict(payload)
    _client, entry, _client_raw = _client_data(response.get("clientDataJSON", ""), "webauthn.create", "register")
    att_raw = _b64u_decode_checked(response.get("attestationObject", ""), "attestationObject")
    try:
        att_obj = _cbor_loads(att_raw)
    except PasskeyError:
        raise
    except Exception as exc:
        raise PasskeyError("Malformed attestation object") from exc
    if not isinstance(att_obj, dict) or not isinstance(att_obj.get("authData"), bytes):
        raise PasskeyError("Malformed attestation object")
    parsed = _parse_auth_data(att_obj["authData"], entry["rp_id"])
    if not (parsed["flags"] & 0x40):
        raise PasskeyError("Passkey credential data missing")
    rest = parsed["rest"]
    if len(rest) < 18:
        raise PasskeyError("Malformed credential data")
    cred_len = int.from_bytes(rest[16:18], "big")
    credential_id = rest[18:18 + cred_len]
    cose_bytes = rest[18 + cred_len:]
    try:
        cose_key = _cbor_loads(cose_bytes)
    except PasskeyError:
        raise
    except Exception as exc:
        raise PasskeyError("Malformed credential public key") from exc
    public_key = _public_key_from_cose(cose_key)
    pem = public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode("ascii")
    cred_id = _b64u(credential_id)
    label = str(payload.get("label") or "Passkey").strip()[:80] or "Passkey"
    creds = [c for c in _load_credentials() if c.get("id") != cred_id]
    record: dict[str, Any] = {
        "id": cred_id,
        "label": label,
        "public_key_pem": pem,
        "sign_count": parsed["sign_count"],
        "created_at": time.time(),
        "last_used_at": None,
    }
    if member_id:
        record["member_id"] = member_id
    creds.append(record)
    _save_credentials(creds)
    credential_meta: dict[str, Any] = {"id": cred_id, "label": label}
    if member_id:
        credential_meta["member_id"] = member_id
    return {"ok": True, "credential": credential_meta}


def finish_login(payload: dict[str, Any], handler) -> dict[str, Any]:
    if serialization is None or hashes is None:
        raise PasskeyError("Passkey support requires the cryptography package")
    if not isinstance(payload, dict):
        raise PasskeyError("Malformed passkey payload", status=401)
    response = payload.get("response")
    if not isinstance(response, dict):
        raise PasskeyError("Malformed passkey response", status=401)
    cred_id = payload.get("id") or payload.get("rawId")
    if not isinstance(cred_id, str) or not cred_id or len(cred_id) > 512:
        raise PasskeyError("Missing passkey credential id", status=401)
    creds = _load_credentials()
    idx = next((i for i, c in enumerate(creds) if c.get("id") == cred_id), -1)
    if idx < 0:
        raise PasskeyError("Unknown passkey", status=401)
    try:
        _client, entry, client_raw = _client_data(response.get("clientDataJSON", ""), "webauthn.get", "login")
        auth_data = _b64u_decode_checked(response.get("authenticatorData", ""), "authenticatorData")
        parsed = _parse_auth_data(auth_data, entry["rp_id"])
        signature = _b64u_decode_checked(response.get("signature", ""), "signature")
    except PasskeyError as exc:
        raise PasskeyError(str(exc), status=401) from exc
    try:
        public_key = serialization.load_pem_public_key(str(creds[idx].get("public_key_pem", "")).encode("ascii"))
    except Exception as exc:
        raise PasskeyError("Stored passkey credential is invalid", status=401) from exc
    signed = auth_data + hashlib.sha256(client_raw).digest()
    try:
        public_key.verify(signature, signed, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature as exc:
        raise PasskeyError("Passkey signature verification failed", status=401) from exc
    except Exception as exc:
        raise PasskeyError("Passkey signature verification failed", status=401) from exc
    old_count = int(creds[idx].get("sign_count") or 0)
    if parsed["sign_count"] and old_count and parsed["sign_count"] <= old_count:
        raise PasskeyError("Passkey sign counter did not advance")
    creds[idx]["sign_count"] = parsed["sign_count"] or old_count
    creds[idx]["last_used_at"] = time.time()
    _save_credentials(creds)
    result: dict[str, Any] = {"ok": True, "credential_id": cred_id}
    if creds[idx].get("member_id"):
        result["member_id"] = creds[idx]["member_id"]
    return result


def delete_credential(credential_id: str) -> dict[str, Any]:
    creds = _load_credentials()
    kept = [c for c in creds if c.get("id") != credential_id]
    if len(kept) == len(creds):
        raise PasskeyError("Passkey not found")
    _save_credentials(kept)
    return {"ok": True, "credentials": registered_credentials()}


def clear_credentials() -> None:
    """Remove all registered passkeys when the user disables all auth."""
    if _CREDENTIALS_FILE.exists():
        _save_credentials([])
