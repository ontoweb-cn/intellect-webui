/**
 * Ontology Graph Overview v3 — 主工作区独立 Graph Overview 页面（合并 SPARQL）。
 * Spec: intellect-team/specs/ontology-editor-v2/spec-v3.md (FR-5.x)
 *
 * 功能：
 *   - 默认显示当前命名图的全部节点和边（上限 100 可编辑）
 *   - 快速查询：关键字匹配节点并高亮
 *   - 高级查询：完整 SPARQL，结果列表显示，URI 可点击联动可视化
 *   - 单击节点：显示节点属性（individual/class 不同字段）
 *   - 单击边：显示边属性（uri/label/comment/subpropertyof/domain/range）
 *   - 双击节点：展开/收起邻接子图
 *
 * Public API: window.OntologyGraphOverview.render(containerEl, state)
 *             state = {scope, namespace, sub_scope, readonly, naming_prefix}
 */
(function () {
  'use strict';

  // ── State ────────────────────────────────────────────────────────────────
  var _container = null;
  var _state = { scope: 'global', namespace: 'schema-kg', sub_scope: '', readonly: false, naming_prefix: '' };
  var _limit = 100;
  var _graphData = { nodes: [], links: [], total_nodes: 0, total_links: 0, limited: false };
  var _selectedNode = null;
  var _selectedEdge = null;
  var _highlightUris = {}; // 快速查询高亮的节点 URI 集合
  var _svg = null;
  var _width = 0;
  var _height = 0;
  var _nodeMap = {}; // uri -> node

  // ── Helpers ──────────────────────────────────────────────────────────────
  function _t(key, fallback) {
    if (typeof t === 'function') {
      var v = t(key);
      if (v && v !== key) return v;
    }
    return fallback || key;
  }
  function _esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function _escAttr(s) {
    return String(s == null ? '' : s).replace(/'/g, "\\'").replace(/"/g, '&quot;');
  }
  async function _api(path, opts) {
    opts = opts || {};
    var fetchOpts = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) {
      fetchOpts.headers['Content-Type'] = 'application/json';
      fetchOpts.body = JSON.stringify(opts.body);
    }
    var r = await fetch(path, fetchOpts);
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
      ['http://www.w3.org/2004/02/skos/core#', 'skos:'],
      ['http://purl.org/dc/terms/', 'dc:'],
      ['http://intellect.local/kg/', 'kg:'],
    ];
    for (var i = 0; i < prefixes.length; i++) {
      if (uri.indexOf(prefixes[i][0]) === 0) return prefixes[i][1] + uri.substring(prefixes[i][0].length);
    }
    var idx = Math.max(uri.lastIndexOf('#'), uri.lastIndexOf('/'));
    if (idx > 0) return uri.substring(idx + 1);
    return uri;
  }
  function _qs() {
    var qs = '?scope=' + encodeURIComponent(_state.scope) + '&namespace=' + encodeURIComponent(_state.namespace);
    if (_state.sub_scope) qs += '&topic=' + encodeURIComponent(_state.sub_scope);
    return qs;
  }

  // ── Public API: render ───────────────────────────────────────────────────
  function render(containerEl, state) {
    _container = containerEl;
    if (state) Object.assign(_state, state);
    _selectedNode = null;
    _selectedEdge = null;
    _highlightUris = {};
    _renderShell();
    _loadGraphOverview();
  }

  function _renderShell() {
    if (!_container) return;
    _container.innerHTML =
      '<div class="onto-go-container">' +
        // 高级 SPARQL 区（默认隐藏）
        '<div class="onto-go-advanced" id="ontoGoAdvanced" style="display:none">' +
          '<textarea id="ontoGoSparql" placeholder="SELECT ?s ?p ?o WHERE { ?s ?p ?o } LIMIT 100" style="width:100%;height:80px;font-family:monospace;font-size:12px"></textarea>' +
          '<div style="margin-top:4px;display:flex;gap:6px;align-items:center">' +
            '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.runSparql()">执行</button>' +
            '<span class="onto-go-hint">结果中节点/边 URI 可点击，联动可视化</span>' +
          '</div>' +
          '<div id="ontoGoSparqlResults" style="margin-top:6px;max-height:200px;overflow:auto"></div>' +
        '</div>' +
        // 主区域：左侧可视化 + 右侧属性面板
        '<div class="onto-go-main">' +
          '<div class="onto-go-canvas-wrap">' +
            '<div id="ontoGoCanvas" style="width:100%;height:100%;min-height:400px"></div>' +
          '</div>' +
          '<div class="onto-go-side" id="ontoGoSide">' +
            '<div class="ontology-empty" style="padding:12px">' + _esc(_t('ontology_select_node', '单击节点或边查看属性。')) + '</div>' +
          '</div>' +
        '</div>' +
        // 状态栏
        '<div class="onto-go-status" id="ontoGoStatus">加载中...</div>' +
      '</div>';
    _injectStyles();
    _renderHeaderActions();
  }

  function _renderHeaderActions() {
    var headerEl = document.querySelector('.ontology-header');
    if (!headerEl) return;
    var actionsEl = document.createElement('div');
    actionsEl.className = 'ontology-header-actions';
    actionsEl.innerHTML =
      '<label>节点上限: <input type="number" id="ontoGoLimit" value="' + _limit + '" min="10" max="500" style="width:60px"></label>' +
      '<button class="primary" onclick="OntologyGraphOverview.refresh()">加载</button>' +
      '<span class="sep">|</span>' +
      '<input id="ontoGoQuickSearch" placeholder="快速查询（关键字匹配节点）" style="flex:1;min-width:180px" onkeyup="OntologyGraphOverview.onQuickSearch(event)">' +
      '<button onclick="OntologyGraphOverview.toggleAdvancedSearch()">高级 SPARQL</button>' +
      '<button onclick="OntologyGraphOverview.resetVis()">重置布局</button>';
    headerEl.appendChild(actionsEl);
  }

  // ── 数据加载 ─────────────────────────────────────────────────────────────
  async function _loadGraphOverview() {
    var statusEl = document.getElementById('ontoGoStatus');
    try {
      var url = '/api/ontology/graph-overview?scope=' + encodeURIComponent(_state.scope) +
        '&namespace=' + encodeURIComponent(_state.namespace) +
        '&limit=' + encodeURIComponent(_limit);
      if (_state.sub_scope) url += '&topic=' + encodeURIComponent(_state.sub_scope);
      var data = await _api(url);
      _graphData = data;
      _nodeMap = {};
      (data.nodes || []).forEach(function (n) { _nodeMap[n.uri] = n; });
      _renderVisualization();
      if (statusEl) {
        var limited = data.limited ? ' (已截断，共 ' + data.total_nodes + ' 节点)' : '';
        statusEl.textContent = '节点 ' + (data.nodes || []).length + ' · 边 ' + (data.links || []).length + limited;
      }
    } catch (e) {
      if (statusEl) statusEl.textContent = '加载失败: ' + e.message;
      var canvas = document.getElementById('ontoGoCanvas');
      if (canvas) canvas.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    }
  }

  // ── 可视化渲染 ───────────────────────────────────────────────────────────
  function _renderVisualization() {
    var canvas = document.getElementById('ontoGoCanvas');
    if (!canvas) return;
    _width = canvas.clientWidth || 800;
    _height = canvas.clientHeight || 400;
    canvas.innerHTML = '';
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('width', '100%');
    svg.setAttribute('height', '100%');
    svg.setAttribute('viewBox', '0 0 ' + _width + ' ' + _height);
    svg.style.background = 'transparent';
    canvas.appendChild(svg);
    _svg = svg;

    var nodes = _graphData.nodes || [];
    var links = _graphData.links || [];
    if (!nodes.length) {
      var t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      t.setAttribute('x', _width / 2);
      t.setAttribute('y', _height / 2);
      t.setAttribute('text-anchor', 'middle');
      t.setAttribute('fill', 'var(--muted, #999)');
      t.setAttribute('font-size', '12');
      t.textContent = _t('ontology_no_data', 'No data found.');
      svg.appendChild(t);
      return;
    }

    // 环形布局（中心 + 同心圆）
    var cx = _width / 2, cy = _height / 2;
    var maxRadius = Math.min(_width, _height) * 0.42;
    nodes.forEach(function (n, i) {
      if (i === 0) { n.x = cx; n.y = cy; return; }
      // 按度数分层：高度数靠中心
      var ring = Math.floor(i / 20) + 1;
      var angle = ((i % 20) / 20) * 2 * Math.PI;
      var radius = (ring / Math.ceil(nodes.length / 20)) * maxRadius;
      n.x = cx + Math.cos(angle) * radius;
      n.y = cy + Math.sin(angle) * radius;
      n.fx = null; n.fy = null;
    });

    // 边
    links.forEach(function (l) {
      var s = _nodeMap[l.source];
      var t = _nodeMap[l.target];
      if (!s || !t) return;
      var line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      line.setAttribute('x1', s.x); line.setAttribute('y1', s.y);
      line.setAttribute('x2', t.x); line.setAttribute('y2', t.y);
      line.setAttribute('stroke', '#666');
      line.setAttribute('stroke-width', '1');
      line.setAttribute('opacity', '0.5');
      line.setAttribute('cursor', 'pointer');
      var lineTitle = document.createElementNS('http://www.w3.org/2000/svg', 'title');
      lineTitle.textContent = l.predicate || l.label || '';
      line.appendChild(lineTitle);
      line.addEventListener('click', function (e) {
        e.stopPropagation();
        _selectEdge(l);
      });
      svg.appendChild(line);
    });

    // 节点
    var svgNS = 'http://www.w3.org/2000/svg';
    nodes.forEach(function (n) {
      var g = document.createElementNS(svgNS, 'g');
      g.setAttribute('transform', 'translate(' + n.x + ',' + n.y + ')');
      g.setAttribute('cursor', 'pointer');
      g.setAttribute('data-uri', n.uri);

      var isHighlighted = _highlightUris[n.uri];
      var color = _nodeColor(n);
      var circle = document.createElementNS(svgNS, 'circle');
      circle.setAttribute('r', isHighlighted ? '9' : '6');
      circle.setAttribute('fill', color);
      circle.setAttribute('stroke', isHighlighted ? '#ff0' : '#fff');
      circle.setAttribute('stroke-width', isHighlighted ? '2' : '1');
      g.appendChild(circle);

      var text = document.createElementNS(svgNS, 'text');
      text.setAttribute('x', '10');
      text.setAttribute('y', '3');
      text.setAttribute('fill', isHighlighted ? '#ff0' : 'var(--text, #eee)');
      text.setAttribute('font-size', '9');
      text.setAttribute('font-family', 'monospace');
      var displayText = n.label || _shortUri(n.uri);
      if (displayText.length > 18) displayText = displayText.substring(0, 16) + '…';
      text.textContent = displayText;
      g.appendChild(text);

      var title = document.createElementNS(svgNS, 'title');
      title.textContent = n.uri;
      g.appendChild(title);

      _attachDragHandlers(g, n);

      g.addEventListener('click', function (e) {
        e.stopPropagation();
        if (n._wasDragged) { n._wasDragged = false; return; }
        _selectNode(n);
      });
      g.addEventListener('dblclick', function (e) {
        e.stopPropagation();
        _toggleNeighbors(n);
      });

      svg.appendChild(g);
    });
  }

  function _nodeColor(n) {
    var COLORS = {
      class: '#e44',
      property: '#4af',
      individual: '#3a9',
      other: '#888',
    };
    return COLORS[n.type] || COLORS.other;
  }

  // v3: 节点拖动
  function _attachDragHandlers(g, node) {
    var dragStart = null;
    var dragging = false;

    function _getSvgPoint(evt) {
      var pt = _svg.createSVGPoint();
      pt.x = evt.clientX; pt.y = evt.clientY;
      var ctm = _svg.getScreenCTM();
      if (!ctm) return { x: evt.clientX, y: evt.clientY };
      return pt.matrixTransform(ctm.inverse());
    }
    g.addEventListener('mousedown', function (e) {
      if (e.button !== 0) return;
      e.stopPropagation();
      dragStart = _getSvgPoint(e);
      dragging = false;
      node._wasDragged = false;
    });
    document.addEventListener('mousemove', function (e) {
      if (!dragStart) return;
      var cur = _getSvgPoint(e);
      var dx = cur.x - dragStart.x;
      var dy = cur.y - dragStart.y;
      if (!dragging && (Math.abs(dx) > 3 || Math.abs(dy) > 3)) dragging = true;
      if (dragging) {
        node._wasDragged = true;
        node.fx = cur.x; node.fy = cur.y;
        node.x = cur.x; node.y = cur.y;
        _redrawAll();
      }
    });
    document.addEventListener('mouseup', function () {
      if (dragStart) { dragStart = null; setTimeout(function () { dragging = false; }, 0); }
    });
  }

  function _redrawAll() {
    if (!_svg) return;
    _renderVisualization();
  }

  // ── 选择节点/边 ──────────────────────────────────────────────────────────
  function _selectNode(node) {
    _selectedNode = node;
    _selectedEdge = null;
    _renderSidePanel();
  }
  function _selectEdge(edge) {
    _selectedEdge = edge;
    _selectedNode = null;
    _renderSidePanel();
  }

  function _renderSidePanel() {
    var el = document.getElementById('ontoGoSide');
    if (!el) return;
    if (_selectedNode) {
      el.innerHTML = _renderNodeProps(_selectedNode);
      _loadNodeDetails(_selectedNode);
    } else if (_selectedEdge) {
      el.innerHTML = _renderEdgeProps(_selectedEdge);
    } else {
      el.innerHTML = '<div class="ontology-empty" style="padding:12px">' + _esc(_t('ontology_select_node', '单击节点或边查看属性。')) + '</div>';
    }
  }

  function _renderNodeProps(node) {
    var html = '<div class="onto-go-props">';
    html += '<div class="onto-section-title">NODE</div>';
    html += '<div class="onto-go-prop"><span class="k">URI</span><span class="v" title="' + _esc(node.uri) + '">' + _esc(node.uri) + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Label</span><span class="v">' + _esc(node.label || '(none)') + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Type</span><span class="v">' + _esc(node.type || 'other') + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Comment</span><span class="v">' + _esc(node.comment || '(none)') + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Degree</span><span class="v">' + _esc(node.degree || 0) + '</span></div>';
    html += '<div id="ontoGoNodeDetails" style="margin-top:8px"><div class="ontology-empty-mini">加载详细属性...</div></div>';
    html += '</div>';
    return html;
  }

  function _renderEdgeProps(edge) {
    var html = '<div class="onto-go-props">';
    html += '<div class="onto-section-title">EDGE</div>';
    html += '<div class="onto-go-prop"><span class="k">Predicate</span><span class="v" title="' + _esc(edge.predicate) + '">' + _esc(edge.predicate) + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Label</span><span class="v">' + _esc(edge.label || '(none)') + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Source</span><span class="v" title="' + _esc(edge.source) + '">' + _esc(_shortUri(edge.source)) + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Target</span><span class="v" title="' + _esc(edge.target) + '">' + _esc(_shortUri(edge.target)) + '</span></div>';
    // 边的额外属性：subpropertyof/domain/range（需要查询，此处仅显示已知）
    html += '<div id="ontoGoEdgeDetails" style="margin-top:8px"><div class="ontology-empty-mini">点击边以查看其作为谓词的三元组列表...</div></div>';
    html += '</div>';
    return html;
  }

  // 加载节点的详细属性（type/subclassof/annotations/objectproperty/dataProperty 键值对）
  async function _loadNodeDetails(node) {
    var el = document.getElementById('ontoGoNodeDetails');
    if (!el) return;
    try {
      // 查询该节点的所有三元组（作为 s 和 o）
      var sparql = 'SELECT ?p ?o WHERE { <' + node.uri + '> ?p ?o } LIMIT 200';
      var r = await _api('/api/ontology/sparql', { method: 'POST', body: {
        query: sparql, namespace: _state.namespace, scope: _state.scope, topic: _state.sub_scope || undefined,
      } });
      var rows = r.results && r.results.bindings || [];
      // 分类：type/subclassof/annotations/其他
      var types = [], subclassof = [], annotations = [], others = [];
      var RDF_TYPE = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type';
      var RDFS_SUBCLASS = 'http://www.w3.org/2000/01/rdf-schema#subClassOf';
      var RDFS_LABEL = 'http://www.w3.org/2000/01/rdf-schema#label';
      var RDFS_COMMENT = 'http://www.w3.org/2000/01/rdf-schema#comment';
      rows.forEach(function (row) {
        var p = row.p && row.p.value;
        var o = row.o && row.o.value;
        if (!p) return;
        if (p === RDF_TYPE) types.push(o);
        else if (p === RDFS_SUBCLASS) subclassof.push(o);
        else if (p === RDFS_LABEL || p === RDFS_COMMENT) annotations.push({ p: p, o: o });
        else others.push({ p: p, o: o });
      });
      var html = '';
      if (types.length) {
        html += '<div class="onto-go-prop"><span class="k">rdf:type</span><span class="v">' + types.map(function (t) { return _esc(_shortUri(t)); }).join(', ') + '</span></div>';
      }
      if (subclassof.length) {
        html += '<div class="onto-go-prop"><span class="k">subClassOf</span><span class="v">' + subclassof.map(function (t) { return _esc(_shortUri(t)); }).join(', ') + '</span></div>';
      }
      if (annotations.length) {
        html += '<div class="onto-section-title" style="margin-top:6px">ANNOTATIONS</div>';
        annotations.forEach(function (a) {
          html += '<div class="onto-go-prop"><span class="k">' + _esc(_shortUri(a.p)) + '</span><span class="v">' + _esc(a.o) + '</span></div>';
        });
      }
      if (others.length) {
        html += '<div class="onto-section-title" style="margin-top:6px">OTHER PROPERTIES (' + others.length + ')</div>';
        others.slice(0, 30).forEach(function (a) {
          html += '<div class="onto-go-prop"><span class="k" title="' + _esc(a.p) + '">' + _esc(_shortUri(a.p)) + '</span><span class="v">' + _esc(a.o) + '</span></div>';
        });
        if (others.length > 30) html += '<div class="ontology-empty-mini">... 还有 ' + (others.length - 30) + ' 条</div>';
      }
      if (!html) html = '<div class="ontology-empty-mini">无更多属性</div>';
      el.innerHTML = html;
    } catch (e) {
      el.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    }
  }

  // ── 双击展开/收起邻接子图 ────────────────────────────────────────────────
  function _toggleNeighbors(node) {
    // v3: Graph Overview 中双击节点 — 高亮其邻接节点
    var neighbors = {};
    (_graphData.links || []).forEach(function (l) {
      if (l.source === node.uri) neighbors[l.target] = true;
      if (l.target === node.uri) neighbors[l.source] = true;
    });
    // 切换高亮
    if (Object.keys(_highlightUris).length && _highlightUris[node.uri]) {
      // 已高亮则清空
      _highlightUris = {};
    } else {
      _highlightUris = Object.assign({}, neighbors);
      _highlightUris[node.uri] = true;
    }
    _renderVisualization();
  }

  // ── 快速查询 ─────────────────────────────────────────────────────────────
  function onQuickSearch(event) {
    if (event && event.key !== 'Enter') return;
    var input = document.getElementById('ontoGoQuickSearch');
    if (!input) return;
    var q = input.value.trim().toLowerCase();
    _highlightUris = {};
    if (!q) { _renderVisualization(); return; }
    (_graphData.nodes || []).forEach(function (n) {
      var label = (n.label || '').toLowerCase();
      var uri = (n.uri || '').toLowerCase();
      if (label.indexOf(q) >= 0 || uri.indexOf(q) >= 0) {
        _highlightUris[n.uri] = true;
      }
    });
    _renderVisualization();
    var statusEl = document.getElementById('ontoGoStatus');
    if (statusEl) {
      var count = Object.keys(_highlightUris).length;
      statusEl.textContent = '快速查询：匹配 ' + count + ' 个节点（黄色高亮）';
    }
  }

  // ── 高级 SPARQL 查询 ─────────────────────────────────────────────────────
  function toggleAdvancedSearch() {
    var el = document.getElementById('ontoGoAdvanced');
    if (el) el.style.display = (el.style.display === 'none' ? 'block' : 'none');
  }

  async function runSparql() {
    var ta = document.getElementById('ontoGoSparql');
    var resultsEl = document.getElementById('ontoGoSparqlResults');
    if (!ta || !resultsEl) return;
    var query = ta.value.trim();
    if (!query) { resultsEl.innerHTML = '<div class="ontology-error">请输入 SPARQL 查询</div>'; return; }
    resultsEl.innerHTML = '<div class="ontology-empty-mini">执行中...</div>';
    try {
      var r = await _api('/api/ontology/sparql', { method: 'POST', body: {
        query: query, namespace: _state.namespace, scope: _state.scope, topic: _state.sub_scope || undefined,
      } });
      _renderSparqlResults(resultsEl, r);
    } catch (e) {
      resultsEl.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    }
  }

  function _renderSparqlResults(el, data) {
    var rows = data.results && data.results.bindings || [];
    var vars = data.head && data.head.vars || [];
    if (!rows.length) {
      el.innerHTML = '<div class="ontology-empty-mini">无结果</div>';
      return;
    }
    var html = '<table class="ontology-table" style="font-size:11px"><thead><tr>';
    vars.forEach(function (v) { html += '<th>' + _esc(v) + '</th>'; });
    html += '</tr></thead><tbody>';
    rows.slice(0, 200).forEach(function (row) {
      html += '<tr>';
      vars.forEach(function (v) {
        var cell = row[v];
        var val = cell ? cell.value : '';
        var isUri = cell && cell.type === 'uri';
        if (isUri && _nodeMap[val]) {
          // 已在 graph 中的节点：可点击
          html += '<td class="ontology-uri"><a href="#" onclick="OntologyGraphOverview.clickResultUri(\'' + _escAttr(val) + '\', \'node\'); return false" title="' + _esc(val) + '">' + _esc(_shortUri(val)) + '</a></td>';
        } else if (isUri) {
          // 检查是否是某条边的 predicate
          var asPred = (_graphData.links || []).find(function (l) { return l.predicate === val; });
          if (asPred) {
            html += '<td class="ontology-uri"><a href="#" onclick="OntologyGraphOverview.clickResultUri(\'' + _escAttr(val) + '\', \'edge\'); return false" title="' + _esc(val) + '">' + _esc(_shortUri(val)) + '</a></td>';
          } else {
            html += '<td class="ontology-uri" title="' + _esc(val) + '">' + _esc(_shortUri(val)) + '</td>';
          }
        } else {
          html += '<td>' + _esc(val) + '</td>';
        }
      });
      html += '</tr>';
    });
    html += '</tbody></table>';
    if (rows.length > 200) html += '<div class="ontology-empty-mini">... 还有 ' + (rows.length - 200) + ' 行</div>';
    el.innerHTML = html;
  }

  function clickResultUri(uri, kind) {
    if (kind === 'node' && _nodeMap[uri]) {
      _selectNode(_nodeMap[uri]);
      // 高亮该节点
      _highlightUris = {}; _highlightUris[uri] = true;
      _renderVisualization();
    } else if (kind === 'edge') {
      // 显示使用该边作为谓词的三元组列表
      _showTriplesForPredicate(uri);
    }
  }

  async function _showTriplesForPredicate(predicateUri) {
    var sideEl = document.getElementById('ontoGoSide');
    if (!sideEl) return;
    sideEl.innerHTML = '<div class="onto-go-props"><div class="onto-section-title">EDGE: ' + _esc(_shortUri(predicateUri)) + '</div><div class="ontology-empty-mini">加载三元组...</div></div>';
    try {
      var sparql = 'SELECT ?s ?o WHERE { ?s <' + predicateUri + '> ?o } LIMIT 100';
      var r = await _api('/api/ontology/sparql', { method: 'POST', body: {
        query: sparql, namespace: _state.namespace, scope: _state.scope, topic: _state.sub_scope || undefined,
      } });
      var rows = r.results && r.results.bindings || [];
      var html = '<div class="onto-go-props">';
      html += '<div class="onto-section-title">EDGE: ' + _esc(_shortUri(predicateUri)) + '</div>';
      html += '<div class="onto-go-prop"><span class="k">Predicate URI</span><span class="v" title="' + _esc(predicateUri) + '">' + _esc(predicateUri) + '</span></div>';
      html += '<div class="onto-section-title" style="margin-top:6px">TRIPLES (' + rows.length + ')</div>';
      rows.forEach(function (row) {
        var s = row.s && row.s.value || '';
        var o = row.o && row.o.value || '';
        html += '<div class="onto-go-triple">';
        html += '<span class="s" title="' + _esc(s) + '">' + _esc(_shortUri(s)) + '</span>';
        html += '<span class="p">→</span>';
        html += '<span class="o" title="' + _esc(o) + '">' + _esc(_shortUri(o)) + '</span>';
        html += '</div>';
      });
      if (!rows.length) html += '<div class="ontology-empty-mini">无使用该谓词的三元组</div>';
      html += '</div>';
      sideEl.innerHTML = html;
    } catch (e) {
      sideEl.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    }
  }

  // ── 其他操作 ─────────────────────────────────────────────────────────────
  function refresh() {
    var limitEl = document.getElementById('ontoGoLimit');
    if (limitEl) {
      var v = parseInt(limitEl.value, 10);
      if (!isNaN(v)) _limit = Math.max(10, Math.min(500, v));
    }
    _loadGraphOverview();
  }
  function resetVis() {
    _highlightUris = {};
    (_graphData.nodes || []).forEach(function (n) { n.fx = null; n.fy = null; });
    _renderVisualization();
  }

  // ── 样式注入（一次性） ───────────────────────────────────────────────────
  function _injectStyles() {
    if (document.getElementById('_ontologyGraphOverviewStyles')) return;
    var style = document.createElement('style');
    style.id = '_ontologyGraphOverviewStyles';
    style.textContent = [
      '.onto-go-container { display:flex; flex-direction:column; height:100%; }',
      '.onto-go-toolbar { display:flex; align-items:center; gap:8px; padding:6px 10px; border-bottom:1px solid var(--border); flex-wrap:wrap; }',
      '.onto-go-toolbar input, .onto-go-toolbar button { font-size:12px; padding:4px 8px; }',
      '.onto-go-limit input { width:60px; }',
      '.onto-go-sep { color:var(--muted); }',
      '.onto-go-advanced { padding:8px 10px; border-bottom:1px solid var(--border); background:var(--bg); }',
      '.onto-go-hint { color:var(--muted); font-size:11px; }',
      '.onto-go-main { flex:1; display:grid; grid-template-columns:70% 30%; min-height:0; }',
      '.onto-go-canvas-wrap { border-right:1px solid var(--border); overflow:hidden; }',
      '.onto-go-side { overflow-y:auto; padding:8px; }',
      '.onto-go-status { padding:4px 10px; border-top:1px solid var(--border); font-size:11px; color:var(--muted); }',
      '.onto-go-props .onto-section-title { font-size:11px; color:var(--muted); margin:6px 0 4px 0; letter-spacing:0.5px; }',
      '.onto-go-prop { display:grid; grid-template-columns:90px 1fr; gap:6px; padding:3px 0; font-size:11px; border-bottom:1px solid var(--border); align-items:start; }',
      '.onto-go-prop .k { color:var(--accent); font-family:monospace; }',
      '.onto-go-prop .v { word-break:break-all; }',
      '.onto-go-triple { display:grid; grid-template-columns:1fr 16px 1fr; gap:4px; padding:2px 0; font-size:11px; border-bottom:1px dotted var(--border); }',
      '.onto-go-triple .s, .onto-go-triple .o { font-family:monospace; word-break:break-all; color:var(--text); }',
      '.onto-go-triple .p { color:var(--muted); text-align:center; }',
      '.ontology-empty-mini { font-size:11px; color:var(--muted); padding:4px 0; }',
    ].join('\n');
    document.head.appendChild(style);
  }

  // ── Public API ───────────────────────────────────────────────────────────
  window.OntologyGraphOverview = {
    render: render,
    refresh: refresh,
    resetVis: resetVis,
    onQuickSearch: onQuickSearch,
    toggleAdvancedSearch: toggleAdvancedSearch,
    runSparql: runSparql,
    clickResultUri: clickResultUri,
    // Test/debug exposure
    getState: function () {
      return {
        nodes: (_graphData.nodes || []).length,
        links: (_graphData.links || []).length,
        limit: _limit,
        highlightCount: Object.keys(_highlightUris).length,
      };
    },
  };
})();
