"""W-5 轮 2: gateway proxy for the WebUI cron surface.

The python ``cron`` module is a host capability (main-program-only) — in a
no-package deploy (dev toolkit-only environment) every ``from cron.jobs
import ...`` 500s with the raw toolkit HostCapabilityUnavailable message.
The Rust gateway owns the SAME data plane (``{INTELLECT_HOME}/cron/
jobs.json`` + ``output/``) and exposes the full management surface at
``/api/jobs/*``, so the WebUI proxies there instead.

Production keeps the python path: ``cron_package_available()`` is True
there and every ``cron_gateway_entry`` call returns ``(None, None)`` —
zero behaviour change.
"""

from __future__ import annotations


def cron_package_available() -> bool:
    """True when the host-provided ``cron`` module can be imported."""
    try:
        import importlib.util as _iu

        return _iu.find_spec("cron.jobs") is not None
    except Exception:
        # toolkit host_api raises HostCapabilityUnavailable (ImportError
        # subclass) from find_spec for host capabilities in standalone mode.
        return False


class CronGatewayAuth(Exception):
    """Gateway cron mode requires a member session → clean 401."""


class CronGatewayUnavailable(Exception):
    """Gateway chain dead → clean 503 (no package fallback exists)."""


def _request(handler, method: str, path: str, *, body=None, query: dict | None = None):
    """One gateway /api/jobs call with the caller's member token.

    Maps gateway error codes onto the shapes the crons handlers already
    produce (bad(..., 404/400) style raises → LookupError/ValueError).
    """
    from urllib.parse import urlencode

    from api import gateway_members_client as _gmc
    from api.gateway_members_client import GatewayMembersError
    from api.members import _gateway_token_from_request

    token = _gateway_token_from_request(handler)
    if not token:
        raise CronGatewayAuth("Cron (gateway mode) requires member sign-in")
    q = ""
    if query:
        clean = {k: v for k, v in query.items() if v is not None and v != ""}
        if clean:
            q = "?" + urlencode(clean)
    try:
        _status, payload = _gmc._request(method, path + q, token=token, body=body, timeout=25)
    except GatewayMembersError as exc:
        msg = exc.message or exc.error or "gateway cron error"
        if exc.status == 404:
            raise LookupError(msg) from None
        if exc.status in (400, 422):
            raise ValueError(msg) from None
        if exc.status == 409:
            raise RuntimeError(msg) from None
        raise CronGatewayUnavailable(msg) from None
    except (CronGatewayAuth, CronGatewayUnavailable):
        raise
    except Exception as exc:  # GatewayMembersUnavailable / OSError / timeout
        raise CronGatewayUnavailable(str(exc)) from None
    return payload


def adapt_job(job) -> dict:
    """Normalise a gateway CronJob into the ``_cron_job_for_api`` envelope."""
    payload = dict(job) if isinstance(job, dict) else {}
    payload.setdefault("profile", None)
    payload["toast_notifications"] = payload.get("toast_notifications") is not False
    return payload


def _job_from_response(payload):
    """Gateway mutations return {ok, job?} / {job_id} — pull the job dict."""
    if isinstance(payload, dict):
        job = payload.get("job")
        if isinstance(job, dict):
            return adapt_job(job)
    return None


class CronGateway:
    """Adapter serving the webui cron surface off the gateway /api/jobs/*."""

    def __init__(self, handler):
        self._handler = handler

    def list_jobs(self) -> dict:
        payload = _request(
            self._handler, "GET", "/api/jobs", query={"include_disabled": "1"}
        )
        jobs = payload.get("jobs") if isinstance(payload, dict) else payload
        return {"jobs": [adapt_job(j) for j in (jobs or [])]}

    def create(self, body: dict) -> dict:
        payload = _request(self._handler, "POST", "/api/jobs", body=body)
        job = _job_from_response(payload)
        if job is None and isinstance(payload, dict) and payload.get("id"):
            job = adapt_job(payload)
        out: dict = {"ok": True, "job": job}
        # python create honours enabled:false; gateway create defaults to
        # enabled and may ignore the flag — pin it with a PATCH when needed.
        if job is not None and body.get("enabled") is False:
            job_id = str(job.get("id") or "")
            if job_id:
                payload = _request(
                    self._handler, "PATCH", f"/api/jobs/{job_id}", body={"enabled": False}
                )
                job = _job_from_response(payload) or job
                job["enabled"] = False
                out["job"] = job
        return out

    def update(self, body: dict) -> dict:
        job_id = str(body.get("job_id") or body.get("id") or "")
        if not job_id:
            raise ValueError("job_id required")
        patch = {k: v for k, v in body.items() if k not in ("job_id", "id")}
        _request(self._handler, "PATCH", f"/api/jobs/{job_id}", body=patch)
        payload = _request(self._handler, "GET", f"/api/jobs/{job_id}")
        job = _job_from_response(payload)
        return {"ok": True, "job": job}

    def delete(self, body: dict) -> dict:
        job_id = str(body.get("job_id") or "")
        if not job_id:
            raise ValueError("job_id required")
        _request(self._handler, "DELETE", f"/api/jobs/{job_id}")
        return {"ok": True, "job_id": job_id}

    def _job_action(self, body: dict, action: str) -> dict:
        job_id = str(body.get("job_id") or "")
        if not job_id:
            raise ValueError("job_id required")
        payload = _request(self._handler, "POST", f"/api/jobs/{job_id}/{action}", body=body)
        job = _job_from_response(payload)
        if job is None:
            job = adapt_job(_request(self._handler, "GET", f"/api/jobs/{job_id}"))
        return {"ok": True, "job": job}

    def pause(self, body: dict) -> dict:
        return self._job_action(body, "pause")

    def resume(self, body: dict) -> dict:
        return self._job_action(body, "resume")

    def run(self, body: dict) -> dict:
        job_id = str(body.get("job_id") or "")
        if not job_id:
            raise ValueError("job_id required")
        payload = _request(self._handler, "POST", f"/api/jobs/{job_id}/run", body=body)
        if isinstance(payload, dict) and payload.get("job_id") is None:
            payload["job_id"] = job_id
        return payload if isinstance(payload, dict) else {"ok": True, "job_id": job_id}


def cron_gateway_entry(handler):
    """Return (adapter, None) to serve cron via the gateway, (None, None)
    to keep the python path, or (None, True) after sending a clean 401/503.

    Auth + chain reachability are validated HERE (pre-flight) so the common
    anonymous / gateway-down cases get clean 401/503 responses instead of a
    raw 500 from an exception raised mid-handler.
    """
    if cron_package_available():
        return None, None
    from api.helpers import bad
    from api.gateway_members_client import gateway_chain_usable
    from api.members import _gateway_token_from_request

    token = _gateway_token_from_request(handler)
    if not token:
        bad(handler, "Cron (gateway mode) requires member sign-in", status=401)
        return None, True
    if not gateway_chain_usable():
        bad(handler, "Cron unavailable: gateway chain unreachable", status=503)
        return None, True
    return CronGateway(handler), None
