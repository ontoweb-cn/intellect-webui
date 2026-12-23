"""User profile API — display name and avatar stored under STATE_DIR."""

import json
import urllib.error
import urllib.request

import pytest

from tests._pytest_port import BASE


@pytest.fixture(autouse=True)
def _ensure_legacy_profile_config():
    """本模块断言 legacy 单用户 profile；每个用例前固定 members.enabled=false，避免受其他测试残留影响。"""
    try:
        from tests.conftest import TEST_STATE_DIR

        (TEST_STATE_DIR / "config.yaml").write_text(
            "members:\n  enabled: false\n", encoding="utf-8"
        )
    except OSError:
        pass
    yield


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read()), r.status


def post(path, body=None):
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read()), r.status
    except urllib.error.HTTPError as e:
        return json.loads(e.read()), e.code


def _multipart_avatar(body: bytes, content_type: str):
    req = urllib.request.Request(
        BASE + "/api/user/profile/avatar",
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read()), r.status
    except urllib.error.HTTPError as e:
        return json.loads(e.read()), e.code


_MIN_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
    b"\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_user_profile_get_legacy_defaults():
    d, status = get("/api/user/profile")
    assert status == 200
    assert d["mode"] == "legacy"
    assert d["profile_key"] == "local"
    assert d["username_editable"] is True
    assert d["has_avatar"] is False


def test_user_profile_display_name_round_trip():
    try:
        d, status = post("/api/user/profile", {"display_name": "Test User"})
        assert status == 200
        assert d["display_name"] == "Test User"
        assert d["stored_display_name"] == "Test User"
        d2, _ = get("/api/user/profile")
        assert d2["display_name"] == "Test User"
    finally:
        post("/api/user/profile", {"display_name": "User"})


def test_user_profile_avatar_upload_and_remove():
    boundary = "----WebUIBoundary7MA4YWxk"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="a.png"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode() + _MIN_PNG + f"\r\n--{boundary}--\r\n".encode()
    content_type = f"multipart/form-data; boundary={boundary}"

    try:
        d, status = _multipart_avatar(body, content_type)
        assert status == 200, d
        assert d["has_avatar"] is True
        assert d["avatar_url"]

        avatar_status = urllib.request.urlopen(BASE + d["avatar_url"], timeout=10).status
        assert avatar_status == 200

        d2, status2 = post("/api/user/profile", {"remove_avatar": True})
        assert status2 == 200
        assert d2["has_avatar"] is False
    finally:
        post("/api/user/profile", {"remove_avatar": True})


def test_user_profile_rejects_invalid_avatar():
    boundary = "----WebUIBoundaryBad"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="a.txt"\r\n'
        "Content-Type: text/plain\r\n\r\n"
        "not-an-image\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    d, status = _multipart_avatar(body, f"multipart/form-data; boundary={boundary}")
    assert status == 400
    assert "error" in d


def test_index_has_user_profile_menu():
    with open("static/index.html", encoding="utf-8") as f:
        html = f.read()
    assert 'id="userProfileMenu"' in html
    assert 'id="appTitlebarBrandTitle"' in html
    assert 'id="appTitlebarContext"' not in html  # class, not id
    assert 'class="app-titlebar-context"' in html
    assert 'id="memberAccountTeam"' not in html
    assert 'id="settingsPassword"' not in html
    assert 'id="btnDisableAuth"' not in html


def test_user_profile_js_wires_password_save():
    with open("static/user-profile.js", encoding="utf-8") as f:
        src = f.read()
    assert "_set_password" in src
    assert "userProfileDisableAuth" in src
    assert "disableAuth" in src
