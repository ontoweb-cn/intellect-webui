"""Hermes 批次 A · SEC-1：上传归档条目炸弹防护。

基线预期：无条目数/路径深度/重复项/符号链接拒绝，相关断言 FAIL。
"""
from __future__ import annotations

import io
import tarfile
import zipfile

import pytest

from api.upload import extract_archive


def _zip_with_dir_entries(count: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i in range(count):
            zf.writestr(f"d{i:05d}/", b"")
    return buf.getvalue()


def _zip_with_duplicates() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("same.txt", b"first")
        zf.writestr("same.txt", b"second")
    return buf.getvalue()


def _zip_with_deep_path() -> bytes:
    # 40 components > depth limit (32); total length also exceeds 1024.
    deep = "/".join(["d" * 10] * 40) + "/file.txt"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(deep, b"deep")
    return buf.getvalue()


def _zip_with_long_path() -> bytes:
    # depth 20 (<=32) but total path length ~1.2KB > 1024.
    long_path = "/".join(["d" * 60] * 20) + "/file.txt"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(long_path, b"long")
    return buf.getvalue()


def _zip_with_symlink_member() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link.txt")
        info.external_attr = (0o120777 << 16)
        zf.writestr(info, b"/etc/passwd")
    return buf.getvalue()


def _tar_with_member(kind: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        info = tarfile.TarInfo("special")
        info.type = kind
        if kind == tarfile.SYMTYPE:
            info.linkname = "/etc/passwd"
        elif kind == tarfile.LNKTYPE:
            info.linkname = "/etc/passwd"
        tf.addfile(info)
    return buf.getvalue()


def _tar_with_dir_entries(count: int) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for i in range(count):
            info = tarfile.TarInfo(f"d{i:05d}/")
            info.type = tarfile.DIRTYPE
            tf.addfile(info)
    return buf.getvalue()


def _dest_exists(workspace, stem="pkg"):
    return (workspace / stem).exists()


def test_archive_member_limit_default_constant_exists():
    import api.upload as upload

    assert getattr(upload, "_MAX_ARCHIVE_MEMBERS", None) == 10000


def test_zip_member_limit_env_override_rejected_and_cleaned(tmp_path, monkeypatch):
    monkeypatch.setenv("INTELLECT_WEBUI_MAX_ARCHIVE_MEMBERS", "10")
    archive = _zip_with_dir_entries(11)
    with pytest.raises(ValueError, match="(?i)member|条目|entry"):
        extract_archive(archive, "pkg.zip", tmp_path)
    assert not _dest_exists(tmp_path)


def test_tar_member_limit_env_override_rejected_and_cleaned(tmp_path, monkeypatch):
    monkeypatch.setenv("INTELLECT_WEBUI_MAX_ARCHIVE_MEMBERS", "10")
    archive = _tar_with_dir_entries(11)
    with pytest.raises(ValueError, match="(?i)member|条目|entry"):
        extract_archive(archive, "pkg.tar", tmp_path)
    assert not _dest_exists(tmp_path)


def test_duplicate_zip_entries_rejected(tmp_path):
    with pytest.raises(ValueError, match="(?i)duplicate|重复"):
        extract_archive(_zip_with_duplicates(), "pkg.zip", tmp_path)
    assert not _dest_exists(tmp_path)


def test_deep_and_long_zip_path_rejected(tmp_path):
    deep_ws = tmp_path / "deepws"
    deep_ws.mkdir()
    with pytest.raises(ValueError, match="(?i)depth|path|层级|深度|long|长"):
        extract_archive(_zip_with_deep_path(), "pkg.zip", deep_ws)
    assert not _dest_exists(deep_ws)

    long_ws = tmp_path / "longws"
    long_ws.mkdir()
    with pytest.raises(ValueError, match="(?i)depth|path|层级|深度|long|长"):
        extract_archive(_zip_with_long_path(), "pkg.zip", long_ws)
    assert not _dest_exists(long_ws)


def test_zip_symlink_member_rejected(tmp_path):
    with pytest.raises(ValueError, match="(?i)symlink|link|符号链接"):
        extract_archive(_zip_with_symlink_member(), "pkg.zip", tmp_path)
    assert not _dest_exists(tmp_path)


@pytest.mark.parametrize(
    "kind",
    [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE],
)
def test_tar_special_members_rejected(tmp_path, kind):
    with pytest.raises(ValueError):
        extract_archive(_tar_with_member(kind), "pkg.tar", tmp_path)
    assert not _dest_exists(tmp_path)


def test_per_member_quota_rejects_oversized_member(tmp_path, monkeypatch):
    monkeypatch.setenv("INTELLECT_WEBUI_MAX_ARCHIVE_MEMBER_MB", "1")
    payload = b"A" * (2 * 1024 * 1024)  # 2MB 高压缩比，zip 体积很小
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.txt", payload)
    with pytest.raises(ValueError, match="(?i)member|large|big|quota|大小|配额"):
        extract_archive(buf.getvalue(), "pkg.zip", tmp_path)
    assert not _dest_exists(tmp_path)


def test_valid_zip_and_tar_still_extract(tmp_path):
    zip_ws = tmp_path / "zipws"
    zip_ws.mkdir()
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("ok.txt", b"ok-zip")
    result = extract_archive(zbuf.getvalue(), "good.zip", zip_ws)
    assert result["extracted"] == 1
    assert (zip_ws / "good" / "ok.txt").read_text() == "ok-zip"

    tar_ws = tmp_path / "tarws"
    tar_ws.mkdir()
    tbuf = io.BytesIO()
    with tarfile.open(fileobj=tbuf, mode="w") as tf:
        data = b"ok-tar"
        info = tarfile.TarInfo("nested/ok.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    result2 = extract_archive(tbuf.getvalue(), "good.tar", tar_ws)
    assert result2["extracted"] == 1
    assert (tar_ws / "good" / "nested" / "ok.txt").read_text() == "ok-tar"
