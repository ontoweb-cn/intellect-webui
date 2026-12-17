#!/usr/bin/env python3
"""Generate hermès-batch-a archive fixtures for SEC-1 复现/验收。

用法：
  python tests/e2e-tests/fixtures/hermes-batch-a/make_archives.py <outdir>

注意：这些夹具只用于自动化断言（直接调用 extract_archive 或通过 R2 直传
multipart），不弹系统文件对话框。
"""
from __future__ import annotations

import io
import sys
import tarfile
import zipfile
from pathlib import Path


def build(outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)

    # 1) 大批目录条目 zip（默认上限 10000 边界）
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i in range(11):
            zf.writestr(f"d{i:05d}/", b"")
    (outdir / "hermes-batch-a-many-entries.zip").write_bytes(buf.getvalue())

    # 2) 重复条目 zip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("dup.txt", b"first")
        zf.writestr("dup.txt", b"second")
    (outdir / "hermes-batch-a-duplicate.zip").write_bytes(buf.getvalue())

    # 3) 深层嵌套长路径 zip
    deep = "/".join(["d" * 40] * 12) + "/file.txt"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(deep, b"deep")
    (outdir / "hermes-batch-a-deep.zip").write_bytes(buf.getvalue())

    # 4) 符号链接成员 zip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link.txt")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, b"/etc/passwd")
    (outdir / "hermes-batch-a-symlink.zip").write_bytes(buf.getvalue())

    # 5) 特殊成员 tar（symlink / hardlink / fifo / 设备）
    for label, kind in (
        ("symlink", tarfile.SYMTYPE),
        ("hardlink", tarfile.LNKTYPE),
        ("fifo", tarfile.FIFOTYPE),
        ("device", tarfile.CHRTYPE),
    ):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            info = tarfile.TarInfo("special")
            info.type = kind
            if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                info.linkname = "/etc/passwd"
            tf.addfile(info)
        (outdir / f"hermes-batch-a-{label}.tar").write_bytes(buf.getvalue())

    # 6) 正常样本（回归对照）
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ok.txt", b"ok-zip")
    (outdir / "hermes-batch-a-good.zip").write_bytes(buf.getvalue())

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        data = b"ok-tar"
        info = tarfile.TarInfo("nested/ok.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    (outdir / "hermes-batch-a-good.tar").write_bytes(buf.getvalue())


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    build(target)
    print(f"fixtures written to {target}")
