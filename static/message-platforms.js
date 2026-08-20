// Message-platform configuration panel (P2).
// Renders the Settings → 消息平台 section from GET /api/message-platforms and
// persists changes via POST /api/message-platforms.

var _messagePlatformsLoaded = false;

function _mpT(key, fallback) {
  return (typeof t === 'function') ? (t(key) || fallback) : fallback;
}

function _mpStateInfo(p) {
  var state = String(p.connected || 'unknown');
  var map = {
    connected: { cls: '#22c55e', label: _mpT('message_platforms_connected', 'Connected') },
    connecting: { cls: '#3b82f6', label: _mpT('message_platforms_connecting', 'Connecting') },
    retrying: { cls: '#f59e0b', label: _mpT('message_platforms_retrying', 'Retrying') },
    fatal: { cls: '#ef4444', label: _mpT('message_platforms_fatal', 'Connection failed') },
    paused: { cls: '#6b7280', label: _mpT('message_platforms_paused', 'Paused') },
    down: { cls: '#6b7280', label: _mpT('message_platforms_gateway_down', 'Gateway not running') },
    unknown: { cls: '#6b7280', label: _mpT('message_platforms_unknown', 'Unknown') }
  };
  var info = map[state] || map.unknown;
  if (!p.configured && state !== 'connected' && state !== 'fatal') {
    info = { cls: '#6b7280', label: _mpT('message_platforms_not_configured', 'Not configured') };
  }
  return info;
}

function _mpFieldInput(field, p) {
  var id = 'mp-' + p.id + '-' + field.key;
  var cls = 'style="width:100%;padding:6px 8px;background:var(--code-bg);color:var(--text);border:1px solid var(--border2);border-radius:6px;font-size:12px"';
  var html = '';
  if (field.type === 'password') {
    html += '<div style="display:flex;gap:6px;align-items:center">'
      + '<input type="password" id="' + id + '" data-mp-field="' + esc(field.key) + '" data-mp-secret="1" autocomplete="new-password" '
      + cls + ' placeholder="' + (field.has_value ? _mpT('message_platforms_secret_keep', 'Configured — leave blank to keep') : _mpT('message_platforms_secret_new', 'New value')) + '">'
      + '<button type="button" class="sm-btn" style="font-size:11px;padding:4px 8px" onclick="_mpToggleSecret(\'' + id + '\')">'
      + _mpT('message_platforms_show', 'Show') + '</button>'
      + (field.has_value ? '<button type="button" class="sm-btn" style="font-size:11px;padding:4px 8px;color:var(--error)" onclick="_mpClearSecret(\'' + id + '\')">'
        + _mpT('message_platforms_clear', 'Clear') + '</button>' : '')
      + '</div>';
  } else if (field.type === 'textarea') {
    html += '<textarea id="' + id + '" data-mp-field="' + esc(field.key) + '" rows="2" ' + cls + '>' + esc(field.value || '') + '</textarea>';
  } else if (field.type === 'select') {
    html += '<select id="' + id + '" data-mp-field="' + esc(field.key) + '" ' + cls + '>';
    (field.options || []).forEach(function (opt) {
      html += '<option value="' + esc(opt) + '"' + (String(field.value || '') === String(opt) ? ' selected' : '') + '>' + esc(opt) + '</option>';
    });
    html += '</select>';
  } else if (field.type === 'bool') {
    html += '<input type="checkbox" id="' + id + '" data-mp-field="' + esc(field.key) + '" data-mp-bool="1" style="width:15px;height:15px;accent-color:var(--accent)"'
      + (String(field.value) === 'true' ? ' checked' : '') + '>';
  } else {
    html += '<input type="text" id="' + id + '" data-mp-field="' + esc(field.key) + '" ' + cls + ' value="' + esc(field.value || '') + '">';
  }
  return html;
}

function _mpBuildCard(p) {
  var card = document.createElement('div');
  card.className = 'provider-card';
  card.style.cssText = 'border:1px solid var(--border);border-radius:10px;background:var(--surface);padding:12px';
  var state = _mpStateInfo(p);
  var legacy = p.legacy_source
    ? '<span style="margin-left:8px;padding:2px 8px;border-radius:10px;background:rgba(245,158,11,.15);color:#f59e0b;font-size:11px">'
      + _mpT('message_platforms_legacy', 'Legacy config location') + '</span>' : '';
  var header = '<div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">'
    + '<span style="font-size:18px">' + esc(p.emoji || '📡') + '</span>'
    + '<span style="font-weight:600;font-size:13px">' + esc(p.label) + '</span>'
    + '<span style="width:8px;height:8px;border-radius:50%;background:' + state.cls + ';display:inline-block"></span>'
    + '<span style="font-size:11px;color:var(--muted)">' + esc(state.label) + '</span>'
    + legacy
    + '</div>';
  var enabledSource = p.enabled_source === 'env'
    ? _mpT('message_platforms_enabled_source_env', 'Enabled by environment variable')
    : p.enabled_source === 'yaml'
      ? _mpT('message_platforms_enabled_source_yaml', 'Enabled by config.yaml')
      : _mpT('message_platforms_enabled_source_credentials', 'Enabled by configured credentials');
  var body = '<div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">'
    + '<input type="checkbox" id="mp-' + p.id + '-enabled" data-mp-enabled="1" data-mp-enabled-original="' + (p.enabled ? 'true' : 'false') + '" style="width:15px;height:15px;accent-color:var(--accent)"' + (p.enabled ? ' checked' : '') + '>'
    + '<label for="mp-' + p.id + '-enabled" style="font-size:12px">' + _mpT('message_platforms_enabled', 'Enabled') + '</label>'
    + '<span style="font-size:11px;color:var(--muted)">' + esc(enabledSource) + '</span>'
    + '</div>';
  (p.fields || []).forEach(function (field) {
    body += '<div style="margin-bottom:8px">'
      + '<label style="display:block;font-size:11px;color:var(--muted);margin-bottom:4px">'
      + esc(field.label_key ? (_mpT(field.label_key, field.key)) : field.key) + '</label>'
      + _mpFieldInput(field, p)
      + '</div>';
  });
  var migrateBtn = p.legacy_source
    ? '<button type="button" class="sm-btn" style="font-size:11px;padding:5px 10px" onclick="void _mpMigrate()">'
      + _mpT('message_platforms_migrate', 'Migrate legacy config') + '</button>' : '';
  body += '<div style="display:flex;gap:8px;margin-top:10px">'
    + '<button type="button" class="sm-btn" style="font-size:12px;padding:6px 14px;font-weight:600" onclick="void _mpSave(\'' + esc(p.id) + '\')">'
    + _mpT('message_platforms_save', 'Save') + '</button>'
    + migrateBtn
    + '</div>';
  card.innerHTML = header + body;
  return card;
}

async function loadMessagePlatformsPanel(force) {
  var list = $('messagePlatformsList');
  if (!list) return;
  if (_messagePlatformsLoaded && !force) return;
  _messagePlatformsLoaded = true;
  list.innerHTML = '<div style="text-align:center;padding:24px;color:var(--muted)">'
    + _mpT('loading', 'Loading…') + '</div>';
  try {
    var data = await api('/api/message-platforms');
    var summary = $('messagePlatformsSummary');
    if (summary) {
      var platforms = data.platforms || [];
      var configured = platforms.filter(function (p) { return p.configured; }).length;
      var connected = platforms.filter(function (p) { return p.connected === 'connected'; }).length;
      summary.textContent = _mpT('message_platforms_summary', '{0} configured, {1} connected, Gateway {2}')
        .replace('{0}', configured).replace('{1}', connected)
        .replace('{2}', data.gateway && data.gateway.running ? 'running' : 'not running');
    }
    list.innerHTML = '';
    (data.platforms || []).forEach(function (p) {
      list.appendChild(_mpBuildCard(p));
    });
  } catch (e) {
    list.innerHTML = '<div style="color:var(--error);padding:12px;font-size:13px">'
      + _mpT('message_platforms_load_failed', 'Failed to load message platforms') + ': ' + esc((e && e.message) || String(e)) + '</div>';
  }
}

function _mpToggleSecret(id) {
  var input = $(id);
  if (!input) return;
  var revealed = input.type === 'text';
  input.type = revealed ? 'password' : 'text';
  input.nextElementSibling.textContent = revealed
    ? _mpT('message_platforms_show', 'Show')
    : _mpT('message_platforms_hide', 'Hide');
}

function _mpClearSecret(id) {
  var input = $(id);
  if (!input) return;
  input.value = '';
  input.dataset.mpClear = '1';
  input.placeholder = _mpT('message_platforms_secret_clearing', 'Will be cleared on save');
}

async function _mpSave(platformId) {
  var card = document.querySelector('#mp-' + platformId + '-enabled').closest('.provider-card');
  var enabledEl = $('mp-' + platformId + '-enabled');
  var payload = { id: platformId, fields: {} };
  if (enabledEl) {
    var originalEnabled = enabledEl.dataset.mpEnabledOriginal === 'true';
    if (enabledEl.checked !== originalEnabled) payload.enabled = enabledEl.checked;
  }
  card.querySelectorAll('[data-mp-field]').forEach(function (input) {
    var key = input.dataset.mpField;
    if (input.dataset.mpSecret === '1') {
      if (input.dataset.mpClear === '1') payload.fields[key] = null;
      else if (String(input.value || '').trim()) payload.fields[key] = String(input.value).trim();
    } else if (input.dataset.mpBool === '1') {
      payload.fields[key] = input.checked;
    } else {
      payload.fields[key] = input.value;
    }
  });
  try {
    await api('/api/message-platforms', { method: 'POST', body: JSON.stringify(payload) });
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_saved', 'Saved — restart Gateway to apply.'), 3200);
    }
    await loadMessagePlatformsPanel(true);
  } catch (e) {
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_save_failed', 'Save failed') + ': ' + ((e && e.message) || String(e)), 'error');
    }
  }
}

async function _mpMigrate() {
  try {
    var dry = await api('/api/message-platforms/migrate', { method: 'POST', body: JSON.stringify({ dry_run: true }) });
    var migrated = dry.migrated || [];
    if (!migrated.length) {
      if (typeof showToast === 'function') showToast(_mpT('message_platforms_nothing_to_migrate', 'Nothing to migrate'), 2000);
      return;
    }
    var conflictNames = Object.keys(dry.conflicts || {}).join(', ') || _mpT('message_platforms_none', 'none');
    var summary = _mpT('message_platforms_migrate_summary', 'Migrate: {0}\nConflicts: {1}\nBackup: {2}')
      .replace('{0}', migrated.join(', '))
      .replace('{1}', conflictNames)
      .replace('{2}', dry.backup || '-');
    if (!confirm(summary)) return;
    var r = await api('/api/message-platforms/migrate', { method: 'POST', body: '{}' });
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_migrated', 'Migrated: ') + (r.migrated || []).join(', ')
        + ' ' + _mpT('message_platforms_backup_at', 'Backup: ') + (r.backup || ''), 4000);
    }
    await loadMessagePlatformsPanel(true);
  } catch (e) {
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_migrate_failed', 'Migration failed') + ': ' + ((e && e.message) || String(e)), 'error');
    }
  }
}

async function _mpRollback() {
  if (!confirm(_mpT('message_platforms_rollback_confirm', 'Roll back the last migration from config.yaml.bak?'))) return;
  try {
    var r = await api('/api/message-platforms/migrate/rollback', { method: 'POST', body: '{}' });
    if (typeof showToast === 'function') showToast(r.message || _mpT('message_platforms_rolled_back', 'Rolled back'), 3000);
    await loadMessagePlatformsPanel(true);
  } catch (e) {
    if (typeof showToast === 'function') {
      showToast(_mpT('message_platforms_rollback_failed', 'Rollback failed') + ': ' + ((e && e.message) || String(e)), 'error');
    }
  }
}

if (typeof window !== 'undefined') {
  window.loadMessagePlatformsPanel = loadMessagePlatformsPanel;
  window._mpSave = _mpSave;
  window._mpMigrate = _mpMigrate;
  window._mpRollback = _mpRollback;
  window._mpToggleSecret = _mpToggleSecret;
  window._mpClearSecret = _mpClearSecret;
}
