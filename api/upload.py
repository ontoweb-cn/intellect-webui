"""
Intellect Web UI -- File upload: multipart parser and upload handler.
"""
import mimetypes
import os
import re as _re
import email.parser
import tempfile
from pathlib import Path

from api.config import MAX_UPLOAD_BYTES, STATE_DIR

# Suffixes the STT endpoint will accept for temporary files.
# Restricting this prevents accidental or malicious use of non-audio
# suffixes that could confuse the transcription tool or leak info.
_STT_ALLOWED_SUFFIXES: frozenset[str] = frozenset({
    '.webm', '.mp3', '.wav', '.ogg', '.flac', '.m4a', '.opus',
    '.aac', '.wma', '.mp4', '.avi', '.mov', '.mkv', '.weba',
    '.oga', '.spx', '.amr', '.3gp', '.caf', '.aiff', '.aif',
})
from api.helpers import j, bad
from api.models import get_session
from api.workspace import safe_resolve_ws

_MAX_EXTRACTED_BYTES = 10 * MAX_UPLOAD_BYTES


def parse_multipart(rfile, content_type, content_length) -> tuple:
    import re as _re, email.parser as _ep
    m = _re.search(r'boundary=([^;\s]+)', content_type)
    if not m:
        raise ValueError('No boundary in Content-Type')
    boundary = m.group(1).strip('"').encode()
    raw = rfile.read(content_length)
    fields = {}
    files = {}
    delimiter = b'--' + boundary
    end_marker = b'--' + boundary + b'--'
    parts = raw.split(delimiter)
    for part in parts[1:]:
        stripped = part.lstrip(b'\r\n')
        if stripped.startswith(b'--'):
            break
        sep = b'\r\n\r\n' if b'\r\n\r\n' in part else b'\n\n'
        if sep not in part:
            continue
        header_raw, body = part.split(sep, 1)
        if body.endswith(b'\r\n'):
            body = body[:-2]
        elif body.endswith(b'\n'):
            body = body[:-1]
        header_text = header_raw.lstrip(b'\r\n').decode('utf-8', errors='replace')
        msg = _ep.HeaderParser().parsestr(header_text)
        disp = msg.get('Content-Disposition', '')
        name_m = _re.search(r'name="([^"]*)"', disp)
        file_m = _re.search(r'filename="([^"]*)"', disp)
        if not name_m:
            continue
        name = name_m.group(1)
        if file_m:
            files[name] = (file_m.group(1), body)
        else:
            fields[name] = body.decode('utf-8', errors='replace')
    return fields, files


def _sanitize_upload_name(filename: str) -> str:
    safe_name = _re.sub(r'[^\w.\-]', '_', Path(filename).name)[:200]
    if not safe_name or safe_name.strip('.') == '':
        raise ValueError('Invalid filename')
    return safe_name


def _attachment_root() -> Path:
    """Return the configured upload inbox root.

    Plain chat attachments are transient context for the agent, not project
    source files.  Keep them out of the active workspace by default while still
    allowing operators to move the inbox with INTELLECT_WEBUI_ATTACHMENT_DIR.
    """
    override = os.getenv('INTELLECT_WEBUI_ATTACHMENT_DIR', '').strip()
    if override:
        return Path(override).expanduser().resolve()
    return (STATE_DIR / 'attachments').resolve()


def _upload_destination(session_id: str, safe_name: str) -> Path:
    dest_dir = _session_attachment_dir(session_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = (dest_dir / safe_name).resolve()
    if not dest.is_relative_to(dest_dir):
        raise ValueError('Invalid upload destination')
    if dest.exists():
        stem = dest.stem
        suffix = dest.suffix
        for idx in range(1, 1000):
            candidate = (dest_dir / f'{stem}-{idx}{suffix}').resolve()
            if not candidate.is_relative_to(dest_dir):
                raise ValueError('Invalid upload destination')
            if not candidate.exists():
                return candidate
        raise ValueError('Too many uploads with the same filename')
    return dest


def _session_attachment_dir(session_id: str, *, root: Path | None = None) -> Path:
    root = (root or _attachment_root()).resolve()
    dest_dir = (root / _re.sub(r'[^\w.\-]', '_', str(session_id or 'session'))[:120]).resolve()
    if not dest_dir.is_relative_to(root):
        raise ValueError('Invalid attachment directory')
    return dest_dir


def handle_upload(handler):
    import traceback as _tb
    try:
        content_type = handler.headers.get('Content-Type', '')
        content_length = int(handler.headers.get('Content-Length', 0) or 0)
        if content_length > MAX_UPLOAD_BYTES:
            return j(handler, {'error': f'File too large (max {MAX_UPLOAD_BYTES//1024//1024}MB)'}, status=413)
        fields, files = parse_multipart(handler.rfile, content_type, content_length)
        session_id = fields.get('session_id', '')
        if 'file' not in files:
            return j(handler, {'error': 'No file field in request'}, status=400)
        filename, file_bytes = files['file']
        if not filename:
            return j(handler, {'error': 'No filename in upload'}, status=400)
        try:
            s = get_session(session_id)
        except KeyError:
            return j(handler, {'error': 'Session not found'}, status=404)
        safe_name = _sanitize_upload_name(filename)
        dest = _upload_destination(session_id, safe_name)
        dest.write_bytes(file_bytes)
        mime = mimetypes.guess_type(safe_name)[0] or 'application/octet-stream'
        return j(handler, {
            'filename': safe_name,
            'path': str(dest),
            'size': dest.stat().st_size,
            'mime': mime,
            'is_image': mime.startswith('image/'),
        })
    except ValueError as e:
        return j(handler, {'error': str(e)}, status=400)
    except Exception:
        print('[webui] upload error: ' + _tb.format_exc(), flush=True)
        return j(handler, {'error': 'Upload failed'}, status=500)


_MAX_ARCHIVE_MEMBERS = 10000
_MAX_ARCHIVE_PATH_LEN = 1024
_MAX_ARCHIVE_DEPTH = 32
_MAX_ARCHIVE_MEMBER_DEFAULT_MB = max(1, _MAX_EXTRACTED_BYTES // (1024 * 1024))


def _archive_member_limit() -> int:
    raw = os.environ.get('INTELLECT_WEBUI_MAX_ARCHIVE_MEMBERS', '')
    try:
        return max(1, int(raw)) if raw.strip() else _MAX_ARCHIVE_MEMBERS
    except (TypeError, ValueError):
        return _MAX_ARCHIVE_MEMBERS


def _archive_member_bytes_limit() -> int:
    raw = os.environ.get('INTELLECT_WEBUI_MAX_ARCHIVE_MEMBER_MB', '')
    try:
        mb = max(1, int(raw)) if raw.strip() else _MAX_ARCHIVE_MEMBER_DEFAULT_MB
    except (TypeError, ValueError):
        mb = _MAX_ARCHIVE_MEMBER_DEFAULT_MB
    return mb * 1024 * 1024


def _validate_archive_member_name(raw: str) -> tuple[str, bool]:
    """Validate an archive member path and return (normalized, is_dir_syntax)."""
    if not isinstance(raw, str) or not raw or '\x00' in raw:
        raise ValueError('Archive member path is empty or invalid')
    # Drive-letter absolute paths need a separator ("C:/x"); "a:b.txt" is a
    # valid POSIX filename and must not be misclassified as a Windows drive.
    if raw.startswith('/') or (
        len(raw) > 2
        and raw[0].isalpha()
        and raw[1] == ':'
        and raw[2] in ('/', '\\')
    ):
        raise ValueError(f'Archive member path is absolute: {raw}')
    if '\\' in raw:
        raise ValueError(f'Archive member path contains backslash: {raw}')
    if len(raw) > _MAX_ARCHIVE_PATH_LEN:
        raise ValueError(f'Archive member path is too long (max {_MAX_ARCHIVE_PATH_LEN}): {raw[:80]}...')
    is_dir_syntax = raw.endswith('/')
    parts = [p for p in raw.rstrip('/').split('/') if p not in ('', '.')]
    if any(p == '..' for p in parts):
        raise ValueError(f'Archive member path escapes destination: {raw}')
    if not parts:
        # Archives created with `tar -czf out.tgz .` include root directory
        # entries "." / "./". They are safe no-ops, not invalid paths.
        if all(p in ('', '.') for p in raw.split('/')):
            return '', True
        raise ValueError('Archive member path is empty or invalid')
    if len(parts) > _MAX_ARCHIVE_DEPTH:
        raise ValueError(
            f'Archive member path depth exceeds limit ({len(parts)} > {_MAX_ARCHIVE_DEPTH}): {raw[:80]}...'
        )
    return '/'.join(parts), is_dir_syntax


def extract_archive(file_bytes: bytes, filename: str, workspace: Path):
    """Extract a zip or tar archive into the workspace.

    Returns a dict with ``extracted`` (int), ``files`` (list[str]).
    Raises ValueError on zip-slip, unsupported format, or resource limits
    (member count, per-member size, duplicate/invalid paths, special members).
    """
    import zipfile, tarfile, io, shutil

    name = Path(filename).name
    stem = Path(filename).stem  # strip .zip / .tar.gz etc.

    if name.lower().endswith(('.zip',)):
        _mode = 'zip'
    elif name.lower().endswith(('.tar', '.tar.gz', '.tgz', '.tar.bz2', '.tbz2', '.tar.xz', '.txz')):
        _mode = 'tar'
    else:
        raise ValueError(f'Unsupported archive format: {filename}')

    member_limit = _archive_member_limit()
    member_bytes_limit = _archive_member_bytes_limit()

    # Pre-scan every member before touching the filesystem: count limits,
    # path policy, duplicate normalized paths, and special member types.
    if _mode == 'zip':
        _zip_plan = []
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            infos = zf.infolist()
            if len(infos) > member_limit:
                raise ValueError(
                    f'Archive has too many members ({len(infos)} > {member_limit} limit)'
                )
            seen_names = set()
            for info in infos:
                norm_name, is_dir_syntax = _validate_archive_member_name(info.filename)
                if norm_name:
                    if norm_name in seen_names:
                        raise ValueError(f'Archive contains duplicate entry: {norm_name}')
                    seen_names.add(norm_name)
                mode_bits = (info.external_attr >> 16) & 0o170000
                if mode_bits == 0o120000:
                    raise ValueError(f'Archive contains symlink member: {info.filename}')
                if mode_bits not in (0, 0o100000, 0o040000):
                    raise ValueError(f'Archive contains unsupported special member: {info.filename}')
                if info.is_dir() or is_dir_syntax:
                    continue
                if info.file_size > member_bytes_limit:
                    raise ValueError(
                        f'Archive member too large ({info.filename}: '
                        f'{info.file_size // (1024*1024)} MB > {member_bytes_limit // (1024*1024)} MB limit)'
                    )
                _zip_plan.append((info, norm_name))
    else:
        _tar_member_count = 0
        with tarfile.open(fileobj=io.BytesIO(file_bytes)) as tf:
            seen_names = set()
            for member in tf:
                _tar_member_count += 1
                if _tar_member_count > member_limit:
                    raise ValueError(
                        f'Archive has too many members (> {member_limit} limit)'
                    )
                if not (member.isfile() or member.isdir()):
                    raise ValueError(f'Archive contains special member: {member.name}')
                norm_name, is_dir_syntax = _validate_archive_member_name(member.name)
                if norm_name:
                    if norm_name in seen_names:
                        raise ValueError(f'Archive contains duplicate entry: {norm_name}')
                    seen_names.add(norm_name)
                if member.isfile() and member.size > member_bytes_limit:
                    raise ValueError(
                        f'Archive member too large ({member.name}: '
                        f'{member.size // (1024*1024)} MB > {member_bytes_limit // (1024*1024)} MB limit)'
                    )

    # Determine destination directory — use archive stem as folder name
    dest_dir = safe_resolve_ws(workspace, stem)
    # Avoid overwriting existing files by appending a suffix
    if dest_dir.exists():
        import string, random
        while dest_dir.exists():
            suffix = ''.join(random.choices(string.digits, k=3))
            dest_dir = dest_dir.with_name(stem + '_' + suffix)
    dest_dir.mkdir(parents=True, exist_ok=True)

    extracted_files = []
    total_extracted = 0
    dest_root = dest_dir.resolve()
    workspace_root = workspace.resolve()

    def _write_bounded(src, dst, member_label: str) -> None:
        nonlocal total_extracted
        member_bytes = 0
        while True:
            chunk = src.read(65536)
            if not chunk:
                break
            member_bytes += len(chunk)
            if member_bytes > member_bytes_limit:
                raise ValueError(
                    f'Archive member too large ({member_label} > '
                    f'{member_bytes_limit // (1024*1024)} MB limit)'
                )
            total_extracted += len(chunk)
            if total_extracted > _MAX_EXTRACTED_BYTES:
                raise ValueError(
                    f'Extraction too large (> '
                    f'{_MAX_EXTRACTED_BYTES // (1024*1024)} MB limit). '
                    f'Possible zip bomb.'
                )
            dst.write(chunk)

    try:
        if _mode == 'zip':
            # Re-verify the member count within the extraction loop (defense in depth).
            if len(_zip_plan) > member_limit:
                raise ValueError(f'Archive has too many members (> {member_limit} limit)')
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                for member, norm_name in _zip_plan:
                    member_path = (dest_dir / norm_name).resolve()
                    if not member_path.is_relative_to(dest_root):
                        raise ValueError(f'Zip-slip blocked: {member.filename}')
                    member_path.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(member) as src, open(member_path, 'wb') as dst:
                        _write_bounded(src, dst, member.filename)
                    extracted_files.append(str(member_path.relative_to(workspace_root)))

        elif _mode == 'tar':
            with tarfile.open(fileobj=io.BytesIO(file_bytes)) as tf:
                _seen_extract = 0
                for member in tf:
                    _seen_extract += 1
                    if _seen_extract > member_limit:
                        raise ValueError(f'Archive has too many members (> {member_limit} limit)')
                    if member.isdir():
                        continue
                    if not member.isfile():
                        raise ValueError(f'Archive contains special member: {member.name}')
                    norm_name, _ = _validate_archive_member_name(member.name)
                    if not norm_name:
                        continue
                    member_path = (dest_dir / norm_name).resolve()
                    if not member_path.is_relative_to(dest_root):
                        raise ValueError(f'Tar-slip blocked: {member.name}')
                    if member.size > member_bytes_limit:
                        raise ValueError(f'Archive member too large ({member.name})')
                    member_path.parent.mkdir(parents=True, exist_ok=True)
                    src_obj = tf.extractfile(member)
                    if src_obj:
                        with src_obj as src, open(member_path, 'wb') as dst:
                            _write_bounded(src, dst, member.name)
                    extracted_files.append(str(member_path.relative_to(workspace_root)))
    except Exception:
        # Clean up partially-extracted directory to avoid orphaned folders
        try:
            shutil.rmtree(dest_dir, ignore_errors=True)
        except Exception:
            pass
        raise

    return {'extracted': len(extracted_files), 'files': extracted_files, 'dest': str(dest_dir)}


def handle_upload_extract(handler):
    """Handle archive upload and extraction."""
    import traceback as _tb
    try:
        content_type = handler.headers.get('Content-Type', '')
        content_length = int(handler.headers.get('Content-Length', 0) or 0)
        if content_length > MAX_UPLOAD_BYTES:
            return j(handler, {'error': f'File too large (max {MAX_UPLOAD_BYTES//1024//1024}MB)'}, status=413)
        fields, files = parse_multipart(handler.rfile, content_type, content_length)
        session_id = fields.get('session_id', '')
        if 'file' not in files:
            return j(handler, {'error': 'No file field in request'}, status=400)
        filename, file_bytes = files['file']
        if not filename:
            return j(handler, {'error': 'No filename in upload'}, status=400)
        try:
            s = get_session(session_id)
        except KeyError:
            return j(handler, {'error': 'Session not found'}, status=404)
        session_dir = _session_attachment_dir(session_id)
        session_dir.mkdir(parents=True, exist_ok=True)
        result = extract_archive(file_bytes, filename, session_dir)
        return j(handler, {'ok': True, **result})
    except ValueError as e:
        return j(handler, {'error': str(e)}, status=400)
    except Exception:
        print('[webui] upload extract error: ' + _tb.format_exc(), flush=True)
        return j(handler, {'error': 'Archive extraction failed'}, status=500)


def handle_transcribe(handler):
    import traceback as _tb
    temp_path = None
    try:
        content_type = handler.headers.get('Content-Type', '')
        content_length = int(handler.headers.get('Content-Length', 0) or 0)
        if content_length > MAX_UPLOAD_BYTES:
            return j(handler, {'error': f'File too large (max {MAX_UPLOAD_BYTES//1024//1024}MB)'}, status=413)
        fields, files = parse_multipart(handler.rfile, content_type, content_length)
        if 'file' not in files:
            return j(handler, {'error': 'No file field in request'}, status=400)
        filename, file_bytes = files['file']
        if not filename:
            return j(handler, {'error': 'No filename in upload'}, status=400)
        safe_name = _sanitize_upload_name(filename)
        suffix = Path(safe_name).suffix or '.webm'
        if suffix not in _STT_ALLOWED_SUFFIXES:
            return j(handler, {'error': f'Audio format {suffix} is not supported'}, status=400)
        with tempfile.NamedTemporaryFile(prefix='webui-stt-', suffix=suffix, delete=False) as tmp:
            temp_path = tmp.name
            tmp.write(file_bytes)
        try:
            from tools.transcription_tools import transcribe_audio
        except ImportError:
            return j(handler, {'error': 'Speech-to-text is unavailable on this server'}, status=503)
        result = transcribe_audio(temp_path)
        if not result.get('success'):
            msg = str(result.get('error') or 'Transcription failed')
            status = 503 if 'unavailable' in msg.lower() or 'not configured' in msg.lower() else 400
            return j(handler, {'error': msg}, status=status)
        transcript = str(result.get('transcript') or '').strip()
        return j(handler, {'ok': True, 'transcript': transcript})
    except ValueError as e:
        return j(handler, {'error': str(e)}, status=400)
    except Exception:
        print('[webui] transcribe error: ' + _tb.format_exc(), flush=True)
        return j(handler, {'error': 'Transcription failed'}, status=500)
    finally:
        if temp_path:
            try:
                Path(temp_path).unlink(missing_ok=True)
            except Exception:
                pass
