"""Gateway members BFF client — W-5 batch 1 (membership auth chain over HTTP).

Standard-library only (urllib): deliberately no team-package imports so the
WebUI auth chain works without `agent.*` installed (W-5 / M9-L3 residual).
The gateway (`/api/members/*`, `platform/members_api/`) is the single writer
of member tokens; this client only consumes it.

Env switches:
  INTELLECT_REMOTE_AGENT_URL          — gateway base URL (from api.config)
  INTELLECT_WEBUI_MEMBERS_ENABLED     — "0"/"false" disables multi-user mode (default on)
  INTELLECT_WEBUI_MEMBER_SESSION_TTL_HOURS — session cookie TTL (default 168)
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request

_DEFAULT_TIMEOUT = 3.0  # identity hot path — fail fast, cache absorbs blips
_PROBE_TIMEOUT = 12.0  # busy-window stalls (dev pbkdf2 ~3s/register ×N 并发) 实测可达 8s+，12s 覆盖
_LOGIN_TIMEOUT = 15.0  # gateway login cold-acquires PG connections (~8s observed)
_PROBE_NEGATIVE_TTL = 5.0  # a failed probe re-checks quickly (cold pool warms in ~8s)
_PROBE_TTL = 60.0
_ME_TTL = 60.0

# The gateway is an internal service: never route it through env/system HTTP
# proxies (macOS urllib picks up system proxies and would black-hole
# 127.0.0.1 traffic on machines with a global proxy configured).
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class GatewayMembersError(Exception):
    """Gateway responded with a non-2xx status."""

    def __init__(self, status: int, error: str, message: str):
        super().__init__(f"[{status}] {error}: {message}")
        self.status = status
        self.error = error
        self.message = message


class GatewayMembersUnavailable(GatewayMembersError):
    """Gateway unreachable / not configured."""

    def __init__(self, reason: str):
        super().__init__(503, "gateway_unavailable", reason)


def gateway_base_url() -> str | None:
    from api.config import remote_agent_url

    return remote_agent_url()


def gateway_members_enabled() -> bool:
    """Multi-user switch (W-5 batch 1: env; config.yaml wiring lands batch 2)."""
    return os.environ.get("INTELLECT_WEBUI_MEMBERS_ENABLED", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def session_ttl_hours() -> float:
    try:
        return float(os.environ.get("INTELLECT_WEBUI_MEMBER_SESSION_TTL_HOURS") or 168)
    except ValueError:
        return 168.0


def _request(
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict | None = None,
    timeout: float = _DEFAULT_TIMEOUT,
) -> tuple[int, dict | None]:
    base = gateway_base_url()
    if not base:
        raise GatewayMembersUnavailable("INTELLECT_REMOTE_AGENT_URL not configured")
    url = base.rstrip("/") + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {}
        if isinstance(payload, dict):
            payload = {
                "error": str(payload.get("error") or ""),
                "message": str(payload.get("message") or ""),
            }
        else:
            payload = {"error": "", "message": ""}
        raise GatewayMembersError(
            exc.code, payload["error"], payload["message"]
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GatewayMembersUnavailable(str(exc)) from None


# ── probes & identity (with short TTL caches so per-request resolution
#    does not translate into per-request HTTP) ─────────────────────────
_probe_lock = threading.Lock()
_probe_cache: tuple[float, bool] | None = None

_me_lock = threading.Lock()
_me_cache: dict[str, tuple[float, dict | None]] = {}


def probe_members_surface(max_age: float = _PROBE_TTL) -> bool:
    """True when the gateway members BFF answers (401 counts as alive)."""
    global _probe_cache
    now = time.monotonic()
    with _probe_lock:
        if _probe_cache:
            ts, alive_cached = _probe_cache
            # 负结果短 TTL：网关冷池 ~8s 内就会转热，不能把 False 缓存一分钟
            effective = _PROBE_NEGATIVE_TTL if not alive_cached else max_age
            if now - ts < effective:
                return alive_cached
    def _once() -> bool:
        try:
            _request("GET", "/api/members/me", timeout=_PROBE_TIMEOUT)
            return True  # 200 would mean unauthenticated access — still alive
        except GatewayMembersError as exc:
            # 401/403 = surface alive and enforcing auth; anything else = not usable
            return exc.status in (401, 403)
        except Exception:
            return False

    # 冷池窗口（网关刚重启后首个请求可达 ~8s）：失败重试一次，避免误判不可用
    alive = _once() or _once()
    with _probe_lock:
        _probe_cache = (now, alive)
    return alive


def gateway_chain_usable(max_age: float = _PROBE_TTL) -> bool:
    """Single predicate for "gateway auth chain is usable" (env + reachability).

    A cached NEGATIVE (one slow probe during a busy window — dev pbkdf2 runs
    ~3s per register/login hash) is re-verified with a fresh live probe once
    before declaring the chain dead, otherwise a single 8s stall cascades
    503s to every panel for the negative-TTL window.
    """
    if not gateway_members_enabled():
        return False
    if probe_members_surface(max_age):
        return True
    invalidate_probe_cache()
    return probe_members_surface(0)


def invalidate_probe_cache() -> None:
    global _probe_cache
    with _probe_lock:
        _probe_cache = None


def login_member(login_name: str, password: str) -> dict:
    """POST /api/members/login → {token, member{id,...}, email}."""
    _, payload = _request(
        "POST",
        "/api/members/login",
        body={"login_name": login_name, "password": password},
        timeout=_LOGIN_TIMEOUT,
    )
    if not payload or not payload.get("token"):
        raise GatewayMembersError(502, "bad_gateway_response", "login returned no token")
    return payload


def member_me(token: str, max_age: float = _ME_TTL) -> dict | None:
    """GET /api/members/me → member dict; None on invalid token / unreachable.

    Only definitive rejections (401/403) cache ``None`` — a transient gateway
    error must not stick as "logged out" for the cache TTL.
    """
    key = hashlib.sha256(token.encode()).hexdigest()
    now = time.monotonic()
    with _me_lock:
        cached = _me_cache.get(key)
        if cached and now - cached[0] < max_age:
            return cached[1]
    try:
        _, payload = _request("GET", "/api/members/me", token=token)
    except GatewayMembersError as exc:
        member = None  # invalid token or gateway error — fail closed on identity
        cache_none = exc.status in (401, 403)
    except Exception:
        member = None
        cache_none = False  # transient — do not poison the cache
    else:
        member = payload if isinstance(payload, dict) and payload.get("id") else None
        cache_none = member is None
    if cache_none or member is not None:
        with _me_lock:
            # 崩溃面收敛：仅保留有限条目（令牌数量 = 活跃成员数，量级极小）
            if len(_me_cache) > 512:
                _me_cache.clear()
            _me_cache[key] = (now, member)
    return member


def invalidate_me_cache(token: str | None = None) -> None:
    with _me_lock:
        if token is None:
            _me_cache.clear()
        else:
            _me_cache.pop(hashlib.sha256(token.encode()).hexdigest(), None)


def logout_member(token: str) -> bool:
    """POST /api/members/logout — revoke the token server-side."""
    try:
        _request("POST", "/api/members/logout", token=token)
        invalidate_me_cache(token)
        return True
    except GatewayMembersError:
        return False


# ── W-5 batch 2: member management plane (admin) ──────────────────────
# All methods take the CALLER's member token — authorization is enforced by
# the gateway (admin/owner gates, self-delete guards, last-owner guard).


def register_with_invite(token: str, display_name: str, password: str, invite_code: str) -> dict:
    """POST /api/members/register — 邀请码注册（admin 发起）。"""
    _, payload = _request(
        "POST",
        "/api/members/register",
        token=token,
        body={
            "display_name": display_name,
            "password": password,
            "invite_code": invite_code,
        },
    )
    return payload or {}


def link_authorize(token: str, provider_id: str, return_to: str = "/") -> dict:
    """POST /api/members/me/identities/link/authorize — link-flow authorize URL.

    The IdP callback binds the identity to the CALLING member (never logs in).
    """
    _, payload = _request(
        "POST",
        "/api/members/me/identities/link/authorize",
        token=token,
        body={"provider_id": provider_id, "return_to": return_to},
    )
    return payload or {}


def register_local(display_name: str, password: str) -> dict:
    """POST /api/members/register/local — W-5 轮 2: 本地自注册（审批队列）。

    Public endpoint (anonymous registration) — no Bearer token attached.
    """
    _, payload = _request(
        "POST",
        "/api/members/register/local",
        body={"display_name": display_name, "password": password},
    )
    return payload or {}


def check_display_name(display_name: str) -> dict:
    """GET /api/members/register/check — 注册页可用性探测（公开）。"""
    from urllib.parse import quote

    _, payload = _request(
        "GET",
        f"/api/members/register/check?display_name={quote(display_name)}",
    )
    return payload or {}


def list_members(token: str) -> dict:
    _, payload = _request("GET", "/api/members", token=token)
    return payload or {}


def activate_member(token: str, member_id: str) -> dict:
    _, payload = _request(
        "POST", f"/api/members/{member_id}/activate", token=token
    )
    return payload or {}


def deactivate_member(token: str, member_id: str) -> dict:
    _, payload = _request(
        "POST", f"/api/members/{member_id}/deactivate", token=token
    )
    return payload or {}


def set_member_role(token: str, member_id: str, role: str) -> dict:
    """role: member|admin|owner (gateway maps to set-admin/set-owner semantics)."""
    _, payload = _request(
        "POST",
        f"/api/members/{member_id}/set-role",
        token=token,
        body={"role": role},
    )
    return payload or {}


def delete_member(token: str, member_id: str) -> dict:
    _, payload = _request("DELETE", f"/api/members/{member_id}", token=token)
    return payload or {}


def list_member_tokens(token: str, member_id: str) -> dict:
    _, payload = _request(
        "GET", f"/api/members/{member_id}/tokens", token=token
    )
    return payload or {}


def revoke_member_token(token: str, member_id: str, token_id: str) -> dict:
    _, payload = _request(
        "DELETE", f"/api/members/{member_id}/tokens/{token_id}", token=token
    )
    return payload or {}


# ── W-5 C 方案轮 1: invite CRUD + local-registration approval + tokens ──


def create_member_token(token: str, member_id: str, label: str | None = None) -> dict:
    """POST /api/members/{member_id}/token — {token, token_id} (bearer shown once)."""
    body = {"label": label} if label else None
    _, payload = _request(
        "POST", f"/api/members/{member_id}/token", token=token, body=body
    )
    return payload or {}


def list_invites(token: str) -> dict:
    _, payload = _request("GET", "/api/members/invites", token=token)
    return payload or {}


def create_invite(token: str, reserved_member_id: str | None = None, ttl_hours: float | None = None) -> dict:
    """POST /api/members/invites — {code, expires_in_hours}."""
    body: dict = {}
    if reserved_member_id:
        body["member_id"] = reserved_member_id
    if ttl_hours is not None:
        body["ttl_hours"] = ttl_hours
    _, payload = _request(
        "POST", "/api/members/invites", token=token, body=body or None
    )
    return payload or {}


def approve_registration(token: str, member_id: str) -> dict:
    """POST /api/members/{member_id}/registration/approve — pending → active."""
    _, payload = _request(
        "POST", f"/api/members/{member_id}/registration/approve", token=token
    )
    return payload or {}


def reject_registration(token: str, member_id: str) -> dict:
    """POST /api/members/{member_id}/registration/reject — pending → deleted."""
    _, payload = _request(
        "POST", f"/api/members/{member_id}/registration/reject", token=token
    )
    return payload or {}
