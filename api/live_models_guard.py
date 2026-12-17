"""MOD-1: SSRF guard + bounded fetch for live model discovery endpoints.

``/api/models/live`` may fetch ``<base_url>/v1/models`` for custom providers
and a fixed set of OpenAI-compatible endpoints. This guard:

* allows only http/https URLs without userinfo, bounded length;
* resolves hostnames and only allows globally routable addresses by default;
  link-local/metadata/unspecified/multicast/reserved/CGNAT/ULA addresses are
  rejected (cloud metadata endpoints included, e.g. 169.254.169.254 and
  fd00:ec2::254);
* local inference servers (LMStudio, Ollama-compatible proxies) can be opted
  in explicitly via ``INTELLECT_WEBUI_MODELS_ALLOW_PRIVATE=1``, which allows
  only loopback and RFC1918 addresses (never metadata or other non-global
  ranges);
* refuses HTTP redirects (no redirect-based SSRF pivot);
* bounds response size (2 MiB) and timeout.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import logging
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

MAX_MODELS_RESPONSE_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 8.0
METADATA_HOSTS = {
    "metadata.google.internal",
    "metadata",
    "instance-data",
}
# Explicit cloud metadata / special-purpose endpoints rejected even when
# private endpoints are opted in.
_METADATA_NETWORKS = (
    ipaddress.ip_network("169.254.169.254/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)
# Non-global ranges allowed ONLY when the operator explicitly opts in.
_LOCAL_INFERENCE_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


class ModelEndpointError(ValueError):
    pass


def _allow_private_endpoints() -> bool:
    """Private/LAN model endpoints are denied unless explicitly opted in."""
    raw = os.getenv("INTELLECT_WEBUI_MODELS_ALLOW_PRIVATE", "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _host_ip_classes(hostname: str, port: int) -> list[ipaddress._BaseAddress]:
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ModelEndpointError("Model endpoint hostname could not be resolved") from exc
    addresses = []
    for info in infos:
        sockaddr = info[4]
        addr = sockaddr[0]
        try:
            addresses.append(ipaddress.ip_address(addr))
        except ValueError:
            continue
    if not addresses:
        raise ModelEndpointError("Model endpoint hostname has no usable address")
    return addresses


def _resolve_validated_endpoint(url: str) -> dict:
    """Validate a URL and return its parsed parts plus a pinned address.

    Validation resolves the hostname once and checks every returned address;
    callers must connect to the returned ``pinned_ip`` instead of re-resolving
    the hostname (prevents DNS-rebinding SSRF bypasses).
    """
    if not isinstance(url, str) or not url.strip() or len(url) > 2048:
        raise ModelEndpointError("Invalid model endpoint URL")
    cleaned = url.strip()
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ModelEndpointError("Model endpoint must use http or https")
    if parsed.username or parsed.password:
        raise ModelEndpointError("Model endpoint must not include userinfo")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ModelEndpointError("Model endpoint hostname is missing")
    if hostname in METADATA_HOSTS or hostname.endswith(".metadata.google.internal"):
        raise ModelEndpointError("Model endpoint host is not allowed")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise ModelEndpointError("Model endpoint port is invalid") from exc
    if not (1 <= port <= 65535):
        raise ModelEndpointError("Model endpoint port is invalid")

    allow_private = _allow_private_endpoints()
    addresses = _host_ip_classes(hostname, port)
    for ip in addresses:
        if ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ModelEndpointError("Model endpoint address is not allowed")
        if any(ip in network for network in _METADATA_NETWORKS):
            raise ModelEndpointError("Model endpoint address is not allowed")
        if ip.is_global:
            continue
        # Any non-global address needs an explicit opt-in and must be one of
        # the local-inference ranges (loopback/RFC1918); CGNAT 100.64/10,
        # IPv6 ULA, documentation, benchmarking ranges etc. stay rejected.
        if not allow_private:
            raise ModelEndpointError("Private model endpoint addresses are disabled")
        if not any(ip in network for network in _LOCAL_INFERENCE_NETWORKS):
            raise ModelEndpointError("Model endpoint address is not allowed")
    return {
        "cleaned": cleaned,
        "parsed": parsed,
        "scheme": scheme,
        "hostname": hostname,
        "port": port,
        "pinned_ip": str(addresses[0]),
        "pinned_ips": [str(ip) for ip in addresses],
    }


def validate_models_endpoint(url: str) -> str:
    """Validate a models endpoint URL; raise ModelEndpointError if unsafe."""
    return _resolve_validated_endpoint(url)["cleaned"]


def _connect_pinned(pinned_ips: list[str], port: int, timeout, source_address):
    """Connect to one of the pre-validated IPs without re-resolving DNS."""
    last_exc: OSError | None = None
    for ip in pinned_ips:
        try:
            return socket.create_connection((ip, port), timeout, source_address)
        except OSError as exc:
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise OSError("No validated endpoint addresses available")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port=None, *, pinned_ips: list[str], **kwargs):
        self._pinned_ips = list(pinned_ips)
        super().__init__(host, port, **kwargs)

    def connect(self):
        self.sock = _connect_pinned(
            self._pinned_ips, self.port, self.timeout, self.source_address
        )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port=None, *, pinned_ips: list[str], **kwargs):
        self._pinned_ips = list(pinned_ips)
        super().__init__(host, port, **kwargs)

    def connect(self):
        raw_sock = _connect_pinned(
            self._pinned_ips, self.port, self.timeout, self.source_address
        )
        self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, pinned_ips: list[str]):
        super().__init__()
        self._pinned_ips = list(pinned_ips)

    def http_open(self, req):
        return self.do_open(
            lambda host, **kwargs: _PinnedHTTPConnection(
                host, pinned_ips=self._pinned_ips, **kwargs
            ),
            req,
        )


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, pinned_ips: list[str]):
        super().__init__()
        self._pinned_ips = list(pinned_ips)

    def https_open(self, req):
        return self.do_open(
            lambda host, **kwargs: _PinnedHTTPSConnection(
                host, pinned_ips=self._pinned_ips, **kwargs
            ),
            req,
            context=self._context,
        )


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ModelEndpointError("Model endpoint redirects are not allowed")


def safe_models_fetch_json(
    url: str,
    *,
    headers: dict | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    on_headers=None,
):
    """Fetch JSON from a validated models endpoint (bounded, no redirects)."""
    endpoint = _resolve_validated_endpoint(url)
    safe_url = endpoint["cleaned"]
    request = urllib.request.Request(safe_url, headers=dict(headers or {}))
    opener = urllib.request.build_opener(
        _NoRedirectHandler(),
        _PinnedHTTPHandler(endpoint["pinned_ips"]),
        _PinnedHTTPSHandler(endpoint["pinned_ips"]),
    )
    try:
        with opener.open(request, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            if status >= 300:
                raise ModelEndpointError("Model endpoint returned an unexpected status")
            if on_headers is not None:
                try:
                    on_headers(getattr(resp, "headers", None))
                except Exception:
                    logger.debug("Model endpoint header callback failed", exc_info=True)
            data = resp.read(MAX_MODELS_RESPONSE_BYTES + 1)
    except ModelEndpointError:
        raise
    except urllib.error.HTTPError as exc:
        if 300 <= int(getattr(exc, "code", 0) or 0) < 400:
            raise ModelEndpointError("Model endpoint redirects are not allowed") from exc
        raise ModelEndpointError(f"Model endpoint HTTP error: {getattr(exc, 'code', '?')}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise ModelEndpointError("Model endpoint request failed") from exc
    if len(data) > MAX_MODELS_RESPONSE_BYTES:
        raise ModelEndpointError("Model endpoint response too large")
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelEndpointError("Model endpoint returned invalid JSON") from exc
