/**
 * Ontology Editor — frontend panel.
 * Spec: intellect-team/specs/ontology-editor/spec.md
 *
 * Hard-depends on the knowledge-graph plugin. When KG plugin is missing /
 * disabled / broken / backend unreachable, renders a degradation view with
 * guidance to fix the issue.
 */

(function () {
  'use strict';

  // ── State ────────────────────────────────────────────────────────────────

  var _healthStatus = null;       // last health check result
  var _healthPollTimer = null;    // periodic health poll when panel is active
  var _currentScope = 'global';
  var _currentNamespace = 'schema-kg';
  var _currentTopic = '';
  var _currentTab = 'classes';    // classes | properties | individuals | sparql | graph
  var _namespaces = [];           // cached namespace list with stats
  var _pluginEventSubscribed = false;
  // 缓存最近一次加载的列表数据，供编辑对话框回填
  var _lastClasses = [];
  var _lastProperties = [];
  var _lastIndividuals = [];

  // ── Helpers ──────────────────────────────────────────────────────────────

  function _t(key, fallback) {
    if (typeof t === 'function') return t(key) || fallback || key;
    return fallback || key;
  }

  function _esc(s) {
    if (typeof esc === 'function') return esc(String(s == null ? '' : s));
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function _resolveUrl(path) {
    if (typeof window._resolveUrl === 'function') return window._resolveUrl(path);
    var p = String(path || '');
    if (/^https?:\/\//i.test(p)) return p;
    if (p.charAt(0) === '/') p = p.slice(1);
    return new URL(p, document.baseURI || window.location.href).href;
  }

  async function _api(path, opts) {
    opts = opts || {};
    var fetchOpts = { method: opts.method || 'GET', headers: {} };
    if (opts.body) {
      fetchOpts.headers['Content-Type'] = 'application/json';
      fetchOpts.body = JSON.stringify(opts.body);
    }
    var r = await fetch(_resolveUrl(path), fetchOpts);
    var data;
    try { data = await r.json(); } catch (e) { data = {}; }
    if (!r.ok) {
      var err = new Error(data.error || ('HTTP ' + r.status));
      err.status = r.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  // ── Health check ─────────────────────────────────────────────────────────

  async function _checkHealth() {
    try {
      var r = await fetch(_resolveUrl('/api/ontology/health'));
      var data;
      try { data = await r.json(); } catch (e) { data = { status: 'plugin_broken', detail: 'invalid response' }; }
      _healthStatus = data;
      return data;
    } catch (e) {
      _healthStatus = { status: 'plugin_broken', detail: String(e) };
      return _healthStatus;
    }
  }

  // ── Panel entry ──────────────────────────────────────────────────────────

  async function loadOntologyPanel(force) {
    var container = document.getElementById('ontologyContent');
    if (!container) return;
    // Subscribe to plugin status change events (once)
    if (!_pluginEventSubscribed) {
      _pluginEventSubscribed = true;
      _subscribePluginEvents();
    }
    // Start health poll
    _startHealthPoll();
    // Render checking state
    container.innerHTML = '<div style="padding:24px;color:var(--muted);font-size:13px">' + _esc(_t('ontology_health_checking', 'Checking KG plugin status...')) + '</div>';
    var health = await _checkHealth();
    _renderByHealth(container, health);
  }

  // ── Plugin event subscription ────────────────────────────────────────────

  function _subscribePluginEvents() {
    // Listen for plugin enable/disable events from plugins-manage.js
    // via a custom DOM event (best-effort, non-breaking if absent)
    document.addEventListener('intellect:plugin-enabled', function (e) {
      if (e.detail && e.detail.key === 'knowledge-graph') {
        _invalidateAndReload();
      }
    });
    document.addEventListener('intellect:plugin-disabled', function (e) {
      if (e.detail && e.detail.key === 'knowledge-graph') {
        _invalidateAndReload();
      }
    });
    // Also poll periodically when panel is visible — covers cases where
    // the event is not dispatched (e.g. CLI-triggered config change)
  }

  function _invalidateAndReload() {
    // Clear the backend KG module cache by appending a cache-bust query
    // to the health check (the backend cache is in-process, so this is
    // mostly for the frontend's peace of mind)
    _healthStatus = null;
    var container = document.getElementById('ontologyContent');
    if (container && _isPanelActive()) {
      loadOntologyPanel(true);
    }
  }

  function _isPanelActive() {
    var el = document.getElementById('panelOntology');
    return el && el.classList.contains('active');
  }

  function _startHealthPoll() {
    _stopHealthPoll();
    // Poll every 60 seconds when panel is active
    _healthPollTimer = setInterval(function () {
      if (!_isPanelActive()) { _stopHealthPoll(); return; }
      _checkHealth().then(function (health) {
        if (health.status !== (_healthStatus || {}).status) {
          var container = document.getElementById('ontologyContent');
          if (container) _renderByHealth(container, health);
        }
        _healthStatus = health;
      });
    }, 60000);
  }

  function _stopHealthPoll() {
    if (_healthPollTimer) { clearInterval(_healthPollTimer); _healthPollTimer = null; }
  }
  // Expose for panels.js cleanup hook
  window._ontologyStopHealthPoll = _stopHealthPoll;

  // ── Render by health status ──────────────────────────────────────────────

  function _renderByHealth(container, health) {
    switch (health.status) {
      case 'ok':
        _renderNormalView(container, health);
        break;
      case 'plugin_missing':
        _renderDegraded(container, 'plugin_missing', health);
        break;
      case 'plugin_disabled':
        _renderDegraded(container, 'plugin_disabled', health);
        break;
      case 'plugin_broken':
        _renderDegraded(container, 'plugin_broken', health);
        break;
      default:
        _renderDegraded(container, 'plugin_broken', health);
    }
  }

  // ── Degraded UI ──────────────────────────────────────────────────────────

  function _renderDegraded(container, status, health) {
    var icon = '';
    var msg = '';
    var actions = '';
    switch (status) {
      case 'plugin_missing':
        icon = '📦';
        msg = _t('ontology_plugin_missing', 'Knowledge Graph plugin is not installed.');
        actions = '<button class="btn-primary" onclick="switchPanel(\'plugins\')">' + _esc(_t('ontology_goto_plugins', 'Go to Plugins')) + '</button>';
        break;
      case 'plugin_disabled':
        icon = '🔒';
        msg = _t('ontology_plugin_disabled', 'Knowledge Graph plugin is disabled.');
        actions = '<button class="btn-primary" onclick="switchPanel(\'plugins\')">' + _esc(_t('ontology_goto_plugins', 'Go to Plugins')) + '</button>';
        break;
      case 'plugin_broken':
        icon = '⚠️';
        msg = _t('ontology_plugin_broken', 'Knowledge Graph plugin is broken.').replace('{detail}', health.detail || '');
        actions = '<button class="btn-primary" onclick="loadOntologyPanel(true)">' + _esc(_t('ontology_retry', 'Retry')) + '</button>';
        break;
    }
    container.innerHTML =
      '<div class="ontology-degraded">' +
        '<div class="ontology-degraded-icon">' + icon + '</div>' +
        '<div class="ontology-degraded-msg">' + _esc(msg) + '</div>' +
        '<div class="ontology-degraded-actions">' + actions + '</div>' +
        '<div class="ontology-degraded-status">Status: ' + _esc(status) + (health.detail ? ' · ' + _esc(health.detail) : '') + '</div>' +
      '</div>';
  }

  // ── Normal view (KG plugin OK) ───────────────────────────────────────────

  async function _renderNormalView(container, health) {
    // v2: sidebar (#panelOntology) → OntologySidebar; main area (#ontologyContent) → three-pane workspace
    if (window.OntologySidebar) {
      window.OntologySidebar.render(health, {
        scope: _currentScope,
        namespace: _currentNamespace,
        sub_scope: _currentTopic,
      }, {
        onScopeChange: function (state) {
          _currentScope = state.scope;
          _currentNamespace = state.namespace;
          _currentTopic = state.sub_scope || '';
          _loadTabContent();
        },
        onGraphSelect: function (state) {
          _currentScope = state.scope;
          _currentNamespace = state.namespace;
          _currentTopic = state.sub_scope || '';
          _loadTabContent();
        },
        onGraphDelete: function () {
          _loadTabContent();
        },
        onImport: function () {
          _loadTabContent();
        },
        onRefresh: function () {
          loadOntologyPanel(true);
        },
      });
    } else {
      _renderSidebar(health); // fallback to v1 sidebar if new module not loaded
    }
    // Sync panel scope with sidebar (sidebar may auto-select a writable scope)
    if (window.OntologySidebar && typeof window.OntologySidebar.getState === 'function') {
      var sbState = window.OntologySidebar.getState();
      _currentScope = sbState.scope || _currentScope;
    }

    container.innerHTML =
      '<div class="ontology-subtitle-bar" id="ontologySubtitleBar"></div>' +
      '<div class="ontology-tabbar">' +
        '<button class="ontology-tab' + (_currentTab === 'classes' ? ' active' : '') + '" onclick="_ontologySwitchTab(\'classes\')">' + _esc(_t('ontology_tab_classes', 'Classes')) + '</button>' +
        '<button class="ontology-tab' + (_currentTab === 'properties' ? ' active' : '') + '" onclick="_ontologySwitchTab(\'properties\')">' + _esc(_t('ontology_tab_properties', 'Properties')) + '</button>' +
        '<button class="ontology-tab' + (_currentTab === 'individuals' ? ' active' : '') + '" onclick="_ontologySwitchTab(\'individuals\')">' + _esc(_t('ontology_tab_individuals', 'Individuals')) + '</button>' +
        '<button class="ontology-tab' + (_currentTab === 'graph-overview' ? ' active' : '') + '" onclick="_ontologySwitchTab(\'graph-overview\')">' + _esc(_t('ontology_tab_graph_overview', 'Graph Overview')) + '</button>' +
      '</div>' +
      '<div class="ontology-tab-content" id="ontologyTabContent">' +
        '<div style="padding:12px;color:var(--muted);font-size:12px">' + _esc(_t('ontology_loading', 'Loading...')) + '</div>' +
      '</div>';
    await _loadNamespaces();
    _renderSubtitle();
    _loadTabContent();
  }

  // v3: 计算资源命名规范前缀
  function _computeNamingPrefix() {
    var base = 'http://intellect.local/kg/' + _currentScope + '/' + _currentNamespace + '/';
    if (_currentTopic) base += 'topic/' + _currentTopic + '/';
    return base;
  }

  // v3 FR-1: 渲染副标题栏（命名图名称 + 命名规范前缀）
  function _renderSubtitle() {
    var el = document.getElementById('ontologySubtitleBar');
    if (!el) return;
    var graphName = _currentScope + '/' + _currentNamespace;
    if (_currentTopic) graphName += '/' + _currentTopic;
    el.innerHTML = '📁 ' + _esc(graphName) +
      ' · ' + _esc(_t('ontology_naming_prefix', '命名规范')) + ': ' +
      '<code style="font-size:11px;background:var(--bg);padding:1px 4px;border-radius:3px">' +
      _esc(_computeNamingPrefix()) + '</code>';
  }

  // ── Sidebar (catalog): graph DB status + scope/namespace/topic selectors ─

  function _renderSidebar(health) {
    var sidebar = document.getElementById('panelOntology');
    if (!sidebar) return;
    // Health summary line
    var healthLine = (health && health.status === 'ok')
      ? '<span style="color:#3a9">● Graph DB connected</span>'
      : '<span style="color:#c33">● ' + _esc(health.status || 'unknown') + '</span>';
    sidebar.innerHTML =
      '<div class="panel-head">' +
        '<span data-i18n="tab_ontology">Ontology</span>' +
        '<div class="panel-head-actions">' +
          '<button class="panel-head-btn has-tooltip has-tooltip--bottom" onclick="loadOntologyPanel(true)" data-tooltip="Refresh" aria-label="Refresh"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg></button>' +
        '</div>' +
      '</div>' +
      '<div class="panel-head-sub" id="ontologySidebarHealth">' + healthLine + '</div>' +
      '<div class="panel-section" style="padding:8px 12px;display:flex;flex-direction:column;gap:8px;flex:1;overflow-y:auto">' +
        '<label class="ontology-field"><span>' + _esc(_t('ontology_scope', 'Scope')) + '</span>' +
          '<select id="ontologyScopeSelect" onchange="_ontologyOnScopeChange()"></select></label>' +
        '<label class="ontology-field"><span>' + _esc(_t('ontology_namespace', 'Namespace')) + '</span>' +
          '<select id="ontologyNsSelect" onchange="_ontologyOnNsChange()"></select></label>' +
        '<label class="ontology-field ontology-topic-field"><span>' + _esc(_t('ontology_topic', 'Topic')) + '</span>' +
          '<input id="ontologyTopicInput" placeholder="(optional)" onchange="_ontologyOnTopicChange()"></label>' +
        '<div class="ontology-toolbar-actions" style="display:flex;gap:6px">' +
          '<button class="btn-primary" style="flex:1" onclick="_ontologyImport()" title="' + _esc(_t('ontology_import', 'Import')) + '">📥 ' + _esc(_t('ontology_import', 'Import')) + '</button>' +
          '<button class="btn-primary" style="flex:1" onclick="_ontologyExport()" title="' + _esc(_t('ontology_export', 'Export')) + '">📤 ' + _esc(_t('ontology_export', 'Export')) + '</button>' +
        '</div>' +
        '<div id="ontologyNamespaceStats" style="font-size:11px;color:var(--muted);padding-top:4px;border-top:1px solid var(--border)"></div>' +
      '</div>';

    // Populate scope select from health check result
    var scopeSelect = document.getElementById('ontologyScopeSelect');
    var scopes = (health.scopes || { global: true });
    var scopeKeys = Object.keys(scopes);
    // Auto-select first writable scope (personal/team/project) if current is global and writable scopes exist
    var writableScopes = scopeKeys.filter(function (k) { return k !== 'global'; });
    if (_currentScope === 'global' && writableScopes.length > 0) {
      var firstWritable = writableScopes[0];
      _currentScope = typeof scopes[firstWritable] === 'string' ? scopes[firstWritable] : firstWritable;
    }
    if (scopeSelect) {
      scopeSelect.innerHTML = scopeKeys.map(function (k) {
        var val = k === 'global' ? 'global' : (typeof scopes[k] === 'string' ? scopes[k] : k);
        return '<option value="' + _esc(val) + '"' + (val === _currentScope ? ' selected' : '') + '>' + _esc(k === 'global' ? 'Global' : k) + '</option>';
      }).join('');
    }
  }

  function _renderNamespaceStats() {
    var el = document.getElementById('ontologyNamespaceStats');
    if (!el) return;
    var current = _namespaces.filter(function (n) { return n.name === _currentNamespace; })[0];
    if (!current) { el.textContent = ''; return; }
    var ro = current.readonly ? ' · <span style="color:#c80">read-only</span>' : '';
    el.innerHTML = _esc(current.name) + ro + ' · ' + (current.triples || 0) + ' triples<br>' +
      '<span style="color:var(--muted)">' + _esc(current.graph_uri || '') + '</span>';
  }

  // ── Namespace loading ────────────────────────────────────────────────────

  async function _loadNamespaces() {
    var nsSelect = document.getElementById('ontologyNsSelect');
    if (!nsSelect) return;
    try {
      var data = await _api('/api/ontology/namespaces?scope=' + encodeURIComponent(_currentScope));
      _namespaces = data.namespaces || [];
      nsSelect.innerHTML = _namespaces.map(function (ns) {
        var label = ns.name + (ns.readonly ? ' (' + _t('ontology_readonly_badge', 'Read-only') + ')' : '') + ' · ' + (ns.triples || 0);
        return '<option value="' + _esc(ns.name) + '"' + (ns.name === _currentNamespace ? ' selected' : '') + '>' + _esc(label) + '</option>';
      }).join('');
      // If current namespace not in list, pick first
      var found = _namespaces.some(function (n) { return n.name === _currentNamespace; });
      if (!found && _namespaces.length > 0) {
        _currentNamespace = _namespaces[0].name;
      }
    } catch (e) {
      nsSelect.innerHTML = '<option value="' + _esc(_currentNamespace) + '">' + _esc(_currentNamespace) + '</option>';
    }
    _renderNamespaceStats();
  }

  function _isReadonly() {
    return _currentNamespace === 'skills-kg' || _currentScope === 'global';
  }

  // ── Tab switching ────────────────────────────────────────────────────────

  window._ontologySwitchTab = function (tab) {
    _currentTab = tab;
    document.querySelectorAll('.ontology-tab').forEach(function (b) { b.classList.remove('active'); });
    var btns = document.querySelectorAll('.ontology-tab');
    var idx = ['classes', 'properties', 'individuals', 'graph-overview'].indexOf(tab);
    if (idx >= 0 && btns[idx]) btns[idx].classList.add('active');
    _loadTabContent();
  };

  function _loadTabContent() {
    var el = document.getElementById('ontologyTabContent');
    console.log('_loadTabContent: el=', el, 'window.OntologyEditor=', !!window.OntologyEditor, '_currentTab=', _currentTab);
    if (!el) return;
    // v3: classes/properties/individuals tabs use two-pane editor (property panel 70%)
    if (window.OntologyEditor && (_currentTab === 'classes' || _currentTab === 'properties' || _currentTab === 'individuals')) {
      console.log('Calling OntologyEditor.render with tab:', _currentTab);
      window.OntologyEditor.render(_currentTab, {
        scope: _currentScope,
        namespace: _currentNamespace,
        sub_scope: _currentTopic,
        readonly: _isReadonly(),
        naming_prefix: _computeNamingPrefix(),
      });
      return;
    }
    console.log('OntologyEditor.render not called, falling back to legacy tabs');
    // v3: Graph Overview tab（合并 SPARQL）
    if (window.OntologyGraphOverview && _currentTab === 'graph-overview') {
      window.OntologyGraphOverview.render(el, {
        scope: _currentScope,
        namespace: _currentNamespace,
        sub_scope: _currentTopic,
        readonly: _isReadonly(),
        naming_prefix: _computeNamingPrefix(),
      });
      return;
    }
    switch (_currentTab) {
      case 'classes': _loadClassesTab(el); break;
      case 'properties': _loadPropertiesTab(el); break;
      case 'individuals': _loadIndividualsTab(el); break;
      case 'graph-overview': _loadGraphOverviewFallback(el); break;
    }
  }

  function _loadGraphOverviewFallback(el) {
    el.innerHTML = '<div class="ontology-error">Graph Overview module not loaded.</div>';
  }

  // ── Classes tab ──────────────────────────────────────────────────────────

  async function _loadClassesTab(el) {
    el.innerHTML = '<div style="padding:12px;color:var(--muted)">' + _esc(_t('ontology_loading', 'Loading...')) + '</div>';
    try {
      var qs = '?scope=' + encodeURIComponent(_currentScope) + '&namespace=' + encodeURIComponent(_currentNamespace);
      if (_currentTopic) qs += '&topic=' + encodeURIComponent(_currentTopic);
      var data = await _api('/api/ontology/classes' + qs);
      _renderClassesTab(el, data.classes || []);
    } catch (e) {
      el.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    }
  }

  function _renderClassesTab(el, classes) {
    _lastClasses = classes || [];
    var readonly = _isReadonly();
    var html = '<div class="ontology-list-header">';
    if (!readonly) {
      html += '<button class="btn-sm btn-primary" onclick="_ontologyEditClass()">' + _esc(_t('ontology_add', 'Add')) + '</button>';
    }
    html += '<span class="ontology-count">' + (classes.length) + ' classes</span>';
    html += '</div>';
    if (classes.length === 0) {
      html += '<div class="ontology-empty">' + _esc(_t('ontology_no_data', 'No data found.')) + '</div>';
    } else {
      // Build a tree from parent relationships
      var byUri = {};
      classes.forEach(function (c) { byUri[c.class] = c; });
      html += '<table class="ontology-table"><thead><tr>' +
        '<th>' + _esc(_t('ontology_uri', 'URI')) + '</th>' +
        '<th>' + _esc(_t('ontology_label', 'Label')) + '</th>' +
        '<th>' + _esc(_t('ontology_parent', 'Parent')) + '</th>' +
        '<th>' + _esc(_t('ontology_comment', 'Comment')) + '</th>' +
        (readonly ? '' : '<th></th>') +
        '</tr></thead><tbody>';
      classes.forEach(function (c) {
        var parentLabel = c.parent ? (byUri[c.parent] ? (byUri[c.parent].label || c.parent) : c.parent) : '';
        html += '<tr>' +
          '<td class="ontology-uri" title="' + _esc(c.class) + '">' + _esc(_shortUri(c.class)) + '</td>' +
          '<td>' + _esc(c.label || '') + '</td>' +
          '<td class="ontology-uri" title="' + _esc(c.parent || '') + '">' + _esc(parentLabel ? _shortUri(parentLabel) : '') + '</td>' +
          '<td>' + _esc(c.comment || '') + '</td>' +
          (readonly ? '' : '<td><button class="btn-sm" onclick="_ontologyEditClass(\'' + _escAttr(c.class) + '\')">✎</button> <button class="btn-sm btn-danger" onclick="_ontologyDeleteClass(\'' + _escAttr(c.class) + '\')">🗑</button></td>') +
          '</tr>';
      });
      html += '</tbody></table>';
    }
    el.innerHTML = html;
  }

  window._ontologyEditClass = function (uri) {
    var cls = null;
    if (uri) {
      for (var i = 0; i < _lastClasses.length; i++) {
        if (_lastClasses[i].class === uri) { cls = _lastClasses[i]; break; }
      }
    }
    _showEditDialog({
      title: uri ? _t('ontology_edit', 'Edit') + ' Class' : _t('ontology_add', 'Add') + ' Class',
      fields: [
        { name: 'uri', label: _t('ontology_uri', 'URI'), required: true, value: uri || '' },
        { name: 'label', label: _t('ontology_label', 'Label'), value: cls ? (cls.label || '') : '' },
        { name: 'parent', label: _t('ontology_parent', 'Parent'), value: cls ? (cls.parent || '') : '' },
        { name: 'comment', label: _t('ontology_comment', 'Comment'), value: cls ? (cls.comment || '') : '' },
        { name: 'definition', label: _t('ontology_definition', 'Definition'), type: 'textarea', value: cls ? (cls.definition || '') : '' },
        { name: 'altLabels', label: _t('ontology_alt_labels', 'Alt Labels (comma-separated)'), value: cls ? (cls.altLabels ? cls.altLabels.join(', ') : '') : '' },
      ],
      onSubmit: function (values) {
        if (values.altLabels) {
          values.altLabels = values.altLabels.split(',').map(function(s) { return s.trim(); }).filter(function(s) { return s; });
        }
        return _api('/api/ontology/classes', {
          method: 'POST',
          body: Object.assign({ scope: _currentScope, namespace: _currentNamespace, topic: _currentTopic || undefined }, values),
        });
      },
      onSuccess: function () { _loadTabContent(); _loadNamespaces(); },
    });
  };

  window._ontologyDeleteClass = function (uri) {
    if (!confirm(_t('ontology_confirm_delete', 'Are you sure you want to delete this?'))) return;
    var qs = '?scope=' + encodeURIComponent(_currentScope) + '&namespace=' + encodeURIComponent(_currentNamespace);
    if (_currentTopic) qs += '&topic=' + encodeURIComponent(_currentTopic);
    _api('/api/ontology/classes/' + encodeURIComponent(uri) + qs, { method: 'DELETE' })
      .then(function () { _loadTabContent(); _loadNamespaces(); })
      .catch(function (e) { alert(e.message); });
  };

  // ── Properties tab ───────────────────────────────────────────────────────

  async function _loadPropertiesTab(el) {
    el.innerHTML = '<div style="padding:12px;color:var(--muted)">' + _esc(_t('ontology_loading', 'Loading...')) + '</div>';
    try {
      var qs = '?scope=' + encodeURIComponent(_currentScope) + '&namespace=' + encodeURIComponent(_currentNamespace);
      if (_currentTopic) qs += '&topic=' + encodeURIComponent(_currentTopic);
      var data = await _api('/api/ontology/properties' + qs);
      _renderPropertiesTab(el, data.properties || []);
    } catch (e) {
      el.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    }
  }

  function _renderPropertiesTab(el, properties) {
    _lastProperties = properties || [];
    var readonly = _isReadonly();
    var html = '<div class="ontology-list-header">';
    if (!readonly) html += '<button class="btn-sm btn-primary" onclick="_ontologyEditProperty()">' + _esc(_t('ontology_add', 'Add')) + '</button>';
    html += '<span class="ontology-count">' + properties.length + ' properties</span></div>';
    if (properties.length === 0) {
      html += '<div class="ontology-empty">' + _esc(_t('ontology_no_data', 'No data found.')) + '</div>';
    } else {
      html += '<table class="ontology-table"><thead><tr>' +
        '<th>' + _esc(_t('ontology_uri', 'URI')) + '</th>' +
        '<th>' + _esc(_t('ontology_label', 'Label')) + '</th>' +
        '<th>' + _esc(_t('ontology_type', 'Type')) + '</th>' +
        '<th>' + _esc(_t('ontology_domain', 'Domain')) + '</th>' +
        '<th>' + _esc(_t('ontology_range', 'Range')) + '</th>' +
        (readonly ? '' : '<th></th>') +
        '</tr></thead><tbody>';
      properties.forEach(function (p) {
        html += '<tr>' +
          '<td class="ontology-uri" title="' + _esc(p.prop) + '">' + _esc(_shortUri(p.prop)) + '</td>' +
          '<td>' + _esc(p.label || '') + '</td>' +
          '<td>' + _esc(p.ptype || '') + '</td>' +
          '<td class="ontology-uri" title="' + _esc(p.domain || '') + '">' + _esc(p.domain ? _shortUri(p.domain) : '') + '</td>' +
          '<td class="ontology-uri" title="' + _esc(p.range || '') + '">' + _esc(p.range ? _shortUri(p.range) : '') + '</td>' +
          (readonly ? '' : '<td><button class="btn-sm" onclick="_ontologyEditProperty(\'' + _escAttr(p.prop) + '\')">✎</button> <button class="btn-sm btn-danger" onclick="_ontologyDeleteProperty(\'' + _escAttr(p.prop) + '\')">🗑</button></td>') +
          '</tr>';
      });
      html += '</tbody></table>';
    }
    el.innerHTML = html;
  }

  window._ontologyEditProperty = function (uri) {
    var p = null;
    if (uri) {
      for (var i = 0; i < _lastProperties.length; i++) {
        if (_lastProperties[i].prop === uri) { p = _lastProperties[i]; break; }
      }
    }
    _showEditDialog({
      title: uri ? _t('ontology_edit', 'Edit') + ' Property' : _t('ontology_add', 'Add') + ' Property',
      fields: [
        { name: 'uri', label: _t('ontology_uri', 'URI'), required: true, value: uri || '' },
        { name: 'label', label: _t('ontology_label', 'Label'), value: p ? (p.label || '') : '' },
        { name: 'type', label: _t('ontology_type', 'Type'), type: 'select', options: ['DatatypeProperty', 'ObjectProperty', 'Property'], value: p ? (p.ptype || 'DatatypeProperty') : 'DatatypeProperty' },
        { name: 'domain', label: _t('ontology_domain', 'Domain'), value: p ? (p.domain || '') : '' },
        { name: 'range', label: _t('ontology_range', 'Range'), value: p ? (p.range || '') : '' },
        { name: 'comment', label: _t('ontology_comment', 'Comment'), value: p ? (p.comment || '') : '' },
        { name: 'definition', label: _t('ontology_definition', 'Definition'), type: 'textarea', value: p ? (p.definition || '') : '' },
        { name: 'altLabels', label: _t('ontology_alt_labels', 'Alt Labels (comma-separated)'), value: p ? (p.altLabels ? p.altLabels.join(', ') : '') : '' },
        { type: 'separator', label: _t('ontology_property_features', 'Property Features') },
        { name: 'transitive', label: _t('ontology_transitive', 'Transitive'), type: 'checkbox', value: p ? p.transitive : false },
        { name: 'symmetric', label: _t('ontology_symmetric', 'Symmetric'), type: 'checkbox', value: p ? p.symmetric : false },
        { name: 'reflexive', label: _t('ontology_reflexive', 'Reflexive'), type: 'checkbox', value: p ? p.reflexive : false },
        { name: 'functional', label: _t('ontology_functional', 'Functional'), type: 'checkbox', value: p ? p.functional : false },
        { name: 'inverseFunctional', label: _t('ontology_inverse_functional', 'Inverse Functional'), type: 'checkbox', value: p ? p.inverseFunctional : false },
        { name: 'inverseOf', label: _t('ontology_inverse_of', 'Inverse Of'), value: p ? (p.inverseOf || '') : '' },
        { type: 'separator', label: _t('ontology_cardinality', 'Cardinality Constraints') },
        { name: 'minCardinality', label: _t('ontology_min_cardinality', 'Min Cardinality'), type: 'number', min: 0, value: p ? (p.minCardinality || '') : '' },
        { name: 'maxCardinality', label: _t('ontology_max_cardinality', 'Max Cardinality'), type: 'number', min: 0, value: p ? (p.maxCardinality || '') : '' },
        { name: 'cardinality', label: _t('ontology_cardinality_exact', 'Exact Cardinality'), type: 'number', min: 0, value: p ? (p.cardinality || '') : '' },
      ],
      onSubmit: function (values) {
        if (values.altLabels) {
          values.altLabels = values.altLabels.split(',').map(function(s) { return s.trim(); }).filter(function(s) { return s; });
        }
        ['minCardinality', 'maxCardinality', 'cardinality'].forEach(function(k) {
          if (values[k] === '' || values[k] === null) delete values[k];
          else values[k] = parseInt(values[k], 10);
        });
        return _api('/api/ontology/properties', {
          method: 'POST',
          body: Object.assign({ scope: _currentScope, namespace: _currentNamespace, topic: _currentTopic || undefined }, values),
        });
      },
      onSuccess: function () { _loadTabContent(); _loadNamespaces(); },
    });
  };

  window._ontologyDeleteProperty = function (uri) {
    if (!confirm(_t('ontology_confirm_delete', 'Are you sure you want to delete this?'))) return;
    var qs = '?scope=' + encodeURIComponent(_currentScope) + '&namespace=' + encodeURIComponent(_currentNamespace);
    if (_currentTopic) qs += '&topic=' + encodeURIComponent(_currentTopic);
    _api('/api/ontology/properties/' + encodeURIComponent(uri) + qs, { method: 'DELETE' })
      .then(function () { _loadTabContent(); _loadNamespaces(); })
      .catch(function (e) { alert(e.message); });
  };

  // ── Individuals tab ──────────────────────────────────────────────────────

  async function _loadIndividualsTab(el) {
    el.innerHTML = '<div style="padding:12px;color:var(--muted)">' + _esc(_t('ontology_loading', 'Loading...')) + '</div>';
    try {
      var qs = '?scope=' + encodeURIComponent(_currentScope) + '&namespace=' + encodeURIComponent(_currentNamespace);
      if (_currentTopic) qs += '&topic=' + encodeURIComponent(_currentTopic);
      var data = await _api('/api/ontology/individuals' + qs);
      _renderIndividualsTab(el, data.individuals || []);
    } catch (e) {
      el.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    }
  }

  function _renderIndividualsTab(el, individuals) {
    _lastIndividuals = individuals || [];
    var readonly = _isReadonly();
    var html = '<div class="ontology-list-header">';
    if (!readonly) html += '<button class="btn-sm btn-primary" onclick="_ontologyEditIndividual()">' + _esc(_t('ontology_add', 'Add')) + '</button>';
    html += '<span class="ontology-count">' + individuals.length + ' individuals</span></div>';
    if (individuals.length === 0) {
      html += '<div class="ontology-empty">' + _esc(_t('ontology_no_data', 'No data found.')) + '</div>';
    } else {
      html += '<table class="ontology-table"><thead><tr>' +
        '<th>' + _esc(_t('ontology_uri', 'URI')) + '</th>' +
        '<th>' + _esc(_t('ontology_label', 'Label')) + '</th>' +
        '<th>' + _esc(_t('ontology_type', 'Type')) + '</th>' +
        (readonly ? '' : '<th></th>') +
        '</tr></thead><tbody>';
      individuals.forEach(function (ind) {
        html += '<tr>' +
          '<td class="ontology-uri" title="' + _esc(ind.ind) + '">' + _esc(_shortUri(ind.ind)) + '</td>' +
          '<td>' + _esc(ind.label || '') + '</td>' +
          '<td class="ontology-uri" title="' + _esc(ind.type || '') + '">' + _esc(ind.type ? _shortUri(ind.type) : '') + '</td>' +
          (readonly ? '' : '<td><button class="btn-sm" onclick="_ontologyEditIndividual(\'' + _escAttr(ind.ind) + '\')">✎</button> <button class="btn-sm btn-danger" onclick="_ontologyDeleteIndividual(\'' + _escAttr(ind.ind) + '\')">🗑</button></td>') +
          '</tr>';
      });
      html += '</tbody></table>';
    }
    el.innerHTML = html;
  }

  window._ontologyEditIndividual = function (uri) {
    var ind = null;
    if (uri) {
      for (var i = 0; i < _lastIndividuals.length; i++) {
        if (_lastIndividuals[i].ind === uri) { ind = _lastIndividuals[i]; break; }
      }
    }
    _showEditDialog({
      title: uri ? _t('ontology_edit', 'Edit') + ' Individual' : _t('ontology_add', 'Add') + ' Individual',
      fields: [
        { name: 'uri', label: _t('ontology_uri', 'URI'), required: true, value: uri || '' },
        { name: 'label', label: _t('ontology_label', 'Label'), value: ind ? (ind.label || '') : '' },
        { name: 'type', label: _t('ontology_type', 'Type'), value: ind ? (ind.type || '') : '' },
        { name: 'comment', label: _t('ontology_comment', 'Comment'), value: ind ? (ind.comment || '') : '' },
      ],
      onSubmit: function (values) {
        return _api('/api/ontology/individuals', {
          method: 'POST',
          body: Object.assign({ scope: _currentScope, namespace: _currentNamespace, topic: _currentTopic || undefined }, values),
        });
      },
      onSuccess: function () { _loadTabContent(); _loadNamespaces(); },
    });
  };

  window._ontologyDeleteIndividual = function (uri) {
    if (!confirm(_t('ontology_confirm_delete', 'Are you sure you want to delete this?'))) return;
    var qs = '?scope=' + encodeURIComponent(_currentScope) + '&namespace=' + encodeURIComponent(_currentNamespace);
    if (_currentTopic) qs += '&topic=' + encodeURIComponent(_currentTopic);
    _api('/api/ontology/individuals/' + encodeURIComponent(uri) + qs, { method: 'DELETE' })
      .then(function () { _loadTabContent(); _loadNamespaces(); })
      .catch(function (e) { alert(e.message); });
  };

  // ── SPARQL tab ───────────────────────────────────────────────────────────

  function _loadSparqlTab(el) {
    var defaultQuery = 'SELECT ?s ?p ?o WHERE {\n  ?s ?p ?o .\n} LIMIT 25';
    el.innerHTML =
      '<div class="ontology-sparql-wrap">' +
        '<textarea id="ontologySparqlEditor" class="ontology-sparql-editor" spellcheck="false">' + _esc(defaultQuery) + '</textarea>' +
        '<div class="ontology-sparql-actions">' +
          '<button class="btn-primary" onclick="_ontologyRunSparql()">' + _esc(_t('ontology_run_query', 'Run Query')) + '</button>' +
          '<button class="btn-sm" onclick="_ontologySaveQuery()">' + _esc(_t('ontology_save_query', 'Save Query')) + '</button>' +
        '</div>' +
        '<div id="ontologySparqlResult" class="ontology-sparql-result"></div>' +
      '</div>';
  }

  window._ontologyRunSparql = function () {
    var query = (document.getElementById('ontologySparqlEditor') || {}).value || '';
    var resultEl = document.getElementById('ontologySparqlResult');
    if (!resultEl) return;
    resultEl.innerHTML = '<div style="padding:8px;color:var(--muted)">Running...</div>';
    _api('/api/ontology/sparql', {
      method: 'POST',
      body: { query: query, scope: _currentScope, namespace: _currentNamespace },
    }).then(function (data) {
      var rows = [];
      if (data.results && data.results.bindings) {
        var vars = data.head ? data.head.vars : [];
        data.results.bindings.forEach(function (binding) {
          var row = { data: {} };
          vars.forEach(function (v) {
            var val = binding[v];
            if (val) {
              row.data[v] = val.value;
            }
          });
          rows.push(row);
        });
      } else if (data.rows) {
        rows = data.rows;
      }
      _renderSparqlResult(resultEl, rows);
    }).catch(function (e) {
      resultEl.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    });
  };

  function _renderSparqlResult(el, rows) {
    if (!rows.length) {
      el.innerHTML = '<div class="ontology-empty">' + _esc(_t('ontology_no_data', 'No data found.')) + '</div>';
      return;
    }
    // Collect all column names from all rows
    var cols = {};
    rows.forEach(function (r) { var d = r.data || {}; Object.keys(d).forEach(function (k) { cols[k] = true; }); });
    var colNames = Object.keys(cols);
    var html = '<table class="ontology-table"><thead><tr>';
    colNames.forEach(function (c) { html += '<th>' + _esc(c) + '</th>'; });
    html += '</tr></thead><tbody>';
    rows.forEach(function (r) {
      var d = r.data || {};
      html += '<tr>';
      colNames.forEach(function (c) {
        html += '<td>' + _esc(d[c] != null ? d[c] : '') + '</td>';
      });
      html += '</tr>';
    });
    html += '</tbody></table>';
    html += '<div class="ontology-count">' + rows.length + ' rows</div>';
    el.innerHTML = html;
  }

  window._ontologySaveQuery = function () {
    var query = (document.getElementById('ontologySparqlEditor') || {}).value || '';
    var name = prompt('Query name:');
    if (!name) return;
    _api('/api/ontology/queries', {
      method: 'POST',
      body: { name: name, query: query, namespace: _currentNamespace, scope: _currentScope },
    }).then(function () { alert('Saved.'); }).catch(function (e) { alert(e.message); });
  };

  // ── Graph tab ────────────────────────────────────────────────────────────

  async function _loadGraphTab(el) {
    el.innerHTML = '<div style="padding:12px;color:var(--muted)">' + _esc(_t('ontology_loading', 'Loading...')) + '</div>';
    try {
      // Fetch classes to build a class hierarchy graph
      var qs = '?scope=' + encodeURIComponent(_currentScope) + '&namespace=' + encodeURIComponent(_currentNamespace);
      if (_currentTopic) qs += '&topic=' + encodeURIComponent(_currentTopic);
      var data = await _api('/api/ontology/classes' + qs);
      _renderGraphTab(el, data.classes || []);
    } catch (e) {
      el.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    }
  }

  function _renderGraphTab(el, classes) {
    if (!classes.length) {
      el.innerHTML = '<div class="ontology-empty">' + _esc(_t('ontology_no_data', 'No data found.')) + '</div>';
      return;
    }
    // Render as a simple indented tree (Mermaid would require the lib; keep MVP simple)
    var byUri = {};
    var roots = [];
    classes.forEach(function (c) { byUri[c.class] = c; });
    classes.forEach(function (c) {
      if (!c.parent || !byUri[c.parent]) roots.push(c);
    });
    function renderNode(c, depth) {
      var children = classes.filter(function (x) { return x.parent === c.class; });
      var html = '<div class="ontology-graph-node" style="margin-left:' + (depth * 20) + 'px">' +
        '<span class="ontology-graph-label">' + _esc(c.label || _shortUri(c.class)) + '</span>' +
        '<span class="ontology-graph-uri">' + _esc(_shortUri(c.class)) + '</span>' +
        '</div>';
      children.forEach(function (ch) { html += renderNode(ch, depth + 1); });
      return html;
    }
    var html = '<div class="ontology-graph-view">';
    roots.forEach(function (r) { html += renderNode(r, 0); });
    html += '</div>';
    el.innerHTML = html;
  }

  // ── Import / Export ──────────────────────────────────────────────────────

  window._ontologyImport = function () {
    var content = prompt('Paste RDF content (Turtle/XML):');
    if (!content) return;
    var fmt = prompt('Format (turtle/owl/xml):', 'turtle') || 'turtle';
    _api('/api/ontology/import', {
      method: 'POST',
      body: { content: content, format: fmt, scope: _currentScope, namespace: _currentNamespace, topic: _currentTopic || undefined },
    }).then(function (data) {
      alert('Imported ' + data.triples + ' triples.');
      _loadTabContent();
      _loadNamespaces();
    }).catch(function (e) { alert(e.message); });
  };

  window._ontologyExport = function () {
    var fmt = prompt('Format (turtle/owl/xml):', 'turtle') || 'turtle';
    var qs = '?scope=' + encodeURIComponent(_currentScope) + '&namespace=' + encodeURIComponent(_currentNamespace) + '&format=' + encodeURIComponent(fmt);
    if (_currentTopic) qs += '&topic=' + encodeURIComponent(_currentTopic);
    _api('/api/ontology/export' + qs).then(function (data) {
      var blob = new Blob([data.data], { type: 'text/plain' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'ontology-' + _currentNamespace + '.' + (fmt === 'owl' ? 'owl' : 'ttl');
      a.click();
      URL.revokeObjectURL(url);
    }).catch(function (e) { alert(e.message); });
  };

  // ── Toolbar change handlers ─────────────────────────────────────────────

  window._ontologyOnScopeChange = function () {
    var sel = document.getElementById('ontologyScopeSelect');
    _currentScope = sel ? sel.value : 'global';
    _loadNamespaces().then(function () { _renderSubtitle(); _loadTabContent(); });
  };

  window._ontologyOnNsChange = function () {
    var sel = document.getElementById('ontologyNsSelect');
    _currentNamespace = sel ? sel.value : 'schema-kg';
    _renderSubtitle();
    _loadTabContent();
  };

  window._ontologyOnTopicChange = function () {
    var inp = document.getElementById('ontologyTopicInput');
    _currentTopic = inp ? inp.value.trim() : '';
    _renderSubtitle();
    _loadTabContent();
  };

  // ── Edit dialog ──────────────────────────────────────────────────────────

  function _showEditDialog(opts) {
    var overlay = document.createElement('div');
    overlay.className = 'ontology-dialog-overlay';
    var html = '<div class="ontology-dialog"><div class="ontology-dialog-title">' + _esc(opts.title) + '</div><div class="ontology-dialog-body">';
    opts.fields.forEach(function (f) {
      if (f.type === 'separator') {
        html += '<div class="ontology-dialog-separator"><span>' + _esc(f.label) + '</span></div>';
        return;
      }
      html += '<label class="ontology-dialog-field"><span>' + _esc(f.label) + (f.required ? ' *' : '') + '</span>';
      if (f.type === 'select') {
        html += '<select name="' + _esc(f.name) + '">';
        (f.options || []).forEach(function (opt) {
          html += '<option value="' + _esc(opt) + '"' + (opt === f.value ? ' selected' : '') + '>' + _esc(opt) + '</option>';
        });
        html += '</select>';
      } else if (f.type === 'textarea') {
        html += '<textarea name="' + _esc(f.name) + '" rows="3"' + (f.required ? ' required' : '') + '>' + _esc(f.value || '') + '</textarea>';
      } else if (f.type === 'checkbox') {
        html += '<input type="checkbox" name="' + _esc(f.name) + '"' + (f.value ? ' checked' : '') + '>';
      } else if (f.type === 'number') {
        html += '<input type="number" name="' + _esc(f.name) + '" value="' + _escAttr(f.value || '') + '" min="' + (f.min != null ? f.min : '') + '"' + (f.required ? ' required' : '') + '>';
      } else {
        html += '<input name="' + _esc(f.name) + '" value="' + _escAttr(f.value || '') + '"' + (f.required ? ' required' : '') + '>';
      }
      html += '</label>';
    });
    html += '</div><div class="ontology-dialog-actions">' +
      '<button class="btn-sm" onclick="this.closest(\'.ontology-dialog-overlay\').remove()">' + _esc(_t('ontology_cancel', 'Cancel')) + '</button>' +
      '<button class="btn-primary" id="ontologyDialogSave">' + _esc(_t('ontology_save', 'Save')) + '</button>' +
      '</div></div>';
    overlay.innerHTML = html;
    document.body.appendChild(overlay);
    overlay.querySelector('#ontologyDialogSave').addEventListener('click', function () {
      var values = {};
      opts.fields.forEach(function (f) {
        if (f.type === 'separator') return;
        var el = overlay.querySelector('[name="' + f.name + '"]');
        if (f.type === 'checkbox') {
          values[f.name] = el ? el.checked : false;
        } else {
          values[f.name] = el ? el.value.trim() : '';
        }
      });
      for (var i = 0; i < opts.fields.length; i++) {
        if (opts.fields[i].required && !values[opts.fields[i].name]) {
          alert(opts.fields[i].label + ' is required');
          return;
        }
      }
      var saveBtn = overlay.querySelector('#ontologyDialogSave');
      saveBtn.disabled = true;
      saveBtn.textContent = '...';
      opts.onSubmit(values).then(function () {
        overlay.remove();
        if (opts.onSuccess) opts.onSuccess();
      }).catch(function (e) {
        alert(e.message);
        saveBtn.disabled = false;
        saveBtn.textContent = _t('ontology_save', 'Save');
      });
    });
  }

  // ── Utility ──────────────────────────────────────────────────────────────

  function _shortUri(uri) {
    if (!uri) return '';
    // Shorten common prefixes
    var prefixes = [
      ['http://www.w3.org/2002/07/owl#', 'owl:'],
      ['http://www.w3.org/2000/01/rdf-schema#', 'rdfs:'],
      ['http://www.w3.org/1999/02/22-rdf-syntax-ns#', 'rdf:'],
      ['http://www.w3.org/2001/XMLSchema#', 'xsd:'],
      ['http://intellect.local/kg/', 'kg:'],
    ];
    for (var i = 0; i < prefixes.length; i++) {
      if (uri.startsWith(prefixes[i][0])) return prefixes[i][1] + uri.substring(prefixes[i][0].length);
    }
    // Show last path segment for long URIs
    if (uri.length > 60) {
      var idx = uri.lastIndexOf('#') || uri.lastIndexOf('/');
      if (idx > 0) return '...' + uri.substring(idx);
    }
    return uri;
  }

  function _escAttr(s) {
    return String(s == null ? '' : s).replace(/'/g, "\\'").replace(/"/g, '&quot;');
  }

  // ── Expose ───────────────────────────────────────────────────────────────

  window.loadOntologyPanel = loadOntologyPanel;

  // ── CSS injection (minimal, uses existing CSS vars) ──────────────────────

  if (!document.getElementById('ontology-panel-styles')) {
    var style = document.createElement('style');
    style.id = 'ontology-panel-styles';
    style.textContent = [
      '.ontology-degraded { display:flex; flex-direction:column; align-items:center; justify-content:center; height:100%; padding:48px 24px; text-align:center; gap:16px; }',
      '.ontology-degraded-icon { font-size:48px; }',
      '.ontology-degraded-msg { color:var(--text); font-size:14px; max-width:400px; line-height:1.5; }',
      '.ontology-degraded-actions { display:flex; gap:8px; }',
      '.ontology-degraded-status { color:var(--muted); font-size:11px; margin-top:8px; }',
      '.ontology-toolbar { display:flex; gap:8px; padding:8px 12px; align-items:flex-end; border-bottom:1px solid var(--border); flex-wrap:wrap; }',
      '.ontology-field { display:flex; flex-direction:column; font-size:11px; color:var(--muted); gap:2px; }',
      '.ontology-field select, .ontology-field input { background:var(--input-bg); color:var(--text); border:1px solid var(--border); border-radius:4px; padding:4px 6px; font-size:12px; min-width:120px; }',
      '.ontology-topic-field input { min-width:80px; }',
      '.ontology-toolbar-actions { margin-left:auto; display:flex; gap:4px; }',
      '.ontology-toolbar-actions button { background:var(--bg); border:1px solid var(--border); border-radius:4px; padding:4px 8px; cursor:pointer; font-size:14px; }',
      '.ontology-tabbar { display:flex; border-bottom:1px solid var(--border); padding:0 12px; gap:4px; }',
      '.ontology-tab { background:none; border:none; border-bottom:2px solid transparent; padding:8px 12px; cursor:pointer; color:var(--muted); font-size:12px; }',
      '.ontology-tab.active { color:var(--text); border-bottom-color:var(--accent); }',
      '.ontology-tab:hover { color:var(--text); }',
      '.ontology-tab-content { flex:1; overflow-y:auto; padding:0; }',
      '.ontology-list-header { display:flex; justify-content:space-between; align-items:center; padding:8px 12px; }',
      '.ontology-count { color:var(--muted); font-size:11px; }',
      '.ontology-table { width:100%; border-collapse:collapse; font-size:12px; }',
      '.ontology-table th { text-align:left; padding:6px 8px; border-bottom:1px solid var(--border); color:var(--muted); font-weight:500; }',
      '.ontology-table td { padding:6px 8px; border-bottom:1px solid var(--border); }',
      '.ontology-table tr:hover td { background:var(--bg); }',
      '.ontology-uri { font-family:monospace; font-size:11px; color:var(--muted); max-width:200px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }',
      '.ontology-empty { padding:24px; text-align:center; color:var(--muted); font-size:13px; }',
      '.ontology-error { padding:12px; color:#c53030; font-size:12px; }',
      '.btn-sm { background:var(--bg); border:1px solid var(--border); border-radius:4px; padding:3px 8px; cursor:pointer; font-size:11px; color:var(--text); }',
      '.btn-sm:hover { background:var(--border); }',
      '.btn-primary { background:var(--accent); color:#fff; border:none; border-radius:4px; padding:6px 12px; cursor:pointer; font-size:12px; }',
      '.btn-primary:hover { opacity:0.9; }',
      '.btn-primary:disabled { opacity:0.5; cursor:wait; }',
      '.btn-danger { color:#c53030; }',
      '.ontology-sparql-wrap { display:flex; flex-direction:column; height:100%; }',
      '.ontology-sparql-editor { width:100%; min-height:120px; font-family:monospace; font-size:12px; border:1px solid var(--border); border-radius:4px; padding:8px; background:var(--input-bg); color:var(--text); resize:vertical; }',
      '.ontology-sparql-actions { display:flex; gap:4px; padding:8px 0; }',
      '.ontology-sparql-result { flex:1; overflow:auto; }',
      '.ontology-graph-view { padding:12px; }',
      '.ontology-graph-node { padding:4px 0; display:flex; gap:8px; align-items:center; }',
      '.ontology-graph-label { font-weight:500; font-size:12px; }',
      '.ontology-graph-uri { font-family:monospace; font-size:10px; color:var(--muted); }',
      '.ontology-dialog-overlay { position:fixed; inset:0; background:rgba(0,0,0,0.5); display:flex; align-items:center; justify-content:center; z-index:10000; }',
      '.ontology-dialog { background:var(--bg); border:1px solid var(--border); border-radius:8px; padding:16px; min-width:400px; max-width:600px; max-height:80vh; overflow-y:auto; }',
      '.ontology-dialog-title { font-size:14px; font-weight:600; margin-bottom:12px; }',
      '.ontology-dialog-body { display:flex; flex-direction:column; gap:8px; }',
      '.ontology-dialog-field { display:flex; flex-direction:column; gap:2px; font-size:11px; color:var(--muted); }',
      '.ontology-dialog-field input, .ontology-dialog-field select, .ontology-dialog-field textarea { background:var(--input-bg); color:var(--text); border:1px solid var(--border); border-radius:4px; padding:6px 8px; font-size:12px; }',
      '.ontology-dialog-field textarea { resize:vertical; }',
      '.ontology-dialog-field input[type="checkbox"] { width:auto; padding:0; }',
      '.ontology-dialog-separator { padding:8px 0 4px; font-size:12px; font-weight:600; color:var(--text); border-top:1px solid var(--border); margin-top:4px; }',
      '.ontology-dialog-actions { display:flex; justify-content:flex-end; gap:8px; margin-top:12px; }',
    ].join('\n');
    document.head.appendChild(style);
  }
})();
