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
from pathlib import Path

import pytest

from api import model_catalog_generated as generated
from api.config import (
    PROVIDER_DEFAULTS,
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
