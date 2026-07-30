/**
 * Ontology Editor v2 — Sidebar catalog.
 * Spec: intellect-team/specs/ontology-editor-v2/prd.md (FR-1.x)
 *
 * Renders into #panelOntology:
 *   - Graph DB health status
 *   - Scope selector (project > team > personal > global)
 *   - Named-graph tree grouped by namespace, with sub_scope leaves
 *   - Search box
 *   - New-graph / Import / Export buttons
 *   - Context menu on graph nodes (rename topic, delete, export, set default)
 *
 * Exposes window.OntologySidebar with:
 *   render(health, state, callbacks) -> renders sidebar
 *   refreshGraphTree() -> re-fetch /graphs and re-render tree
 *   getState() -> { scope, namespace, sub_scope, graph_uri }
 */
(function () {
  'use strict';

  // ── State ────────────────────────────────────────────────────────────────
  var _state = {
    scope: 'global',
    namespace: 'schema-kg',
    sub_scope: '',
    graph_uri: '',
  };
  var _health = null;
  var _graphs = [];           // [{uri, namespace, sub_scope, triples}]
  var _searchQuery = '';
  var _defaultGraphs = {};    // {scope: graph_uri} from localStorage
  var _collapsed = {};        // {namespace: bool} collapsed state
  var _callbacks = {};        // {onGraphSelect, onScopeChange, onRefresh}

  // ── Helpers ──────────────────────────────────────────────────────────────
  function _t(key, fallback) {
    if (typeof t === 'function') {
      var v = t(key);
      if (v && v !== key) return v;
    }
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
    if (opts.formData !== undefined) {
      fetchOpts.body = opts.formData;
    } else if (opts.body !== undefined) {
      fetchOpts.headers['Content-Type'] = 'application/json';
      fetchOpts.body = JSON.stringify(opts.body);
    }
    var r = await fetch(_resolveUrl(path), fetchOpts);
    var data;
    try { data = await r.json(); } catch (e) { data = {}; }
    if (!r.ok) {
      var err = new Error(data.error || ('HTTP ' + r.status));
      err.status = r.status; err.data = data;
      throw err;
    }
    return data;
  }
  function _loadDefaultGraphs() {
    try {
      _defaultGraphs = JSON.parse(localStorage.getItem('ontology_default_graphs') || '{}');
    } catch (e) { _defaultGraphs = {}; }
  }
  function _saveDefaultGraphs() {
    try { localStorage.setItem('ontology_default_graphs', JSON.stringify(_defaultGraphs)); } catch (e) {}
  }

  // ── Render ───────────────────────────────────────────────────────────────
  function render(health, state, callbacks) {
    _health = health;
    if (state) Object.assign(_state, state);
    if (callbacks) _callbacks = callbacks;
    _loadDefaultGraphs();

    var sidebar = document.getElementById('panelOntology');
    if (!sidebar) return;

    var healthLine = (health && health.status === 'ok')
      ? '<span class="onto-status-dot"></span>'
      : '<span class="onto-status-dot error"></span>';
    var backendLabel = (health && health.backend) ? health.backend : (health && health.status || 'unknown');

    sidebar.innerHTML =
      '<div class="panel-head">' +
        '<span data-i18n="tab_ontology">Ontology</span>' +
        '<div class="panel-head-actions">' +
          '<button class="panel-head-btn has-tooltip has-tooltip--bottom" onclick="OntologySidebar.refresh()" data-tooltip="Refresh" aria-label="Refresh"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg></button>' +
        '</div>' +
      '</div>' +
      '<div class="panel-head-sub" id="ontologySidebarHealth">' +
        '<div class="onto-status-row" onclick="OntologySidebar.showHealthDetail()">' +
          healthLine +
          '<span class="onto-status-text">' + _esc(backendLabel) + '</span>' +
          '<span class="onto-status-detail">ⓘ</span>' +
        '</div>' +
      '</div>' +
      '<div class="onto-sidebar-body">' +
        '<label class="onto-editor-field"><span>' + _esc(_t('ontology_scope', 'Scope')) + '</span>' +
          '<select id="ontologyScopeSelect" class="onto-scope-select" onchange="OntologySidebar.onScopeChange()"></select></label>' +
        '<input id="ontologySearchInput" class="onto-search-input" placeholder="' + _esc(_t('ontology_search_placeholder', 'Search graphs...')) + '" oninput="OntologySidebar.onSearch(this.value)">' +
        '<div class="onto-graph-tree" id="ontologyGraphTree">' +
          '<div class="onto-graph-empty">' + _esc(_t('ontology_loading', 'Loading...')) + '</div>' +
        '</div>' +
        '<div class="onto-sidebar-actions">' +
          '<button class="primary" onclick="OntologySidebar.openNewGraphDialog()">+ ' + _esc(_t('ontology_new_graph', 'New Graph')) + '</button>' +
          '<button onclick="OntologySidebar.openImportDialog()">📥 ' + _esc(_t('ontology_import', 'Import')) + '</button>' +
          '<button onclick="OntologySidebar.openExportDialog()">📤 ' + _esc(_t('ontology_export', 'Export')) + '</button>' +
        '</div>' +
      '</div>';

    _renderScopeSelect();
    // Async load graph tree
    refreshGraphTree();
  }

  function _renderScopeSelect() {
    var sel = document.getElementById('ontologyScopeSelect');
    if (!sel) return;
    var scopes = (_health && _health.scopes) ? _health.scopes : { global: true };
    // Scopes object from /health: { "personal/alice-001": true, "team/t1": true, "global": true }
    // Order: project > team > personal > global
    var keys = Object.keys(scopes);
    keys.sort(function (a, b) {
      function rank(k) {
        if (k.indexOf('project/') === 0) return 0;
        if (k.indexOf('team/') === 0) return 1;
        if (k.indexOf('personal/') === 0) return 2;
        return 3; // global
      }
      return rank(a) - rank(b);
    });
    // Auto-select first writable scope if current is global and writable scopes exist
    var writableKeys = keys.filter(function (k) { return k !== 'global'; });
    if (_state.scope === 'global' && writableKeys.length > 0) {
      var firstWritable = writableKeys[0];
      _state.scope = typeof scopes[firstWritable] === 'string' ? scopes[firstWritable] : firstWritable;
    }

    sel.innerHTML = keys.map(function (k) {
      var val = k === 'global' ? 'global' : (typeof scopes[k] === 'string' ? scopes[k] : k);
      var label = k === 'global' ? 'Global (system)' : k;
      return '<option value="' + _esc(val) + '"' + (val === _state.scope ? ' selected' : '') + '>' + _esc(label) + '</option>';
    }).join('');
  }

  // ── Graph tree ───────────────────────────────────────────────────────────
  async function refreshGraphTree() {
    var treeEl = document.getElementById('ontologyGraphTree');
    if (!treeEl) return;
    try {
      var data = await _api('/api/ontology/graphs?scope=' + encodeURIComponent(_state.scope));
      _graphs = data.graphs || [];
    } catch (e) {
      treeEl.innerHTML = '<div class="onto-graph-empty">' + _esc(e.message) + '</div>';
      return;
    }
    _renderGraphTree();
  }

  function _renderGraphTree() {
    var treeEl = document.getElementById('ontologyGraphTree');
    if (!treeEl) return;

    // Group by namespace
    var byNs = {};
    _graphs.forEach(function (g) {
      if (!byNs[g.namespace]) byNs[g.namespace] = [];
      byNs[g.namespace].push(g);
    });

    // Apply search filter
    var q = _searchQuery.trim().toLowerCase();
    var filteredNs = Object.keys(byNs);
    if (q) {
      filteredNs = filteredNs.filter(function (ns) {
        if (ns.toLowerCase().indexOf(q) >= 0) return true;
        return byNs[ns].some(function (g) {
          return (g.sub_scope || '').toLowerCase().indexOf(q) >= 0;
        });
      });
    }

    // Sort namespaces: skills-kg last (read-only system)
    filteredNs.sort(function (a, b) {
      if (a === 'skills-kg') return 1;
      if (b === 'skills-kg') return -1;
      return a.localeCompare(b);
    });

    if (!filteredNs.length) {
      treeEl.innerHTML = '<div class="onto-graph-empty">' +
        _esc(_t('ontology_no_graphs', 'No graphs found.')) + '</div>';
      return;
    }

    var html = filteredNs.map(function (ns) {
      var graphs = byNs[ns];
      var totalTriples = graphs.reduce(function (s, g) { return s + (g.triples || 0); }, 0);
      var isRO = (ns === 'skills-kg');
      var collapsed = _collapsed[ns];
      var defaultG = _defaultGraphs[_state.scope];

      var childrenHtml = collapsed ? '' : graphs.map(function (g) {
        var isDefault = (g.uri === defaultG);
        var isSelected = (g.uri === _state.graph_uri);
        var sub = g.sub_scope || ('(' + _t('ontology_root', 'root') + ')');
        var icon = g.sub_scope ? '📄' : '◯';
        return '<div class="onto-graph-leaf' + (isSelected ? ' selected' : '') + '"' +
          ' onclick="OntologySidebar.selectGraph(\'' + _esc(g.uri).replace(/'/g, "\\'") + '\')"' +
          ' oncontextmenu="OntologySidebar.showContextMenu(event, \'' + _esc(g.uri).replace(/'/g, "\\'") + '\'); return false"' +
          ' title="' + _esc(g.uri) + '">' +
          '<span class="leaf-icon">' + icon + '</span>' +
          '<span class="leaf-name">' + _esc(sub) + (isDefault ? ' ★' : '') + '</span>' +
          '<span class="leaf-count">' + (g.triples || 0) + '</span>' +
          '</div>';
      }).join('');

      return '<div class="onto-graph-group">' +
        '<div class="onto-graph-group-head" onclick="OntologySidebar.toggleGroup(\'' + _esc(ns) + '\')">' +
          '<span class="caret">' + (collapsed ? '▶' : '▼') + '</span>' +
          '<span class="icon">📁</span>' +
          '<span>' + _esc(ns) + '</span>' +
          (isRO ? '<span class="readonly-flag">(RO)</span>' : '') +
          '<span class="count">' + totalTriples + '</span>' +
        '</div>' +
        '<div class="onto-graph-group-body">' + childrenHtml + '</div>' +
      '</div>';
    }).join('');

    treeEl.innerHTML = html;
  }

  // ── Event handlers (exposed on window.OntologySidebar) ───────────────────
  function onScopeChange() {
    var sel = document.getElementById('ontologyScopeSelect');
    if (!sel) return;
    _state.scope = sel.value;
    _state.graph_uri = '';
    _state.namespace = 'schema-kg';
    _state.sub_scope = '';
    console.log('onScopeChange: scope=', _state.scope);
    refreshGraphTree().then(function () {
      console.log('refreshGraphTree done, _graphs.length=', _graphs.length);
      if (_graphs.length > 0) {
        var firstGraph = _graphs[0];
        console.log('selecting first graph:', firstGraph.uri, 'sub_scope:', firstGraph.sub_scope);
        selectGraph(firstGraph.uri);
        console.log('after selectGraph, _state.sub_scope=', _state.sub_scope);
        if (_callbacks.onScopeChange) _callbacks.onScopeChange(_state);
        if (_callbacks.onGraphSelect) _callbacks.onGraphSelect(_state);
      } else {
        if (_callbacks.onScopeChange) _callbacks.onScopeChange(_state);
      }
    });
  }

  function onSearch(q) {
    _searchQuery = q || '';
    _renderGraphTree();
  }

  function toggleGroup(ns) {
    _collapsed[ns] = !_collapsed[ns];
    _renderGraphTree();
  }

  function selectGraph(uri) {
    // Find graph in _graphs
    var g = null;
    for (var i = 0; i < _graphs.length; i++) {
      if (_graphs[i].uri === uri) { g = _graphs[i]; break; }
    }
    if (!g) return;
    _state.graph_uri = uri;
    _state.namespace = g.namespace;
    _state.sub_scope = g.sub_scope || '';
    _renderGraphTree();
    if (_callbacks.onGraphSelect) _callbacks.onGraphSelect(_state);
  }

  function showContextMenu(ev, uri) {
    // Close any existing menu
    _closeContextMenu();
    var g = null;
    for (var i = 0; i < _graphs.length; i++) {
      if (_graphs[i].uri === uri) { g = _graphs[i]; break; }
    }
    if (!g) return;
    var isRO = (g.namespace === 'skills-kg');
    var isDefault = (_defaultGraphs[_state.scope] === uri);

    var menu = document.createElement('div');
    menu.className = 'onto-ctx-menu';
    menu.id = '_ontoCtxMenu';
    menu.style.left = ev.clientX + 'px';
    menu.style.top = ev.clientY + 'px';

    var items = [];
    items.push({ label: _t('ontology_set_default', 'Set as default graph'), action: function () {
      _defaultGraphs[_state.scope] = uri;
      _saveDefaultGraphs();
      _renderGraphTree();
    }, disabled: isDefault });
    items.push({ label: _t('ontology_export', 'Export'), action: function () {
      _openExportDialogForGraph(uri);
    } });
    if (g.sub_scope && !isRO) {
      items.push({ label: _t('ontology_rename_topic', 'Rename topic'), action: function () {
        var newName = prompt(_t('ontology_rename_topic_prompt', 'New topic name:'), g.sub_scope);
        if (newName && newName !== g.sub_scope) {
          _renameTopic(uri, newName);
        }
      } });
    }
    if (!isRO) {
      items.push({ divider: true });
      items.push({ label: _t('ontology_delete_graph', 'Delete graph'), danger: true, action: function () {
        if (confirm(_t('ontology_delete_confirm', 'Delete this graph and all its triples?') + '\n' + uri)) {
          _deleteGraph(uri);
        }
      } });
    }

    items.forEach(function (it) {
      if (it.divider) {
        var d = document.createElement('div');
        d.className = 'onto-ctx-menu-divider';
        menu.appendChild(d);
        return;
      }
      var el = document.createElement('div');
      el.className = 'onto-ctx-menu-item' + (it.danger ? ' danger' : '') + (it.disabled ? ' disabled' : '');
      el.textContent = it.label;
      if (!it.disabled) {
        el.onclick = function () { it.action(); _closeContextMenu(); };
      }
      menu.appendChild(el);
    });
    document.body.appendChild(menu);
    // Close on outside click
    setTimeout(function () {
      document.addEventListener('click', _closeContextMenu, { once: true });
    }, 0);
  }

  function _closeContextMenu() {
    var existing = document.getElementById('_ontoCtxMenu');
    if (existing) existing.remove();
  }

  // ── Graph operations ────────────────────────────────────────────────────
  function openNewGraphDialog() {
    var namespaces = ['schema-kg', 'business-kg', 'document-kg'];
    var nsOpts = namespaces.map(function (n) {
      return '<option value="' + _esc(n) + '">' + _esc(n) + '</option>';
    }).join('');
    var html =
      '<div class="ontology-dialog-field"><span>Namespace *</span>' +
        '<select id="_ontoNewNs">' + nsOpts + '</select></div>' +
      '<div class="ontology-dialog-field"><span>Topic / Sub-scope (optional for schema-kg, document-kg)</span>' +
        '<input id="_ontoNewTopic" placeholder="e.g. customer_ontology"></div>' +
      '<div class="ontology-dialog-field"><span>Template</span>' +
        '<select id="_ontoNewTpl"><option value="empty">(empty)</option><option value="basic_owl">Basic OWL</option></select></div>';
    _showDialog({
      title: _t('ontology_new_graph', 'New Graph'),
      bodyHtml: html,
      onOk: function () {
        var ns = document.getElementById('_ontoNewNs').value;
        var topic = document.getElementById('_ontoNewTopic').value.trim();
        var tpl = document.getElementById('_ontoNewTpl').value;
        _api('/api/ontology/graphs?scope=' + encodeURIComponent(_state.scope), {
          method: 'POST',
          body: { namespace: ns, sub_scope: topic || undefined, template: tpl || 'empty' },
        }).then(function (data) {
          if (data && data.uri) {
            refreshGraphTree().then(function () {
              selectGraph(data.uri);
              if (_callbacks.onGraphSelect) _callbacks.onGraphSelect(_state);
            });
          } else {
            refreshGraphTree();
          }
        }).catch(function (e) { alert(e.message); });
      },
    });
  }

  function _deleteGraph(uri) {
    _api('/api/ontology/graphs?uri=' + encodeURIComponent(uri), { method: 'DELETE' })
      .then(function () {
        if (_state.graph_uri === uri) {
          _state.graph_uri = '';
          _state.sub_scope = '';
        }
        refreshGraphTree();
        if (_callbacks.onGraphDelete) _callbacks.onGraphDelete(uri);
      })
      .catch(function (e) { alert(e.message); });
  }

  function _renameTopic(uri, newName) {
    // Rename = create new graph with new sub_scope, copy triples, delete old
    // Backend doesn't have a direct rename endpoint; do client-side via export+import
    alert('Rename topic not yet implemented. Use export + import to new graph + delete old.');
  }

  // ── Import ───────────────────────────────────────────────────────────────
  function openImportDialog() {
    var html =
      '<div class="ontology-dialog-field"><span>File (.owl/.rdf/.ttl/.nt/.jsonld)</span>' +
        '<input type="file" id="_ontoImpFile" accept=".owl,.rdf,.ttl,.nt,.json,.jsonld,.json-ld"></div>' +
      '<div class="ontology-dialog-field"><span>Or paste RDF content</span>' +
        '<textarea id="_ontoImpContent" rows="6" placeholder="@prefix ..."></textarea></div>' +
      '<div class="ontology-dialog-field"><span>Target graph</span>' +
        '<select id="_ontoImpTarget"><option value="">(current selection)</option></select></div>' +
      '<div class="ontology-dialog-field"><span>Or new sub_scope</span>' +
        '<input id="_ontoImpTopic" placeholder="e.g. new_topic"></div>' +
      '<div class="ontology-dialog-field"><span>Mode</span>' +
        '<select id="_ontoImpMode"><option value="merge">Merge (append)</option><option value="replace">Replace (drop first)</option></select></div>';
    _showDialog({
      title: _t('ontology_import', 'Import'),
      bodyHtml: html,
      onOk: function () {
        var fileInput = document.getElementById('_ontoImpFile');
        var content = document.getElementById('_ontoImpContent').value;
        var topic = document.getElementById('_ontoImpTopic').value.trim();
        var mode = document.getElementById('_ontoImpMode').value;
        var file = fileInput.files && fileInput.files[0];

        if (!file && !content.trim()) {
          alert('Choose a file or paste content.');
          return false; // keep dialog open
        }

        var formData = new FormData();
        formData.append('scope', _state.scope);
        formData.append('namespace', _state.namespace);
        if (topic) formData.append('sub_scope', topic);
        else if (_state.sub_scope) formData.append('sub_scope', _state.sub_scope);
        formData.append('mode', mode);
        if (file) {
          formData.append('file', file);
        } else {
          // paste content as a synthetic file
          var fmt = 'turtle';
          formData.append('format', fmt);
          formData.append('file', new Blob([content], { type: 'text/turtle' }), 'paste.ttl');
        }

        _api('/api/ontology/import', { method: 'POST', formData: formData })
          .then(function (data) {
            alert('Imported ' + (data.imported || 0) + ' triples (' + (data.skipped || 0) + ' skipped).');
            refreshGraphTree();
            // Select the target graph
            if (data.target_graph) {
              selectGraph(data.target_graph);
              if (_callbacks.onGraphSelect) _callbacks.onGraphSelect(_state);
            }
            if (_callbacks.onImport) _callbacks.onImport(data);
          })
          .catch(function (e) { alert(e.message); });
      },
    });
  }

  // ── Export ───────────────────────────────────────────────────────────────
  function openExportDialog() {
    if (!_state.graph_uri) {
      alert('Select a graph to export.');
      return;
    }
    _openExportDialogForGraph(_state.graph_uri);
  }

  function _openExportDialogForGraph(uri) {
    var html =
      '<div class="ontology-dialog-field"><span>Format</span>' +
        '<select id="_ontoExpFmt">' +
          '<option value="turtle">Turtle (.ttl)</option>' +
          '<option value="xml">RDF/XML (.rdf)</option>' +
          '<option value="json-ld">JSON-LD (.jsonld)</option>' +
          '<option value="nt">N-Triples (.nt)</option>' +
        '</select></div>' +
      '<div class="ontology-dialog-field"><span>Graph URI</span>' +
        '<input value="' + _esc(uri) + '" readonly class="uri-readonly"></div>';
    _showDialog({
      title: _t('ontology_export', 'Export'),
      bodyHtml: html,
      okLabel: 'Download',
      onOk: function () {
        var fmt = document.getElementById('_ontoExpFmt').value;
        var ext = { turtle: 'ttl', xml: 'rdf', 'json-ld': 'jsonld', nt: 'nt' }[fmt] || 'ttl';
        _api('/api/ontology/export?uri=' + encodeURIComponent(uri) + '&format=' + encodeURIComponent(fmt))
          .then(function (data) {
            var blob = new Blob([data.data || ''], { type: 'text/plain' });
            var url = URL.createObjectURL(blob);
            var a = document.createElement('a');
            a.href = url;
            a.download = 'ontology-' + Date.now() + '.' + ext;
            a.click();
            URL.revokeObjectURL(url);
          })
          .catch(function (e) { alert(e.message); });
      },
    });
  }

  // ── Health detail ────────────────────────────────────────────────────────
  function showHealthDetail() {
    if (!_health) return;
    var lines = ['Status: ' + (_health.status || 'unknown')];
    if (_health.backend) lines.push('Backend: ' + _health.backend);
    if (_health.endpoint) lines.push('Endpoint: ' + _health.endpoint);
    if (_health.detail) lines.push('Detail: ' + _health.detail);
    if (_health.scopes) lines.push('Scopes: ' + Object.keys(_health.scopes).join(', '));
    alert(lines.join('\n'));
  }

  // ── Dialog helper ────────────────────────────────────────────────────────
  function _showDialog(opts) {
    var overlay = document.createElement('div');
    overlay.className = 'ontology-dialog-overlay';
    overlay.innerHTML =
      '<div class="ontology-dialog">' +
        '<div class="ontology-dialog-title">' + _esc(opts.title) + '</div>' +
        '<div class="ontology-dialog-body">' + (opts.bodyHtml || '') + '</div>' +
        '<div class="ontology-dialog-actions">' +
          '<button onclick="this.closest(\'.ontology-dialog-overlay\').remove()">Cancel</button>' +
          '<button class="primary" id="_ontoDlgOk">' + _esc(opts.okLabel || 'OK') + '</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(overlay);
    overlay.querySelector('#_ontoDlgOk').onclick = function () {
      var keepOpen = false;
      if (opts.onOk) keepOpen = opts.onOk();
      if (keepOpen === false) return; // keep open
      overlay.remove();
    };
    overlay.addEventListener('click', function (e) {
      if (e.target === overlay) overlay.remove();
    });
  }

  // ── Public API ───────────────────────────────────────────────────────────
  window.OntologySidebar = {
    render: render,
    refreshGraphTree: refreshGraphTree,
    refresh: function () {
      // Re-render everything (called by panel refresh button)
      if (_callbacks.onRefresh) _callbacks.onRefresh();
      else { render(_health, _state, _callbacks); }
    },
    getState: function () { return Object.assign({}, _state); },
    setState: function (s) { if (s) Object.assign(_state, s); },
    onScopeChange: onScopeChange,
    onSearch: onSearch,
    toggleGroup: toggleGroup,
    selectGraph: selectGraph,
    showContextMenu: showContextMenu,
    openNewGraphDialog: openNewGraphDialog,
    openImportDialog: openImportDialog,
    openExportDialog: openExportDialog,
    showHealthDetail: showHealthDetail,
  };
})();
