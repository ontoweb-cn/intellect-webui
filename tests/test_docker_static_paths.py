"""Docker static asset path contract — index.html and STATIC_DIR must agree."""
from __future__ import annotations

import pathlib
import re
import subprocess
import time

import pytest

REPO = pathlib.Path(__file__).parent.parent
DOCKERFILE = (REPO / "Dockerfile").read_text(encoding="utf-8")
INDEX_HTML = (REPO / "static" / "index.html").read_text(encoding="utf-8")


def test_dockerfile_does_not_override_static_dir_to_webui():
    """Production Docker must serve bundled assets at /static/, matching index.html."""
    assert "INTELLECT_WEBUI_STATIC_DIR=webui" not in DOCKERFILE
    assert "cp -r /apptoo/static /apptoo/webui" not in DOCKERFILE


def test_index_html_uses_static_asset_prefix():
    """Shell page asset URLs must stay on the static/ prefix the server exposes."""
    assert 'href="static/' in INDEX_HTML
    assert 'src="static/' in INDEX_HTML
    assert 'href="webui/' not in INDEX_HTML
    assert 'src="webui/' not in INDEX_HTML


def test_static_boot_js_served_at_default_static_dir(tmp_path, monkeypatch):
    """With default STATIC_DIR=static, /static/boot.js must not 404."""
    import urllib.request

    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("INTELLECT_WEBUI_STATE_DIR", str(tmp_path / "home" / "webui"))
    monkeypatch.delenv("INTELLECT_WEBUI_STATIC_DIR", raising=False)

    port = 9131
    for candidate in range(9131, 9140):
        try:
            import socket

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", candidate))
            port = candidate
            break
        except OSError:
            continue

    monkeypatch.setenv("INTELLECT_WEBUI_PORT", str(port))
    monkeypatch.setenv("INTELLECT_WEBUI_HOST", "127.0.0.1")

    proc = subprocess.Popen(
        ["python3", str(REPO / "server.py")],
        cwd=str(REPO),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        url = f"http://127.0.0.1:{port}/static/boot.js"
        deadline = time.monotonic() + 15
        last_exc = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                pytest.fail("server exited before static asset probe")
            try:
                with urllib.request.urlopen(url, timeout=1) as resp:
                    assert resp.status == 200
                    return
            except Exception as exc:  # noqa: BLE001 — polling until ready
                last_exc = exc
                time.sleep(0.25)
        pytest.fail(f"timed out waiting for {url}: {last_exc}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_webui_static_dir_mismatch_returns_404_for_static_prefix(tmp_path, monkeypatch):
    """Regression: Docker previously set STATIC_DIR=webui while HTML still used static/."""
    import urllib.request

    webui_dir = REPO / "webui"
    if webui_dir.exists():
        pytest.skip("webui/ already present in workspace")

    monkeypatch.setenv("INTELLECT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("INTELLECT_WEBUI_STATE_DIR", str(tmp_path / "home" / "webui"))
    monkeypatch.setenv("INTELLECT_WEBUI_STATIC_DIR", "webui")

    port = 9141
    for candidate in range(9141, 9150):
        try:
            import socket

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", candidate))
            port = candidate
            break
        except OSError:
            continue

    monkeypatch.setenv("INTELLECT_WEBUI_PORT", str(port))
    monkeypatch.setenv("INTELLECT_WEBUI_HOST", "127.0.0.1")

    subprocess.run(
        ["cp", "-R", str(REPO / "static"), str(webui_dir)],
        check=True,
    )
    proc = subprocess.Popen(
        ["python3", str(REPO / "server.py")],
        cwd=str(REPO),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        url = f"http://127.0.0.1:{port}/static/boot.js"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                pytest.fail("server exited before mismatch probe")
            try:
                with urllib.request.urlopen(url, timeout=1) as resp:
                    assert resp.status == 404
                    return
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return
            except Exception:
                pass
            time.sleep(0.25)
        pytest.fail(f"expected 404 from {url}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        subprocess.run(["rm", "-rf", str(webui_dir)], check=False)
