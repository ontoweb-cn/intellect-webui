"""INS-1 / INS-2 regression tests: insights date range, member scope, cache metrics."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent


class FakeHandler:
    def __init__(self):
        self.status = None
        self.sent_headers = []
        self.body = bytearray()
        self.wfile = self
        self.headers = {}

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.sent_headers.append((name, value))

    def end_headers(self):
        pass

    def write(self, data):
        self.body.extend(data)

    def json_body(self):
        return json.loads(bytes(self.body).decode("utf-8"))


def _call(monkeypatch, tmp_path, entries, query):
    import api.routes as routes

    session_dir = tmp_path / "sessions"
    session_dir.mkdir(exist_ok=True)
    (session_dir / "_index.json").write_text(json.dumps(entries), encoding="utf-8")
    monkeypatch.setattr(routes, "SESSION_DIR", session_dir)
    handler = FakeHandler()
    routes._handle_insights(handler, SimpleNamespace(query=query))
    assert handler.status == 200
    return handler.json_body()


def _entry(ts, **kw):
    base = {
        "session_id": f"s-{int(ts)}-{kw.get('model', 'm')}",
        "created_at": ts,
        "updated_at": ts,
        "message_count": 1,
        "input_tokens": 100,
        "output_tokens": 10,
        "estimated_cost": 0.01,
        "model": "gpt-5",
    }
    base.update(kw)
    return base


def test_range_start_end_inclusive_calendar_days(monkeypatch, tmp_path):
    # 2026-05-01 .. 2026-05-03 inclusive
    in1 = time.mktime((2026, 5, 1, 0, 0, 1, 0, 0, -1))
    in2 = time.mktime((2026, 5, 3, 23, 59, 59, 0, 0, -1))
    before = time.mktime((2026, 4, 30, 23, 59, 59, 0, 0, -1))
    after = time.mktime((2026, 5, 4, 0, 0, 1, 0, 0, -1))
    entries = [_entry(before), _entry(in1), _entry(in2), _entry(after)]
    data = _call(monkeypatch, tmp_path, entries, "start=2026-05-01&end=2026-05-03")
    assert data["period_mode"] == "range"
    assert data["range_start"] == "2026-05-01"
    assert data["range_end"] == "2026-05-03"
    assert data["period_days"] == 3
    assert [row["date"] for row in data["daily_tokens"]] == ["2026-05-01", "2026-05-02", "2026-05-03"]
    assert data["total_sessions"] == 2
    assert data["timezone"]


def test_invalid_range_falls_back_to_days(monkeypatch, tmp_path):
    now = time.time()
    entries = [_entry(now)]
    for query in (
        "days=7&start=2026-05-01",  # unpaired
        "days=7&start=bad&end=2026-05-03",
        "days=7&start=2026-05-05&end=2026-05-01",  # reversed
        "days=7&start=2000-01-01&end=2026-05-01",  # too long
    ):
        data = _call(monkeypatch, tmp_path, entries, query)
        assert data["period_mode"] == "days", query
        assert data["period_days"] == 7, query
        assert data["range_start"] is None and data["range_end"] is None
        assert len(data["daily_tokens"]) == 7


def test_cache_metrics_and_prompt_denominator(monkeypatch, tmp_path):
    now = time.time()
    entries = [
        _entry(now, input_tokens=100, output_tokens=20, cache_read_tokens=300, cache_write_tokens=50),
        _entry(now, input_tokens=200, output_tokens=30, cache_read_tokens=100, cache_write_tokens=50),
    ]
    data = _call(monkeypatch, tmp_path, entries, "days=7")
    assert data["total_input_tokens"] == 300
    assert data["total_cache_read_tokens"] == 400
    assert data["total_cache_write_tokens"] == 100
    # prompt = input + cache_read + cache_write (team log口径)
    assert data["total_prompt_tokens"] == 800
    assert data["cache_hit_percent"] == 50.0
    model = data["models"][0]
    assert model["cache_read_tokens"] == 400
    assert model["cache_write_tokens"] == 100
    assert model["prompt_tokens"] == 800
    assert model["cache_hit_percent"] == 50.0
    assert model["total_tokens"] == 350  # input + output unchanged for compatibility


def test_member_scope_applied_before_aggregation(monkeypatch, tmp_path):
    now = time.time()
    entries = [
        _entry(now, session_id="a", member_id="m1", input_tokens=100),
        _entry(now, session_id="b", member_id="m2", input_tokens=900),
    ]
    calls = []
    import api.session_visibility as vis

    def fake_scope(rows):
        calls.append(len(rows))
        return [r for r in rows if r.get("member_id") == "m1"]

    monkeypatch.setattr(vis, "apply_member_scope_to_session_rows", fake_scope)
    data = _call(monkeypatch, tmp_path, entries, "days=7")
    assert calls == [2]
    assert data["total_sessions"] == 1
    assert data["total_input_tokens"] == 100


def test_frontend_custom_range_and_cache_metrics():
    panels = (REPO / "static" / "panels.js").read_text(encoding="utf-8")
    html = (REPO / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="insightsStart"' in html and 'id="insightsEnd"' in html
    assert "/api/insights?start=" in panels
    assert "/api/insights?days=${period}" in panels  # legacy path kept
    assert "total_cache_read_tokens" in panels
    assert "cache_hit_percent" in panels
    assert "Cache hit rate" in panels
    assert "period_mode === 'range'" in panels
