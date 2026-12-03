"""Tests for the published model-catalog manifest consumer (Phase C).

The manifest is fetched from the docs site; every path here is mocked so the
suite stays hermetic.
"""

from __future__ import annotations

import json
import time

import pytest

from api import model_catalog as mc


@pytest.fixture(autouse=True)
def _clean_cache():
    mc.reset_cache()
    yield
    mc.reset_cache()


def _manifest(models, *, version=1):
    return {
        "version": version,
        "catalog_id": "sha256:test",
        "providers": {
            "deepseek": {
                "label": "DeepSeek",
                "default_model": "deepseek-flash",
                "models": models,
            }
        },
    }


MODELS = [
    {"id": "deepseek-flash", "label": "DeepSeek V4.1 Flash"},
    {"id": "deepseek-v4-flash", "label": "DeepSeek V4 Flash (legacy alias)", "legacy": True},
]


def test_disabled_by_env(monkeypatch):
    monkeypatch.setenv("INTELLECT_WEBUI_MODEL_CATALOG", "0")
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: pytest.fail("must not fetch"))
    assert mc.get_catalog() == {}
    assert mc.get_provider_models() == {}


def test_fetch_normalizes_entries(monkeypatch, tmp_path):
    monkeypatch.setattr(mc, "_cache_path", lambda: tmp_path / "cache.json")
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: _manifest(MODELS))

    models = mc.get_provider_models()
    assert models["deepseek"][0] == {"id": "deepseek-flash", "label": "DeepSeek V4.1 Flash"}
    assert models["deepseek"][1]["legacy"] is True
    assert mc.get_provider_default("deepseek") == "deepseek-flash"
    # Disk cache is written for the next process.
    assert json.loads((tmp_path / "cache.json").read_text())["providers"]["deepseek"]


def test_disk_cache_serves_when_the_network_dies(monkeypatch, tmp_path):
    cache = tmp_path / "cache.json"
    monkeypatch.setattr(mc, "_cache_path", lambda: cache)
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: _manifest(MODELS))
    assert mc.get_provider_models()

    mc.reset_cache()
    # Age the cache past the TTL, then break the network.
    stale = time.time() - (mc.DEFAULT_TTL_SECONDS + 60)
    import os
    os.utime(cache, (stale, stale))
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: None)
    assert mc.get_provider_models()["deepseek"]


def test_unsupported_version_is_rejected(monkeypatch):
    """A future schema version is refused rather than guessed at."""
    assert not mc._validate_manifest(_manifest(MODELS, version=2))
    assert not mc._validate_manifest({"providers": {"deepseek": {"models": MODELS}}})
    assert mc._validate_manifest(_manifest(MODELS))


def test_failure_is_not_retried_every_call(monkeypatch, tmp_path):
    monkeypatch.setattr(mc, "_cache_path", lambda: tmp_path / "cache.json")
    calls = {"n": 0}

    def _fail(*a, **k):
        calls["n"] += 1
        return None

    monkeypatch.setattr(mc, "_fetch_manifest", _fail)
    assert mc.get_catalog() == {}
    assert mc.get_catalog() == {}
    assert calls["n"] == 1, "failures must back off instead of hammering the CDN"


def test_memory_cache_hit_does_not_reread_the_disk(monkeypatch, tmp_path):
    """The memory-cache fast path stats the file but never re-parses it."""
    monkeypatch.setattr(mc, "_cache_path", lambda: tmp_path / "cache.json")
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: _manifest(MODELS))
    assert mc.get_catalog(), "initial fetch must populate the cache"

    def _no_read(*a, **k):
        pytest.fail("memory-cache hit must not re-read the disk cache")

    monkeypatch.setattr(mc, "_read_disk_cache", _no_read)
    assert mc.get_catalog(), "second call must be served from memory"


def test_legacy_entries_are_hidden_unless_configured(monkeypatch, tmp_path):
    from api.config import _remote_provider_models

    monkeypatch.setattr(mc, "_cache_path", lambda: tmp_path / "cache.json")
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: _manifest(MODELS))

    offered = {m["id"] for m in _remote_provider_models("deepseek")}
    assert "deepseek-flash" in offered
    assert "deepseek-v4-flash" not in offered

    configured = {m["id"] for m in _remote_provider_models("deepseek", "deepseek-v4-flash")}
    assert "deepseek-v4-flash" in configured


def test_catalog_id_is_exposed_and_cached_with_the_payload(monkeypatch, tmp_path):
    """Downstream caches key on this id — it must survive the disk round-trip."""
    cache = tmp_path / "cache.json"
    monkeypatch.setattr(mc, "_cache_path", lambda: cache)
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: _manifest(MODELS))

    assert mc.get_catalog_id() == "sha256:test"
    assert json.loads(cache.read_text())["catalog_id"] == "sha256:test"

    # A fresh process (empty memory) must recover the id from the disk copy.
    mc.reset_cache()
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: pytest.fail("must not refetch"))
    assert mc.get_catalog_id() == "sha256:test"


def test_catalog_id_is_empty_when_disabled(monkeypatch):
    monkeypatch.setenv("INTELLECT_WEBUI_MODEL_CATALOG", "0")
    assert mc.get_catalog_id() == ""


def test_models_cache_fingerprint_follows_the_manifest(monkeypatch, tmp_path):
    """A republished manifest must invalidate the 24h /api/models cache."""
    from api import config as cfg

    monkeypatch.setattr(mc, "_cache_path", lambda: tmp_path / "cache.json")
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: _manifest(MODELS))
    first = cfg._models_cache_catalog_fingerprint()["remote_catalog_id"]
    assert first == "sha256:test"

    newer = dict(_manifest(MODELS), catalog_id="sha256:newer")
    mc.reset_cache()
    monkeypatch.setattr(mc, "_fetch_manifest", lambda *a, **k: newer)
    mc.get_catalog(force_refresh=True)

    second = cfg._models_cache_catalog_fingerprint()["remote_catalog_id"]
    assert second == "sha256:newer"
    assert second != first
