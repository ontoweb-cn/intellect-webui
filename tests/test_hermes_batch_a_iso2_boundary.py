"""Hermes 批次 A · ISO-2：记忆/技能/MCP/密钥边界与可观测性。

基线预期：memory_status 字段/事件/前端提示缺失；跨 profile 显式写入未返回 403。
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import urllib.error
import urllib.request

import pytest

from tests._pytest_port import BASE

MODULE = "hermes-batch-a"


def _state_dir() -> pathlib.Path:
    return pathlib.Path(os.environ["INTELLECT_WEBUI_TEST_STATE_DIR"])


def _req(method: str, path: str, body: dict | None = None, *, profile: str | None = None):
    headers = {}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if profile:
        headers["Cookie"] = f"intellect_profile={profile}"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}, resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {"raw": raw.decode("utf-8", "replace")}
        return payload, exc.code


def test_session_memory_status_field_and_compact_payload():
    from api.models import Session

    s = Session(session_id="e2e-batcha-memstatus")
    assert hasattr(s, "memory_status"), "Session 缺少 memory_status 字段"
    s.memory_status = {"enabled": False, "reason": "scope_mismatch"}
    payload = s.compact(include_runtime=True)
    assert payload.get("memory_status") == {"enabled": False, "reason": "scope_mismatch"}


def test_memory_status_metadata_persisted_and_event_emitted():
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    models_src = (root / "api" / "models.py").read_text(encoding="utf-8")
    assert "'memory_status'" in models_src or '"memory_status"' in models_src
    streaming_src = (root / "api" / "streaming.py").read_text(encoding="utf-8")
    assert "memory_status" in streaming_src
    # W-4 后由 _project_backend_memory_status 通过 _write_to_queue 发出该事件。
    assert "_project_backend_memory_status(" in streaming_src
    assert '"type": "memory_status"' in streaming_src


def test_frontend_memory_status_hint_contract():
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    index = (root / "static" / "index.html").read_text(encoding="utf-8")
    messages = (root / "static" / "messages.js").read_text(encoding="utf-8")
    i18n = (root / "static" / "i18n.js").read_text(encoding="utf-8")
    assert 'id="memoryStatusHint"' in index
    assert "memory_status" in messages
    assert "memory_status_disabled" in i18n


@pytest.mark.parametrize(
    "method,path,body",
    [
        (
            "POST",
            "/api/memory/write",
            {"section": "memory", "content": "e2e-batcha-should-not-write"},
        ),
        (
            "POST",
            "/api/skills/toggle",
            {"name": "e2e-batcha-skill", "enabled": False},
        ),
        (
            "PATCH",
            "/api/mcp/servers/e2e-batcha-mcp",
            {"enabled": True},
        ),
        (
            "POST",
            "/api/providers",
            {"provider": "e2e-batcha-provider", "api_key": "sk-e2e-batcha-should-not-save"},
        ),
    ],
)
def test_explicit_cross_profile_write_rejected_with_403(method, path, body):
    """请求显式声明与当前激活 profile 不一致的 profile 时，写入必须 403。"""
    profile_a = "e2e-batcha-a"
    profile_b = "e2e-batcha-b"
    payload = dict(body)
    payload["profile"] = profile_b
    profile_home_b = _state_dir() / "profiles" / profile_b
    mem_b = profile_home_b / "memories" / "MEMORY.md"
    try:
        data, status = _req(method, path, payload, profile=profile_a)
        assert status == 403, f"expected 403, got {status}: {data}"
        # 响应只含代码字段，不回显文件系统路径
        assert str(_state_dir()) not in json.dumps(data, ensure_ascii=False)
        assert "sk-e2e-batcha-should-not-save" not in json.dumps(data, ensure_ascii=False)
        assert not mem_b.exists(), "越界写入不应落到目标 profile"
    finally:
        for name in (profile_a, profile_b):
            shutil.rmtree(_state_dir() / "profiles" / name, ignore_errors=True)


def test_memory_write_scoped_to_active_profile_only():
    profile_a = "e2e-batcha-scope"
    profile_b = "e2e-batcha-other"
    marker = "e2e-batcha-memory-content"
    mem_a = _state_dir() / "profiles" / profile_a / "memories" / "MEMORY.md"
    mem_b = _state_dir() / "profiles" / profile_b / "memories" / "MEMORY.md"
    try:
        data, status = _req(
            "POST",
            "/api/memory/write",
            {"section": "memory", "content": marker},
            profile=profile_a,
        )
        assert status == 200, f"memory write failed: {status} {data}"
        assert mem_a.exists() and marker in mem_a.read_text(encoding="utf-8")
        assert not mem_b.exists()
    finally:
        for name in (profile_a, profile_b):
            shutil.rmtree(_state_dir() / "profiles" / name, ignore_errors=True)


def test_redact_text_masks_common_secret_shapes():
    from api.helpers import _redact_text

    sample = (
        "provider error: key sk-ant-api03-abcdefghijklmnopqrstuvwxyz012345 "
        "Authorization: Bearer abcdef0123456789abcdef0123456789"
    )
    redacted = _redact_text(sample)
    assert "sk-ant-api03-abcdefghijklmnopqrstuvwxyz012345" not in redacted
    assert "abcdef0123456789abcdef0123456789" not in redacted


def test_profile_switch_invalidates_models_cache_guard():
    """profile 切换后模型/provider 不得吃旧缓存（回归验证项）。"""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    src = (root / "api" / "routes.py").read_text(encoding="utf-8")
    idx = src.index("switch_profile(name, process_wide=False)")
    block = src[idx: idx + 800]
    assert "invalidate_models_cache()" in block
