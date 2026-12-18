"""Hardened file reads for skill linked files and workspace previews (SEC-4).

All reads go through an already-opened file descriptor:

* path components are validated (no absolute paths, ``..``, backslashes or NUL);
* directory traversal uses anchored ``openat`` with ``O_NOFOLLOW``;
* the final open uses ``O_NOFOLLOW | O_NONBLOCK``;
* ``fstat`` verifies regular file, ``st_nlink == 1`` and bounded size;
* a post-read ``fstat`` comparison detects replacement/truncation mid-read.

Failures are honest exceptions (``ValueError`` for policy/size/change,
``FileNotFoundError`` for missing paths) rather than silently reading a
mismatched file.
"""

from __future__ import annotations

import errno
import os
import re
import stat
from pathlib import Path

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
# Only drive-absolute paths ("C:/x", "C:\\x") are rejected; POSIX names such
# as "a:b.txt" are legal filenames and must not be mistaken for a drive path.
_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _validate_rel_path(rel_path: str) -> list[str]:
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise ValueError("Invalid file path")
    if "\x00" in rel_path:
        raise ValueError("Invalid file path")
    if "\\" in rel_path:
        raise ValueError("Invalid file path")
    if rel_path.startswith("/") or os.path.isabs(rel_path) or _DRIVE_RE.match(rel_path):
        raise ValueError("Invalid file path")
    parts: list[str] = []
    for part in rel_path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError("Invalid file path")
        if len(part) > 255:
            raise ValueError("File name too long")
        parts.append(part)
    if not parts:
        raise ValueError("Invalid file path")
    return parts


def _mapped(exc: OSError):
    if exc.errno in (errno.ELOOP, errno.EMLINK):
        raise ValueError("Symlink not allowed") from exc
    if exc.errno in (errno.ENOENT, errno.ENOTDIR):
        raise FileNotFoundError(str(exc.filename or "")) from exc
    raise ValueError("Cannot read file") from exc


def _read_fd_bounded(
    fd: int, max_bytes: int, errors: str, *, reject_hardlinks: bool = True
) -> dict:
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        raise ValueError("Not a regular file")
    if reject_hardlinks and st.st_nlink != 1:
        raise ValueError("Hard link rejected")
    if st.st_size > max_bytes:
        raise ValueError("File too large")

    chunks: list[bytes] = []
    total = 0
    while True:
        # Read one extra byte to detect growth past the limit.
        want = min(65536, max_bytes - total + 1)
        if want <= 0:
            break
        chunk = os.read(fd, want)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError("File too large")
        chunks.append(chunk)

    data = b"".join(chunks)
    post = os.fstat(fd)
    if (
        post.st_ino != st.st_ino
        or post.st_dev != st.st_dev
        or post.st_size != st.st_size
        or post.st_mtime_ns != st.st_mtime_ns
        or len(data) != st.st_size
    ):
        raise ValueError("File changed while reading")

    try:
        content = data.decode("utf-8", errors=errors)
    except UnicodeDecodeError as exc:
        raise ValueError("File is not valid UTF-8") from exc

    return {
        "content": content,
        "size": len(data),
        "lines": len(content.splitlines()),
    }


def read_text_file(
    anchor_dir,
    rel_path: str,
    *,
    max_bytes: int,
    errors: str = "strict",
    reject_hardlinks: bool = True,
) -> dict:
    """Read *rel_path* anchored at *anchor_dir* via fd-based checks."""
    parts = _validate_rel_path(rel_path)
    if not isinstance(max_bytes, int) or max_bytes < 0:
        raise ValueError("Invalid size limit")
    anchor = str(Path(anchor_dir).expanduser())
    try:
        dir_fd = os.open(anchor, os.O_RDONLY | _O_DIRECTORY)
    except OSError as exc:
        _mapped(exc)
    try:
        for part in parts[:-1]:
            try:
                next_fd = os.open(
                    part, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=dir_fd
                )
            except OSError as exc:
                _mapped(exc)
            os.close(dir_fd)
            dir_fd = next_fd
        try:
            fd = os.open(
                parts[-1], os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK, dir_fd=dir_fd
            )
        except OSError as exc:
            _mapped(exc)
        try:
            return _read_fd_bounded(
                fd, max_bytes, errors, reject_hardlinks=reject_hardlinks
            )
        finally:
            os.close(fd)
    finally:
        os.close(dir_fd)


def _fd_real_path(fd: int) -> str | None:
    """Best-effort real path for an open fd (macOS F_GETPATH / Linux procfs)."""
    try:
        import fcntl
        import sys

        if sys.platform == "darwin" and hasattr(fcntl, "fcntl"):
            buf = fcntl.fcntl(fd, 50, b"\x00" * 1024)  # F_GETPATH
            if isinstance(buf, bytes):
                raw = buf.split(b"\x00", 1)[0]
                if raw:
                    return os.fsdecode(raw)
        proc = f"/proc/self/fd/{fd}"
        if os.path.exists(proc):
            return os.path.realpath(os.readlink(proc))
    except Exception:
        return None
    return None


def read_text_file_abs(
    target, *, max_bytes: int, errors: str = "replace", anchor_dir=None
) -> dict:
    """Read an already-resolved absolute path with fd-level checks.

    When *anchor_dir* is supplied, the opened fd's real path is verified to
    stay inside that directory (detects parent-directory symlink swaps).
    """
    if not isinstance(max_bytes, int) or max_bytes < 0:
        raise ValueError("Invalid size limit")
    target_path = Path(target)
    if not target_path.is_absolute():
        raise ValueError("Invalid file path")
    try:
        fd = os.open(str(target_path), os.O_RDONLY | _O_NOFOLLOW | _O_NONBLOCK)
    except OSError as exc:
        _mapped(exc)
    try:
        if anchor_dir is not None:
            real = _fd_real_path(fd)
            if not real:
                # Fail closed: if we cannot resolve the opened fd's real path,
                # we cannot verify it stayed inside the workspace anchor.
                raise ValueError("Unable to verify file path")
            anchor_real = os.path.realpath(os.path.expanduser(str(anchor_dir)))
            try:
                if os.path.commonpath([anchor_real, os.path.realpath(real)]) != anchor_real:
                    raise ValueError("File path escapes workspace")
            except ValueError as exc:
                if str(exc) == "File path escapes workspace":
                    raise
                raise ValueError("File path escapes workspace") from exc
        return _read_fd_bounded(fd, max_bytes, errors)
    finally:
        os.close(fd)
