"""T4 (review G4): /api/providers/status (GET) and /api/providers/import (POST).

Route-level smoke tests with a fake handler; the heavy registry logic is
covered in test_provider_store.py.
"""

from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse


def test_get_provider_status_route(monkeypatch):
    import api.provider_store as ps
    import api.routes as routes

    monkeypatch.setattr(ps, "registry_status",
                        lambda: {"available": False, "import": {}})
    captured = {}

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["status"] = status
        captured["payload"] = payload

    with patch("api.routes.j", side_effect=fake_j):
        handled = routes.handle_get(
            SimpleNamespace(), urlparse("/api/providers/status")
        )

    assert handled is True
    assert captured["status"] == 200
    assert captured["payload"]["available"] is False


def test_post_provider_import_route(monkeypatch):
    import api.provider_store as ps
    import api.routes as routes

    monkeypatch.setattr(ps, "run_first_run_import",
                        lambda: {"attempted": True, "ok": True})
    monkeypatch.setattr(ps, "registry_status",
                        lambda: {"import": {"completed": True}})
    captured = {}
    handler = SimpleNamespace(headers={}, path="/api/providers/import")

    def fake_j(handler, payload, status=200, extra_headers=None):
        captured["status"] = status
        captured["payload"] = payload

    with patch("api.routes.read_body", return_value={}), \
            patch("api.routes.j", side_effect=fake_j):
        handled = routes.handle_post(handler, urlparse("/api/providers/import"))

    assert handled is True
    assert captured["status"] == 200
    assert captured["payload"]["ok"] is True
    assert captured["payload"]["status"]["import"]["completed"] is True
