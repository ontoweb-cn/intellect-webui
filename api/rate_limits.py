"""QUOTA-1: capture provider rate-limit response headers per profile/credential.

WebUI records sanitized rate-limit snapshots observed from provider responses
(OpenAI-compatible ``x-ratelimit-*``, Anthropic ``anthropic-ratelimit-*`` and
``retry-after``). Values are boundary-validated; malformed headers are ignored
and recording never raises (fail-safe). Cache keys include the active profile
and a hash of the credential so different keys/accounts never share limits.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

logger = logging.getLogger(__name__)

_MAX_SNAPSHOT_TTL_SECONDS = 3600.0
_MAX_NUMBER = 10**12
_MAX_RESET_WINDOW_SECONDS = 7 * 24 * 3600
_MAX_ABS_EPOCH_SKEW = 366 * 24 * 3600

_LOCK = threading.Lock()
_SNAPSHOTS: dict[tuple[str, str, str], dict[str, Any]] = {}

_DURATION_RE = re.compile(
    r"^(?:(?P<h>\d+(?:\.\d+)?)h)?(?:(?P<m>\d+(?:\.\d+)?)m)?(?:(?P<s>\d+(?:\.\d+)?)s)?$",
    re.IGNORECASE,
)


def _credential_fingerprint(credential: str | None) -> str:
    raw = str(credential or "").strip()
    if not raw:
        return "default"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _active_profile_name() -> str:
    try:
        from api.profiles import get_active_profile_name

        return str(get_active_profile_name() or "default")
    except Exception:
        return "default"


def _header_map(headers: Any) -> dict[str, str]:
    result: dict[str, str] = {}
    if headers is None:
        return result
    try:
        items = headers.items()
    except Exception:
        return result
    for key, value in items:
        if key is None or value is None:
            continue
        k = str(key).strip().lower()
        v = str(value).strip()
        if k and len(k) <= 128 and len(v) <= 256:
            result[k] = v
    return result


def _parse_nonneg_number(raw: str | None) -> int | float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or len(text) > 64:
        return None
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    if value != value or value < 0 or value > _MAX_NUMBER:
        return None
    return int(value) if value.is_integer() else value


def _parse_reset_seconds(raw: str | None, now_ts: float) -> float | None:
    """Parse reset header into seconds from now with strict bounds."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or len(text) > 64:
        return None
    # Numeric: either a delta in seconds or an absolute epoch timestamp.
    try:
        numeric = float(text)
    except (TypeError, ValueError):
        numeric = None
    if numeric is not None:
        if numeric != numeric or numeric < 0:
            return None
        if numeric > 1_000_000_000:  # absolute epoch seconds
            delta = numeric - now_ts
            if -86400 <= delta <= _MAX_ABS_EPOCH_SKEW:
                return max(0.0, delta)
            return None
        if numeric <= _MAX_RESET_WINDOW_SECONDS:
            return numeric
        return None
    # ISO-8601 timestamp (Anthropic reset headers).
    try:
        normalized = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = dt.timestamp() - now_ts
        if -86400 <= delta <= _MAX_ABS_EPOCH_SKEW:
            return max(0.0, delta)
        return None
    except (ValueError, TypeError, OverflowError):
        pass
    # Go-style duration like "1h2m3.5s" / "6m0s".
    if re.fullmatch(r"(?:\d+(?:\.\d+)?[hms])+", text, flags=re.IGNORECASE):
        match = _DURATION_RE.fullmatch(text)
        if match:
            seconds = (
                float(match.group("h") or 0) * 3600
                + float(match.group("m") or 0) * 60
                + float(match.group("s") or 0)
            )
            if 0 <= seconds <= _MAX_RESET_WINDOW_SECONDS:
                return seconds
    return None


def _parse_retry_after(raw: str | None, now_ts: float) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or len(text) > 128:
        return None
    try:
        seconds = float(text)
        if seconds != seconds or seconds < 0 or seconds > _MAX_RESET_WINDOW_SECONDS:
            return None
        return seconds
    except (TypeError, ValueError):
        pass
    try:
        dt = parsedate_to_datetime(text)
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = dt.timestamp() - now_ts
        if -86400 <= delta <= _MAX_ABS_EPOCH_SKEW:
            return max(0.0, delta)
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _extract_rate_limits(headers: dict[str, str], now_ts: float) -> dict[str, Any]:
    windows: list[dict[str, Any]] = []
    families = (
        ("requests", ("x-ratelimit-limit-requests", "x-ratelimit-remaining-requests", "x-ratelimit-reset-requests"),
         ("anthropic-ratelimit-requests-limit", "anthropic-ratelimit-requests-remaining", "anthropic-ratelimit-requests-reset")),
        ("tokens", ("x-ratelimit-limit-tokens", "x-ratelimit-remaining-tokens", "x-ratelimit-reset-tokens"),
         ("anthropic-ratelimit-tokens-limit", "anthropic-ratelimit-tokens-remaining", "anthropic-ratelimit-tokens-reset")),
        ("input_tokens", None, ("anthropic-ratelimit-input-tokens-limit", "anthropic-ratelimit-input-tokens-remaining", "anthropic-ratelimit-input-tokens-reset")),
        ("output_tokens", None, ("anthropic-ratelimit-output-tokens-limit", "anthropic-ratelimit-output-tokens-remaining", "anthropic-ratelimit-output-tokens-reset")),
    )
    for name, openai_keys, anthropic_keys in families:
        chosen = None
        for keys in (openai_keys, anthropic_keys):
            if not keys:
                continue
            if any(k in headers for k in keys):
                chosen = keys
                break
        if not chosen:
            continue
        limit_key, remaining_key, reset_key = chosen
        limit = _parse_nonneg_number(headers.get(limit_key))
        remaining = _parse_nonneg_number(headers.get(remaining_key))
        reset_seconds = _parse_reset_seconds(headers.get(reset_key), now_ts)
        if limit is None and remaining is None and reset_seconds is None:
            continue
        entry: dict[str, Any] = {"name": name}
        if limit is not None:
            entry["limit"] = limit
        if remaining is not None:
            entry["remaining"] = remaining
            if limit:
                entry["remaining_percent"] = max(0.0, min(100.0, round((remaining / limit) * 100, 1)))
        if reset_seconds is not None:
            entry["reset_after_seconds"] = round(reset_seconds, 1)
            entry["reset_at"] = datetime.fromtimestamp(now_ts + reset_seconds, tz=timezone.utc).isoformat()
        windows.append(entry)
    retry_after = _parse_retry_after(headers.get("retry-after"), now_ts)
    return {"rate_limits": windows, "retry_after_seconds": retry_after}


def record_provider_rate_limit_headers(
    provider_id: str,
    headers: Any,
    *,
    profile: str | None = None,
    credential: str | None = None,
    observed_at: float | None = None,
) -> dict[str, Any] | None:
    """Record a sanitized rate-limit snapshot (never raises, fail-safe)."""
    try:
        provider = str(provider_id or "").strip().lower()
        if not provider:
            return None
        header_map = _header_map(headers)
        if not header_map:
            return None
        now_ts = float(observed_at if observed_at is not None else time.time())
        extracted = _extract_rate_limits(header_map, now_ts)
        if not extracted["rate_limits"] and extracted["retry_after_seconds"] is None:
            return None
        profile_key = str(profile or _active_profile_name() or "default")
        cred_key = _credential_fingerprint(credential)
        snapshot = {
            "provider": provider,
            "profile": profile_key,
            "rate_limits": extracted["rate_limits"],
            "retry_after_seconds": extracted["retry_after_seconds"],
            "fetched_at": datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat(),
            "fetched_at_ts": now_ts,
            "source": "response_headers",
        }
        with _LOCK:
            # Opportunistic cleanup of stale entries to bound memory.
            stale = [
                key
                for key, value in _SNAPSHOTS.items()
                if now_ts - float(value.get("fetched_at_ts") or 0) > _MAX_SNAPSHOT_TTL_SECONDS * 4
            ]
            for key in stale:
                _SNAPSHOTS.pop(key, None)
            _SNAPSHOTS[(profile_key, provider, cred_key)] = snapshot
        return dict(snapshot)
    except Exception:
        logger.debug("Failed to record provider rate-limit headers", exc_info=True)
        return None


def get_rate_limit_snapshot(
    provider_id: str,
    *,
    profile: str | None = None,
    credential: str | None = None,
    max_age_seconds: float = _MAX_SNAPSHOT_TTL_SECONDS,
    now: float | None = None,
) -> dict[str, Any] | None:
    try:
        provider = str(provider_id or "").strip().lower()
        profile_key = str(profile or _active_profile_name() or "default")
        cred_key = _credential_fingerprint(credential)
        now_ts = float(now if now is not None else time.time())
        with _LOCK:
            snapshot = _SNAPSHOTS.get((profile_key, provider, cred_key))
            if snapshot is None:
                return None
            age = now_ts - float(snapshot.get("fetched_at_ts") or 0)
            if age < 0 or age > max_age_seconds:
                return None
            return dict(snapshot)
    except Exception:
        logger.debug("Failed to read rate-limit snapshot", exc_info=True)
        return None


def clear_rate_limit_snapshots() -> None:
    with _LOCK:
        _SNAPSHOTS.clear()
