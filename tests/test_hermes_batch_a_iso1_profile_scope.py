"""Hermes 批次 A · ISO-1：流式运行的 profile 作用域构造（并发隔离）。

基线预期：全部 FAIL（api.profile_scope 尚不存在，streaming finally 未恢复技能模块）。
"""
from __future__ import annotations

import importlib
import sys
import threading
import time
import types

import pytest


def _mod():
    return importlib.import_module("api.profile_scope")


def test_profile_run_scope_isolates_contextvars_across_threads(tmp_path):
    """两个并发 run 的 (webui, toolkit) home 解析必须各自等于自己的 profile home。"""
    ps = _mod()
    from api.intellect_home import get_intellect_home as webui_home

    try:
        from intellect_toolkit.intellect_constants import get_intellect_home as tk_home
    except ImportError:
        tk_home = None

    home_a = tmp_path / "profiles" / "e2e-a"
    home_b = tmp_path / "profiles" / "e2e-b"
    home_a.mkdir(parents=True)
    home_b.mkdir(parents=True)
    baseline_webui = str(webui_home())

    barrier = threading.Barrier(2)
    results: dict[str, dict] = {}
    errors: list[BaseException] = []

    def worker(tag: str, home):
        try:
            state = ps.begin_profile_run_scope(home)
            try:
                barrier.wait(timeout=5)
                time.sleep(0.05)
                results[tag] = {
                    "webui": str(webui_home()),
                    "toolkit": str(tk_home()) if tk_home else None,
                }
                time.sleep(0.05)
                results[f"{tag}_after"] = {
                    "webui": str(webui_home()),
                    "toolkit": str(tk_home()) if tk_home else None,
                }
            finally:
                ps.end_profile_run_scope(state)
        except BaseException as exc:  # pragma: no cover - 诊断用
            errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=("a", home_a)),
        threading.Thread(target=worker, args=("b", home_b)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors, f"scope worker raised: {errors!r}"
    assert results["a"]["webui"] == str(home_a)
    assert results["b"]["webui"] == str(home_b)
    assert results["a_after"]["webui"] == str(home_a)
    assert results["b_after"]["webui"] == str(home_b)
    if tk_home is not None:
        assert results["a"]["toolkit"] == str(home_a)
        assert results["b"]["toolkit"] == str(home_b)
    # 作用域结束后恢复原值（作用域本身不泄漏）
    assert str(webui_home()) == baseline_webui


def test_profile_run_scope_does_not_mutate_os_environ(tmp_path):
    ps = _mod()
    import os

    home = tmp_path / "profiles" / "e2e-env"
    home.mkdir(parents=True)
    before = os.environ.get("INTELLECT_HOME")
    state = ps.begin_profile_run_scope(home)
    try:
        assert os.environ.get("INTELLECT_HOME") == before
    finally:
        ps.end_profile_run_scope(state)


def test_profile_run_scope_restores_skill_module_globals(tmp_path, monkeypatch):
    """技能模块全局变量在 run 结束后必须恢复（修复停在最后 profile 的泄漏）。"""
    ps = _mod()
    home = tmp_path / "profiles" / "e2e-skill"
    home.mkdir(parents=True)

    fake = types.ModuleType("tools.skills_tool")
    fake.INTELLECT_HOME = "/sentinel/home"
    fake.SKILLS_DIR = "/sentinel/skills"
    monkeypatch.setitem(sys.modules, "tools.skills_tool", fake)

    state = ps.begin_profile_run_scope(home)
    try:
        assert str(fake.INTELLECT_HOME) == str(home)
        assert str(fake.SKILLS_DIR) == str(home / "skills")
    finally:
        ps.end_profile_run_scope(state)

    assert fake.INTELLECT_HOME == "/sentinel/home"
    assert fake.SKILLS_DIR == "/sentinel/skills"


def test_memory_status_fail_closed_on_scope_mismatch(tmp_path):
    ps = _mod()
    home = tmp_path / "profiles" / "e2e-mem"
    home.mkdir(parents=True)

    class FakeProvider:
        profile_home = str(tmp_path / "profiles" / "other")

    class FakeAgent:
        _memory_manager = types.SimpleNamespace(providers=[FakeProvider()])
        _memory_store = None

    agent = FakeAgent()
    status = ps.evaluate_memory_status(
        agent, skip_memory=False, expected_home=home
    )
    assert status["enabled"] is False
    assert status["reason"] == "scope_mismatch"
    assert agent._memory_manager is None
    # 只允许代码字段，禁止回显路径/密钥
    assert set(status) <= {"enabled", "reason"}
    assert str(home) not in repr(status)
    assert "other" not in repr(status)


def test_memory_status_ok_and_disabled_codes(tmp_path):
    ps = _mod()
    home = tmp_path / "profiles" / "e2e-mem-ok"
    home.mkdir(parents=True)
    commit = ps.begin_profile_run_scope(home)
    try:
        class FakeProvider:
            profile_home = str(home)

        class FakeAgent:
            _memory_manager = types.SimpleNamespace(providers=[FakeProvider()])
            _memory_store = None

        state = ps.evaluate_memory_status(
            FakeAgent(), skip_memory=False, expected_home=home
        )
        assert state == {"enabled": True, "reason": "ok"}

        skipped = ps.evaluate_memory_status(
            FakeAgent(), skip_memory=True, expected_home=home
        )
        assert skipped["enabled"] is False
        assert skipped["reason"] == "skip_memory"
    finally:
        ps.end_profile_run_scope(commit)


def test_streaming_wires_scope_and_restores_skills():
    """streaming 必须接入作用域构造并在 finally 完整恢复（静态门禁）。"""
    import pathlib

    src = (pathlib.Path(__file__).resolve().parents[1] / "api" / "streaming.py").read_text(
        encoding="utf-8"
    )
    assert "begin_profile_run_scope(" in src
    assert "end_profile_run_scope(" in src
    # W-4 移除进程内 python 路径后，memory_status 改由 early-backend 投影函数统一发出。
    assert "_project_backend_memory_status(" in src
    # 不再只有 patch 没有 restore：restore 由 profile_scope.end... 统一执行
    scope_src = (
        pathlib.Path(__file__).resolve().parents[1] / "api" / "profile_scope.py"
    ).read_text(encoding="utf-8")
    assert "restore_skill_home_modules(" in scope_src
    assert "patch_skill_home_modules(" in scope_src
