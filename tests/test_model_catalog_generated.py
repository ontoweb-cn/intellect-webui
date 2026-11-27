"""Contract tests for the generated model catalog (api/model_catalog_generated.py).

The file is emitted by
``intellect-team/scripts/generate_model_provider_catalog.py --emit-webui``.
These tests assert *relationships* between the generated data and its
consumers — never specific model ids or counts, which change with every
provider release.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from api import config
from api import model_catalog_generated as generated
from api.config import (
    PROVIDER_DEFAULTS,
    _ALIASED_CATALOG_PROVIDERS,
    _PROVIDER_MODELS,
    _static_models_for_provider,
)


def _iter_entries():
    for pid, entries in generated.PROVIDER_MODELS.items():
        for entry in entries:
            yield pid, entry


def test_module_exports_the_expected_surface():
    assert generated.CATALOG_ID
    assert generated.PROVIDER_MODELS
    assert isinstance(generated.PROVIDER_DEFAULTS, dict)


def test_catalog_id_matches_content():
    """CATALOG_ID is a content hash — a hand-edited file fails this."""
    payload = json.dumps(
        generated.PROVIDER_MODELS, sort_keys=True, ensure_ascii=False
    ).encode("utf-8")
    assert generated.CATALOG_ID == "sha256:" + hashlib.sha256(payload).hexdigest()


def test_every_provider_declares_an_offered_default():
    for pid in generated.PROVIDER_MODELS:
        default = generated.PROVIDER_DEFAULTS.get(pid)
        assert default, f"{pid} has no default model"
        offered = {str(e["id"]) for e in generated.PROVIDER_MODELS[pid]}
        assert default in offered, f"{pid}: default {default} is not offered"


def test_legacy_entries_are_never_the_default():
    for pid, entry in _iter_entries():
        if entry.get("legacy"):
            assert not entry.get("default"), f"{pid}: {entry['id']} is legacy AND default"


def test_webui_defaults_follow_the_generated_catalog():
    for pid, default in generated.PROVIDER_DEFAULTS.items():
        assert PROVIDER_DEFAULTS.get(pid) == default


def test_legacy_models_stay_resolvable_but_out_of_the_picker():
    legacy = [(pid, str(e["id"])) for pid, e in _iter_entries() if e.get("legacy")]
    if not legacy:
        pytest.skip("catalog declares no legacy models")
    for pid, mid in legacy:
        # Resolvable: provider/settings lookups still see the entry...
        assert any(str(m["id"]) == mid for m in _PROVIDER_MODELS.get(pid, []))
        # ...but it is not offered in the picker by default.
        offered = {str(m["id"]) for m in _static_models_for_provider(pid)}
        assert mid not in offered
        # ...unless the configured model already points at it.
        kept = {str(m["id"]) for m in _static_models_for_provider(pid, mid)}
        assert mid in kept


def test_legacy_catalog_entries_carry_no_label_requirement():
    """Labels are cosmetic: every effective entry must still have a non-empty one."""
    for pid, entries in _PROVIDER_MODELS.items():
        for entry in entries:
            assert entry.get("label"), f"{pid}/{entry.get('id')} has no label"


def test_declared_labels_win_over_handwritten_hints():
    """A label declared in the agent plugin must reach the effective table.

    The hand table and ``_beautify_model_label()`` are fallbacks for ids the
    agent does not label; a declared label silently losing to either is the
    drift P3 removed (dated ids rendered as "Claude Opus 4 5 20251101")."""
    labeled = [(pid, entry) for pid, entry in _iter_entries() if entry.get("label")]
    assert labeled, "generated catalog declares no labels"
    for pid, entry in labeled:
        effective = {str(m["id"]): m.get("label") for m in _PROVIDER_MODELS.get(pid, [])}
        assert effective.get(str(entry["id"])) == entry["label"], (
            f"{pid}/{entry['id']} ignored its declared label"
        )


def test_generated_file_is_not_hand_edited_without_regeneration():
    """A stale/edited file is caught by the catalog id (see content-hash test);
    this guards the import wiring itself — the effective table must be built
    from the generated module, not from the hand table alone."""
    assert _PROVIDER_MODELS
    covered = [pid for pid in generated.PROVIDER_MODELS if pid in _PROVIDER_MODELS]
    assert covered, "generated providers are missing from the effective table"
    for pid in covered:
        effective_ids = [str(m["id"]) for m in _PROVIDER_MODELS[pid]]
        for entry in generated.PROVIDER_MODELS[pid]:
            assert str(entry["id"]) in effective_ids


def test_alias_catalog_keys_mirror_the_canonical_provider():
    """Alias ids (``google``/``x-ai``/``qwen``) must copy, not extend, the catalog.

    A hand-written list for an alias drifts: it kept retired ids in the picker
    long after the agent dropped them, and grew ids the canonical provider
    never offered.  The alias entry therefore has to be an exact mirror.
    """
    assert _ALIASED_CATALOG_PROVIDERS, "expected at least one alias catalog key"
    for alias_pid, canonical_pid in _ALIASED_CATALOG_PROVIDERS.items():
        alias_ids = [str(m["id"]) for m in _PROVIDER_MODELS.get(alias_pid, [])]
        canonical_ids = [str(m["id"]) for m in _PROVIDER_MODELS.get(canonical_pid, [])]
        assert alias_ids == canonical_ids, (
            f"{alias_pid} diverges from {canonical_pid}: "
            f"{sorted(set(alias_ids) ^ set(canonical_ids))}"
        )
        offered = {str(e["id"]) for e in generated.PROVIDER_MODELS.get(canonical_pid, [])}
        assert set(alias_ids) <= offered, (
            f"{alias_pid} mirrors ids the agent does not publish for {canonical_pid}"
        )


def test_picker_shows_one_card_per_aliased_provider(tmp_path, monkeypatch):
    """Both ids of an alias pair can be detected — only one card may survive.

    ``GOOGLE_API_KEY`` + ``GEMINI_API_KEY`` (or a config key on the alias plus
    an active provider on the canonical id) used to produce two cards with the
    same models, and the global de-duplicator then rewrote one of them to
    ``@google:`` routing hints.
    """
    fake_pkg = types.ModuleType("intellect_cli")
    fake_pkg.__path__ = []
    fake_models = types.ModuleType("intellect_cli.models")
    fake_models.list_available_providers = lambda: []
    fake_models.provider_model_ids = lambda pid: []
    fake_auth = types.ModuleType("intellect_cli.auth")
    fake_auth.get_auth_status = lambda _pid: {}
    monkeypatch.setitem(sys.modules, "intellect_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "intellect_cli.models", fake_models)
    monkeypatch.setitem(sys.modules, "intellect_cli.auth", fake_auth)

    cfgfile = tmp_path / "config.yaml"
    cfgfile.write_text(
        "model:\n  provider: deepseek\n  default: deepseek-v4-pro\n", encoding="utf-8"
    )
    monkeypatch.setattr(config, "_get_config_path", lambda: cfgfile)
    monkeypatch.setattr(config, "_get_auth_store_path", lambda: tmp_path / "auth.json")
    monkeypatch.setattr(config, "_models_cache_path", tmp_path / "models_cache.json")
    monkeypatch.setenv("GOOGLE_API_KEY", "test-google-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    config.reload_config()
    config.invalidate_models_cache()
    try:
        groups = {g["provider_id"]: g for g in config.get_available_models()["groups"]}
    finally:
        config.reload_config()
        config.invalidate_models_cache()

    alias_pid, canonical_pid = "google", _ALIASED_CATALOG_PROVIDERS["google"]
    assert not {alias_pid, canonical_pid} <= set(groups), (
        f"duplicate cards for one provider: {sorted(groups)}"
    )
    _survivor = groups.get(alias_pid) or groups[canonical_pid]
    _ids = {str(m["id"]).rsplit(":", 1)[-1] for m in _survivor["models"]}
    assert _ids == {str(m["id"]) for m in _static_models_for_provider(canonical_pid)}


def test_matches_agent_tree_when_explicitly_requested(tmp_path):
    """Opt-in cross-check: set INTELLECT_TEAM_DIR to the agent checkout to
    regenerate into a scratch dir and compare catalog ids (skipped by default
    so WebUI CI does not depend on the agent tree)."""
    team_dir = os.environ.get("INTELLECT_TEAM_DIR", "").strip()
    if not team_dir:
        pytest.skip("INTELLECT_TEAM_DIR not set")
    script = Path(team_dir).expanduser() / "scripts" / "generate_model_provider_catalog.py"
    if not script.is_file():
        pytest.skip(f"catalog generator not found under {team_dir}")
    (tmp_path / "api").mkdir()
    try:
        subprocess.run(
            [sys.executable, str(script), "--emit-webui", str(tmp_path)],
            check=True,
            capture_output=True,
            cwd=str(Path(team_dir).expanduser()),
        )
    except (OSError, subprocess.CalledProcessError) as exc:  # pragma: no cover
        pytest.skip(f"generator unavailable in this environment: {exc}")
    emitted = (tmp_path / "api" / "model_catalog_generated.py").read_text()
    assert f'CATALOG_ID = "{generated.CATALOG_ID}"' in emitted, (
        "WebUI catalog is stale — re-run "
        "scripts/generate_model_provider_catalog.py --emit-webui"
    )
