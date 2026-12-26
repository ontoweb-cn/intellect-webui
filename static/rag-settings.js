// ── RAG Settings Panel ──────────────────────────────────────────────────────
// Renders the RAG provider list, Enable/Disable toggle, plugin config form
// (Layer 2: provider config.json), and agent config form (Layer 3: config.yaml).
//
// Loaded via <script defer> in index.html. Reuses globals:
//   api(), esc(), t(), showToast(), $ = id => document.getElementById(id)

var _ragPanelLoaded = false;
var _ragProviders = [];
var _ragActiveProvider = null;
var _ragPluginAutosaveTimer = null;
var _ragAgentAutosaveTimer = null;

// ── Main entry point ────────────────────────────────────────────────────────

async function loadRagPanel() {
  const list = $('ragProvidersList');
  const empty = $('ragProvidersEmpty');
  if (!list) return;
  if (_ragPanelLoaded) return;
  _ragPanelLoaded = true;

  list.innerHTML = '<div style="text-align:center;padding:24px;color:var(--muted)">'
    + esc(t('loading') || 'Loading…') + '</div>';

  try {
    const data = await api('/api/rag/providers');
    const providers = Array.isArray(data.providers) ? data.providers : [];
    _ragProviders = providers;
    _ragActiveProvider = data.active_provider || null;
    list.innerHTML = '';

    if (providers.length === 0) {
      list.style.display = 'none';
      if (empty) empty.style.display = '';
      _hideRagConfigSections();
      return;
    }
    if (empty) empty.style.display = 'none';
    list.style.display = '';

    for (const p of providers) {
      list.appendChild(_buildRagProviderCard(p));
    }

    // Auto-expand the active provider
    if (_ragActiveProvider) {
      const card = list.querySelector('.rag-provider-card[data-rag-key="' + esc(_ragActiveProvider) + '"]');
      if (card) {
        card.classList.add('rag-provider-card--active');
        await _expandRagProvider(_ragActiveProvider);
        await _loadRagAgentConfig();
      }
    }
  } catch (e) {
    _ragPanelLoaded = false;
    list.innerHTML = '<div style="color:var(--error);padding:12px;font-size:13px">'
      + esc(t('rag_load_failed') || 'Failed to load RAG providers: ')
      + esc(e.message || String(e)) + '</div>';
  }
}

// ── Provider card ───────────────────────────────────────────────────────────

function _ragDisplayName(name) {
  // Capitalize known provider names for display.
  var map = { lightrag: 'LightRAG', kag: 'KAG' };
  var lower = (name || '').toLowerCase();
  return map[lower] || name;
}

function _buildRagProviderCard(provider) {
  var card = document.createElement('div');
  card.className = 'provider-card rag-provider-card';
  card.dataset.ragKey = provider.name || '';

  var isActive = !!provider.is_active;
  var isAvailable = !!provider.is_available;
  var displayName = _ragDisplayName(provider.name || '');
  var toggleId = 'ragToggle_' + (provider.name || 'x').replace(/[^a-zA-Z0-9]/g, '_');

  var availDot = isAvailable
    ? '<span class="rag-status-dot rag-status-ok" title="Available"></span>'
    : '<span class="rag-status-dot rag-status-err" title="Unavailable"></span>';

  card.innerHTML =
    '<div class="provider-card-header rag-card-header">'
    + '<div class="provider-card-info">'
    + '<div class="provider-card-name">' + availDot + esc(displayName) + '</div>'
    + '<div class="provider-card-meta">' + esc(provider.description || '') + '</div>'
    + '</div>'
    + '<label class="rag-toggle" title="' + (isActive ? esc(t('rag_disable') || 'Disable') : esc(t('rag_enable') || 'Enable')) + '">'
    + '<input type="checkbox" id="' + toggleId + '" class="rag-toggle-input"'
    + (isActive ? ' checked' : '')
    + ' data-key="' + esc(provider.name || '') + '">'
    + '<span class="rag-toggle-track"><span class="rag-toggle-thumb"></span></span>'
    + '</label>'
    + '</div>';

  var cb = card.querySelector('.rag-toggle-input');
  if (cb) {
    cb.addEventListener('change', function () {
      var enabled = cb.checked;
      var wasActive = isActive;
      cb.disabled = true;
      _toggleRagProvider(provider.name, enabled).catch(function () {
        // On failure, _toggleRagProvider won't rebuild the panel,
        // so revert the toggle to its previous state.
        cb.checked = wasActive;
        cb.disabled = false;
      });
    });
  }

  return card;
}

// ── Enable / Disable ────────────────────────────────────────────────────────

async function _toggleRagProvider(key, enabled) {
  try {
    const res = await api('/api/rag/providers', {
      method: 'POST',
      body: JSON.stringify({ provider: key, enabled: enabled })
    });

    // Reset state and reload
    _ragPanelLoaded = false;
    _ragProviderConfigLoaded = false;
    _ragAgentConfigLoaded = false;
    _hideRagConfigSections();

    if (enabled) {
      _ragActiveProvider = key;
    } else {
      _ragActiveProvider = null;
    }

    await loadRagPanel();

    if (enabled) {
      await _expandRagProvider(key);
      await _loadRagAgentConfig();
    }

    showToast(t('rag_toggle_saved') || 'RAG provider updated');
  } catch (e) {
    showToast(e.message || String(e));
  }
}

// ── Layer 2: Provider plugin config (config.json) ───────────────────────────

var _ragProviderConfigLoaded = false;

async function _expandRagProvider(key) {
  const wrap = $('ragProviderConfig');
  const fields = $('ragProviderConfigFields');
  if (!wrap || !fields) return;
  fields.innerHTML = '<div style="text-align:center;padding:16px;color:var(--muted);font-size:12px">'
    + esc(t('loading') || 'Loading…') + '</div>';
  wrap.style.display = 'block';

  try {
    const data = await api('/api/rag/providers/' + encodeURIComponent(key));
    _ragProviderConfigLoaded = true;

    // Update meta text
    const meta = $('ragProviderConfigMeta');
    if (meta) {
      meta.textContent = (t('settings_rag_plugin_config_meta') || 'Stored in {name}/config.json')
        .replace('{name}', key);
    }

    const schema = Array.isArray(data.schema) ? data.schema : [];
    const values = data.values || {};
    const envValues = data.env_values || {};
    const readonlyKeys = Array.isArray(data.readonly_keys) ? data.readonly_keys : [];
    _renderRagProviderFields(schema, values, envValues, readonlyKeys);
    _ragKbBanner(data.kb);
    _ragStorageOverlayHint(data.storage_overlay, data.storage_impl);
  } catch (e) {
    fields.innerHTML = '<div style="color:var(--error);padding:12px;font-size:13px">'
      + esc(t('rag_load_failed') || 'Failed to load config: ')
      + esc(e.message || String(e)) + '</div>';
  }
}

// Show a local-vs-live hint in the intellect-rag storage section: without it
// the panel displays local mirror values indistinguishable from live service
// state, and a non-S3 service would silently accept a rogue pushed config.
function _ragStorageOverlayHint(overlay, impl) {
  const container = $('ragProviderConfigFields');
  if (!container) return;
  const sec = container.querySelector('[data-rag-section="storage"]');
  if (!sec) return;
  sec.querySelectorAll('.rag-storage-overlay-hint').forEach(function (n) { n.remove(); });
  let msg = '';
  if (overlay === 'unavailable') {
    msg = t('rag_storage_overlay_unavailable')
      || 'RAG service unreachable (or endpoint unsupported) — showing locally saved values; S3 changes are stored locally only.';
  } else if (overlay === 'empty') {
    msg = t('rag_storage_overlay_empty')
      || 'The RAG service reports no S3 configuration — showing locally saved values.';
  }
  if (overlay && impl) {
    msg += (msg ? ' ' : '') + (t('rag_storage_impl') || 'Service storage backend: {impl}.').replace('{impl}', impl);
  }
  if (!msg) return;
  const hint = document.createElement('div');
  hint.className = 'rag-field-hint rag-storage-overlay-hint';
  hint.style.marginBottom = '6px';
  hint.textContent = msg;
  const title = sec.querySelector('.rag-config-section-title');
  if (title && title.nextSibling) sec.insertBefore(hint, title.nextSibling);
  else sec.appendChild(hint);
}

// W3: KB mode banner (facade / legacy fallback / door unavailable).
function _ragKbBanner(kb) {
  const container = $('ragProviderConfigFields');
  if (!container || !kb) return;
  const old = container.querySelector('.rag-kb-banner');
  if (old) old.remove();
  let msg = '';
  if (kb.mode === 'kb') {
    msg = 'KB mode active: ' + (kb.door_url || '') + '/kb/rag (legacy Base URL / API Key are derived and read-only)';
  } else if (kb.mode === 'unavailable') {
    msg = 'KB facade unavailable (kb_door_unavailable): ' + (kb.door_url || '') + ' — requests will fail with 503 until the facade recovers';
  } else if (kb.reason === 'kb_endpoint_fallback') {
    msg = 'KB facade not deployed (kb_endpoint_fallback): using legacy direct config';
  }
  if (!msg) return;
  const banner = document.createElement('div');
  banner.className = 'rag-kb-banner';
  banner.style.cssText = 'margin:8px 0;padding:8px 10px;border-radius:6px;font-size:12px;'
    + 'border:1px solid var(--border);background:var(--input-bg);color:var(--text)';
  banner.textContent = msg;
  container.parentNode.insertBefore(banner, container);
}

function _renderRagProviderFields(schema, values, envValues, readonlyKeys) {
  const container = $('ragProviderConfigFields');
  if (!container) return;
  container.innerHTML = '';
  const readonly = new Set(readonlyKeys || []);

  // Group by section
  const sections = {};
  const sectionOrder = [];
  for (const field of schema) {
    const sec = field.section || 'general';
    if (!sections[sec]) {
      sections[sec] = [];
      sectionOrder.push(sec);
    }
    sections[sec].push(field);
  }

  for (const secName of sectionOrder) {
    const fields = sections[secName];
    const secDiv = document.createElement('div');
    secDiv.className = 'rag-config-section';
    secDiv.dataset.ragSection = secName;

    const title = document.createElement('div');
    title.className = 'rag-config-section-title';
    title.textContent = _ragSectionLabel(secName);
    secDiv.appendChild(title);

    const grid = document.createElement('div');
    grid.className = 'rag-field-grid';

    for (const field of fields) {
      const key = field.key || '';
      let val = values.hasOwnProperty(key) ? values[key] : (field.default !== undefined ? field.default : '');
      if (field.secret && envValues[key]) {
        val = envValues[key]; // "(set)" or null
      }
      const cell = _buildRagField(field, val, field.secret);
      if (readonly.has(key)) {
        cell.querySelectorAll('input, select').forEach(function (el) {
          el.disabled = true;
          el.dataset.ragReadonly = '1';
        });
      }
      grid.appendChild(cell);
    }
    secDiv.appendChild(grid);
    container.appendChild(secDiv);
  }

  // Attach autosave listeners
  container.querySelectorAll('input, select').forEach(function (el) {
    el.addEventListener('change', _scheduleRagPluginAutosave);
    el.addEventListener('input', _scheduleRagPluginAutosave);
  });
}

// ── Layer 3: Agent config (config.yaml) ─────────────────────────────────────

var _ragAgentConfigLoaded = false;

async function _loadRagAgentConfig() {
  const wrap = $('ragAgentConfig');
  const fields = $('ragAgentConfigFields');
  if (!wrap || !fields) return;
  fields.innerHTML = '<div style="text-align:center;padding:16px;color:var(--muted);font-size:12px">'
    + esc(t('loading') || 'Loading…') + '</div>';
  wrap.style.display = 'block';

  try {
    const data = await api('/api/rag/agent-config');
    _ragAgentConfigLoaded = true;
    _renderRagAgentFields(data.rag || {}, data.auxiliary_lightrag || {});
  } catch (e) {
    fields.innerHTML = '<div style="color:var(--error);padding:12px;font-size:13px">'
      + esc(t('rag_load_failed') || 'Failed to load agent config: ')
      + esc(e.message || String(e)) + '</div>';
  }
}

function _renderRagAgentFields(rag, auxLr) {
  const container = $('ragAgentConfigFields');
  if (!container) return;

  container.innerHTML = '';

  // ── rag.* section ──
  const ragSec = document.createElement('div');
  ragSec.className = 'rag-config-section';
  const ragTitle = document.createElement('div');
  ragTitle.className = 'rag-config-section-title';
  ragTitle.textContent = 'rag.* — ' + (t('rag_agent_section_rag') || 'Agent RAG Behavior');
  ragSec.appendChild(ragTitle);
  const ragGrid = document.createElement('div');
  ragGrid.className = 'rag-field-grid';

  const ragFields = [
    { key: 'rag.prefetch_policy', label: 'Prefetch Policy', type: 'select',
      options: ['always', 'hybrid', 'keyword', 'never'],
      value: rag.prefetch_policy !== undefined ? rag.prefetch_policy : 'hybrid',
      hint: 'When to run background RAG recall before each turn' },
    { key: 'rag.prefetch_min_chars', label: 'Prefetch Min Chars', type: 'number',
      value: rag.prefetch_min_chars !== undefined ? rag.prefetch_min_chars : 40,
      hint: 'Minimum query length for keyword-triggered prefetch' },
    { key: 'rag.prefetch_mode', label: 'Prefetch Mode', type: 'select',
      options: ['mix', 'hybrid', 'local', 'global', 'naive'],
      value: rag.prefetch_mode || 'hybrid',
      hint: 'LightRAG retrieval mode used for background prefetch' },
    { key: 'rag.max_prefetch_tokens', label: 'Max Prefetch Tokens', type: 'number',
      value: rag.max_prefetch_tokens !== undefined ? rag.max_prefetch_tokens : 2000,
      hint: 'Maximum tokens of RAG context to inject each turn' },
    { key: 'rag.prefetch_keywords', label: 'Prefetch Keywords', type: 'string',
      value: Array.isArray(rag.prefetch_keywords) ? rag.prefetch_keywords.join(', ') : '',
      hint: 'Comma-separated trigger keywords for keyword prefetch policy' },
  ];

  for (const f of ragFields) {
    ragGrid.appendChild(_buildRagStaticField(f.key, f.label, f.value, f.type, f.options, f.hint));
  }
  ragSec.appendChild(ragGrid);
  container.appendChild(ragSec);

  // ── auxiliary.lightrag.* section ──
  const auxSec = document.createElement('div');
  auxSec.className = 'rag-config-section';
  const auxTitle = document.createElement('div');
  auxTitle.className = 'rag-config-section-title';
  auxTitle.textContent = 'auxiliary.lightrag.* — ' + (t('rag_agent_section_aux') || 'Summary Ingest LLM');
  auxSec.appendChild(auxTitle);
  const auxGrid = document.createElement('div');
  auxGrid.className = 'rag-field-grid';

  const auxFields = [
    { key: 'aux_lightrag.provider', label: 'Provider', type: 'string',
      value: auxLr.provider || 'auto',
      hint: '"auto" inherits main model, or specify a provider name' },
    { key: 'aux_lightrag.model', label: 'Model', type: 'string',
      value: auxLr.model || '',
      hint: 'e.g. google/gemini-2.5-flash for cheap summaries' },
    { key: 'aux_lightrag.base_url', label: 'Base URL', type: 'string',
      value: auxLr.base_url || '',
      hint: 'Custom API endpoint if not using default' },
    { key: 'aux_lightrag.api_key', label: 'API Key', type: 'password',
      value: auxLr.api_key || '',
      hint: 'API key override for summary LLM' },
    { key: 'aux_lightrag.timeout', label: 'Timeout (s)', type: 'number',
      value: auxLr.timeout !== undefined ? auxLr.timeout : 60,
      hint: 'LLM request timeout in seconds' },
    { key: 'aux_lightrag.extra_body', label: 'Extra Body', type: 'string',
      value: typeof auxLr.extra_body === 'object' ? JSON.stringify(auxLr.extra_body) : (auxLr.extra_body || ''),
      hint: 'JSON string of extra parameters for the LLM request' },
  ];

  for (const f of auxFields) {
    auxGrid.appendChild(_buildRagStaticField(f.key, f.label, f.value, f.type, f.options, f.hint));
  }
  auxSec.appendChild(auxGrid);
  container.appendChild(auxSec);

  // Attach autosave listeners
  container.querySelectorAll('input, select').forEach(function (el) {
    el.addEventListener('change', _scheduleRagAgentAutosave);
    el.addEventListener('input', _scheduleRagAgentAutosave);
  });
}

// ── Field builders ──────────────────────────────────────────────────────────

function _buildRagField(field, value, isSecret) {
  const div = document.createElement('div');
  div.className = 'rag-field';
  const safeKey = (field.key || '').replace(/\./g, '_');
  const label = field.label || field.key || '';
  const hint = field.hint || '';
  const fieldType = field.type || 'string';

  let inputHtml = '';
  if (isSecret) {
    const hasVal = value && value !== '(set)';
    inputHtml =
      '<div class="rag-secret-row">'
      + '<input type="password" id="ragcf_' + safeKey + '" data-rag-key="' + esc(field.key) + '"'
      + ' value="' + esc(hasVal ? String(value) : '') + '"'
      + ' placeholder="' + (value === '(set)' ? esc(value) : '') + '"'
      + ' style="padding:6px 8px;border:1px solid var(--border);border-radius:6px;font-size:12px;background:var(--input-bg);color:var(--text);flex:1">'
      + (value === '(set)'
        ? '<span style="font-size:10px;color:var(--muted);white-space:nowrap">' + esc(t('rag_env_set') || 'via env') + '</span>'
        : '')
      + '</div>';
  } else if (fieldType === 'select' && Array.isArray(field.options)) {
    inputHtml = '<select id="ragcf_' + safeKey + '" data-rag-key="' + esc(field.key) + '"'
      + ' style="padding:6px 8px;border:1px solid var(--border);border-radius:6px;font-size:12px;background:var(--input-bg);color:var(--text);width:100%">'
      + field.options.map(function (o) {
          var sel = String(value) === String(o) ? ' selected' : '';
          return '<option value="' + esc(o) + '"' + sel + '>' + esc(o) + '</option>';
        }).join('')
      + '</select>';
  } else if (fieldType === 'number') {
    inputHtml = '<input type="number" id="ragcf_' + safeKey + '" data-rag-key="' + esc(field.key) + '"'
      + ' value="' + esc(String(value != null ? value : '')) + '"'
      + ' style="padding:6px 8px;border:1px solid var(--border);border-radius:6px;font-size:12px;background:var(--input-bg);color:var(--text);width:100%">';
  } else if (fieldType === 'boolean') {
    inputHtml = '<label class="rag-checkbox-label">'
      + '<input type="checkbox" id="ragcf_' + safeKey + '" data-rag-key="' + esc(field.key) + '"'
      + (value ? ' checked' : '')
      + ' style="width:15px;height:15px;accent-color:var(--accent)">'
      + '<span>' + esc(value ? 'true' : 'false') + '</span>'
      + '</label>';
    // Update span on toggle
    setTimeout(function () {
      var cb = document.getElementById('ragcf_' + safeKey);
      if (cb) {
        cb.addEventListener('change', function () {
          var sp = cb.parentNode.querySelector('span');
          if (sp) sp.textContent = cb.checked ? 'true' : 'false';
        });
      }
    }, 0);
  } else {
    // §7.4: capability-filtered suggestions from the provider registry —
    // render a combobox (native datalist) so known models are one click
    // away while free text stays legal (custom/unregistered models).
    var sugg = Array.isArray(field.suggestions) ? field.suggestions : [];
    var listAttr = '';
    var datalistHtml = '';
    if (sugg.length) {
      var dlId = 'ragdl_' + safeKey;
      listAttr = ' list="' + dlId + '"';
      datalistHtml = '<datalist id="' + dlId + '">'
        + sugg.map(function (s) {
            return '<option value="' + esc(s.value) + '">' + esc(s.label || s.value) + '</option>';
          }).join('')
        + '</datalist>';
    }
    inputHtml = '<input type="text" id="ragcf_' + safeKey + '" data-rag-key="' + esc(field.key) + '"' + listAttr
      + ' value="' + esc(String(value != null ? value : '')) + '"'
      + ' style="padding:6px 8px;border:1px solid var(--border);border-radius:6px;font-size:12px;background:var(--input-bg);color:var(--text);width:100%">'
      + datalistHtml;
  }

  div.innerHTML =
    '<label for="ragcf_' + safeKey + '" class="rag-field-label">' + esc(label) + '</label>'
    + inputHtml
    + (hint ? '<div class="rag-field-hint">' + esc(hint) + '</div>' : '');

  return div;
}

// Static field builder for Layer 3 (not schema-driven)
function _buildRagStaticField(key, label, value, type, options, hint) {
  var field = { key: key, label: label, type: type, options: options, hint: hint };
  return _buildRagField(field, value, false);
}

// ── Autosave: Plugin config ─────────────────────────────────────────────────

function _scheduleRagPluginAutosave() {
  if (_ragPluginAutosaveTimer) clearTimeout(_ragPluginAutosaveTimer);
  _ragPluginAutosaveTimer = setTimeout(_applyRagPluginConfig, 500);
  _setRagAutosaveStatus('ragProviderAutosaveStatus', 'Saving…');
}

async function _applyRagPluginConfig() {
  if (_ragPluginAutosaveTimer) clearTimeout(_ragPluginAutosaveTimer);
  var payload = _ragCollectPluginFields();
  try {
    const res = await api('/api/rag/providers/' + encodeURIComponent(_ragActiveProvider || 'lightrag'), {
      method: 'POST',
      body: JSON.stringify(payload)
    });
    const sp = res && res.storage_push;
    if (sp && sp.applied === false) {
      // The local mirror was saved but the service rejected/is unreachable —
      // saying just "Saved" would leave the user believing the S3 config
      // reached the service (and the next live overlay would repaint the
      // service's stale values over theirs).
      const failMsg = (t('rag_storage_push_failed')
        || 'Saved locally, but applying S3 config to the RAG service failed: ')
        + (sp.error || 'unknown error');
      _setRagAutosaveStatus('ragProviderAutosaveStatus', failMsg, true);
      showToast(failMsg);
      return;
    }
    if (sp && sp.applied && sp.restart_required) {
      const restartMsg = t('rag_storage_restart_required')
        || 'Saved — restart the RAG service for the new S3 credentials to take effect';
      _setRagAutosaveStatus('ragProviderAutosaveStatus', restartMsg, false);
      showToast(restartMsg);
      return;
    }
    _setRagAutosaveStatus('ragProviderAutosaveStatus', t('rag_plugin_config_saved') || 'Saved', false);
  } catch (e) {
    _setRagAutosaveStatus('ragProviderAutosaveStatus', t('rag_load_failed') + (e.message || ''), true);
    showToast(e.message || String(e));
  }
}

function _ragCollectPluginFields() {
  var fields = {};
  var secrets = {};
  var container = $('ragProviderConfigFields');
  if (!container) return { fields: fields, secrets: secrets };

  container.querySelectorAll('[data-rag-key]').forEach(function (el) {
    if (el.dataset.ragReadonly === '1' || el.disabled) return;
    var key = el.dataset.ragKey;
    var isSecret = el.type === 'password';
    var val;
    if (el.type === 'checkbox') {
      val = el.checked;
    } else if (el.type === 'number') {
      val = el.value === '' ? null : Number(el.value);
    } else {
      val = el.value;
    }
    if (isSecret && val !== '') {
      secrets[key.replace(/\./g, '_').toUpperCase()] = val;
    } else if (!isSecret) {
      _setNestedValue(fields, key, val);
    }
  });
  return { fields: fields, secrets: secrets };
}

// ── Autosave: Agent config ──────────────────────────────────────────────────

function _scheduleRagAgentAutosave() {
  if (_ragAgentAutosaveTimer) clearTimeout(_ragAgentAutosaveTimer);
  _ragAgentAutosaveTimer = setTimeout(_applyRagAgentConfig, 500);
  _setRagAutosaveStatus('ragAgentAutosaveStatus', 'Saving…');
}

async function _applyRagAgentConfig() {
  if (_ragAgentAutosaveTimer) clearTimeout(_ragAgentAutosaveTimer);
  var payload = _ragCollectAgentFields();
  try {
    await api('/api/rag/agent-config', {
      method: 'POST',
      body: JSON.stringify(payload)
    });
    _setRagAutosaveStatus('ragAgentAutosaveStatus', t('rag_agent_config_saved') || 'Saved', false);
  } catch (e) {
    _setRagAutosaveStatus('ragAgentAutosaveStatus', t('rag_load_failed') + (e.message || ''), true);
    showToast(e.message || String(e));
  }
}

function _ragCollectAgentFields() {
  var rag = {};
  var aux_lightrag = {};
  var container = $('ragAgentConfigFields');
  if (!container) return { rag: rag, auxiliary_lightrag: aux_lightrag };

  container.querySelectorAll('[data-rag-key]').forEach(function (el) {
    var key = el.dataset.ragKey;
    var val;
    if (el.type === 'checkbox') {
      val = el.checked;
    } else if (el.type === 'number') {
      val = el.value === '' ? null : Number(el.value);
    } else {
      val = el.value;
    }

    if (key.startsWith('rag.')) {
      var k = key.slice(4); // remove "rag."
      if (k === 'prefetch_keywords') {
        val = val ? val.split(',').map(function (s) { return s.trim(); }).filter(Boolean) : [];
      }
      rag[k] = val;
    } else if (key.startsWith('aux_lightrag.')) {
      var ak = key.slice(14); // remove "aux_lightrag."
      if (ak === 'extra_body') {
        try { val = val ? JSON.parse(val) : {}; } catch (e) { val = {}; }
      }
      aux_lightrag[ak] = val;
    }
  });
  return { rag: rag, auxiliary_lightrag: aux_lightrag };
}

// ── Helpers ─────────────────────────────────────────────────────────────────

function _hideRagConfigSections() {
  var p = $('ragProviderConfig');
  var a = $('ragAgentConfig');
  if (p) p.style.display = 'none';
  if (a) a.style.display = 'none';
}

function _setRagAutosaveStatus(elId, msg, isError) {
  var el = $(elId);
  if (!el) return;
  el.textContent = msg;
  el.style.color = isError ? 'var(--error)' : 'var(--muted)';
  setTimeout(function () {
    if (el.textContent === msg) {
      el.textContent = '';
    }
  }, 2000);
}

function _ragSectionLabel(name) {
  var labels = {
    'kb': 'Unified KB Entry',
    'server': 'Server Connection',
    'workspace': 'Workspace',
    'llm': 'LLM / Embedding',
    'query': 'Query / Search',
    'search': 'Search & Rerank',
    'ingest': 'Conversation Ingest',
    'storage': 'Object Storage (S3)',
    'circuit_breaker': 'Circuit Breaker',
    'upload': 'Document Upload',
  };
  return labels[name] || name;
}

function _setNestedValue(obj, path, value) {
  var parts = path.split('.');
  var cur = obj;
  for (var i = 0; i < parts.length - 1; i++) {
    if (!(parts[i] in cur) || typeof cur[parts[i]] !== 'object' || cur[parts[i]] === null) {
      cur[parts[i]] = {};
    }
    cur = cur[parts[i]];
  }
  cur[parts[parts.length - 1]] = value;
}
