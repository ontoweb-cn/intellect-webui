/**
 * Ontology Editor v3 — Two-pane workspace editor.
 * Spec: intellect-team/specs/ontology-editor-v2/spec-v3.md (FR-2.x)
 *
 * Two-pane layout (3栏→2栏, 注释面板合入属性面板):
 *   ┌─────────────┬─────────────────────────────────────┐
 *   │ 树形导航 30% │ [属性] [可视化]              属性 70% │
 *   │             │ ─────────────────────────────────── │
 *   │ • ClassA    │ 字段编辑区                          │
 *   │   ├ SubA    │ ─────────────────────────────────── │
 *   │   └ SubB    │ Annotations 区（选 predicate + 值） │
 *   │ • ClassB    │ ─────────────────────────────────── │
 *   │             │ Comments 区（直接填值）             │
 *   └─────────────┴─────────────────────────────────────┘
 *
 * Renders into #ontologyTabContent. Exposes window.OntologyEditor.
 *
 * Public API:
 *   render(tab, state) -> renders two-pane for given tab
 *   where tab ∈ {'classes','properties','individuals'}
 *   and state = {scope, namespace, sub_scope, graph_uri, readonly, naming_prefix}
 */
(function () {
  'use strict';

  // ── State ────────────────────────────────────────────────────────────────
  var _tab = 'classes';
  var _state = { scope: 'global', namespace: 'schema-kg', sub_scope: '', graph_uri: '', readonly: false, naming_prefix: '' };
  var _data = { classes: [], properties: [], individuals: [] };
  var _selectedUri = null;       // currently selected node in left tree
  var _midView = { classes: 'props', properties: 'props', individuals: 'props' }; // props|vis
  var _searchQuery = '';
  var _annotationsCache = [];    // v3: 缓存当前选中实体的 annotations（含 comments）
  var _individualPropertiesCache = []; // 缓存当前选中individual的属性值

  // v3: 可选 annotation predicate（与后端 _EMBEDDED_ANN_PREDICATES 对应）
  var _ANN_PREDICATES = [
    { pred: 'http://www.w3.org/2000/01/rdf-schema#label', label: 'rdfs:label' },
    { pred: 'http://www.w3.org/2000/01/rdf-schema#comment', label: 'rdfs:comment' },
    { pred: 'http://www.w3.org/2004/02/skos/core#definition', label: 'skos:definition' },
    { pred: 'http://www.w3.org/2004/02/skos/core#prefLabel', label: 'skos:prefLabel' },
    { pred: 'http://www.w3.org/2004/02/skos/core#altLabel', label: 'skos:altLabel' },
    { pred: 'http://purl.org/dc/terms/creator', label: 'dc:creator' },
    { pred: 'http://purl.org/dc/terms/created', label: 'dc:created' },
    { pred: 'http://purl.org/dc/terms/modified', label: 'dc:modified' },
  ];

  // ── Helpers ──────────────────────────────────────────────────────────────
  function _t(key, fallback) {
    if (typeof t === 'function') {
      var v = t(key);
      // i18n.js returns the key itself when no translation found; use fallback in that case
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
  function _escAttr(s) {
    return String(s == null ? '' : s).replace(/'/g, "\\'").replace(/"/g, '&quot;');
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
    if (opts.body !== undefined) {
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
  function _shortUri(uri) {
    if (!uri) return '';
    var prefixes = [
      ['http://www.w3.org/2002/07/owl#', 'owl:'],
      ['http://www.w3.org/2000/01/rdf-schema#', 'rdfs:'],
      ['http://www.w3.org/1999/02/22-rdf-syntax-ns#', 'rdf:'],
      ['http://www.w3.org/2001/XMLSchema#', 'xsd:'],
      ['http://intellect.local/kg/', 'kg:'],
    ];
    for (var i = 0; i < prefixes.length; i++) {
      if (uri.indexOf(prefixes[i][0]) === 0) return prefixes[i][1] + uri.substring(prefixes[i][0].length);
    }
    if (uri.length > 60) {
      var idx = Math.max(uri.lastIndexOf('#'), uri.lastIndexOf('/'));
      if (idx > 0) return '...' + uri.substring(idx);
    }
    return uri;
  }
  function _loadMidView() {
    try {
      var v = JSON.parse(localStorage.getItem('ontology_mid_view') || '{}');
      Object.assign(_midView, v);
    } catch (e) {}
  }
  function _saveMidView() {
    try { localStorage.setItem('ontology_mid_view', JSON.stringify(_midView)); } catch (e) {}
  }
  function _qs() {
    var qs = '?scope=' + encodeURIComponent(_state.scope) + '&namespace=' + encodeURIComponent(_state.namespace);
    if (_state.sub_scope) qs += '&topic=' + encodeURIComponent(_state.sub_scope);
    return qs;
  }

  // ── Public API: render ───────────────────────────────────────────────────
  function render(tab, state) {
    console.log('OntologyEditor.render called with tab:', tab, 'state:', state);
    _tab = tab;
    if (state) Object.assign(_state, state);
    _loadMidView();
    var el = document.getElementById('ontologyTabContent');
    console.log('ontologyTabContent element:', el);
    if (!el) {
      console.error('ontologyTabContent element not found!');
      return;
    }

    // v3: Two-pane shell (left 30% / mid 70%, no right pane)
    el.innerHTML =
      '<div class="ontology-workspace ontology-workspace-v3">' +
        '<div class="panel" id="ontoLeftPane">' +
          '<input class="onto-search-input" placeholder="' + _esc(_t('ontology_search_placeholder', 'Search...')) + '" oninput="OntologyEditor.onSearch(this.value)" style="margin-bottom:6px">' +
          '<div id="ontoTree" class="onto-tree">' + _esc(_t('ontology_loading', 'Loading...')) + '</div>' +
        '</div>' +
        '<div class="panel" id="ontoMidPane">' +
          '<div class="onto-mid-tabs">' +
            '<button class="' + (_midView[tab] === 'props' ? 'active' : '') + '" onclick="OntologyEditor.setMidView(\'props\')">' + _esc(_t('ontology_view_props', '属性')) + '</button>' +
            '<button class="' + (_midView[tab] === 'vis' ? 'active' : '') + '" onclick="OntologyEditor.setMidView(\'vis\')">' + _esc(_t('ontology_view_vis', '可视化')) + '</button>' +
            (!_state.readonly ? '<button class="onto-mid-action" onclick="OntologyEditor.addChildNode()">+ 子节点</button>' : '') +
            (!_state.readonly && tab === 'individuals' ? '<button class="onto-mid-action" onclick="OntologyEditor.addIndividual()">+ 新建 Individual</button>' : '') +
          '</div>' +
          '<div id="ontoMidBody"></div>' +
        '</div>' +
      '</div>';
    // Load data then render panes
    console.log('Calling _loadDataAndRender...');
    _loadDataAndRender();
  }

  async function _loadDataAndRender() {
    try {
      console.log('_loadDataAndRender: _tab=', _tab, '_state=', _state);
      if (_tab === 'classes') {
        var d = await _api('/api/ontology/classes' + _qs());
        console.log('API response:', d);
        _data.classes = d.classes || [];
        console.log('_data.classes length:', _data.classes.length);
      } else if (_tab === 'properties') {
        var d = await _api('/api/ontology/properties' + _qs());
        _data.properties = d.properties || [];
      } else if (_tab === 'individuals') {
        var promises = [
          _api('/api/ontology/individuals' + _qs()),
          _api('/api/ontology/classes' + _qs()),
          _api('/api/ontology/properties' + _qs())
        ];
        var results = await Promise.all(promises);
        _data.individuals = results[0].individuals || [];
        _data.classes = results[1].classes || [];
        _data.properties = results[2].properties || [];
      }
    } catch (e) {
      console.error('_loadDataAndRender error:', e);
      var treeEl = document.getElementById('ontoTree');
      if (treeEl) treeEl.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
      return;
    }
    _renderLeftTree();
    _renderMidPane();
  }

  // ── Left tree ────────────────────────────────────────────────────────────
  function _currentList() {
    if (_tab === 'classes') return _data.classes;
    if (_tab === 'properties') return _data.properties;
    return _data.individuals;
  }
  function _itemUri(item) {
    if (_tab === 'classes') return item.class;
    if (_tab === 'properties') return item.prop;
    return item.ind;
  }
  function _itemLabel(item) {
    return item.label || _shortUri(_itemUri(item));
  }

  function _renderLeftTree() {
    var el = document.getElementById('ontoTree');
    if (!el) return;
    var items = _currentList();

    // Filter
    var q = _searchQuery.trim().toLowerCase();
    var filtered = q ? items.filter(function (it) {
      var uri = _itemUri(it);
      var label = _itemLabel(it);
      return uri.toLowerCase().indexOf(q) >= 0 || label.toLowerCase().indexOf(q) >= 0;
    }) : items;

    if (_tab === 'classes' || _tab === 'properties') {
      _renderTreeHierarchy(el, filtered);
    } else {
      _renderIndividualsList(el, filtered);
    }
  }

  function _renderTreeHierarchy(el, items) {
    var parentKey = _tab === 'classes' ? 'parent' : 'parent';
    var byUri = {};
    items.forEach(function (it) { byUri[_itemUri(it)] = it; });
    var roots = [];
    items.forEach(function (it) {
      var p = it[parentKey];
      if (!p || !byUri[p]) roots.push(it);
    });
    roots.sort(function (a, b) { return _itemLabel(a).localeCompare(_itemLabel(b)); });

    var html = '';
    function walk(item, depth) {
      var uri = _itemUri(item);
      var children = items.filter(function (x) { return x[parentKey] === uri; });
      children.sort(function (a, b) { return _itemLabel(a).localeCompare(_itemLabel(b)); });
      var hasChildren = children.length > 0;
      var isSelected = uri === _selectedUri;
      html += '<div class="onto-tree-node' + (isSelected ? ' selected' : '') + '"' +
        ' onclick="OntologyEditor.selectNode(\'' + _escAttr(uri) + '\')"' +
        ' oncontextmenu="OntologyEditor.showTreeContextMenu(event, \'' + _escAttr(uri) + '\'); return false"' +
        ' style="padding-left:' + (4 + depth * 12) + 'px">' +
        '<span class="caret">' + (hasChildren ? '▾' : '·') + '</span>' +
        '<span class="label" title="' + _esc(uri) + '">' + _esc(_itemLabel(item)) + '</span>' +
        '</div>';
      if (hasChildren) {
        html += '<div class="onto-tree-children">';
        children.forEach(function (c) { walk(c, depth + 1); });
        html += '</div>';
      }
    }
    roots.forEach(function (r) { walk(r, 0); });
    if (!roots.length) {
      html = '<div class="ontology-empty">' + _esc(_t('ontology_no_data', 'No data found.')) + '</div>';
    }
    el.innerHTML = html;
  }

  function _renderIndividualsList(el, items) {
    // Group by rdf:type
    var byType = {};
    items.forEach(function (it) {
      var type = it.type || '(untyped)';
      if (!byType[type]) byType[type] = [];
      byType[type].push(it);
    });
    var types = Object.keys(byType).sort();
    var html = '';
    types.forEach(function (type) {
      html += '<div class="onto-tree-node" style="font-weight:600;color:var(--muted);cursor:default"><span class="caret">▾</span><span class="label">' + _esc(_shortUri(type)) + ' (' + byType[type].length + ')</span></div>';
      html += '<div class="onto-tree-children">';
      byType[type].sort(function (a, b) { return _itemLabel(a).localeCompare(_itemLabel(b)); });
      byType[type].forEach(function (it) {
        var uri = _itemUri(it);
        var isSelected = uri === _selectedUri;
        html += '<div class="onto-tree-node' + (isSelected ? ' selected' : '') + '"' +
          ' onclick="OntologyEditor.selectNode(\'' + _escAttr(uri) + '\')"' +
          ' oncontextmenu="OntologyEditor.showTreeContextMenu(event, \'' + _escAttr(uri) + '\'); return false"' +
          '><span class="caret">·</span><span class="label" title="' + _esc(uri) + '">' + _esc(_itemLabel(it)) + '</span></div>';
      });
      html += '</div>';
    });
    if (!types.length) {
      html = '<div class="ontology-empty">' + _esc(_t('ontology_no_data', 'No data found.')) + '</div>';
    }
    el.innerHTML = html;
  }

  // ── Mid pane (props / vis) ───────────────────────────────────────────────
  function setMidView(view) {
    _midView[_tab] = view;
    _saveMidView();
    // Update active button
    var btns = document.querySelectorAll('.onto-mid-tabs button');
    if (btns.length >= 2) {
      btns[0].classList.toggle('active', view === 'props');
      btns[1].classList.toggle('active', view === 'vis');
    }
    _renderMidPane();
  }

  function _renderMidPane() {
    var el = document.getElementById('ontoMidBody');
    if (!el) return;
    if (_midView[_tab] === 'vis') {
      _renderVisualization(el);
    } else {
      _renderPropertyForm(el);
    }
  }

  // v3: selectNode 时同步加载 annotations（用于属性面板的 annotations/comments 区）
  async function _loadAnnotationsForSelected() {
    if (!_selectedUri) { _annotationsCache = []; _individualPropertiesCache = []; return; }
    try {
      var data = await _api('/api/ontology/annotations?uri=' + encodeURIComponent(_selectedUri));
      _annotationsCache = data.annotations || [];
    } catch (e) { _annotationsCache = []; }
    
    if (_tab === 'individuals') {
      try {
        var propsData = await _api('/api/ontology/individuals/' + encodeURIComponent(_selectedUri) + '/properties' + _qs());
        _individualPropertiesCache = propsData.properties || [];
      } catch (e) { _individualPropertiesCache = []; }
    } else {
      _individualPropertiesCache = [];
    }
    
    if (_midView[_tab] === 'props') {
      var annEl = document.getElementById('ontoAnnotationsSection');
      var cmtEl = document.getElementById('ontoCommentsSection');
      if (annEl) annEl.innerHTML = _renderAnnotationsList();
      if (cmtEl) cmtEl.innerHTML = _renderCommentsList();
      if (_tab === 'individuals') {
        var propEl = document.getElementById('ontoIndividualPropertiesSection');
        if (propEl) propEl.innerHTML = _renderIndividualPropertiesList();
        var propTitleEl = document.querySelector('.onto-section-title');
        if (propTitleEl && propTitleEl.textContent.indexOf('PROPERTY VALUES') >= 0) {
          propTitleEl.textContent = 'PROPERTY VALUES (' + (_individualPropertiesCache || []).length + ')';
        }
      }
    } else if (_midView[_tab] === 'vis') {
      // 可视化视图：属性数据加载完成后重新渲染
      _renderMidPane();
    }
  }

  function _currentItem() {
    if (!_selectedUri) return null;
    var list = _currentList();
    for (var i = 0; i < list.length; i++) {
      if (_itemUri(list[i]) === _selectedUri) return list[i];
    }
    return null;
  }

  function _renderPropertyForm(el) {
    console.log('_renderPropertyForm called: _tab=', _tab, '_selectedUri=', _selectedUri);
    var item = _currentItem();
    if (!item) {
      el.innerHTML = '<div class="ontology-empty">' + _esc(_t('ontology_select_node', 'Select a node from the left tree.')) + '</div>';
      return;
    }
    var readonly = _state.readonly;
    var uri = _itemUri(item);
    var fields = _buildEditorFields(item);
    var html = '<div class="onto-editor-form">';
    html += '<div class="onto-editor-field"><label>URI</label><input class="uri-readonly" value="' + _esc(uri) + '" readonly></div>';
    fields.forEach(function (f) {
      html += '<div class="onto-editor-field"><label>' + _esc(f.label) + (f.required ? ' *' : '') + '</label>';
      if (f.type === 'select') {
        html += '<select name="' + _esc(f.name) + '"' + (f.readonly ? ' disabled' : '') + '>';
        (f.options || []).forEach(function (opt) {
          var v = typeof opt === 'object' ? opt.value : opt;
          var l = typeof opt === 'object' ? opt.label : opt;
          html += '<option value="' + _esc(v) + '"' + (v === f.value ? ' selected' : '') + '>' + _esc(l) + '</option>';
        });
        html += '</select>';
      } else if (f.type === 'textarea') {
        html += '<textarea name="' + _esc(f.name) + '"' + (f.readonly ? ' readonly' : '') + '>' + _esc(f.value || '') + '</textarea>';
      } else {
        html += '<input name="' + _esc(f.name) + '" value="' + _escAttr(f.value || '') + '"' + (f.readonly ? ' readonly' : '') + '>';
      }
      html += '</div>';
    });
    if (!readonly) {
      html += '<div class="onto-editor-actions">' +
        '<button class="primary" onclick="OntologyEditor.saveItem()">保存</button>' +
        '<button class="danger" onclick="OntologyEditor.deleteItem()">删除</button>' +
      '</div>';
    }
    html += '</div>';

    var currentTab = (typeof OntologyEditor !== 'undefined' && OntologyEditor.getState) ? OntologyEditor.getState().tab : (_tab || '');

    if (currentTab === 'classes') {
      var rels = item.relationships || [];
      html += '<div class="onto-section onto-section-v3">';
      html += '<div class="onto-section-title">RELATIONSHIPS (' + rels.length + ')</div>';
      html += '<div id="ontoRelationshipsSection">' + _renderRelationshipsList(rels) + '</div>';
      if (!readonly) {
        html += '<div class="onto-add-row">';
        html += '<input id="ontoRelPropInput" placeholder="属性" style="flex:1">';
        html += '<input id="ontoRelValueInput" placeholder="值" style="flex:1">';
        html += '<button class="btn-sm btn-primary" onclick="OntologyEditor.addRelationship()">+ 添加</button>';
        html += '</div>';
      }
      html += '</div>';
    }
    
    if (currentTab === 'individuals') {
      html += '<div class="onto-section onto-section-v3">';
      html += '<div class="onto-section-title">PROPERTY VALUES (' + (_individualPropertiesCache || []).length + ')</div>';
      html += '<div id="ontoIndividualPropertiesSection">' + _renderIndividualPropertiesList() + '</div>';
      if (!readonly) {
        html += '<div class="onto-add-row">';
        html += '<select id="ontoIndPropInput" style="flex:1">';
        html += '<option value="">请选择属性</option>';
        (_data.properties || []).forEach(function (p) {
          var label = p.label || p.prop.split('/').pop();
          html += '<option value="' + _esc(p.prop) + '">' + _esc(label) + '</option>';
        });
        html += '</select>';
        html += '<input id="ontoIndValueInput" placeholder="值" style="flex:1">';
        html += '<select id="ontoIndValueType" style="width:120px">';
        html += '<option value="true">文本</option>';
        html += '<option value="false">URI</option>';
        html += '</select>';
        html += '<button class="btn-sm btn-primary" onclick="OntologyEditor.addIndividualProperty()">+ 添加</button>';
        html += '</div>';
      }
      html += '</div>';
    }

    // v3: Annotations 区（合入属性面板）— 选 predicate + 填值
    var annos = _annotationsCache.filter(function (a) { return a.type !== 'comment'; });
    html += '<div class="onto-section onto-section-v3">';
    html += '<div class="onto-section-title">ANNOTATIONS (' + annos.length + ')</div>';
    html += '<div id="ontoAnnotationsSection">' + _renderAnnotationsList() + '</div>';
    if (!readonly) {
      html += '<div class="onto-add-row">';
      html += '<select id="ontoAnnPredSelect">' + _ANN_PREDICATES.map(function (p) {
        return '<option value="' + _escAttr(p.pred) + '">' + _esc(p.label) + '</option>';
      }).join('') + '</select>';
      html += '<input id="ontoAnnValueInput" placeholder="值" style="flex:1">';
      html += '<button class="btn-sm btn-primary" onclick="OntologyEditor.addAnnotation()">+ 添加</button>';
      html += '</div>';
    }
    html += '</div>';

    // v3: Comments 区（直接填值）
    var comments = _annotationsCache.filter(function (a) { return a.type === 'comment'; });
    html += '<div class="onto-section onto-section-v3">';
    html += '<div class="onto-section-title">COMMENTS (' + comments.length + ')</div>';
    html += '<div id="ontoCommentsSection">' + _renderCommentsList() + '</div>';
    if (!readonly) {
      html += '<div class="onto-add-row">';
      html += '<input id="ontoCommentInput" placeholder="评论内容..." style="flex:1">';
      html += '<button class="btn-sm btn-primary" onclick="OntologyEditor.addComment()">+ 评论</button>';
      html += '</div>';
    }
    html += '</div>';

    el.innerHTML = html;
    
    var relInput = document.getElementById('ontoRelPropInput');
    if (relInput) {
      relInput.addEventListener('keypress', function(e) {
        if (e.key === 'Enter') {
          addRelationship();
        }
      });
    }
    
    _loadAnnotationsForSelected();
  }

  function _renderRelationshipsList(rels) {
    if (!rels || !rels.length) return '<div class="ontology-empty-mini">无 relationship</div>';
    var html = '<div class="onto-anno-list">';
    rels.forEach(function (rel) {
      var propLabel = rel.label || _shortUri(rel.prop);
      var rangeLabel = rel.range ? _shortUri(rel.range) : '';
      html += '<div class="onto-anno-item">' +
        '<div class="pred">' + _esc(propLabel) + '</div>' +
        '<div class="val">' + _esc(rangeLabel) + '</div>' +
        (!_state.readonly ? '<div class="actions"><button class="danger" onclick="OntologyEditor.deleteRelationship(\'' + _escAttr(rel.prop) + '\')">🗑</button></div>' : '') +
      '</div>';
    });
    html += '</div>';
    return html;
  }

  function _renderAnnotationsList() {
    var annos = _annotationsCache.filter(function (a) { return a.type !== 'comment'; });
    if (!annos.length) return '<div class="ontology-empty-mini">无 annotation</div>';
    var html = '<div class="onto-anno-list">';
    annos.forEach(function (a) {
      html += '<div class="onto-anno-item">' +
        '<div class="pred">' + _esc(_shortUri(a.predicate)) + '</div>' +
        '<div class="val">' + _esc(a.value) + (a.lang ? '@' + _esc(a.lang) : '') + '</div>' +
        (!_state.readonly ? '<div class="actions"><button class="danger" onclick="OntologyEditor.deleteAnnotation(\'' + _escAttr(a.predicate) + '\')">🗑</button></div>' : '') +
      '</div>';
    });
    html += '</div>';
    return html;
  }

  function _renderCommentsList() {
    var comments = _annotationsCache.filter(function (a) { return a.type === 'comment'; });
    if (!comments.length) return '<div class="ontology-empty-mini">无评论</div>';
    var html = '';
    comments.forEach(function (c) {
      html += '<div class="onto-comment-item">' +
        '<div class="meta">' + _esc(c.creator || 'anonymous') + ' · ' + _esc(c.created || '') + '</div>' +
        '<div class="body">' + _esc(c.body || '') + '</div>' +
        (!_state.readonly ? '<div class="actions" style="margin-top:4px"><button class="danger" onclick="OntologyEditor.deleteComment(\'' + _escAttr(c.anno_uri || '') + '\')">🗑</button></div>' : '') +
      '</div>';
    });
    return html;
  }

  function _buildEditorFields(item) {
    if (_tab === 'classes') {
      return [
        { name: 'label', label: _t('ontology_label', 'Label'), value: item.label || '' },
        { name: 'parent', label: _t('ontology_parent', 'SubClassOf'), value: item.parent || '' },
        { name: 'comment', label: _t('ontology_comment', 'Comment'), type: 'textarea', value: item.comment || '' },
      ];
    }
    if (_tab === 'properties') {
      return [
        { name: 'label', label: _t('ontology_label', 'Label'), value: item.label || '' },
        { name: 'type', label: _t('ontology_type', 'Type'), type: 'select', value: item.ptype || 'DatatypeProperty', options: ['DatatypeProperty', 'ObjectProperty', 'AnnotationProperty'], readonly: true },
        { name: 'domain', label: _t('ontology_domain', 'Domain'), value: item.domain || '' },
        { name: 'range', label: _t('ontology_range', 'Range'), value: item.range || '' },
        { name: 'comment', label: _t('ontology_comment', 'Comment'), type: 'textarea', value: item.comment || '' },
      ];
    }
    // individuals
    return [
      { name: 'label', label: _t('ontology_label', 'Label'), value: item.label || '' },
      { name: 'type', label: _t('ontology_type', 'rdf:type'), value: item.type || '' },
      { name: 'comment', label: _t('ontology_comment', 'Comment'), type: 'textarea', value: item.comment || '' },
    ];
  }

  function _renderVisualization(el) {
    var item = _currentItem();
    if (!item) {
      el.innerHTML = '<div class="ontology-empty">' + _esc(_t('ontology_select_node', 'Select a node from the left tree.')) + '</div>';
      return;
    }
    el.innerHTML =
      '<div class="onto-vis-container">' +
        '<div class="onto-vis-toolbar">' +
          '<button onclick="OntologyEditor.resetVis()">重置</button>' +
          '<button onclick="OntologyEditor.refreshVis()">刷新</button>' +
          '<span class="limit-label">节点上限: <input type="number" id="ontoVisLimit" value="50" min="10" max="200" style="width:50px" onchange="OntologyEditor.refreshVis()"></span>' +
        '</div>' +
        '<div id="ontoVisCanvas" style="height:300px"></div>' +
      '</div>';
    if (window.OntologyNeighborVis) {
      var canvas = document.getElementById('ontoVisCanvas');
      var limitEl = document.getElementById('ontoVisLimit');
      var limit = limitEl ? parseInt(limitEl.value, 10) || 50 : 50;
      var extraData = {};
      if (_tab === 'individuals') {
        extraData.individualProperties = _individualPropertiesCache || [];
      }
      var visData = Object.assign({}, _data, extraData);
      window.OntologyNeighborVis.render(canvas, _tab, item, visData, { limit: limit });
    } else {
      var canvas2 = document.getElementById('ontoVisCanvas');
      if (canvas2) canvas2.innerHTML = '<div class="onto-vis-empty">可视化组件未加载</div>';
    }
  }

  // v3: 原 _renderRightPane 已删除，annotations/comments 合入属性面板
  // （见 _renderPropertyForm 中的 ontoAnnotationsSection / ontoCommentsSection）

  // ── Event handlers ───────────────────────────────────────────────────────
  function onSearch(q) {
    _searchQuery = q || '';
    _renderLeftTree();
  }

  function selectNode(uri) {
    _selectedUri = uri;
    _annotationsCache = [];
    _individualPropertiesCache = [];
    _renderLeftTree();
    _renderMidPane();
    _loadAnnotationsForSelected();
  }

  function setTab(tab) {
    _tab = tab;
    _selectedUri = null;
    _searchQuery = '';
    render(tab, _state);
  }

  function showTreeContextMenu(ev, uri) {
    _closeContextMenu();
    var menu = document.createElement('div');
    menu.className = 'onto-ctx-menu';
    menu.id = '_ontoTreeCtxMenu';
    menu.style.left = ev.clientX + 'px';
    menu.style.top = ev.clientY + 'px';
    var items = [
      { label: _t('ontology_copy_uri', 'Copy URI'), action: function () {
        if (navigator.clipboard) navigator.clipboard.writeText(uri);
        else prompt('Copy:', uri);
      } },
      { label: _t('ontology_select', 'Select'), action: function () { selectNode(uri); } },
    ];
    if (!_state.readonly) {
      if (_tab === 'classes') {
        items.push({ label: _t('ontology_add_subclass', 'Add subclass'), action: function () {
          var newUri = prompt('New subclass URI:');
          if (newUri) _addChildClass(uri, newUri);
        } });
      } else if (_tab === 'properties') {
        items.push({ label: 'Add subproperty', action: function () {
          var newUri = prompt('New subproperty URI:');
          if (newUri) {
            _api('/api/ontology/properties', { method: 'POST', body: {
              scope: _state.scope, namespace: _state.namespace, topic: _state.sub_scope || undefined,
              uri: newUri, parent: uri,
            } }).then(_loadDataAndRender).catch(function (e) { alert(e.message); });
          }
        } });
      } else if (_tab === 'individuals') {
        items.push({ label: 'Add property value', action: function () {
          _addIndividualProperty(uri);
        } });
      }
      items.push({ divider: true });
      items.push({ label: _t('ontology_delete', 'Delete'), danger: true, action: function () {
        if (confirm('Delete ' + uri + '?')) _deleteItem(uri);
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
      el.className = 'onto-ctx-menu-item' + (it.danger ? ' danger' : '');
      el.textContent = it.label;
      el.onclick = function () { it.action(); _closeContextMenu(); };
      menu.appendChild(el);
    });
    document.body.appendChild(menu);
    setTimeout(function () { document.addEventListener('click', _closeContextMenu, { once: true }); }, 0);
  }

  function _closeContextMenu() {
    var existing = document.getElementById('_ontoTreeCtxMenu');
    if (existing) existing.remove();
  }

  // ── CRUD operations ─────────────────────────────────────────────────────
  async function saveItem() {
    var item = _currentItem();
    if (!item) return;
    var uri = _itemUri(item);
    var values = {};
    document.querySelectorAll('#ontoMidBody [name]').forEach(function (el) {
      values[el.getAttribute('name')] = el.value.trim();
    });
    // v3: Client-side boundary checks（与后端 _validate_uri_strict/_validate_label 一致）
    if (!uri) { alert(_t('ontology_err_no_uri', 'URI 不能为空')); return; }
    if (!/^https?:\/\/[^\s<>]+$/.test(uri)) {
      alert(_t('ontology_err_uri_format', 'URI 格式无效：必须为 http(s)://...'));
      return;
    }
    if ('label' in values && !values.label) {
      alert(_t('ontology_err_label_required', 'label 不能为空'));
      return;
    }
    if ('label' in values && values.label.length > 200) {
      alert('label 过长（最大 200 字符）');
      return;
    }
    // parent（subClassOf/subPropertyOf）若填写必须是合法 URI
    if ('parent' in values && values.parent && !/^https?:\/\/[^\s<>]+$/.test(values.parent)) {
      alert(_t('ontology_err_parent_uri', '父节点 URI 格式无效'));
      return;
    }
    // Length sanity check (prevent oversized inputs)
    Object.keys(values).forEach(function (k) {
      if (values[k] && values[k].length > 2000) {
        alert(_t('ontology_err_field_too_long', '字段过长：') + k);
        values[k] = values[k].substring(0, 2000);
      }
    });
    var body = Object.assign({ scope: _state.scope, namespace: _state.namespace, topic: _state.sub_scope || undefined, uri: uri }, values);
    try {
      var endpoint = _tab === 'classes' ? '/api/ontology/classes' : (_tab === 'properties' ? '/api/ontology/properties' : '/api/ontology/individuals');
      await _api(endpoint + _qs(), { method: 'POST', body: body });
      await _loadDataAndRender();
    } catch (e) { alert(e.message); }
  }

  async function _deleteItem(uri) {
    var endpoint = _tab === 'classes' ? '/api/ontology/classes' : (_tab === 'properties' ? '/api/ontology/properties' : '/api/ontology/individuals');
    try {
      await _api(endpoint + '/' + encodeURIComponent(uri) + _qs(), { method: 'DELETE' });
      if (_selectedUri === uri) _selectedUri = null;
      await _loadDataAndRender();
    } catch (e) { alert(e.message); }
  }
  function deleteItem() {
    if (!_selectedUri) return;
    if (!confirm(_t('ontology_confirm_delete', 'Are you sure you want to delete this?'))) return;
    _deleteItem(_selectedUri);
  }

  async function _addChildClass(parentUri, newUri) {
    try {
      await _api('/api/ontology/classes', { method: 'POST', body: {
        scope: _state.scope, namespace: _state.namespace, topic: _state.sub_scope || undefined,
        uri: newUri, parent: parentUri,
      } });
      await _loadDataAndRender();
    } catch (e) { alert(e.message); }
  }

  // ── Annotation / Comment operations (v3: 使用属性面板内联输入) ─────────
  function addAnnotation() {
    if (!_selectedUri) return;
    var predEl = document.getElementById('ontoAnnPredSelect');
    var valEl = document.getElementById('ontoAnnValueInput');
    var pred = predEl ? predEl.value : '';
    var val = valEl ? valEl.value.trim() : '';
    if (!pred) { alert('请选择 annotation 属性'); return; }
    if (!val) { alert('请输入值'); return; }
    if (val.length > 2000) { alert('值过长（最大 2000 字符）'); return; }
    _api('/api/ontology/annotations', { method: 'POST', body: {
      entity_uri: _selectedUri, predicate: pred, value: val,
      namespace: _state.namespace, scope: _state.scope, sub_scope: _state.sub_scope || undefined,
    } }).then(function () {
      if (valEl) valEl.value = '';
      _loadAnnotationsForSelected();
    }).catch(function (e) { alert(e.message); });
  }

  function editAnnotation(idx) {
    alert('Edit annotation: re-add via + button (or implement inline edit in next iteration).');
  }

  function deleteAnnotation(predicate) {
    if (!_selectedUri) return;
    if (!confirm('Delete this annotation?')) return;
    // v3: 内嵌 annotation 通过 SPARQL UPDATE 删除该三元组
    var graphUri = _state.graph_uri || '';
    var del = 'DELETE WHERE { GRAPH ?g { <' + _selectedUri + '> <' + predicate + '> ?o } }';
    _api('/api/ontology/sparql/update', { method: 'POST', body: {
      update: del, namespace: _state.namespace, scope: _state.scope, topic: _state.sub_scope || undefined,
    } }).then(function () { _loadAnnotationsForSelected(); })
      .catch(function (e) { alert(e.message); });
  }

  function addRelationship() {
    if (!_selectedUri) return;
    var propEl = document.getElementById('ontoRelPropInput');
    var rangeEl = document.getElementById('ontoRelValueInput');
    var propUri = propEl ? propEl.value.trim() : '';
    var range = rangeEl ? rangeEl.value.trim() : '';
    if (!propUri) { alert('请输入属性'); return; }
    
    var prop_full_uri = propUri;
    if (!propUri.startsWith('http://') && !propUri.startsWith('https://')) {
      prop_full_uri = _state.naming_prefix + propUri;
    }
    
    var body = {
      prop_uri: prop_full_uri,
      domain_uri: _selectedUri,
      namespace: _state.namespace,
      scope: _state.scope,
      topic: _state.sub_scope || undefined,
    };
    if (range) {
      var range_full_uri = range;
      if (!range.startsWith('http://') && !range.startsWith('https://')) {
        range_full_uri = _state.naming_prefix + range;
      }
      body.range_uri = range_full_uri;
    }
    _api('/api/ontology/property/domain', { method: 'POST', body: body }).then(function () {
      if (rangeEl) rangeEl.value = '';
      _reloadCurrentTab();
    }).catch(function (e) { alert(e.message); });
  }

  function deleteRelationship(propUri) {
    if (!_selectedUri) return;
    if (!confirm('删除此关系？')) return;
    var del = 'DELETE WHERE { GRAPH ?g { <' + propUri + '> <http://www.w3.org/2000/01/rdf-schema#domain> <' + _selectedUri + '> } }';
    _api('/api/ontology/sparql/update', { method: 'POST', body: {
      update: del, namespace: _state.namespace, scope: _state.scope, topic: _state.sub_scope || undefined,
    } }).then(function () { _reloadCurrentTab(); })
      .catch(function (e) { alert(e.message); });
  }

  function addComment() {
    if (!_selectedUri) return;
    var inputEl = document.getElementById('ontoCommentInput');
    var body = inputEl ? inputEl.value.trim() : '';
    if (!body) { alert('请输入评论内容'); return; }
    if (body.length > 2000) { alert('评论过长（最大 2000 字符）'); return; }
    _api('/api/ontology/comments', { method: 'POST', body: {
      entity_uri: _selectedUri, body: body,
      namespace: _state.namespace, scope: _state.scope, sub_scope: _state.sub_scope || undefined,
    } }).then(function () {
      if (inputEl) inputEl.value = '';
      _loadAnnotationsForSelected();
    }).catch(function (e) { alert(e.message); });
  }

  function deleteComment(annoUri) {
    if (!_selectedUri) return;
    if (!annoUri) { alert('Comment URI not found.'); return; }
    if (!confirm('Delete this comment?')) return;
    _api('/api/ontology/comments/' + encodeURIComponent(annoUri) + '?namespace=' + encodeURIComponent(_state.namespace) + '&scope=' + encodeURIComponent(_state.scope) + (_state.sub_scope ? '&topic=' + encodeURIComponent(_state.sub_scope) : ''), { method: 'DELETE' })
      .then(function () { _loadAnnotationsForSelected(); })
      .catch(function (e) { alert(e.message); });
  }

  function _renderIndividualPropertiesList() {
    var props = _individualPropertiesCache || [];
    if (!props.length) {
      return '<div class="ontology-empty">No property values.</div>';
    }
    var html = '<table class="onto-rel-table">';
    html += '<thead><tr><th>Property</th><th>Value</th><th>Type</th><th></th></tr></thead>';
    html += '<tbody>';
    props.forEach(function (p) {
      html += '<tr>';
      html += '<td><span title="' + _esc(p.predicate) + '">' + _esc(_shortUri(p.predicate)) + '</span></td>';
      html += '<td>' + _esc(p.value) + '</td>';
      html += '<td>' + _esc(p.is_literal ? 'Literal' : 'URI') + '</td>';
      html += '<td><button class="btn-sm btn-danger" onclick="OntologyEditor.removeIndividualProperty(\'' + _escAttr(p.predicate) + '\', \'' + _escAttr(p.value) + '\', ' + p.is_literal + ')">🗑</button></td>';
      html += '</tr>';
    });
    html += '</tbody></table>';
    return html;
  }

  function removeIndividualProperty(predicate, value, isLiteral) {
    if (!_selectedUri) return;
    if (!confirm('Remove property value?')) return;
    var body = {
      namespace: _state.namespace,
      topic: _state.sub_scope || undefined,
      predicate: predicate,
      value: value,
      is_literal: isLiteral
    };
    var endpoint = '/api/ontology/individuals/' + encodeURIComponent(_selectedUri) + '/properties';
    var qs = '?scope=' + encodeURIComponent(_state.scope) + '&namespace=' + encodeURIComponent(_state.namespace);
    if (_state.sub_scope) qs += '&topic=' + encodeURIComponent(_state.sub_scope);
    _api(endpoint + qs, { method: 'DELETE', body: body }).then(function () {
      _loadAnnotationsForSelected();
    }).catch(function (e) { alert(e.message); });
  }

  // v3: 添加子节点（子类/子属性）或为 individual 添加属性值
  function addChildNode() {
    if (!_selectedUri) { alert('请先在左侧树选择一个父节点'); return; }
    var parentUri = _selectedUri;
    
    if (_tab === 'individuals') {
      _addIndividualProperty(parentUri);
      return;
    }
    
    var kind = _tab === 'classes' ? 'subclass' : (_tab === 'properties' ? 'subproperty' : null);
    if (!kind) { alert('不支持的操作'); return; }
    var localName = prompt('新建' + (kind === 'subclass' ? '子类' : '子属性') + '名称（localName 或完整 URI）：');
    if (!localName) return;
    localName = localName.trim();
    var newUri = '';
    var isFullUri = /^https?:\/\/[^\s<>]+$/.test(localName);
    if (isFullUri) {
      newUri = localName;
    } else if (/^[A-Za-z\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff-]*$/.test(localName)) {
      var prefix = _state.naming_prefix || '';
      newUri = prefix + localName;
    } else {
      alert('名称格式无效：需为合法 localName（字母或中文开头，可含字母数字中文_-）或完整 http(s):// URI');
      return;
    }
    var label = prompt('Label（可选，回车跳过）：') || '';
    var body = {
      namespace: _state.namespace, topic: _state.sub_scope || undefined,
      uri: newUri, label: label,
    };
    if (kind === 'subclass') body.parent = parentUri;
    else body.parent = parentUri; // subproperty 也用 parent 字段
    var endpoint = kind === 'subclass' ? '/api/ontology/classes' : '/api/ontology/properties';
    var qs = '?scope=' + encodeURIComponent(_state.scope);
    _api(endpoint + qs, { method: 'POST', body: body }).then(function () {
      _selectedUri = newUri; // 选中新节点
      _loadDataAndRender();
    }).catch(function (e) { alert(e.message); });
  }

  function _addIndividualProperty(individualUri) {
    var propOptions = _data.properties.map(function (p) {
      return { value: p.prop, label: p.label || p.prop.split('/').pop() };
    });
    
    _showSimpleDialog({
      title: '添加属性值',
      fields: [
        { name: 'predicate', label: '属性', type: 'select', options: propOptions, allowEmpty: false },
        { name: 'value', label: '属性值', required: true, placeholder: '如：Bob' },
        { name: 'is_literal', label: '值类型', type: 'select', options: [
          { value: 'true', label: '文本 (Literal)' },
          { value: 'false', label: 'URI 引用' }
        ], value: 'true' }
      ]
    }).then(function (values) {
      if (!values) return;
      
      var body = {
        namespace: _state.namespace,
        topic: _state.sub_scope || undefined,
        predicate: values.predicate,
        value: values.value,
        is_literal: values.is_literal === 'true'
      };
      
      var endpoint = '/api/ontology/individuals/' + encodeURIComponent(individualUri) + '/properties';
      var qs = '?scope=' + encodeURIComponent(_state.scope) + '&namespace=' + encodeURIComponent(_state.namespace);
      if (_state.sub_scope) qs += '&topic=' + encodeURIComponent(_state.sub_scope);
      _api(endpoint + qs, { method: 'POST', body: body }).then(async function () {
        await _loadAnnotationsForSelected();
        _renderMidPane();
      }).catch(function (e) { alert(e.message); });
    });
  }

  function addIndividualProperty() {
    if (!_selectedUri) { alert('请先选择一个 individual'); return; }
    var propInput = document.getElementById('ontoIndPropInput');
    var valueInput = document.getElementById('ontoIndValueInput');
    var propUri = propInput ? propInput.value.trim() : '';
    var value = valueInput ? valueInput.value.trim() : '';
    
    if (!propUri) { alert('请选择或输入属性'); return; }
    if (!value) { alert('请输入属性值'); return; }
    
    var isLiteral = true;
    var typeSelect = document.getElementById('ontoIndValueType');
    if (typeSelect) {
      isLiteral = typeSelect.value === 'true';
    }
    
    var body = {
      namespace: _state.namespace,
      topic: _state.sub_scope || undefined,
      predicate: propUri,
      value: value,
      is_literal: isLiteral
    };
    
    var endpoint = '/api/ontology/individuals/' + encodeURIComponent(_selectedUri) + '/properties';
    var qs = '?scope=' + encodeURIComponent(_state.scope) + '&namespace=' + encodeURIComponent(_state.namespace);
    if (_state.sub_scope) qs += '&topic=' + encodeURIComponent(_state.sub_scope);
    _api(endpoint + qs, { method: 'POST', body: body }).then(async function () {
      if (propInput) propInput.value = '';
      if (valueInput) valueInput.value = '';
      await _loadAnnotationsForSelected();
      _renderMidPane();
    }).catch(function (e) { alert(e.message); });
  }

  function _showSimpleDialog(opts) {
    return new Promise(function (resolve) {
      var overlay = document.createElement('div');
      overlay.className = 'ontology-dialog-overlay';
      var html = '<div class="ontology-dialog"><div class="ontology-dialog-title">' + _esc(opts.title) + '</div><div class="ontology-dialog-body">';
      opts.fields.forEach(function (f) {
        html += '<label class="ontology-dialog-field"><span>' + _esc(f.label) + (f.required ? ' *' : '') + '</span>';
        if (f.type === 'select') {
          html += '<select name="' + _esc(f.name) + '">';
          if (f.allowEmpty) html += '<option value="">' + _esc(f.emptyText || '请选择') + '</option>';
          (f.options || []).forEach(function (opt) {
            var val = typeof opt === 'object' ? opt.value : opt;
            var lbl = typeof opt === 'object' ? opt.label : opt;
            html += '<option value="' + _esc(val) + '"' + (val === f.value ? ' selected' : '') + '>' + _esc(lbl) + '</option>';
          });
          html += '</select>';
        } else if (f.type === 'textarea') {
          html += '<textarea name="' + _esc(f.name) + '" rows="3">' + _esc(f.value || '') + '</textarea>';
        } else {
          html += '<input name="' + _esc(f.name) + '" value="' + _escAttr(f.value || '') + '" placeholder="' + _esc(f.placeholder || '') + '"' + (f.required ? ' required' : '') + '>';
        }
        html += '</label>';
      });
      html += '</div><div class="ontology-dialog-actions">' +
        '<button class="btn-sm" id="ontologyDialogCancel">取消</button>' +
        '<button class="btn-primary" id="ontologyDialogSave">保存</button>' +
        '</div></div>';
      overlay.innerHTML = html;
      document.body.appendChild(overlay);
      overlay.querySelector('#ontologyDialogSave').addEventListener('click', function () {
        var values = {};
        opts.fields.forEach(function (f) {
          var el = overlay.querySelector('[name="' + f.name + '"]');
          values[f.name] = el ? el.value.trim() : '';
        });
        for (var i = 0; i < opts.fields.length; i++) {
          if (opts.fields[i].required && !values[opts.fields[i].name]) {
            alert(opts.fields[i].label + ' 是必填项');
            return;
          }
        }
        overlay.remove();
        resolve(values);
      });
      var cancelBtn = overlay.querySelector('#ontologyDialogCancel');
      cancelBtn.addEventListener('click', function () {
        overlay.remove();
        resolve(null);
      });
    });
  }

  // ── Individual creation ─────────────────────────────────────────────────
  function addIndividual() {
    var classOptions = _data.classes.map(function (c) {
      return { value: c.class, label: c.label || c.class.split('/').pop() };
    });
    
    _showSimpleDialog({
      title: '新建 Individual',
      fields: [
        { name: 'label', label: 'Label', required: true, placeholder: '如：Bob' },
        { name: 'type', label: '所属类', type: 'select', options: classOptions, allowEmpty: true, emptyText: '不选择（无类型）' }
      ]
    }).then(function (values) {
      if (!values) return;
      
      var prefix = _state.naming_prefix || '';
      var uri = prefix + values.label.replace(/\s+/g, '_');
      
      var body = {
        namespace: _state.namespace,
        topic: _state.sub_scope || undefined,
        uri: uri,
        label: values.label,
        type: values.type || '',
        comment: ''
      };
      
      var qs = '?scope=' + encodeURIComponent(_state.scope);
      _api('/api/ontology/individuals' + qs, { method: 'POST', body: body }).then(function (result) {
        if (result && result.uri) {
          _selectedUri = result.uri;
        }
        _loadDataAndRender();
      }).catch(function (e) { alert(e.message); });
    });
  }

  // ── Vis actions (placeholder, real impl in Phase 5) ─────────────────────
  function resetVis() {
    if (window.OntologyNeighborVis && window.OntologyNeighborVis.reset) {
      window.OntologyNeighborVis.reset();
    }
  }
  function refreshVis() {
    var item = _currentItem();
    if (!item) return;
    var canvas = document.getElementById('ontoVisCanvas');
    if (!canvas || !window.OntologyNeighborVis) return;
    var limitEl = document.getElementById('ontoVisLimit');
    var limit = limitEl ? parseInt(limitEl.value, 10) || 50 : 50;
    window.OntologyNeighborVis.render(canvas, _tab, item, _data, { limit: limit });
  }

  // ── Public API ───────────────────────────────────────────────────────────
  window.OntologyEditor = {
    render: render,
    setTab: setTab,
    setMidView: setMidView,
    onSearch: onSearch,
    selectNode: selectNode,
    showTreeContextMenu: showTreeContextMenu,
    saveItem: saveItem,
    deleteItem: deleteItem,
    addAnnotation: addAnnotation,
    editAnnotation: editAnnotation,
    deleteAnnotation: deleteAnnotation,
    addRelationship: addRelationship,
    deleteRelationship: deleteRelationship,
    addComment: addComment,
    deleteComment: deleteComment,
    addChildNode: addChildNode,
    addIndividual: addIndividual,
    addIndividualProperty: addIndividualProperty,
    removeIndividualProperty: removeIndividualProperty,
    resetVis: resetVis,
    refreshVis: refreshVis,
    // Test/debug exposure
    getState: function () { return { tab: _tab, selectedUri: _selectedUri, midView: _midView, readonly: _state.readonly, listLen: _currentList().length }; },
  };

  // v3: 注入两栏布局 + 属性面板分区样式
  if (!document.getElementById('_ontologyEditorV3Styles')) {
    var style = document.createElement('style');
    style.id = '_ontologyEditorV3Styles';
    style.textContent = [
      '.ontology-workspace-v3 { display: grid; grid-template-columns: 30% 70%; gap: 0; height: 100%; }',
      '.ontology-workspace-v3 #ontoLeftPane { border-right: 1px solid var(--border); overflow-y: auto; padding: 6px; }',
      '.ontology-workspace-v3 #ontoMidPane { overflow-y: auto; }',
      '.onto-mid-tabs { display: flex; align-items: center; gap: 4px; border-bottom: 1px solid var(--border); padding: 4px 8px; }',
      '.onto-mid-tabs button { background: none; border: none; border-bottom: 2px solid transparent; padding: 6px 12px; cursor: pointer; color: var(--muted); font-size: 12px; }',
      '.onto-mid-tabs button.active { color: var(--text); border-bottom-color: var(--accent); }',
      '.onto-mid-action { margin-left: auto !important; color: var(--accent) !important; border: 1px solid var(--accent) !important; border-radius: 4px !important; padding: 2px 8px !important; border-bottom: 1px solid var(--accent) !important; }',
      '.onto-section-v3 { margin-top: 12px; padding: 8px; border-top: 1px dashed var(--border); }',
      '.onto-section-v3 .onto-section-title { font-size: 11px; color: var(--muted); margin-bottom: 6px; letter-spacing: 0.5px; }',
      '.onto-add-row { display: flex; gap: 4px; margin-top: 6px; align-items: center; }',
      '.onto-add-row select, .onto-add-row input { background: var(--input-bg); color: var(--text); border: 1px solid var(--border); border-radius: 4px; padding: 4px 6px; font-size: 12px; }',
      '.onto-add-row button { white-space: nowrap; }',
      '.ontology-empty-mini { font-size: 11px; color: var(--muted); padding: 4px 0; }',
      '.onto-anno-list .onto-anno-item { display: grid; grid-template-columns: 100px 1fr auto; gap: 6px; padding: 4px 0; border-bottom: 1px solid var(--border); font-size: 12px; align-items: center; }',
      '.onto-anno-list .onto-anno-item .pred { color: var(--accent); font-family: monospace; }',
      '.onto-anno-list .onto-anno-item .val { word-break: break-all; }',
      '.onto-comment-item { padding: 6px 0; border-bottom: 1px solid var(--border); font-size: 12px; }',
      '.onto-comment-item .meta { color: var(--muted); font-size: 10px; margin-bottom: 2px; }',
      '.onto-comment-item .body { word-break: break-all; }',
    ].join('\n');
    document.head.appendChild(style);
  }
})();
