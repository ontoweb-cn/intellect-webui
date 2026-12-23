"""Hermes 批次 A · SEC-4：技能/工作区文件读取加固。

基线预期：硬链接/符号链接/非普通文件/无界读取未按加固口径拒绝。
"""
from __future__ import annotations

import importlib
import os
import pathlib
import shutil
import urllib.error
import urllib.parse
import urllib.request

import pytest

from tests._pytest_port import BASE
from tests.agent_gate import requires_team


def _mod():
    return importlib.import_module("api.safe_file_read")


def _state_dir() -> pathlib.Path:
    return pathlib.Path(os.environ["INTELLECT_WEBUI_TEST_STATE_DIR"])


def _get(path: str, *, profile: str | None = None):
    headers = {}
    if profile:
        headers["Cookie"] = f"intellect_profile={profile}"
    req = urllib.request.Request(BASE + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            import json

            return json.loads(resp.read()), resp.status
    except urllib.error.HTTPError as exc:
        import json

        raw = exc.read()
        try:
            body = json.loads(raw) if raw else {}
        except Exception:
            body = {"raw": raw.decode("utf-8", "replace")}
        return body, exc.code


def _make_profile_skill(profile: str, name: str) -> pathlib.Path:
    skill_dir = _state_dir() / "profiles" / profile / "skills" / name
    (skill_dir / "references").mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: e2e\n---\n\n# {name}\n", encoding="utf-8"
    )
    (skill_dir / "references" / "note.md").write_text("regular-note\n", encoding="utf-8")
    return skill_dir


# ── 端点级负向用例（真实 HTTP + 隔离 profile） ─────────────────────────────

@requires_team
@pytest.mark.parametrize("profile", ["e2e-batcha-sec4"])
def test_skills_content_hardlink_rejected(profile, tmp_path):
    name = "e2e-batcha-skill"
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("OUTSIDE_SECRET", encoding="utf-8")
    skill_dir = _make_profile_skill(profile, name)
    try:
        os.link(outside, skill_dir / "references" / "hard.txt")
        data, status = _get(
            f"/api/skills/content?name={urllib.parse.quote(name)}"
            "&file=references%2Fhard.txt",
            profile=profile,
        )
        assert status in (400, 403), f"hardlink should be rejected: {status} {data}"
        assert "OUTSIDE_SECRET" not in str(data)
    finally:
        shutil.rmtree(_state_dir() / "profiles" / profile, ignore_errors=True)


@requires_team
def test_skills_content_symlink_rejected(tmp_path):
    profile = "e2e-batcha-sec4"
    name = "e2e-batcha-skill"
    outside = tmp_path / "outside.txt"
    outside.write_text("OUTSIDE_SECRET", encoding="utf-8")
    skill_dir = _make_profile_skill(profile, name)
    try:
        os.symlink(outside, skill_dir / "references" / "link.txt")
        data, status = _get(
            f"/api/skills/content?name={urllib.parse.quote(name)}"
            "&file=references%2Flink.txt",
            profile=profile,
        )
        assert status in (400, 403), f"symlink should be rejected: {status} {data}"
        assert "OUTSIDE_SECRET" not in str(data)
    finally:
        shutil.rmtree(_state_dir() / "profiles" / profile, ignore_errors=True)


@requires_team
def test_skills_content_fifo_and_oversize_rejected():
    profile = "e2e-batcha-sec4"
    name = "e2e-batcha-skill"
    skill_dir = _make_profile_skill(profile, name)
    try:
        os.mkfifo(skill_dir / "references" / "pipe.txt")
        data, status = _get(
            f"/api/skills/content?name={urllib.parse.quote(name)}"
            "&file=references%2Fpipe.txt",
            profile=profile,
        )
        assert status in (400, 403, 415), f"FIFO should be rejected: {status} {data}"

        (skill_dir / "references" / "big.txt").write_bytes(b"B" * (1024 * 1024 + 64))
        data2, status2 = _get(
            f"/api/skills/content?name={urllib.parse.quote(name)}"
            "&file=references%2Fbig.txt",
            profile=profile,
        )
        assert status2 in (400, 413), f"oversize should be rejected: {status2} {data2}"
    finally:
        shutil.rmtree(_state_dir() / "profiles" / profile, ignore_errors=True)


@requires_team
def test_skills_content_malformed_paths_return_4xx_not_5xx():
    profile = "e2e-batcha-sec4"
    name = "e2e-batcha-skill"
    _make_profile_skill(profile, name)
    try:
        for bad in ["a%00b.txt", "..%2F..%2Fetc%2Fpasswd", "..%5C..%5Cetc%5Cpasswd"]:
            data, status = _get(
                f"/api/skills/content?name={urllib.parse.quote(name)}&file={bad}",
                profile=profile,
            )
            assert status in (400, 403, 404), f"{bad} -> {status} {data}"
            assert status != 500
    finally:
        shutil.rmtree(_state_dir() / "profiles" / profile, ignore_errors=True)


# ── 安全读取 helper 单测 ─────────────────────────────────────────────────

def test_safe_read_helper_rejects_symlink_hardlink_fifo_and_large(tmp_path):
    sfr = _mod()
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("OUTSIDE", encoding="utf-8")
    (root / "ok.txt").write_text("OK", encoding="utf-8")
    os.symlink(outside, root / "link.txt")
    os.link(outside, root / "hard.txt")
    os.mkfifo(root / "pipe.txt")

    ok = sfr.read_text_file(root, "ok.txt", max_bytes=1024)
    assert ok["content"] == "OK"
    assert ok["size"] == 2

    for bad in ("link.txt", "hard.txt", "pipe.txt", "../outside.txt", "/etc/passwd", "a\x00b"):
        with pytest.raises((ValueError, OSError)):
            sfr.read_text_file(root, bad, max_bytes=1024)

    with pytest.raises(ValueError):
        sfr.read_text_file(root, "ok.txt", max_bytes=1)


def test_safe_read_helper_detects_post_read_change(tmp_path, monkeypatch):
    sfr = _mod()
    root = tmp_path / "root"
    root.mkdir()
    target = root / "f.txt"
    target.write_text("hello", encoding="utf-8")

    real_fstat = os.fstat
    calls = {"n": 0}

    def fake_fstat(fd):
        st = real_fstat(fd)
        calls["n"] += 1
        if calls["n"] >= 2:
            return os.stat_result((
                st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid, st.st_gid,
                st.st_size + 1, st.st_atime, st.st_mtime, st.st_ctime,
            ))
        return st

    monkeypatch.setattr(sfr.os, "fstat", fake_fstat)
    with pytest.raises(ValueError, match="(?i)chang|mismatch|变化|不一致"):
        sfr.read_text_file(root, "f.txt", max_bytes=1024)


# ── 工作区读取加固 ───────────────────────────────────────────────────────

def test_workspace_read_rejects_hardlink_and_fifo(tmp_path):
    from api.workspace import read_file_content

    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("OUTSIDE", encoding="utf-8")
    os.link(outside, ws / "hard.txt")
    (ws / "ok.txt").write_text("workspace-ok", encoding="utf-8")

    result = read_file_content(ws, "ok.txt")
    assert result["content"] == "workspace-ok"

    with pytest.raises(ValueError):
        read_file_content(ws, "hard.txt")

    os.mkfifo(ws / "pipe.txt")
    with pytest.raises(ValueError):
        read_file_content(ws, "pipe.txt")


def test_workspace_read_preserves_in_root_symlink_to_regular_file(tmp_path):
    from api.workspace import read_file_content

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "real.txt").write_text("real-content", encoding="utf-8")
    os.symlink(ws / "real.txt", ws / "alias.txt")
    result = read_file_content(ws, "alias.txt")
    assert result["content"] == "real-content"
