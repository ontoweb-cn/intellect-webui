"""Settings: configurable dashboard_title for the title-bar brand."""

import json
import urllib.error
import urllib.request

from tests._pytest_port import BASE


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


def test_settings_default_dashboard_title():
    d, status = get("/api/settings")
    assert status == 200
    assert d.get("dashboard_title") == "Intellect Agent Harness"


def test_settings_dashboard_title_round_trip():
    try:
        d, status = post("/api/settings", {"dashboard_title": "My Harness"})
        assert status == 200
        assert d.get("dashboard_title") == "My Harness"
        d2, _ = get("/api/settings")
        assert d2.get("dashboard_title") == "My Harness"
    finally:
        post("/api/settings", {"dashboard_title": "Intellect Agent Harness"})


def test_settings_empty_dashboard_title_defaults():
    try:
        d, status = post("/api/settings", {"dashboard_title": ""})
        assert status == 200
        assert d.get("dashboard_title") == "Intellect Agent Harness"
    finally:
        post("/api/settings", {"dashboard_title": "Intellect Agent Harness"})


def test_index_titlebar_brand_and_context():
    with open("static/index.html", encoding="utf-8") as f:
        html = f.read()
    assert 'id="appTitlebarBrandTitle"' in html
    assert 'class="app-titlebar-brand"' in html
    assert 'class="app-titlebar-context"' in html
    assert 'id="titlebarTeamDisplay"' not in html
    assert 'id="settingsDashboardTitle"' in html
    start = html.index('id="settingsPanePreferences"')
    end = html.index('id="settingsPaneProviders"')
    prefs = html[start:end]
    assert "settingsDashboardTitle" in prefs


def test_apply_dashboard_title_in_panels_js():
    with open("static/panels.js", encoding="utf-8") as f:
        src = f.read()
    assert "function applyDashboardTitle" in src
    assert "appTitlebarBrandTitle" in src
