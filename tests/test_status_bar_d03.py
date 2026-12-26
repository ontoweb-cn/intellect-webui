"""D-03 WebUI status bar: field contract, member preferences, frontend harness."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests._pytest_port import BASE

REPO = Path(__file__).resolve().parents[1]
STATIC = REPO / "static"
NODE = shutil.which("node")


@pytest.fixture(autouse=True)
def _legacy_profile_and_clean_status_bar():
    """Pin legacy profile for live API tests and reset stored status bar prefs."""
    try:
        from tests.conftest import TEST_STATE_DIR

        (TEST_STATE_DIR / "config.yaml").write_text(
            "members:\n  enabled: false\n", encoding="utf-8"
        )
    except Exception:
        pass
    try:
        _post_json("/api/user/profile/preferences", {"display": {"status_bar": {"fields": []}}})
    except Exception:
        pass
    yield
    try:
        _post_json("/api/user/profile/preferences", {"display": {"status_bar": {"fields": []}}})
    except Exception:
        pass


def _get_json(path):
    import urllib.request

    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.loads(r.read()), r.status


def _post_json(path, body):
    import urllib.error
    import urllib.request

    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read()), r.status
    except urllib.error.HTTPError as e:
        return json.loads(e.read()), e.code


# ── Backend contract ────────────────────────────────────────────────────────


def test_status_bar_field_contract_constants():
    from api.status_bar import (
        STATUS_BAR_FIELD_ORDER,
        WEBUI_DEFAULT_FIELDS,
        WEBUI_OPT_IN_FIELDS,
        WEBUI_SUPPORTED_FIELDS,
    )

    assert WEBUI_DEFAULT_FIELDS == [
        "model",
        "duration",
        "context_pct",
        "cache_hit",
        "tps",
        "latency",
        "context_detail",
        "bg_tasks",
        "queue_depth",
    ]
    assert WEBUI_OPT_IN_FIELDS == ["total_tokens", "git_branch"]
    assert "vim_mode" not in WEBUI_SUPPORTED_FIELDS
    assert "total_tokens" not in WEBUI_DEFAULT_FIELDS
    assert "git_branch" not in WEBUI_DEFAULT_FIELDS
    # Supported list is in canonical TUI order (filter only, never reorder).
    canonical = [f for f in STATUS_BAR_FIELD_ORDER if f in set(WEBUI_SUPPORTED_FIELDS)]
    assert WEBUI_SUPPORTED_FIELDS == canonical


def test_status_bar_resolve_precedence_and_unknown_preservation():
    from api.status_bar import WEBUI_DEFAULT_FIELDS, resolve_status_bar_preferences

    default = resolve_status_bar_preferences([], [])
    assert default["source"] == "default"
    assert default["effective_fields"] == WEBUI_DEFAULT_FIELDS
    assert default["saved_fields"] == []

    member = resolve_status_bar_preferences(
        ["latency", "model", "future_field", "cache_hit"], ["git_branch", "model"]
    )
    assert member["source"] == "member"
    assert member["saved_fields"] == ["latency", "model", "future_field", "cache_hit"]
    # Fixed canonical order despite raw order; unknown does not render.
    assert member["effective_fields"] == ["model", "cache_hit", "latency"]

    config = resolve_status_bar_preferences([], ["git_branch", "model"])
    assert config["source"] == "config"
    assert config["effective_fields"] == ["model", "git_branch"]

    only_unknown = resolve_status_bar_preferences(["future_field"], [])
    assert only_unknown["source"] == "member"
    assert only_unknown["saved_fields"] == ["future_field"]
    assert only_unknown["effective_fields"] == []


def test_status_bar_config_fallback_reads_yaml(monkeypatch):
    from api import config as cfg
    from api.status_bar import load_config_status_bar_fields

    monkeypatch.setattr(cfg, "_get_config_path", lambda: Path("/tmp/fake-config.yaml"))
    monkeypatch.setattr(
        cfg,
        "_load_yaml_config_file",
        lambda _p: {"display": {"status_bar": {"fields": ["git_branch", " model ", 3]}}},
    )
    assert load_config_status_bar_fields() == ["git_branch", "model"]

    monkeypatch.setattr(cfg, "_load_yaml_config_file", lambda _p: {"display": {}})
    assert load_config_status_bar_fields() == []
    monkeypatch.setattr(cfg, "_load_yaml_config_file", lambda _p: {"display": {"status_bar": {"fields": "model"}}})
    assert load_config_status_bar_fields() == []


def test_status_bar_sanitize_limits_and_types():
    from api.status_bar import MAX_FIELD_NAME_LEN, MAX_FIELDS, sanitize_status_bar_fields

    assert sanitize_status_bar_fields("model") == []
    assert sanitize_status_bar_fields([" model ", "", "model", 1, None, "x" * (MAX_FIELD_NAME_LEN + 1)]) == ["model"]
    many = [f"f{i}" for i in range(MAX_FIELDS + 5)]
    assert len(sanitize_status_bar_fields(many)) == MAX_FIELDS


# ── Live API: member profile preferences ────────────────────────────────────


def test_status_bar_preferences_api_round_trip_and_reset():
    d, status = _get_json("/api/user/profile/preferences")
    assert status == 200
    assert d["profile_key"] == "local"
    assert d["source"] == "default"
    assert d["saved_fields"] == []
    assert d["effective_fields"] == d["default_fields"]

    d, status = _post_json(
        "/api/user/profile/preferences",
        {
            "display": {
                "status_bar": {
                    "fields": ["latency", "model", "unknown_future_field", "model", " total_tokens "]
                }
            }
        },
    )
    assert status == 200, d
    assert d["ok"] is True
    assert d["source"] == "member"
    assert d["saved_fields"] == ["latency", "model", "unknown_future_field", "total_tokens"]
    assert d["effective_fields"] == ["model", "total_tokens", "latency"]
    assert d["display"]["status_bar"]["fields"] == d["saved_fields"]

    d2, status2 = _get_json("/api/user/profile/preferences")
    assert status2 == 200
    assert d2["saved_fields"] == d["saved_fields"]
    assert d2["effective_fields"] == ["model", "total_tokens", "latency"]

    # Shorthand body `fields` is accepted too.
    d3, status3 = _post_json("/api/user/profile/preferences", {"fields": []})
    assert status3 == 200
    assert d3["source"] == "default"
    assert d3["saved_fields"] == []
    assert d3["effective_fields"] == d3["default_fields"]


def test_status_bar_preferences_api_rejects_invalid_body():
    d, status = _post_json(
        "/api/user/profile/preferences",
        {"display": {"status_bar": {"fields": "model"}}},
    )
    assert status == 400
    assert "error" in d

    d2, status2 = _post_json("/api/user/profile/preferences", {})
    assert status2 == 400
    assert "error" in d2

    # Invalid body does not clobber an already stored valid preference.
    ok, status3 = _post_json("/api/user/profile/preferences", {"fields": ["model", "latency"]})
    assert status3 == 200
    _post_json("/api/user/profile/preferences", {"fields": "bad"})
    after, _ = _get_json("/api/user/profile/preferences")
    assert after["saved_fields"] == ["model", "latency"]


def test_status_bar_preferences_member_isolation_and_auth(monkeypatch):
    import api.auth as auth
    import api.user_profile as up

    stores = {}
    bodies = {}
    responses = {}
    errors = []

    monkeypatch.setattr(up, "resolve_profile_key", lambda h, p: h.key)
    monkeypatch.setattr(up, "_load_profile_data", lambda k: json.loads(json.dumps(stores.get(k, {}))))
    monkeypatch.setattr(up, "_save_profile_data", lambda k, data: stores.__setitem__(k, data))
    monkeypatch.setattr(up, "read_body", lambda h: bodies.get(h.key))
    monkeypatch.setattr(up, "j", lambda h, obj: responses.setdefault(h.key, []).append(obj))
    monkeypatch.setattr(up, "bad", lambda h, msg, status=400: errors.append((h.key, msg, status)))
    monkeypatch.setattr(up, "load_config_status_bar_fields", lambda: [])
    monkeypatch.setattr(
        auth,
        "build_login_context",
        lambda h, p: {"mode": "multi_user", "actor_member_id": h.member},
    )

    m1 = SimpleNamespace(key="member-a", member="a")
    m2 = SimpleNamespace(key="member-b", member="b")
    bodies[m1.key] = {"fields": ["latency", "model", "shared_unknown"]}
    bodies[m2.key] = {"fields": ["git_branch", "model"]}

    assert up._post_status_bar_preferences(m1, None) is True
    assert up._post_status_bar_preferences(m2, None) is True
    assert stores["member-a"]["preferences"]["display"]["status_bar"]["fields"] == [
        "latency",
        "model",
        "shared_unknown",
    ]
    assert stores["member-b"]["preferences"]["display"]["status_bar"]["fields"] == ["git_branch", "model"]
    assert responses["member-a"][-1]["effective_fields"] == ["model", "latency"]
    assert responses["member-b"][-1]["effective_fields"] == ["model", "git_branch"]

    unauth = SimpleNamespace(key="anon", member=None)
    bodies[unauth.key] = {"fields": ["model"]}
    assert up._post_status_bar_preferences(unauth, None) is True
    assert errors == [("anon", "Not authenticated", 401)]
    assert "anon" not in stores


# ── Static wiring contracts ─────────────────────────────────────────────────


def test_status_bar_html_css_wiring():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")

    # Composer footer no longer hosts a status bar; transient status is a
    # fixed-size dot + an sr-only live region that does not affect layout.
    assert 'id="composerStatusBar"' not in html
    assert 'id="composerActivityDot"' in html
    assert 'id="composerStatus"' in html
    assert 'class="composer-status sr-only"' in html
    assert 'role="status"' in html and 'aria-live="polite"' in html
    assert html.index("static/status-bar.js") < html.index("static/boot.js")
    assert 'id="composerMobileStatusSection"' in html
    assert 'id="composerMobileStatusRows"' in html
    assert 'id="statusBarFieldChips"' in html
    assert 'id="btnResetStatusBarFields"' in html
    assert 'data-i18n="settings_label_status_bar_fields"' in html
    assert 'data-i18n="settings_desc_status_bar_fields"' in html
    assert "Workspace Status panel" in html
    assert 'onclick="resetStatusBarFields()"' in html

    # Workspace Status tab + panel wiring.
    for token in (
        'id="workspaceStatusTab"',
        'aria-controls="workspaceStatusPanel"',
        'aria-controls="workspaceArtifacts"',
        'id="workspaceStatusDot"',
        'id="workspacePanelEdgeDot"',
        'id="composerWorkspaceDot"',
        'id="workspaceStatusPanel"',
        'id="workspaceStatusActivityIndicator"',
        'id="workspaceStatusActivityText"',
        'id="workspaceStatusActivityMeta"',
        'id="workspaceStatusActivityEvents"',
        'id="workspaceStatusRows"',
        'id="workspaceStatusEmpty"',
        'id="workspaceStatusFooter"',
        'data-i18n="workspace_tab_status"',
        'data-i18n="status_section_activity"',
        'data-i18n="status_section_metrics"',
        'data-i18n="status_empty_metrics"',
        'data-i18n="status_configure_fields"',
        'data-i18n-aria-label="status_configure_fields"',
        'onclick="openWorkspaceStatusTab()"',
    ):
        assert token in html, token

    for token in (
        ".workspace-status",
        ".workspace-status-row",
        ".workspace-status-indicator",
        ".workspace-status-dot",
        ".composer-activity-dot",
        '.rightpanel[data-active-tab="status"]',
        ".workspace-panel-tab",
        ".composer-mobile-status-section",
        ".composer-mobile-status-row",
    ):
        assert token in css, token
    for removed in (
        ".composer-statusbar",
        ".composer-status-slot-hidden",
        ".status-bar-explicit",
        ".ctx-detail-off",
    ):
        assert removed not in css, removed
    # Dynamic activity text must not carry a static data-i18n attribute, or
    # applyLocaleToDOM() would overwrite an active status with localized "Idle".
    assert 'data-i18n="status_activity_idle"' not in html


def test_status_bar_hook_wiring():
    messages = (STATIC / "messages.js").read_text(encoding="utf-8")
    ui = (STATIC / "ui.js").read_text(encoding="utf-8")
    sessions = (STATIC / "sessions.js").read_text(encoding="utf-8")
    boot = (STATIC / "boot.js").read_text(encoding="utf-8")
    workspace = (STATIC / "workspace.js").read_text(encoding="utf-8")
    statusbar = (STATIC / "status-bar.js").read_text(encoding="utf-8")

    assert "_recordStatusBarMetering(d, activeSid)" in messages
    assert messages.count("_scheduleStatusBarRender") >= 2
    assert "_statusBarQueueDepth" in ui
    assert ui.count("_scheduleStatusBarRender") >= 3
    assert sessions.count("_resetStatusBarSessionState") >= 3
    assert "_initStatusBarPrefs" in boot
    assert "_onWorkspacePanelVisibilityChange" in boot

    assert "window._onWorkspaceStatusTabShown" in workspace
    assert "window._onWorkspaceStatusTabHidden" in workspace
    assert "function openWorkspaceStatusTab" in workspace
    assert "function _initWorkspacePanelTabKeyboard" in workspace
    assert "WORKSPACE_PANEL_TABS = ['files', 'artifacts', 'status']" in workspace
    # P2 decoupling: Ctrl+` panel toggle is pure UI navigation and must not be
    # blocked while a turn is streaming.
    assert "e.key==='`'&&(e.metaKey||e.ctrlKey)&&!S.busy" not in boot
    assert "e.key==='`'&&(e.metaKey||e.ctrlKey)" in boot
    assert "_onWorkspaceStatusTabShown" in statusbar
    assert "function _setComposerActivity" in statusbar
    assert "function _statusBarWorkspaceVisible" in statusbar
    assert "function _statusBarPanelRendered" in statusbar
    assert "addEventListener('resize'" in statusbar
    assert "window._setComposerActivity" in ui
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    assert "window._renderWorkspaceActivity" in i18n
    assert "function _initComposerDropdownResizeObserver" in ui
    assert "new ResizeObserver(schedule)" in ui
    assert "'.composer-footer','.composer-left','.rightpanel'" in ui
    for fn in ("_positionModelDropdown", "_positionReasoningDropdown", "_positionToolsetsDropdown", "_positionProfileDropdown", "_positionComposerWsDropdown", "_positionComposerRagDropdown"):
        assert fn in ui, fn

    # Timer-based status stays seq-guarded; bare clear timeouts are gone.
    assert "{ttl: 3000}" in messages
    assert "setTimeout(()=>setComposerStatus(''),3000)" not in messages
    assert "setTimeout(()=>setComposerStatus(''),4000)" not in messages


def test_status_bar_i18n_keys_and_parity():
    i18n = (STATIC / "i18n.js").read_text(encoding="utf-8")
    keys = [
        "status_bar_label",
        "workspace_tab_status",
        "status_section_activity",
        "status_activity_idle",
        "status_activity_updated_at",
        "status_section_metrics",
        "status_empty_metrics",
        "status_configure_fields",
        "settings_label_status_bar_fields",
        "settings_desc_status_bar_fields",
        "settings_status_bar_reset",
        "status_bar_min_one_field",
        "status_bar_save_failed",
        "status_field_model",
        "status_field_total_tokens",
        "status_field_duration",
        "status_field_context_pct",
        "status_field_cache_hit",
        "status_field_tps",
        "status_field_latency",
        "status_field_context_detail",
        "status_field_bg_tasks",
        "status_field_queue_depth",
        "status_field_git_branch",
        "status_cache_hit_fmt",
        "status_latency_ms_fmt",
        "status_latency_s_fmt",
        "status_tps_fmt",
        "status_total_tokens_fmt",
        "status_git_branch_fmt",
        "status_bg_tasks_fmt",
        "status_queue_fmt",
    ]
    for key in keys:
        matches = len(re.findall(rf"^\s+{re.escape(key)}:", i18n, re.MULTILINE))
        assert matches >= 12, f"{key} should exist in all 12 locales, found {matches}"


# ── Node VM frontend harness ────────────────────────────────────────────────


_HARNESS_PRELUDE = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const src = fs.readFileSync(process.argv[process.argv.length - 1], 'utf8');
function eqDeep(actual, expected, msg) {
  const norm = JSON.parse(JSON.stringify(actual));
  const target = JSON.parse(JSON.stringify(expected));
  if (msg === undefined) assert.deepStrictEqual(norm, target);
  else assert.deepStrictEqual(norm, target, msg);
}

function makeClassList(node) {
  const set = new Set();
  return {
    add(...xs) { xs.forEach(x => set.add(x)); sync(); },
    remove(...xs) { xs.forEach(x => set.delete(x)); sync(); },
    toggle(x, force) {
      const on = force === undefined ? !set.has(x) : !!force;
      if (on) set.add(x); else set.delete(x);
      sync();
      return on;
    },
    contains(x) { return set.has(x); },
    _set: set,
  };
  function sync() { node._className = Array.from(set).join(' '); }
}

function makeNode(tag, id) {
  const node = {
    tagName: String(tag || 'DIV').toUpperCase(),
    id: id || '',
    children: [],
    attributes: {},
    style: {},
    hidden: false,
    title: '',
    _textContent: '',
    _className: '',
  };
  node.classList = makeClassList(node);
  Object.defineProperty(node, 'className', {
    get() { return node._className; },
    set(v) {
      node._className = String(v || '');
      node.classList._set.clear();
      node._className.split(/\s+/).filter(Boolean).forEach(c => node.classList._set.add(c));
    },
  });
  Object.defineProperty(node, 'textContent', {
    get() { return node._textContent; },
    set(v) { node._textContent = String(v == null ? '' : v); },
  });
  node.setAttribute = (k, v) => { node.attributes[k] = String(v); };
  node.getAttribute = (k) => (k in node.attributes ? node.attributes[k] : null);
  node.appendChild = (child) => { node.children.push(child); return child; };
  node.removeChild = (child) => {
    const i = node.children.indexOf(child);
    if (i >= 0) node.children.splice(i, 1);
    return child;
  };
  Object.defineProperty(node, 'firstChild', { get() { return node.children[0] || null; } });
  return node;
}

const byId = {};
function reg(tag, id) {
  const n = makeNode(tag, id);
  byId[id] = n;
  return n;
}
const rightpanel = makeNode('aside');
rightpanel.dataset = { activeTab: 'status' };
const panelStyle = { display: 'flex', visibility: 'visible', position: 'relative' };
function getComputedStyle(el) {
  if (el === rightpanel) return panelStyle;
  return { display: '', visibility: '', position: '' };
}
const rows = reg('div', 'workspaceStatusRows');
const empty = reg('div', 'workspaceStatusEmpty');
const statusPanel = reg('div', 'workspaceStatusPanel');
const activityText = reg('span', 'workspaceStatusActivityText');
const activityIndicator = reg('span', 'workspaceStatusActivityIndicator');
const activityMeta = reg('div', 'workspaceStatusActivityMeta');
const activityEvents = reg('div', 'workspaceStatusActivityEvents');
const activityDot = reg('button', 'composerActivityDot');
activityDot.hidden = true; // matches hidden attribute in index.html
const composerStatusEl = reg('span', 'composerStatus');
const statusTabDot = reg('span', 'workspaceStatusDot');
statusTabDot.hidden = true;
const edgeDot = reg('span', 'workspacePanelEdgeDot');
edgeDot.hidden = true;
const composerWorkspaceDot = reg('span', 'composerWorkspaceDot');
composerWorkspaceDot.hidden = true;
activityText.textContent = 'Idle';
empty.hidden = true;
statusPanel.hidden = true;
const mobileSection = reg('div', 'composerMobileStatusSection');
const mobileRows = reg('div', 'composerMobileStatusRows');
const chips = reg('div', 'statusBarFieldChips');
const ctxWrap = reg('div', 'ctxIndicatorWrap');
const mobileCtx = reg('div', 'composerMobileContextAction');
const modelWrap = reg('div', 'composerModelWrap');
const bgBadge = reg('span', 'bgBadge');
const queuePill = reg('button', 'queuePill');
const modelSelect = reg('select', 'modelSelect');
modelSelect.value = '';

const document = {
  hidden: false,
  documentElement: { dataset: { workspacePanel: 'open' } },
  getElementById(id) { return byId[id] || null; },
  querySelector(sel) {
    if (sel === '.rightpanel') return rightpanel;
    return null;
  },
  querySelectorAll(selector) {
    const out = [];
    selector.split(',').map(s => s.trim()).forEach(sel => {
      const m = /^#([A-Za-z0-9_-]+)$/.exec(sel);
      if (m && byId[m[1]]) out.push(byId[m[1]]);
      if (sel === '.composer-model-wrap' && byId.composerModelWrap) out.push(byId.composerModelWrap);
    });
    return out;
  },
  createElement(tag) { return makeNode(tag); },
};

const lsData = {};
const localStorage = {
  getItem(k) { return Object.prototype.hasOwnProperty.call(lsData, k) ? lsData[k] : null; },
  setItem(k, v) { lsData[k] = String(v); },
  removeItem(k) { delete lsData[k]; },
};

const toasts = [];
function showToast(msg) { toasts.push(String(msg)); }
function _fmtTokens(n) {
  n = Number(n);
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k';
  return String(n);
}
const apiCalls = [];
let apiHandler = async (path, opts) => ({ display: { status_bar: { fields: [] } }, saved_fields: [], effective_fields: [], source: 'default' });
async function api(path, opts) {
  apiCalls.push({ path, opts: opts || {} });
  return apiHandler(path, opts || {});
}

const S = { session: {}, lastUsage: {}, lastMetering: {} };
const window = {
  _statusBarQueueDepth: 0,
  addEventListener() {},
};
let nextIntervalId = 1;
const activeIntervals = new Map();
const clearedIntervals = [];
function setIntervalStub(fn, ms) {
  const id = nextIntervalId++;
  activeIntervals.set(id, { fn, ms });
  return id;
}
function clearIntervalStub(id) {
  activeIntervals.delete(id);
  clearedIntervals.push(id);
}
const sandbox = {
  window, document, localStorage, S, api, showToast, _fmtTokens, getComputedStyle,
  requestAnimationFrame: (cb) => { cb(); return 1; },
  setInterval: setIntervalStub, clearInterval: clearIntervalStub,
  setTimeout, clearTimeout, console,
  Date, Math, Number, String, Array, Object, Set, Map, JSON, Promise, encodeURIComponent,
  _bgActiveTasks: new Set(),
};
sandbox.globalThis = sandbox;
sandbox.window.document = document;
sandbox.document.addEventListener = undefined;
vm.createContext(sandbox);
vm.runInContext(src, sandbox, { filename: 'status-bar.js' });
const sb = sandbox._statusBar;
assert(sb && typeof sb.render === 'function', 'status-bar exports missing');
"""


def _run_node(body: str):
    assert NODE, "node is required for D-03 frontend harness tests"
    script = _HARNESS_PRELUDE + "\n" + body
    proc = subprocess.run(
        [NODE, "-e", script, str(STATIC / "status-bar.js")],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"node harness failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc.stdout


def test_status_bar_frontend_format_helpers():
    _run_node(r"""
assert.strictEqual(sb.formatDuration(0), '00:00');
assert.strictEqual(sb.formatDuration(65), '01:05');
assert.strictEqual(sb.formatDuration(3661), '1:01:01');
assert.strictEqual(sb.formatLatency(500), '500 ms');
assert.strictEqual(sb.formatLatency(1500), '1.5 s');
assert.strictEqual(sb.formatLatency(-1), '');
assert.strictEqual(sb.formatLatency(null), '');
assert.strictEqual(sb.formatLatency(undefined), '');
assert.strictEqual(sb.formatTps(42.34), '42.3 tok/s');
assert.strictEqual(sb.formatTps(123.6), '124 tok/s');
assert.strictEqual(sb.formatTps(0), '');
eqDeep(sb.normalizeFields(['latency', 'model', 'unknown', 'model']), ['model', 'latency']);
for (const name of ['_initStatusBarPrefs', '_recordStatusBarMetering', '_scheduleStatusBarRender', '_resetStatusBarSessionState', 'resetStatusBarFields', '_clearStatusBarPrefsCache']) {
  assert.strictEqual(typeof window[name], 'function', name + ' global missing');
}
""")


def test_status_bar_frontend_render_order_opt_in_and_no_data():
    _run_node(r"""
const nowSec = Date.now() / 1000;
S.session = { session_id: 's1', model: 'gpt-x', created_at: nowSec - 65 };
S.lastUsage = { last_prompt_tokens: 64000, context_length: 128000, input_tokens: 1000, output_tokens: 500, estimated_cost: 0.012, cache_hit_percent: 42 };
S.lastMetering = { cacheHitPercent: 55, latencyMs: 850, tokensPerSec: 42.5 };
sandbox._bgActiveTasks.add('task-1');
window._statusBarQueueDepth = 2;

function rowField(field) {
  return rows.children.find(n => n.getAttribute('data-status-field') === field);
}
function rowValue(field) {
  const row = rowField(field);
  return row && row.children[1] ? row.children[1].textContent : undefined;
}

// Default set: fixed order, no opt-in total_tokens/git_branch.
sb.applyPrefs({ saved_fields: [], effective_fields: sb.defaultFields.slice(), source: 'default' });
sb.render();
assert.strictEqual(rows.children.length, 9);
eqDeep(rows.children.map(n => n.getAttribute('data-status-field')), [
  'model', 'duration', 'context_pct', 'cache_hit', 'tps', 'latency',
  'context_detail', 'bg_tasks', 'queue_depth',
]);
assert.strictEqual(empty.hidden, true);
assert.strictEqual(rowValue('model'), 'gpt-x');
assert.strictEqual(rowValue('duration'), '01:05');
assert.strictEqual(rowValue('context_pct'), '50%');
assert.strictEqual(rowValue('cache_hit'), 'cache 55%');
assert.strictEqual(rowValue('tps'), '42.5 tok/s');
assert.strictEqual(rowValue('latency'), '850 ms');
assert(rowValue('context_detail').includes('64.0k / 128.0k'));
assert.strictEqual(rowValue('bg_tasks'), '1 bg');
assert.strictEqual(rowValue('queue_depth'), '2 queued');
assert(!rowField('total_tokens'));
assert(!rowField('git_branch'));
assert.strictEqual(rowField('duration').getAttribute('aria-label'), 'Duration: 01:05');
assert.strictEqual(rowField('duration').children[0].textContent, 'Duration');
// Field preferences only filter the Status tab; composer controls stay intact.
assert(!ctxWrap.classList.contains('composer-status-slot-hidden'));
assert(!ctxWrap.classList.contains('ctx-detail-off'));
assert(!modelWrap.classList.contains('composer-status-slot-hidden'));
assert(!bgBadge.classList.contains('composer-status-slot-hidden'));
assert(!queuePill.classList.contains('composer-status-slot-hidden'));
// Mobile Status section lists all effective fields in fixed order.
const mobileFields = mobileRows.children.map(r => r.getAttribute('data-status-field'));
eqDeep(mobileFields, ['model', 'duration', 'context_pct', 'cache_hit', 'tps', 'latency', 'context_detail', 'bg_tasks', 'queue_depth']);
assert.strictEqual(mobileSection.style.display, '');
// No git_branch probe when not explicitly requested.
assert(!apiCalls.some(c => String(c.path).includes('/api/git-info')));
// Visible Status tab starts the duration interval.
assert.strictEqual(activeIntervals.size, 1);

// Opt-in total_tokens appears only when explicitly listed, with fixed order.
sb.applyPrefs({ saved_fields: ['total_tokens', 'model', 'tps'], effective_fields: ['model', 'total_tokens', 'tps'], source: 'member' });
sb.render();
eqDeep(rows.children.map(n => n.getAttribute('data-status-field')), ['model', 'total_tokens', 'tps']);
assert.strictEqual(rowValue('total_tokens'), '1.5k tok');
// Delegated fields excluded from prefs must NOT hide composer controls.
assert(!modelWrap.classList.contains('composer-status-slot-hidden'));
assert(!ctxWrap.classList.contains('composer-status-slot-hidden'));
assert(!bgBadge.classList.contains('composer-status-slot-hidden'));
assert(!queuePill.classList.contains('composer-status-slot-hidden'));
// Duration field is off now => interval cleared.
assert.strictEqual(activeIntervals.size, 0);

// No data => no fabricated metrics and empty-state shown.
S.session = { session_id: 's2' };
S.lastUsage = {};
S.lastMetering = {};
sb.applyPrefs({ saved_fields: ['tps', 'latency', 'cache_hit'], effective_fields: ['cache_hit', 'tps', 'latency'], source: 'member' });
sb.render();
assert.strictEqual(rows.children.length, 0);
assert.strictEqual(empty.hidden, false);
assert.strictEqual(mobileSection.style.display, 'none');
""")


def test_status_bar_frontend_context_detail_and_git_branch():
    _run_node(r"""
(async () => {
  const nowSec = Date.now() / 1000;
  S.session = { session_id: 's3', model: 'gpt-y', workspace: '/tmp/ws', created_at: nowSec - 5 };
  S.lastUsage = { last_prompt_tokens: 64000, context_length: 128000, input_tokens: 100, output_tokens: 50 };
  S.lastMetering = {};

  function rowField(field) {
    return rows.children.find(n => n.getAttribute('data-status-field') === field);
  }
  function rowValue(field) {
    const row = rowField(field);
    return row && row.children[1] ? row.children[1].textContent : undefined;
  }

  // model + context_pct enabled: both rows render, composer ctx ring untouched.
  sb.applyPrefs({ saved_fields: ['model', 'context_pct'], effective_fields: ['model', 'context_pct'], source: 'member' });
  sb.render();
  eqDeep(rows.children.map(n => n.getAttribute('data-status-field')), ['model', 'context_pct']);
  assert.strictEqual(rowValue('context_pct'), '50%');
  assert(!ctxWrap.classList.contains('composer-status-slot-hidden'));
  assert(!ctxWrap.classList.contains('ctx-detail-off'));
  assert(!mobileCtx.classList.contains('ctx-detail-off'));

  // context_pct off, context_detail on => detail still rendered as a Status row.
  sb.applyPrefs({ saved_fields: ['context_detail'], effective_fields: ['context_detail'], source: 'member' });
  sb.render();
  eqDeep(rows.children.map(n => n.getAttribute('data-status-field')), ['context_detail']);
  assert(rowValue('context_detail').includes('64.0k / 128.0k'));
  assert(!ctxWrap.classList.contains('composer-status-slot-hidden'));

  // git_branch opt-in => lazy fetch only while Status tab is visible.
  apiCalls.length = 0;
  apiHandler = async (path) => {
    if (String(path).includes('/api/git-info')) return { git: { branch: 'feat/d03' } };
    return {};
  };
  sb.applyPrefs({ saved_fields: [], effective_fields: sb.defaultFields.slice(), source: 'default' });
  sb.render();
  assert.strictEqual(apiCalls.filter(c => String(c.path).includes('/api/git-info')).length, 0);

  // Hidden panel/tab: opt-in git_branch must not issue requests and duration
  // timer must stay stopped.
  rightpanel.dataset.activeTab = 'files';
  sb.applyPrefs({ saved_fields: ['git_branch', 'model', 'duration'], effective_fields: ['model', 'duration', 'git_branch'], source: 'member' });
  sb.render();
  await new Promise(r => setTimeout(r, 10));
  assert.strictEqual(apiCalls.filter(c => String(c.path).includes('/api/git-info')).length, 0);
  assert.strictEqual(activeIntervals.size, 0);
  document.documentElement.dataset.workspacePanel = 'closed';
  rightpanel.dataset.activeTab = 'status';
  sb.render();
  await new Promise(r => setTimeout(r, 10));
  assert.strictEqual(apiCalls.filter(c => String(c.path).includes('/api/git-info')).length, 0);
  assert.strictEqual(activeIntervals.size, 0);

  // Showing the Status tab triggers lazy fetch + render + duration interval.
  document.documentElement.dataset.workspacePanel = 'open';
  sandbox._onWorkspaceStatusTabShown();
  await new Promise(r => setTimeout(r, 10));
  sandbox._onWorkspaceStatusTabShown();
  const gitCalls = apiCalls.filter(c => String(c.path).includes('/api/git-info'));
  assert(gitCalls.length >= 1);
  assert(gitCalls[0].path.includes('/api/git-info?session_id=s3'));
  assert.strictEqual(rowValue('git_branch'), '\u2387 feat/d03');
  assert.strictEqual(activeIntervals.size, 1);

  // Visibility change while page hidden stops the timer.
  document.hidden = true;
  sandbox._onWorkspacePanelVisibilityChange();
  assert.strictEqual(activeIntervals.size, 0);
  assert.strictEqual(sb.workspaceVisible(), false);
  document.hidden = false;
  rightpanel.dataset.activeTab = 'status';
  sandbox._onWorkspacePanelVisibilityChange();
  assert.strictEqual(activeIntervals.size, 1);

  // Session switch resets metering, branch cache and queue depth.
  S.lastMetering = { cacheHitPercent: 55 };
  window._statusBarQueueDepth = 3;
  sb.resetSession();
  eqDeep(S.lastMetering, {});
  assert.strictEqual(window._statusBarQueueDepth, 0);
})().catch(e => { console.error(e); process.exit(1); });
""")


def test_status_bar_frontend_visibility_gating_respects_css_layout():
    _run_node(r"""
(async () => {
  S.session = { session_id: 's6', model: 'gpt-x', workspace: '/tmp/ws', created_at: Date.now() / 1000 - 10 };
  S.lastUsage = {};
  S.lastMetering = {};
  rightpanel.dataset.activeTab = 'status';
  document.documentElement.dataset.workspacePanel = 'open';
  panelStyle.display = 'flex';
  panelStyle.visibility = 'visible';
  panelStyle.position = 'relative';
  sb.applyPrefs({ saved_fields: ['duration'], effective_fields: ['duration'], source: 'member' });
  sb.render();
  assert.strictEqual(sb.workspaceVisible(), true);
  assert.strictEqual(activeIntervals.size, 1);

  // 641–900px tablet rule hides .rightpanel even though JS state says open.
  panelStyle.display = 'none';
  sandbox._onWorkspacePanelVisibilityChange();
  assert.strictEqual(sb.workspaceVisible(), false);
  assert.strictEqual(activeIntervals.size, 0);
  sb.render();
  assert.strictEqual(activeIntervals.size, 0);
  assert.strictEqual(sandbox._onWorkspaceStatusTabShown(), undefined);
  assert.strictEqual(activeIntervals.size, 0);

  // Compact/mobile drawer is fixed/off-screen until .mobile-open is set.
  panelStyle.display = 'flex';
  panelStyle.position = 'fixed';
  rightpanel.classList.toggle('mobile-open', false);
  sandbox._onWorkspacePanelVisibilityChange();
  assert.strictEqual(sb.workspaceVisible(), false);
  assert.strictEqual(activeIntervals.size, 0);

  rightpanel.classList.add('mobile-open');
  sandbox._onWorkspacePanelVisibilityChange();
  assert.strictEqual(sb.workspaceVisible(), true);
  assert.strictEqual(activeIntervals.size, 1);

  // Hidden page, non-status tab, and CSS visibility:hidden all disable gating.
  document.hidden = true;
  sandbox._onWorkspacePanelVisibilityChange();
  assert.strictEqual(sb.workspaceVisible(), false);
  assert.strictEqual(activeIntervals.size, 0);
  document.hidden = false;
  panelStyle.position = 'relative';
  panelStyle.visibility = 'hidden';
  sandbox._onWorkspacePanelVisibilityChange();
  assert.strictEqual(sb.workspaceVisible(), false);
  assert.strictEqual(activeIntervals.size, 0);
  panelStyle.visibility = 'visible';
  rightpanel.dataset.activeTab = 'files';
  sandbox._onWorkspacePanelVisibilityChange();
  assert.strictEqual(sb.workspaceVisible(), false);
  assert.strictEqual(activeIntervals.size, 0);
})().catch(e => { console.error(e); process.exit(1); });
""")


def test_status_bar_frontend_session_reset_clears_activity_events():
    _run_node(r"""
(async () => {
  sandbox._setComposerActivity('Running: bash...', { level: 'info' });
  sandbox._setComposerActivity('Error: boom', { level: 'error' });
  assert.strictEqual(sb.activity().events.length, 2);
  assert.strictEqual(activityDot.hidden, false);
  assert.strictEqual(activityEvents.hidden, false);
  S.session = { session_id: 'old' };
  S.lastMetering = { cacheHitPercent: 50 };
  window._statusBarQueueDepth = 4;
  sb.resetSession();
  eqDeep(S.lastMetering, {});
  assert.strictEqual(window._statusBarQueueDepth, 0);
  assert.strictEqual(sb.activity().text, '');
  assert.strictEqual(sb.activity().level, 'idle');
  assert.strictEqual(sb.activity().events.length, 0);
  assert.strictEqual(activityDot.hidden, true);
  assert.strictEqual(activityText.textContent, 'Idle');
  assert.strictEqual(activityEvents.hidden, true);
  assert.strictEqual(activityEvents.children.length, 0);
  assert.strictEqual(composerStatusEl.textContent, '');

  // Pending TTL timers from the previous session must not clear new activity.
  sandbox._setComposerActivity('old-ttl', { ttl: 30 });
  sb.resetSession();
  sandbox._setComposerActivity('new-session');
  await new Promise(r => setTimeout(r, 60));
  assert.strictEqual(sb.activity().text, 'new-session');
})().catch(e => { console.error(e); process.exit(1); });
""")


def test_status_bar_frontend_incremental_rows_reuse_nodes():
    _run_node(r"""
const nowSec = Date.now() / 1000;
S.session = { session_id: 's5', model: 'gpt-z', created_at: nowSec - 5 };
S.lastUsage = { last_prompt_tokens: 32000, context_length: 128000 };
S.lastMetering = { cacheHitPercent: 40, latencyMs: 200, tokensPerSec: 10 };

sb.applyPrefs({ saved_fields: [], effective_fields: sb.defaultFields.slice(), source: 'default' });
sb.render();
const durationRow = rows.children.find(n => n.getAttribute('data-status-field') === 'duration');
const cacheRow = rows.children.find(n => n.getAttribute('data-status-field') === 'cache_hit');
assert(durationRow && cacheRow);
assert.strictEqual(cacheRow.children[1].textContent, 'cache 40%');

// Same field set: rows are reused (no rebuild), only changed values are written.
S.lastMetering = { cacheHitPercent: 66, latencyMs: 200, tokensPerSec: 10 };
sb.render();
const cacheRowAfter = rows.children.find(n => n.getAttribute('data-status-field') === 'cache_hit');
assert.strictEqual(cacheRowAfter, cacheRow, 'row node should be reused on value-only update');
assert.strictEqual(cacheRowAfter.children[1].textContent, 'cache 66%');

// Field set changes => rows rebuilt in canonical order.
sb.applyPrefs({ saved_fields: ['latency', 'model'], effective_fields: ['model', 'latency'], source: 'member' });
sb.render();
eqDeep(rows.children.map(n => n.getAttribute('data-status-field')), ['model', 'latency']);
assert.notStrictEqual(rows.children[0], durationRow);
""")


def test_status_bar_frontend_activity_seq_and_badges():
    _run_node(r"""
(async () => {
  // Idle defaults.
  assert.strictEqual(activityDot.hidden, true);
  assert.strictEqual(activityText.textContent, 'Idle');
  assert.strictEqual(composerStatusEl.textContent, '');
  assert.strictEqual(statusTabDot.hidden, true);

  // Running activity updates live region, dot, Status tab Activity + events.
  rightpanel.dataset.activeTab = 'files';
  const seq1 = sandbox._setComposerActivity('Running: bash...');
  assert.strictEqual(activityText.textContent, 'Running: bash...');
  assert.strictEqual(composerStatusEl.textContent, 'Running: bash...');
  assert.strictEqual(activityDot.hidden, false);
  assert(activityDot.className.includes('has-activity'));
  assert(activityDot.className.includes('level-info'));
  assert.strictEqual(activityDot.getAttribute('aria-label'), 'Running: bash...');
  assert.strictEqual(activityIndicator.hidden, false);
  assert(activityIndicator.className.includes('level-info'));
  assert(activityMeta.textContent.includes('Updated'));
  assert.strictEqual(activityEvents.hidden, false);
  assert.strictEqual(activityEvents.children.length, 1);
  assert.strictEqual(activityEvents.children[0].children[1].textContent, 'Running: bash...');
  // Status tab is not visible => tab badge and entry hint dots show.
  assert.strictEqual(statusTabDot.hidden, false);
  assert.strictEqual(edgeDot.hidden, false);
  assert.strictEqual(composerWorkspaceDot.hidden, false);
  // Showing Status tab clears all hint dots while activity stays visible.
  rightpanel.dataset.activeTab = 'status';
  sandbox._onWorkspaceStatusTabShown();
  assert.strictEqual(statusTabDot.hidden, true);
  assert.strictEqual(edgeDot.hidden, true);
  assert.strictEqual(composerWorkspaceDot.hidden, true);
  assert.strictEqual(activityText.textContent, 'Running: bash...');

  // Error level with toast.
  toasts.length = 0;
  sandbox._setComposerActivity('Boom', { level: 'error', toast: true });
  assert.strictEqual(toasts.length, 1);
  assert(toasts[0].includes('Boom'));
  assert(activityDot.className.includes('level-error'));
  assert(activityIndicator.className.includes('level-error'));

  // TTL timers are seq-guarded: stale timer must not clear newer activity.
  sandbox._setComposerActivity('first', { ttl: 30 });
  await new Promise(r => setTimeout(r, 5));
  const seq2 = sandbox._setComposerActivity('second');
  await new Promise(r => setTimeout(r, 50));
  assert.strictEqual(sb.activity().text, 'second');
  assert.strictEqual(sb.activity().seq, seq2);
  sandbox._clearComposerStatusIfSeq(seq1);
  assert.strictEqual(sb.activity().text, 'second');
  sandbox._clearComposerStatusIfSeq(seq2);
  assert.strictEqual(sb.activity().text, '');
  assert.strictEqual(activityText.textContent, 'Idle');
  assert.strictEqual(activityMeta.textContent, '');
  assert.strictEqual(activityDot.hidden, true);
  assert.strictEqual(composerStatusEl.textContent, '');

  // Event history caps at 5 most recent entries.
  for (let i = 0; i < 7; i++) sandbox._setComposerActivity('step-' + i);
  const events = sb.activity().events;
  assert.strictEqual(events.length, 5);
  assert.strictEqual(events[0].text, 'step-2');
  assert.strictEqual(events[4].text, 'step-6');
})().catch(e => { console.error(e); process.exit(1); });
""")


def test_workspace_panel_tabs_three_state_harness():
    assert NODE, "node is required for D-03 frontend harness tests"
    script = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const src = fs.readFileSync(process.argv[process.argv.length - 1], 'utf8');
function makeNode(id) {
  const n = {
    id, hidden: false, attrs: {}, classes: new Set(), children: [], textContent: '', innerHTML: '',
    dataset: {},
  };
  n.classList = {
    toggle(c, on) { if (on) n.classes.add(c); else n.classes.delete(c); return !!on; },
    contains(c) { return n.classes.has(c); },
    add(c) { n.classes.add(c); },
  };
  n.setAttribute = (k, v) => { n.attrs[k] = String(v); };
  n.getAttribute = (k) => (k in n.attrs ? n.attrs[k] : null);
  n.focus = () => { n.focused = true; };
  return n;
}
const nodes = {
  workspaceFilesTab: makeNode('workspaceFilesTab'),
  workspaceArtifactsTab: makeNode('workspaceArtifactsTab'),
  workspaceStatusTab: makeNode('workspaceStatusTab'),
  workspaceArtifacts: makeNode('workspaceArtifacts'),
  workspaceStatusPanel: makeNode('workspaceStatusPanel'),
};
const panel = makeNode('rightpanel');
const tablist = makeNode('workspacePanelTabs');
let tablistKeydown = null;
tablist.addEventListener = (type, fn) => { if (type === 'keydown') tablistKeydown = fn; };
const hooks = [];
const sandbox = {
  document: {
    readyState: 'complete',
    querySelector(sel) {
      if (sel === '.rightpanel') return panel;
      if (sel === '.workspace-panel-tabs') return tablist;
      return null;
    },
  },
  window: null,
  S: { session: null, toolCalls: [], messages: [] },
  console, setTimeout, clearTimeout, Date, Math, JSON, Set, Map, Promise,
  Object, Array, String, Number, Boolean, RegExp,
};
sandbox.$ = (id) => nodes[id] || null;
sandbox.window = sandbox;
sandbox.window._onWorkspaceStatusTabShown = () => hooks.push('shown');
sandbox.window._onWorkspaceStatusTabHidden = () => hooks.push('hidden');
vm.createContext(sandbox);
vm.runInContext(src, sandbox, { filename: 'workspace.js' });

assert.strictEqual(panel.dataset.activeTab, 'files');

sandbox.switchWorkspacePanelTab('status');
assert.strictEqual(panel.dataset.activeTab, 'status');
assert.strictEqual(nodes.workspaceStatusTab.getAttribute('aria-selected'), 'true');
assert.strictEqual(nodes.workspaceFilesTab.getAttribute('aria-selected'), 'false');
assert.strictEqual(nodes.workspaceArtifactsTab.getAttribute('aria-selected'), 'false');
assert.strictEqual(nodes.workspaceStatusTab.classes.has('active'), true);
assert.strictEqual(nodes.workspaceStatusPanel.hidden, false);
assert.strictEqual(nodes.workspaceArtifacts.hidden, true);
assert.deepStrictEqual(hooks, ['shown']);

sandbox.switchWorkspacePanelTab('artifacts');
assert.strictEqual(panel.dataset.activeTab, 'artifacts');
assert.strictEqual(nodes.workspaceArtifactsTab.getAttribute('aria-selected'), 'true');
assert.strictEqual(nodes.workspaceArtifacts.hidden, false);
assert.strictEqual(nodes.workspaceStatusPanel.hidden, true);
assert.deepStrictEqual(hooks, ['shown', 'hidden']);

// Unknown tab names normalize to files.
sandbox.switchWorkspacePanelTab('bogus');
assert.strictEqual(panel.dataset.activeTab, 'files');
assert.strictEqual(nodes.workspaceFilesTab.getAttribute('aria-selected'), 'true');

// Re-enter status then leave: hooks fire on transitions only.
sandbox.switchWorkspacePanelTab('status');
sandbox.switchWorkspacePanelTab('status');
sandbox.switchWorkspacePanelTab('files');
assert.deepStrictEqual(hooks, ['shown', 'hidden', 'shown', 'hidden']);

// Keyboard navigation cycles tabs with ArrowLeft/ArrowRight/Home/End and
// moves focus to the newly selected tab button.
assert.strictEqual(typeof tablistKeydown, 'function');
const keyEv = (key) => {
  let prevented = false;
  tablistKeydown({ key, preventDefault() { prevented = true; } });
  return prevented;
};
assert.strictEqual(keyEv('ArrowRight'), true); // files -> artifacts
assert.strictEqual(panel.dataset.activeTab, 'artifacts');
assert.strictEqual(nodes.workspaceArtifactsTab.focused, true);
assert.strictEqual(keyEv('ArrowRight'), true); // artifacts -> status
assert.strictEqual(panel.dataset.activeTab, 'status');
assert.strictEqual(nodes.workspaceStatusTab.focused, true);
assert.strictEqual(keyEv('ArrowRight'), true); // status -> files (wrap)
assert.strictEqual(panel.dataset.activeTab, 'files');
assert.strictEqual(keyEv('ArrowLeft'), true); // files -> status (wrap)
assert.strictEqual(panel.dataset.activeTab, 'status');
assert.strictEqual(keyEv('Home'), true);
assert.strictEqual(panel.dataset.activeTab, 'files');
assert.strictEqual(keyEv('End'), true);
assert.strictEqual(panel.dataset.activeTab, 'status');
assert.strictEqual(keyEv('Escape'), false);
assert.strictEqual(panel.dataset.activeTab, 'status');
"""
    proc = subprocess.run(
        [NODE, "-e", script, str(STATIC / "workspace.js")],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"workspace node harness failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


def test_status_bar_frontend_metering_toggle_and_cache():
    _run_node(r"""
(async () => {
  // Metering session mismatch ignored; top-level gateway fields mapped.
  S.session = { session_id: 's4' };
  S.lastMetering = {};
  sb.recordMetering({ session_id: 'other', cache_hit_rate: 0.1, latency_ms: 1, tokens_per_sec: 2 }, 's4');
  eqDeep(S.lastMetering, {});
  sb.recordMetering({ session_id: 's4', cache_hit_rate: 0.42, latency_ms: 900, tokens_per_sec: 40.5, context_tokens: 1234 }, 's4');
  assert.strictEqual(S.lastMetering.cacheHitPercent, 42);
  assert.strictEqual(S.lastMetering.latencyMs, 900);
  assert.strictEqual(S.lastMetering.tokensPerSec, 40.5);
  assert.strictEqual(S.lastMetering.contextTokens, 1234);

  // Settings chips: 11 supported fields, switch semantics.
  sb.applyPrefs({ saved_fields: ['model', 'latency'], effective_fields: ['model', 'latency'], source: 'member' });
  sb.renderSettingsChips();
  assert.strictEqual(chips.children.length, 11);
  eqDeep(chips.children.map(c => c.getAttribute('data-status-field')), sb.supportedFields);
  const modelChip = chips.children.find(c => c.getAttribute('data-status-field') === 'model');
  const tpsChip = chips.children.find(c => c.getAttribute('data-status-field') === 'tps');
  assert.strictEqual(modelChip.getAttribute('role'), 'switch');
  assert.strictEqual(modelChip.getAttribute('aria-checked'), 'true');
  assert.strictEqual(tpsChip.getAttribute('aria-checked'), 'false');
  assert(tpsChip.classList.contains('chip-off'));

  // Toggling preserves unknown stored fields and POSTs full field list.
  apiCalls.length = 0;
  apiHandler = async (path, opts) => {
    const body = opts && opts.body ? JSON.parse(opts.body) : {};
    const fields = body.display && body.display.status_bar ? body.display.status_bar.fields : [];
    const effective = fields.length ? sb.normalizeFields(fields) : sb.defaultFields.slice();
    return { display: { status_bar: { fields } }, saved_fields: fields, effective_fields: effective, source: fields.length ? 'member' : 'default' };
  };
  sb.applyPrefs({ saved_fields: ['model', 'unknown_future', 'latency'], effective_fields: ['model', 'latency'], source: 'member' });
  sb.toggleField('tps');
  await new Promise(r => setTimeout(r, 5));
  assert.strictEqual(apiCalls.length, 1);
  assert.strictEqual(apiCalls[0].path, '/api/user/profile/preferences');
  assert.strictEqual(apiCalls[0].opts.method, 'POST');
  const posted = JSON.parse(apiCalls[0].opts.body).display.status_bar.fields;
  eqDeep(posted, ['model', 'unknown_future', 'latency', 'tps']);
  assert(sb.state().savedFields.includes('unknown_future'));

  // Removing the last supported field is blocked with toast and no POST.
  sb.applyPrefs({ saved_fields: ['model'], effective_fields: ['model'], source: 'member' });
  apiCalls.length = 0;
  toasts.length = 0;
  sb.toggleField('model');
  await new Promise(r => setTimeout(r, 5));
  assert.strictEqual(apiCalls.length, 0);
  assert.strictEqual(toasts.length, 1);
  assert(toasts[0].includes('Keep at least one field'));

  // Reset sends [] (contract default) and applies returned default set.
  apiCalls.length = 0;
  await sb.reset();
  assert.strictEqual(apiCalls.length, 1);
  eqDeep(JSON.parse(apiCalls[0].opts.body).display.status_bar.fields, []);
  eqDeep(sb.state().effectiveFields, sb.defaultFields);

  // Init falls back to localStorage cache only when it belongs to the current profile.
  const lsKey = 'intellect-webui-status-bar-fields';
  localStorage.setItem(lsKey, JSON.stringify({ profile_key: 'local', fields: ['latency', 'model'], effective: ['model', 'latency'], source: 'member' }));
  apiHandler = async (path) => {
    if (String(path).includes('/api/user/profile') && !String(path).includes('/preferences')) return { profile_key: 'local' };
    throw new Error('offline');
  };
  await sb.init(true);
  assert.strictEqual(sb.state().source, 'member');
  eqDeep(sb.state().effectiveFields, ['model', 'latency']);

  // Cache from another member must not be used.
  localStorage.setItem(lsKey, JSON.stringify({ profile_key: 'member-a', fields: ['latency'], effective: ['latency'], source: 'member' }));
  apiHandler = async (path) => {
    if (String(path).includes('/api/user/profile') && !String(path).includes('/preferences')) return { profile_key: 'member-b' };
    throw new Error('offline');
  };
  await sb.init(true);
  assert.strictEqual(sb.state().source, 'default');
  eqDeep(sb.state().effectiveFields, sb.defaultFields);
  window._clearStatusBarPrefsCache();
  assert.strictEqual(localStorage.getItem(lsKey), null);
})().catch(e => { console.error(e); process.exit(1); });
""")


def test_status_bar_frontend_save_queue_serializes_and_ignores_stale_response():
    _run_node(r"""
(async () => {
  sb.applyPrefs({ profile_key: 'local', saved_fields: ['model'], effective_fields: ['model'], source: 'member' });
  apiCalls.length = 0;
  const pending = [];
  apiHandler = (path, opts) => new Promise((resolve) => {
    pending.push({ opts, resolve });
  });
  sb.toggleField('latency');
  sb.toggleField('tps');
  await new Promise(r => setTimeout(r, 0));
  assert.strictEqual(pending.length, 1, 'only one POST should be in flight');
  eqDeep(JSON.parse(pending[0].opts.body).display.status_bar.fields, ['model', 'latency']);
  // Resolve the first (now stale) save; the queued second save must follow.
  const fields1 = ['model', 'latency'];
  pending[0].resolve({ profile_key: 'local', display: { status_bar: { fields: fields1 } }, saved_fields: fields1, effective_fields: fields1, source: 'member' });
  await new Promise(r => setTimeout(r, 0));
  assert.strictEqual(pending.length, 2);
  eqDeep(JSON.parse(pending[1].opts.body).display.status_bar.fields, ['model', 'latency', 'tps']);
  assert(sb.state().effectiveFields.includes('tps'), 'optimistic state lost during save');
  const fields2 = ['model', 'latency', 'tps'];
  pending[1].resolve({ profile_key: 'local', display: { status_bar: { fields: fields2 } }, saved_fields: fields2, effective_fields: fields2, source: 'member' });
  await new Promise(r => setTimeout(r, 0));
  eqDeep(sb.state().effectiveFields, ['model', 'tps', 'latency']);
})().catch(e => { console.error(e); process.exit(1); });
""")
