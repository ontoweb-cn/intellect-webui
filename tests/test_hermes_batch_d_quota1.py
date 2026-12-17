"""QUOTA-1 regression tests: rate-limit header capture, validation, cache keys."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _clean():
    from api import rate_limits

    rate_limits.clear_rate_limit_snapshots()
    yield
    rate_limits.clear_rate_limit_snapshots()


def test_records_and_reads_openai_and_anthropic_headers():
    from api import rate_limits

    now = 1_700_000_000.0
    snap = rate_limits.record_provider_rate_limit_headers(
        "openai",
        {
            "X-RateLimit-Limit-Requests": "500",
            "x-ratelimit-remaining-requests": "480",
            "x-ratelimit-reset-requests": "1m30s",
            "X-RateLimit-Limit-Tokens": "100000",
            "x-ratelimit-remaining-tokens": "25000",
            "x-ratelimit-reset-tokens": "6s",
            "Retry-After": "12",
        },
        profile="p1",
        credential="sk-aaa",
        observed_at=now,
    )
    assert snap is not None
    windows = {w["name"]: w for w in snap["rate_limits"]}
    assert windows["requests"]["limit"] == 500
    assert windows["requests"]["remaining"] == 480
    assert windows["requests"]["remaining_percent"] == 96.0
    assert windows["requests"]["reset_after_seconds"] == 90.0
    assert windows["tokens"]["reset_after_seconds"] == 6.0
    assert snap["retry_after_seconds"] == 12.0
    assert "sk-aaa" not in str(snap)

    got = rate_limits.get_rate_limit_snapshot("openai", profile="p1", credential="sk-aaa", now=now + 10)
    assert got and got["rate_limits"]
    # Different credential / profile must not collide.
    assert rate_limits.get_rate_limit_snapshot("openai", profile="p1", credential="sk-bbb", now=now + 10) is None
    assert rate_limits.get_rate_limit_snapshot("openai", profile="p2", credential="sk-aaa", now=now + 10) is None


def test_anthropic_reset_iso_timestamps():
    from api import rate_limits

    now = 1_700_000_000.0
    import datetime as dt

    reset_iso = dt.datetime.fromtimestamp(now + 120, tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")
    snap = rate_limits.record_provider_rate_limit_headers(
        "anthropic",
        {
            "anthropic-ratelimit-requests-limit": "1000",
            "anthropic-ratelimit-requests-remaining": "999",
            "anthropic-ratelimit-requests-reset": reset_iso,
            "anthropic-ratelimit-input-tokens-limit": "200000",
            "anthropic-ratelimit-input-tokens-remaining": "150000",
        },
        profile="default",
        credential="sk-ant",
        observed_at=now,
    )
    windows = {w["name"]: w for w in snap["rate_limits"]}
    assert windows["requests"]["reset_after_seconds"] == 120.0
    assert windows["input_tokens"]["remaining"] == 150000


def test_malformed_headers_ignored_and_never_raise():
    from api import rate_limits

    snap = rate_limits.record_provider_rate_limit_headers(
        "openai",
        {
            "x-ratelimit-limit-tokens": "-5",
            "x-ratelimit-remaining-tokens": "1e99",
            "x-ratelimit-reset-tokens": "not-a-date",
            "retry-after": "999999999999",
        },
        profile="default",
        credential="k",
        observed_at=1_700_000_000.0,
    )
    assert snap is None
    # Recording corrupt/odd objects must not raise.
    assert rate_limits.record_provider_rate_limit_headers("openai", object()) is None
    assert rate_limits.record_provider_rate_limit_headers("", {"x-ratelimit-limit-requests": "1"}) is None


def test_expired_snapshot_ignored():
    from api import rate_limits

    now = 1_700_000_000.0
    rate_limits.record_provider_rate_limit_headers(
        "openai",
        {"x-ratelimit-limit-requests": "10", "x-ratelimit-remaining-requests": "5"},
        profile="default",
        credential="k",
        observed_at=now,
    )
    assert rate_limits.get_rate_limit_snapshot("openai", profile="default", credential="k", now=now + 3601) is None


def test_provider_quota_returns_captured_rate_limits(monkeypatch):
    from api import providers, rate_limits

    monkeypatch.setattr(providers, "_active_provider_id", lambda: "openai")
    monkeypatch.setattr(providers, "_get_provider_api_key", lambda pid: "sk-key")
    monkeypatch.setattr(providers, "_ACCOUNT_USAGE_PROVIDERS", set())
    assert providers.get_provider_quota("openai")["status"] == "unsupported"

    rate_limits.record_provider_rate_limit_headers(
        "openai",
        {
            "x-ratelimit-limit-requests": "100",
            "x-ratelimit-remaining-requests": "0",
            "x-ratelimit-reset-requests": "30s",
        },
        profile="default",
        credential="sk-key",
    )
    result = providers.get_provider_quota("openai")
    assert result["ok"] is True and result["supported"] is True
    assert result["status"] == "exhausted"
    assert result["quota"]["source"] == "response_headers"
    assert result["quota"]["rate_limits"][0]["remaining"] == 0


def test_frontend_renders_rate_limit_windows_with_hover():
    panels = (REPO / "static" / "panels.js").read_text(encoding="utf-8")
    assert "quota.rate_limits" in panels
    assert "provider-quota-window" in panels
    assert "resets " in panels
    assert "Retry after " in panels
