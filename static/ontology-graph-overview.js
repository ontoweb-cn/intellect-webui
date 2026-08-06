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
  var _collapsedUris = {};  // 双击折叠的节点 URI 集合（邻接节点被隐藏）
  var _svg = null;
  var _svgContainer = null;
  var _svgGroup = null;
  var _width = 0;
  var _height = 0;
  var _nodeMap = {}; // uri -> node
  var _scale = 1;
  var _translateX = 0;
  var _translateY = 0;
  var _isDragging = false;
  var _dragStartX = 0;
  var _dragStartY = 0;
  
  var _initialTranslateX = 0;
  var _initialTranslateY = 0;
  
  var _layoutMode = 'tree'; // 'tree' | 'ring'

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
    if (state) {
      Object.assign(_state, state);
      console.log('OntologyGraphOverview.render() - state updated:', JSON.stringify(_state));
    }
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
        '<div class="onto-go-toolbar">' +
          '<label class="onto-go-limit">节点上限: <input type="number" id="ontoGoLimit" value="' + _limit + '" min="10" max="500" style="width:60px"></label>' +
          '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.refresh()">加载</button>' +
          '<span class="onto-go-sep">|</span>' +
          '<button class="btn-sm btn-success" onclick="OntologyGraphOverview.showCreateForm()">+ 创建</button>' +
          '<button class="btn-sm" onclick="OntologyGraphOverview.toggleHierarchyView()">层次视图</button>' +
          '<button class="btn-sm btn-warning" onclick="OntologyGraphOverview.runReasoning()">▶ 推理</button>' +
          '<button class="btn-sm" onclick="OntologyGraphOverview.showExportForm()">导出</button>' +
          '<button class="btn-sm" onclick="OntologyGraphOverview.showImportForm()">导入</button>' +
          '<input id="ontoGoQuickSearch" placeholder="快速查询（关键字匹配节点）" style="flex:1;min-width:180px" onkeyup="OntologyGraphOverview.onQuickSearch(event)">' +
          '<button class="btn-sm" onclick="OntologyGraphOverview.toggleAdvancedSearch()">高级 SPARQL</button>' +
          '<button class="btn-sm" onclick="OntologyGraphOverview.zoomIn()">放大</button>' +
          '<button class="btn-sm" onclick="OntologyGraphOverview.zoomOut()">缩小</button>' +
          '<button class="btn-sm" onclick="OntologyGraphOverview.resetVis()">重置布局</button>' +
        '</div>' +
        '<div class="onto-go-advanced" id="ontoGoAdvanced" style="display:none">' +
          '<textarea id="ontoGoSparql" placeholder="SELECT ?s ?p ?o WHERE { ?s ?p ?o } LIMIT 100" style="width:100%;height:80px;font-family:monospace;font-size:12px"></textarea>' +
          '<div style="margin-top:4px;display:flex;gap:6px;align-items:center">' +
            '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.runSparql()">执行</button>' +
            '<span class="onto-go-hint">结果中节点/边 URI 可点击，联动可视化</span>' +
          '</div>' +
          '<div id="ontoGoSparqlResults" style="margin-top:6px;max-height:200px;overflow:auto"></div>' +
        '</div>' +
        '<div class="onto-go-main">' +
          '<div class="onto-go-canvas-wrap">' +
            '<div id="ontoGoCanvas" style="width:100%;height:100%;min-height:400px;position:relative"></div>' +
            '<button class="btn-sm onto-go-layout-btn" id="layoutModeBtn" onclick="OntologyGraphOverview.layoutMode=OntologyGraphOverview.layoutMode===\'tree\'?\'ring\':\'tree\';this.textContent=OntologyGraphOverview.layoutMode===\'tree\'?\'树状分布\':\'环状分布\';OntologyGraphOverview.refresh()">树状分布</button>' +
          '</div>' +
          '<div class="onto-go-side" id="ontoGoSide">' +
            '<div class="ontology-empty" style="padding:12px">' + _esc(_t('ontology_select_node', '单击节点或边查看属性。')) + '</div>' +
          '</div>' +
        '</div>' +
        '<div class="onto-go-status" id="ontoGoStatus">加载中...</div>' +
      '</div>';
    _injectStyles();
    
    var canvas = document.getElementById('ontoGoCanvas');
    if (canvas) {
      canvas.style.touchAction = 'none';
      canvas.style.overflow = 'hidden';
      canvas.style.position = 'relative';
    }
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
      _collapsedUris = {};  // 重置折叠状态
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
      if (canvas) {
        while (canvas.firstChild) {
          canvas.removeChild(canvas.firstChild);
        }
        var container = document.createElement('div');
        container.className = 'ontology-error';
        container.style.transform = 'translate(0px, 0px) scale(1)';
        container.textContent = e.message;
        canvas.appendChild(container);
      }
    }
  }

  // ── 可视化渲染 ───────────────────────────────────────────────────────────
  function _renderVisualization() {
    var canvas = document.getElementById('ontoGoCanvas');
    console.log('_renderVisualization: canvas found:', !!canvas, 'canvas id:', canvas ? canvas.id : 'null');
    if (!canvas) return;
    _width = canvas.clientWidth || 800;
    _height = canvas.clientHeight || 400;
    
    var children = canvas.children;
    for (var i = children.length - 1; i >= 0; i--) {
      canvas.removeChild(children[i]);
    }
    canvas.style.touchAction = 'none';
    canvas.style.overflow = 'hidden';
    canvas.style.position = 'relative';

    // Guard against listener accumulation on repeated renders:
    // attach canvas-level pan/zoom handlers only once per canvas lifetime.
    if (!canvas._dragHandlersAttached) {
      canvas._dragHandlersAttached = true;

      canvas.addEventListener('mousedown', function(e) {
        if (e.button !== 0) return;
        var target = e.target;
        if (target.closest('[data-uri]')) return;

        _isDragging = true;
        _dragStartX = e.clientX;
        _dragStartY = e.clientY;
        _initialTranslateX = _translateX;
        _initialTranslateY = _translateY;
      });

      canvas.addEventListener('wheel', function(e) {
        console.log('CANVAS WHEEL HANDLER CALLED! deltaY=' + e.deltaY);
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();

        var rect = canvas.getBoundingClientRect();
        var mouseX = e.clientX - rect.left;
        var mouseY = e.clientY - rect.top;

        var delta = e.deltaY || e.detail || e.wheelDelta;

        var container = _svgContainer;
        if (!container) return;

        var currentTransform = container.style.transform;
        var scaleMatch = currentTransform.match(/scale\(([^)]+)\)/);
        var translateXMatch = currentTransform.match(/translate\(([^,]+)px/);
        var translateYMatch = currentTransform.match(/,\s*([^,]+)px/);

        var currentScale = scaleMatch ? parseFloat(scaleMatch[1]) : 1;
        var currentTx = translateXMatch ? parseFloat(translateXMatch[1]) : 0;
        var currentTy = translateYMatch ? parseFloat(translateYMatch[1]) : 0;

        var scaleFactor = delta < 0 ? 1.1 : 0.9;
        var newScale = Math.max(0.1, Math.min(5, currentScale * scaleFactor));
        var scaleDiff = newScale / currentScale;

        var newTx = mouseX - (mouseX - currentTx) * scaleDiff;
        var newTy = mouseY - (mouseY - currentTy) * scaleDiff;

        container.style.transform = 'translate(' + newTx + 'px, ' + newTy + 'px) scale(' + newScale + ')';
        console.log('CANVAS WHEEL HANDLER: transform set to ' + container.style.transform);
      }, { passive: false, capture: true });
    }

    var container = document.createElement('div');
    container.style.position = 'relative';
    container.style.width = _width + 'px';
    container.style.height = _height + 'px';
    container.style.transformOrigin = '0 0';
    container.style.transform = 'translate(' + _translateX + 'px, ' + _translateY + 'px) scale(' + _scale + ')';
    canvas.appendChild(container);
    _svgContainer = container;

    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('width', _width);
    svg.setAttribute('height', _height);
    svg.setAttribute('style', 'overflow:visible;');
    container.appendChild(svg);
    _svg = svg;

    console.log('renderVisualization: _svgGroup set, scale=' + _scale + ', translateX=' + _translateX + ', translateY=' + _translateY);

    _ensureGlobalDragHandlers();

    var hidden = _hiddenUris();
    var nodes = (_graphData.nodes || []).filter(function (n) { return !hidden[n.uri]; });
    var links = (_graphData.links || []).filter(function (l) {
      return !hidden[l.source] && !hidden[l.target];
    });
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

    var mode = OntologyGraphOverview.layoutMode || 'tree';
    if (mode === 'tree') {
      _layoutHierarchical(nodes, links);
    } else {
      _layoutRadial(nodes, links);
    }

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
      line.setAttribute('data-source', l.source);
      line.setAttribute('data-target', l.target);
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
      var nodeG = document.createElementNS(svgNS, 'g');
      nodeG.setAttribute('transform', 'translate(' + n.x + ',' + n.y + ')');
      nodeG.setAttribute('cursor', 'pointer');
      nodeG.setAttribute('data-uri', n.uri);

      var isHighlighted = _highlightUris[n.uri];
      var isCollapsed = _collapsedUris[n.uri];
      var color = _nodeColor(n);
      var circle = document.createElementNS(svgNS, 'circle');
      circle.setAttribute('r', isHighlighted ? '9' : '6');
      circle.setAttribute('fill', color);
      circle.setAttribute('stroke', isHighlighted ? '#ff0' : '#fff');
      circle.setAttribute('stroke-width', isHighlighted ? '2' : '1');
      nodeG.appendChild(circle);

      // 折叠指示器：虚线外环表示有隐藏的邻居节点
      if (isCollapsed) {
        var ring = document.createElementNS(svgNS, 'circle');
        ring.setAttribute('r', '10');
        ring.setAttribute('fill', 'none');
        ring.setAttribute('stroke', '#f80');
        ring.setAttribute('stroke-width', '1.5');
        ring.setAttribute('stroke-dasharray', '3,2');
        nodeG.appendChild(ring);
      }

      var text = document.createElementNS(svgNS, 'text');
      text.setAttribute('x', '10');
      text.setAttribute('y', '3');
      text.setAttribute('fill', isHighlighted ? '#ff0' : 'var(--text, #eee)');
      text.setAttribute('font-size', '9');
      text.setAttribute('font-family', 'monospace');
      var displayText = n.label || _shortUri(n.uri);
      if (displayText.length > 18) displayText = displayText.substring(0, 16) + '…';
      text.textContent = displayText;
      nodeG.appendChild(text);

      var title = document.createElementNS(svgNS, 'title');
      title.textContent = n.uri + (isCollapsed ? ' (已折叠，双击展开)' : ' (双击折叠邻居)');
      nodeG.appendChild(title);

      _attachDragHandlers(nodeG, n);

      nodeG.addEventListener('click', function (e) {
        e.stopPropagation();
        if (n._wasDragged) { n._wasDragged = false; return; }
        _selectNode(n);
      });
      nodeG.addEventListener('dblclick', function (e) {
        e.stopPropagation();
        _toggleNeighbors(n);
      });

      svg.appendChild(nodeG);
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

  // v3: 节点拖动 - 使用全局拖拽状态
  var _dragState = null;

  function _getSvgPoint(evt) {
    var svgEl = _svg || document.querySelector('#ontoGoCanvas svg');
    if (!svgEl) return { x: evt.clientX, y: evt.clientY };
    var pt = svgEl.createSVGPoint();
    pt.x = evt.clientX; pt.y = evt.clientY;
    var ctm = svgEl.getScreenCTM();
    if (!ctm) return { x: evt.clientX, y: evt.clientY };
    return pt.matrixTransform(ctm.inverse());
  }

  function _onMouseMove(e) {
    if (_dragState) {
      var cur = _getSvgPoint(e);
      var dx = cur.x - _dragState.startPoint.x;
      var dy = cur.y - _dragState.startPoint.y;
      if (!_dragState.dragging && (Math.abs(dx) > 3 || Math.abs(dy) > 3)) _dragState.dragging = true;
      if (_dragState.dragging) {
        _dragState.node._wasDragged = true;
        _dragState.node.fx = _dragState.startX + dx;
        _dragState.node.fy = _dragState.startY + dy;
        _dragState.node.x = _dragState.node.fx;
        _dragState.node.y = _dragState.node.fy;
        _updateNodePosition(_dragState.g, _dragState.node);
        _updateLinks();
      }
    } else if (_isDragging) {
      _translateX = _initialTranslateX + (e.clientX - _dragStartX);
      _translateY = _initialTranslateY + (e.clientY - _dragStartY);
      _updateTransform();
    }
  }

  function _onMouseUp(e) {
    if (_dragState) {
      _dragState = null;
    }
    _isDragging = false;
  }

  function _onCanvasMouseDown(e) {
    if (e.button !== 0) return;
    var target = e.target;
    if (target.closest('[data-uri]')) return;
    
    _isDragging = true;
    _dragStartX = e.clientX;
    _dragStartY = e.clientY;
    _initialTranslateX = _translateX;
    _initialTranslateY = _translateY;
  }
  
  function _onCanvasMouseDownGlobal(e) {
    var canvas = document.getElementById('ontoGoCanvas');
    if (!canvas) return;
    
    var rect = canvas.getBoundingClientRect();
    var mouseX = e.clientX - rect.left;
    var mouseY = e.clientY - rect.top;
    
    if (mouseX >= 0 && mouseX <= rect.width && mouseY >= 0 && mouseY <= rect.height) {
      _onCanvasMouseDown(e);
    }
  }

  function _updateTransform() {
    console.log('_updateTransform: _svgContainer=' + (_svgContainer ? 'found' : 'null'));
    if (!_svgContainer) return;
    _svgContainer.style.transform = 'translate(' + _translateX + 'px, ' + _translateY + 'px) scale(' + _scale + ')';
    console.log('_updateTransform: applied transform=translate(' + _translateX + 'px, ' + _translateY + 'px) scale(' + _scale + ')');
  }

  function zoomIn() {
    var newScale = Math.min(5, _scale * 1.2);
    var scaleDiff = newScale / _scale;
    var canvas = document.getElementById('ontoGoCanvas');
    if (canvas) {
      var rect = canvas.getBoundingClientRect();
      var mouseX = rect.width / 2;
      var mouseY = rect.height / 2;
      _translateX = mouseX - (mouseX - _translateX) * scaleDiff;
      _translateY = mouseY - (mouseY - _translateY) * scaleDiff;
    }
    _scale = newScale;
    _updateTransform();
  }
  
  function zoomOut() {
    var newScale = Math.max(0.1, _scale / 1.2);
    var scaleDiff = newScale / _scale;
    var canvas = document.getElementById('ontoGoCanvas');
    if (canvas) {
      var rect = canvas.getBoundingClientRect();
      var mouseX = rect.width / 2;
      var mouseY = rect.height / 2;
      _translateX = mouseX - (mouseX - _translateX) * scaleDiff;
      _translateY = mouseY - (mouseY - _translateY) * scaleDiff;
    }
    _scale = newScale;
    _updateTransform();
  }
  
  function _resetView() {
    _scale = 1;
    _translateX = 0;
    _translateY = 0;
    _updateTransform();
  }

  function _attachDragHandlers(g, node) {
    g.addEventListener('mousedown', function (e) {
      if (e.button !== 0) return;
      e.stopPropagation();
      _dragState = {
        g: g,
        node: node,
        startPoint: _getSvgPoint(e),
        startX: node.x,
        startY: node.y,
        dragging: false
      };
      node._wasDragged = false;
    });
  }

  function _ensureGlobalDragHandlers() {
    document.removeEventListener('mousemove', _onMouseMove);
    document.removeEventListener('mouseup', _onMouseUp);
    
    document.addEventListener('mousemove', _onMouseMove);
    document.addEventListener('mouseup', _onMouseUp);
  }

  function _updateNodePosition(g, node) {
    g.setAttribute('transform', 'translate(' + node.x + ',' + node.y + ')');
  }

  function _updateLinks() {
    if (!_svg) return;
    var linkEls = _svg.querySelectorAll('line');
    linkEls.forEach(function (line) {
      var sourceUri = line.getAttribute('data-source');
      var targetUri = line.getAttribute('data-target');
      var s = _nodeMap[sourceUri];
      var t = _nodeMap[targetUri];
      if (!s || !t) return;
      line.setAttribute('x1', s.x);
      line.setAttribute('y1', s.y);
      line.setAttribute('x2', t.x);
      line.setAttribute('y2', t.y);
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
    html += '<div class="onto-section-title" style="display:flex;justify-content:space-between;align-items:center">';
    html += '<span>NODE</span>';
    html += '<button class="onto-edit-btn" onclick="OntologyGraphOverview.editNode(\'' + _escAttr(node.uri) + '\')">✏ 编辑</button>';
    html += '</div>';
    html += '<div class="onto-go-prop"><span class="k">URI</span><span class="v uri-readonly" title="' + _esc(node.uri) + '">' + _esc(node.uri) + '</span></div>';
    var nodeLabel = (node.label || '').trim().toLowerCase() === 'none' ? '' : (node.label || '');
    var nodeComment = (node.comment || '').trim().toLowerCase() === 'none' ? '' : (node.comment || '');
    html += '<div class="onto-go-prop"><span class="k">Label</span><span class="v">' + _esc(nodeLabel || '(none)') + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Type</span><span class="v">' + _esc(node.type || 'other') + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Comment</span><span class="v">' + _esc(nodeComment || '(none)') + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Degree</span><span class="v">' + _esc(node.degree || 0) + '</span></div>';
    html += '<div id="ontoGoNodeDetails" style="margin-top:8px"><div class="ontology-empty-mini">加载详细属性...</div></div>';
    html += '<div class="onto-go-actions" style="margin-top:10px">';
    html += '<button class="onto-delete-btn" onclick="OntologyGraphOverview.deleteNode(\'' + _escAttr(node.uri) + '\')">🗑 删除节点</button>';
    html += '</div>';
    html += '</div>';
    return html;
  }

  function _renderEdgeProps(edge) {
    var html = '<div class="onto-go-props">';
    html += '<div class="onto-section-title" style="display:flex;justify-content:space-between;align-items:center">';
    html += '<span>EDGE</span>';
    html += '<button class="onto-edit-btn" onclick="OntologyGraphOverview.editEdge(\'' + _escAttr(edge.predicate) + '\')">✏ 编辑</button>';
    html += '</div>';
    var edgeLabel = (edge.label || '').trim().toLowerCase() === 'none' ? '' : (edge.label || '');
    html += '<div class="onto-go-prop"><span class="k">Predicate</span><span class="v" title="' + _esc(edge.predicate) + '">' + _esc(edge.predicate) + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Label</span><span class="v">' + _esc(edgeLabel || '(none)') + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Source</span><span class="v" title="' + _esc(edge.source) + '">' + _esc(_shortUri(edge.source)) + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Target</span><span class="v" title="' + _esc(edge.target) + '">' + _esc(_shortUri(edge.target)) + '</span></div>';
    html += '<div id="ontoGoEdgeDetails" style="margin-top:8px"><div class="ontology-empty-mini">点击边以查看其作为谓词的三元组列表...</div></div>';
    html += '<div class="onto-go-actions" style="margin-top:10px">';
    html += '<button class="onto-delete-btn" onclick="OntologyGraphOverview.deleteEdgeTriple(\'' + _escAttr(edge.source) + '\', \'' + _escAttr(edge.predicate) + '\', \'' + _escAttr(edge.target) + '\')">🗑 删除三元组</button>';
    html += '</div>';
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
  // 计算节点的直接邻居 URI 集合
  function _neighborUris(uri) {
    var result = {};
    (_graphData.links || []).forEach(function (l) {
      if (l.source === uri) result[l.target] = true;
      if (l.target === uri) result[l.source] = true;
    });
    return result;
  }

  function _toggleNeighbors(node) {
    var uri = node.uri;
    if (_collapsedUris[uri]) {
      // 已折叠 → 展开
      delete _collapsedUris[uri];
    } else {
      // 展开 → 折叠（隐藏仅通过此节点连接的邻居）
      _collapsedUris[uri] = true;
    }
    _renderVisualization();
  }

  // 计算被折叠隐藏的节点集合
  function _hiddenUris() {
    if (Object.keys(_collapsedUris).length === 0) return {};
    var hidden = {};
    var allLinks = _graphData.links || [];
    Object.keys(_collapsedUris).forEach(function (collapsedUri) {
      var neighbors = _neighborUris(collapsedUri);
      Object.keys(neighbors).forEach(function (nbUri) {
        // 只隐藏「仅通过折叠节点连接」的邻居：
        // 如果该邻居还有其他未被折叠的连接，则保持可见
        var hasOtherConnection = false;
        for (var i = 0; i < allLinks.length; i++) {
          var l = allLinks[i];
          var otherEnd = null;
          if (l.source === nbUri) otherEnd = l.target;
          else if (l.target === nbUri) otherEnd = l.source;
          if (!otherEnd || otherEnd === collapsedUri) continue;
          if (_collapsedUris[otherEnd]) continue;
          if (otherEnd === nbUri) continue;
          hasOtherConnection = true;
          break;
        }
        if (!hasOtherConnection && !_collapsedUris[nbUri]) {
          hidden[nbUri] = true;
        }
      });
    });
    return hidden;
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

  // ── 编辑操作 ─────────────────────────────────────────────────────────────
  function editNode(uri) {
    var node = _nodeMap[uri];
    if (!node) return;
    var el = document.getElementById('ontoGoSide');
    if (!el) return;
    var html = '<div class="onto-go-props">';
    html += '<div class="onto-section-title">编辑节点</div>';
    html += '<div class="onto-go-prop"><span class="k">URI</span><input type="text" value="' + _escAttr(node.uri) + '" readonly style="flex:1"></div>';
    html += '<div class="onto-go-prop"><span class="k">Type</span><span class="v">' + _esc(node.type || 'other') + '</span></div>';
    html += '<div class="onto-go-prop"><span class="k">Label</span><input type="text" id="editNodeLabel" value="' + _escAttr(node.label || '') + '" style="flex:1"></div>';
    html += '<div class="onto-go-prop"><span class="k">Comment</span><textarea id="editNodeComment" style="flex:1;height:60px">' + _esc(node.comment || '') + '</textarea></div>';
    if (node.type === 'class') {
      html += '<div class="onto-go-prop"><span class="k">Parent</span><input type="text" id="editNodeParent" value="' + _escAttr(node.parent || '') + '" placeholder="rdfs:Class" style="flex:1"></div>';
    } else if (node.type === 'property') {
      html += '<div class="onto-go-prop"><span class="k">Domain</span><input type="text" id="editNodeDomain" value="' + _escAttr(node.domain || '') + '" style="flex:1"></div>';
      html += '<div class="onto-go-prop"><span class="k">Range</span><input type="text" id="editNodeRange" value="' + _escAttr(node.range || '') + '" style="flex:1"></div>';
    }
    if (node.type === 'individual') {
      html += '<div style="margin-top:10px;padding-top:8px;border-top:1px solid var(--border)">';
      html += '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">';
      html += '<span style="font-size:11px;color:var(--muted)">属性值</span>';
      html += '<button class="btn-sm btn-success" onclick="OntologyGraphOverview.showAddPropertyValueForm(\'' + _escAttr(uri) + '\')">+ 添加</button>';
      html += '</div>';
      html += '<div id="editNodeProperties">加载中...</div>';
      html += '</div>';
    }
    html += '<div class="onto-go-actions" style="margin-top:10px;display:flex;gap:6px">';
    html += '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.saveNode(\'' + _escAttr(uri) + '\')">保存</button>';
    html += '<button class="btn-sm" onclick="OntologyGraphOverview.cancelEdit()">取消</button>';
    html += '</div>';
    html += '</div>';
    el.innerHTML = html;
    if (node.type === 'individual') {
      _loadIndividualProperties(uri);
    }
  }

  async function _loadIndividualProperties(uri) {
    var el = document.getElementById('editNodeProperties');
    if (!el) return;
    try {
      var url = '/api/ontology/individuals/' + encodeURIComponent(uri) + '/properties?scope=' + encodeURIComponent(_state.scope || 'personal/test') + '&namespace=' + encodeURIComponent(_state.namespace || 'schema-kg');
      var data = await _api(url);
      var properties = data.properties || [];
      if (properties.length === 0) {
        el.innerHTML = '<div class="ontology-empty-mini">暂无属性值</div>';
        return;
      }
      var html = '';
      properties.forEach(function (prop) {
        html += '<div class="onto-go-prop" style="grid-template-columns:1fr auto">';
        html += '<div>';
        html += '<span style="color:var(--accent)">' + _esc(_shortUri(prop.predicate)) + '</span>';
        html += ' = ';
        html += prop.is_literal ? '<span style="color:#8a8">' + _esc(prop.value) + '</span>' : '<span style="color:#4af">' + _esc(_shortUri(prop.value)) + '</span>';
        html += '</div>';
        html += '<button class="btn-sm btn-danger" onclick="OntologyGraphOverview.removePropertyValue(\'' + _escAttr(uri) + '\', \'' + _escAttr(prop.predicate) + '\', \'' + _escAttr(prop.value) + '\', ' + prop.is_literal + ')">删除</button>';
        html += '</div>';
      });
      el.innerHTML = html;
    } catch (e) {
      el.innerHTML = '<div class="ontology-empty-mini">加载失败: ' + _esc(e.message) + '</div>';
    }
  }

  function showAddPropertyValueForm(uri) {
    var el = document.getElementById('editNodeProperties');
    if (!el) return;
    var html = '<div class="onto-go-prop" style="grid-template-columns:1fr">';
    html += '<div style="display:flex;gap:4px;margin-bottom:4px">';
    html += '<input type="text" id="addPropPredicate" placeholder="属性 URI 或名称" style="flex:1">';
    html += '<input type="text" id="addPropValue" placeholder="属性值" style="flex:1">';
    html += '<select id="addPropValueType" style="width:100px">';
    html += '<option value="literal">文本</option>';
    html += '<option value="uri">URI</option>';
    html += '</select>';
    html += '</div>';
    html += '<div style="display:flex;gap:4px">';
    html += '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.addPropertyValue(\'' + _escAttr(uri) + '\')">添加</button>';
    html += '<button class="btn-sm" onclick="OntologyGraphOverview._loadIndividualProperties(\'' + _escAttr(uri) + '\')">取消</button>';
    html += '</div>';
    html += '</div>';
    el.innerHTML = html;
  }

  async function addPropertyValue(uri) {
    var predicateEl = document.getElementById('addPropPredicate');
    var valueEl = document.getElementById('addPropValue');
    var typeEl = document.getElementById('addPropValueType');

    var predicate = predicateEl ? predicateEl.value.trim() : '';
    var value = valueEl ? valueEl.value.trim() : '';
    var isLiteral = typeEl ? typeEl.value === 'literal' : true;

    if (!predicate || !value) { alert('请输入属性和值'); return; }

    if (!predicate.startsWith('http://')) {
      predicate = 'http://intellect.local/kg/' + (_state.scope || 'personal/test') + '/' + (_state.namespace || 'schema-kg') + '/' + predicate;
    }

    try {
      var endpoint = '/api/ontology/individuals/' + encodeURIComponent(uri) + '/properties?scope=' + encodeURIComponent(_state.scope || 'personal/test') + '&namespace=' + encodeURIComponent(_state.namespace || 'schema-kg');
      await _api(endpoint, { method: 'POST', body: {
        predicate: predicate,
        value: value,
        is_literal: isLiteral,
      } });
      _loadIndividualProperties(uri);
    } catch (e) { alert(e.message); }
  }

  async function removePropertyValue(uri, predicate, value, isLiteral) {
    if (!confirm('确定要删除属性值吗？')) return;
    try {
      var endpoint = '/api/ontology/individuals/' + encodeURIComponent(uri) + '/properties?scope=' + encodeURIComponent(_state.scope || 'personal/test') + '&namespace=' + encodeURIComponent(_state.namespace || 'schema-kg');
      await _api(endpoint, { method: 'DELETE', body: {
        predicate: predicate,
        value: value,
        is_literal: isLiteral,
      } });
      _loadIndividualProperties(uri);
    } catch (e) { alert(e.message); }
  }

  async function saveNode(uri) {
    var node = _nodeMap[uri];
    if (!node) return;
    var labelEl = document.getElementById('editNodeLabel');
    var commentEl = document.getElementById('editNodeComment');
    var parentEl = document.getElementById('editNodeParent');
    var domainEl = document.getElementById('editNodeDomain');
    var rangeEl = document.getElementById('editNodeRange');

    var body = {
      namespace: _state.namespace || 'schema-kg',
      topic: _state.sub_scope || undefined,
      uri: uri,
      label: labelEl ? labelEl.value.trim() : '',
      comment: commentEl ? commentEl.value.trim() : '',
    };
    if (parentEl) body.parent = parentEl.value.trim();
    if (domainEl) body.domain = domainEl.value.trim();
    if (rangeEl) body.range = rangeEl.value.trim();

    try {
      var endpoint = node.type === 'class' ? '/api/ontology/classes' : (node.type === 'property' ? '/api/ontology/properties' : '/api/ontology/individuals');
      endpoint += '?scope=' + encodeURIComponent(_state.scope || 'personal/test');
      await _api(endpoint, { method: 'POST', body: body });
      _selectNode(_nodeMap[uri]);
      refresh();
    } catch (e) { alert(e.message); }
  }

  function deleteNode(uri) {
    if (!confirm('确定要删除节点 ' + _shortUri(uri) + ' 吗？')) return;
    var node = _nodeMap[uri];
    if (!node) return;
    var endpoint = node.type === 'class' ? '/api/ontology/classes' : (node.type === 'property' ? '/api/ontology/properties' : '/api/ontology/individuals');
    _api(endpoint + '/' + encodeURIComponent(uri) + '?scope=' + encodeURIComponent(_state.scope || 'personal/test') + '&namespace=' + encodeURIComponent(_state.namespace || 'schema-kg'), { method: 'DELETE' })
      .then(function () {
        _selectedNode = null;
        refresh();
      })
      .catch(function (e) { alert(e.message); });
  }

  function editEdge(predicateUri) {
    var el = document.getElementById('ontoGoSide');
    if (!el) return;
    var html = '<div class="onto-go-props">';
    html += '<div class="onto-section-title">编辑谓词属性</div>';
    html += '<div class="onto-go-prop"><span class="k">Predicate</span><input type="text" value="' + _escAttr(predicateUri) + '" readonly style="flex:1"></div>';
    html += '<div class="onto-go-prop"><span class="k">Label</span><input type="text" id="editEdgeLabel" placeholder="输入 label" style="flex:1"></div>';
    html += '<div class="onto-go-prop"><span class="k">Comment</span><textarea id="editEdgeComment" placeholder="输入 comment" style="flex:1;height:60px"></textarea></div>';
    html += '<div class="onto-go-actions" style="margin-top:10px;display:flex;gap:6px">';
    html += '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.saveEdge(\'' + _escAttr(predicateUri) + '\')">保存</button>';
    html += '<button class="btn-sm" onclick="OntologyGraphOverview.cancelEdit()">取消</button>';
    html += '</div>';
    html += '</div>';
    el.innerHTML = html;
  }

  async function saveEdge(predicateUri) {
    var labelEl = document.getElementById('editEdgeLabel');
    var commentEl = document.getElementById('editEdgeComment');
    var label = labelEl ? labelEl.value.trim() : '';
    var comment = commentEl ? commentEl.value.trim() : '';

    if (!label && !comment) { alert('请输入 label 或 comment'); return; }

    try {
      var endpoint = '/api/ontology/properties?scope=' + encodeURIComponent(_state.scope || 'personal/test');
      await _api(endpoint, { method: 'POST', body: {
        namespace: _state.namespace || 'schema-kg',
        topic: _state.sub_scope || undefined,
        uri: predicateUri,
        label: label,
        comment: comment,
      } });
      refresh();
    } catch (e) { alert(e.message); }
  }

  function deleteEdgeTriple(source, predicate, target) {
    if (!confirm('确定要删除三元组 ' + _shortUri(source) + ' → ' + _shortUri(predicate) + ' → ' + _shortUri(target) + ' 吗？')) return;
    var del = 'DELETE WHERE { GRAPH ?g { <' + source + '> <' + predicate + '> <' + target + '> } }';
    var endpoint = '/api/ontology/sparql/update?scope=' + encodeURIComponent(_state.scope || 'personal/test');
    _api(endpoint, { method: 'POST', body: {
      update: del,
      namespace: _state.namespace || 'schema-kg',
      topic: _state.sub_scope || undefined,
    } })
      .then(function () {
        _selectedEdge = null;
        refresh();
      })
      .catch(function (e) { alert(e.message); });
  }

  // ── 创建新实体 ─────────────────────────────────────────────────────────────
  function showCreateForm() {
    var el = document.getElementById('ontoGoSide');
    if (!el) return;
    var html = '<div class="onto-go-props">';
    html += '<div class="onto-section-title">创建新实体</div>';
    html += '<div class="onto-go-prop"><span class="k">类型</span>';
    html += '<select id="createType" onchange="OntologyGraphOverview.onCreateTypeChange()" style="flex:1">';
    html += '<option value="class">类 (Class)</option>';
    html += '<option value="property">属性 (Property)</option>';
    html += '<option value="individual">个体 (Individual)</option>';
    html += '</select></div>';
    html += '<div class="onto-go-prop"><span class="k">名称</span><input type="text" id="createName" placeholder="输入实体名称" style="flex:1"></div>';
    html += '<div class="onto-go-prop"><span class="k">Label</span><input type="text" id="createLabel" placeholder="输入显示标签" style="flex:1"></div>';
    html += '<div class="onto-go-prop"><span class="k">Comment</span><textarea id="createComment" placeholder="输入注释" style="flex:1;height:60px"></textarea></div>';
    html += '<div id="createExtraFields" style="display:none"></div>';
    html += '<div class="onto-go-actions" style="margin-top:10px;display:flex;gap:6px">';
    html += '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.createEntity()">创建</button>';
    html += '<button class="btn-sm" onclick="OntologyGraphOverview.cancelEdit()">取消</button>';
    html += '</div>';
    html += '</div>';
    el.innerHTML = html;
    _renderCreateExtraFields('class');
  }

  function onCreateTypeChange() {
    var typeEl = document.getElementById('createType');
    var type = typeEl ? typeEl.value : 'class';
    _renderCreateExtraFields(type);
  }

  function _renderCreateExtraFields(type) {
    var el = document.getElementById('createExtraFields');
    if (!el) return;
    var html = '';
    if (type === 'class') {
      html += '<div class="onto-go-prop"><span class="k">Parent</span><input type="text" id="createParent" placeholder="rdfs:Class" style="flex:1"></div>';
    } else if (type === 'property') {
      html += '<div class="onto-go-prop"><span class="k">Domain</span><input type="text" id="createDomain" placeholder="域" style="flex:1"></div>';
      html += '<div class="onto-go-prop"><span class="k">Range</span><input type="text" id="createRange" placeholder="范围" style="flex:1"></div>';
      html += '<div class="onto-go-prop"><span class="k">属性类型</span>';
      html += '<select id="createPropertyType" style="flex:1">';
      html += '<option value="object">对象属性 (ObjectProperty)</option>';
      html += '<option value="data">数据属性 (DatatypeProperty)</option>';
      html += '</select></div>';
    } else if (type === 'individual') {
      html += '<div class="onto-go-prop"><span class="k">类型</span><input type="text" id="createIndividualType" placeholder="所属类，如 Person" style="flex:1"></div>';
    }
    el.innerHTML = html;
    el.style.display = 'block';
  }

  async function createEntity() {
    var typeEl = document.getElementById('createType');
    var nameEl = document.getElementById('createName');
    var labelEl = document.getElementById('createLabel');
    var commentEl = document.getElementById('createComment');

    var type = typeEl ? typeEl.value : 'class';
    var name = nameEl ? nameEl.value.trim() : '';
    var label = labelEl ? labelEl.value.trim() : '';
    var comment = commentEl ? commentEl.value.trim() : '';

    if (!name) { alert('请输入实体名称'); return; }

    var baseUri = _state.naming_prefix || 'http://intellect.local/kg/' + (_state.scope || 'personal/test') + '/' + (_state.namespace || 'schema-kg');
    var uri = baseUri + '/' + name;

    var body = {
      uri: uri,
      label: label || name,
      comment: comment,
    };

    if (type === 'class') {
      var parentEl = document.getElementById('createParent');
      if (parentEl) body.parent = parentEl.value.trim() || 'http://www.w3.org/2000/01/rdf-schema#Class';
    } else if (type === 'property') {
      var domainEl = document.getElementById('createDomain');
      var rangeEl = document.getElementById('createRange');
      if (domainEl) body.domain = domainEl.value.trim();
      if (rangeEl) body.range = rangeEl.value.trim();
      var propTypeEl = document.getElementById('createPropertyType');
      if (propTypeEl) body.property_type = propTypeEl.value;
    } else if (type === 'individual') {
      var indTypeEl = document.getElementById('createIndividualType');
      if (indTypeEl) body.type = indTypeEl.value.trim();
    }

    try {
      var endpoint = type === 'class' ? '/api/ontology/classes' : (type === 'property' ? '/api/ontology/properties' : '/api/ontology/individuals');
      endpoint += '?scope=' + encodeURIComponent(_state.scope || 'personal/test');
      await _api(endpoint, { method: 'POST', body: body });
      refresh();
    } catch (e) { alert(e.message); }
  }

  // ── 类层次结构视图 ─────────────────────────────────────────────────────────
  var _hierarchyView = false;

  function toggleHierarchyView() {
    _hierarchyView = !_hierarchyView;
    if (_hierarchyView) {
      _renderHierarchyView();
    } else {
      _renderShell();
      _loadGraphOverview();
    }
  }
  
  function toggleLayoutMode() {
    _layoutMode = _layoutMode === 'tree' ? 'ring' : 'tree';
    var btn = document.getElementById('layoutModeBtn');
    if (btn) {
      btn.textContent = _layoutMode === 'tree' ? '树状分布' : '环状分布';
    }
    if (_graphData.nodes && _graphData.nodes.length > 0) {
      _renderVisualization();
    }
  }

  async function _renderHierarchyView() {
    var canvas = document.getElementById('ontoGoCanvas');
    if (!canvas) return;
    canvas.innerHTML = '<div class="ontology-loading">加载层次结构...</div>';
    try {
      var url = '/api/ontology/classes?scope=' + encodeURIComponent(_state.scope || 'personal/test') + '&namespace=' + encodeURIComponent(_state.namespace || 'schema-kg');
      var data = await _api(url);
      var classes = data.classes || [];
      var tree = _buildClassTree(classes);
      canvas.innerHTML = '<div class="onto-hierarchy">' + _renderHierarchyTree(tree) + '</div>';
    } catch (e) {
      canvas.innerHTML = '<div class="ontology-error">' + _esc(e.message) + '</div>';
    }
  }

  function _buildClassTree(classes) {
    var nodeMap = {};
    var roots = [];
    classes.forEach(function (c) {
      nodeMap[c.uri] = { uri: c.uri, label: c.label || _shortUri(c.uri), children: [], data: c };
    });
    classes.forEach(function (c) {
      var node = nodeMap[c.uri];
      var parentUri = c.parent || 'http://www.w3.org/2000/01/rdf-schema#Class';
      if (nodeMap[parentUri]) {
        nodeMap[parentUri].children.push(node);
      } else {
        roots.push(node);
      }
    });
    return roots;
  }

  function _renderHierarchyTree(nodes, depth) {
    if (!depth) depth = 0;
    if (!nodes || nodes.length === 0) return '';
    var html = '<ul class="onto-hierarchy-list" style="padding-left:' + (depth * 16) + 'px">';
    nodes.forEach(function (node) {
      var hasChildren = node.children && node.children.length > 0;
      html += '<li class="onto-hierarchy-item">';
      html += '<div class="onto-hierarchy-node" style="padding-left:' + (depth * 8) + 'px" onclick="OntologyGraphOverview._selectHierarchyNode(\'' + _escAttr(node.uri) + '\')">';
      if (hasChildren) {
        html += '<span class="onto-hierarchy-expand" onclick="event.stopPropagation(); OntologyGraphOverview._toggleHierarchyExpand(this)">▶</span>';
      } else {
        html += '<span class="onto-hierarchy-placeholder">·</span>';
      }
      html += '<span class="onto-hierarchy-label" style="color:#e44">' + _esc(node.label) + '</span>';
      html += '</div>';
      if (hasChildren) {
        html += '<div class="onto-hierarchy-children">' + _renderHierarchyTree(node.children, depth + 1) + '</div>';
      }
      html += '</li>';
    });
    html += '</ul>';
    return html;
  }

  function _selectHierarchyNode(uri) {
    var node = _nodeMap[uri];
    if (node) {
      _selectNode(node);
    } else {
      alert('节点不在当前视图中');
    }
  }

  function _toggleHierarchyExpand(el) {
    var parent = el.parentNode;
    var children = parent.nextElementSibling;
    if (children && children.classList.contains('onto-hierarchy-children')) {
      if (children.style.display === 'none') {
        children.style.display = 'block';
        el.textContent = '▼';
      } else {
        children.style.display = 'none';
        el.textContent = '▶';
      }
    }
  }

  // ── 导入/导出 ─────────────────────────────────────────────────────────────
  function showExportForm() {
    var el = document.getElementById('ontoGoSide');
    if (!el) return;
    var html = '<div class="onto-go-props">';
    html += '<div class="onto-section-title">导出本体</div>';
    html += '<div class="onto-go-prop"><span class="k">格式</span>';
    html += '<select id="exportFormat" style="flex:1">';
    html += '<option value="turtle">Turtle</option>';
    html += '<option value="xml">RDF/XML</option>';
    html += '<option value="json-ld">JSON-LD</option>';
    html += '<option value="n3">N3</option>';
    html += '</select></div>';
    html += '<div class="onto-go-actions" style="margin-top:10px;display:flex;gap:6px">';
    html += '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.exportOntology()">下载文件</button>';
    html += '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.exportOntology(false)">复制内容</button>';
    html += '<button class="btn-sm" onclick="OntologyGraphOverview.cancelEdit()">取消</button>';
    html += '</div>';
    html += '</div>';
    el.innerHTML = html;
  }

  async function exportOntology(download) {
    if (download === undefined) download = true;
    var formatEl = document.getElementById('exportFormat');
    var format = formatEl ? formatEl.value : 'turtle';
    var query = 'scope=' + encodeURIComponent(_state.scope || 'personal/test') +
      '&namespace=' + encodeURIComponent(_state.namespace || 'schema-kg') +
      '&format=' + encodeURIComponent(format);
    if (download) query += '&download=1';
    var url = _resolveUrl('/api/ontology/export?' + query);
    try {
      var r = await fetch(url);
      if (!r.ok) {
        var data = await r.json();
        throw new Error(data.error || '导出失败');
      }
      var content = await r.text();
      if (download) {
        var blob = new Blob([content], { type: 'text/plain' });
        var a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = (_state.namespace || 'ontology') + '.' + format;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
      } else {
        navigator.clipboard.writeText(content).then(function () {
          alert('已复制到剪贴板');
        });
      }
    } catch (e) { alert(e.message); }
  }

  function showImportForm() {
    var el = document.getElementById('ontoGoSide');
    if (!el) return;
    var html = '<div class="onto-go-props">';
    html += '<div class="onto-section-title">导入本体</div>';
    html += '<div class="onto-go-prop"><span class="k">文件</span><input type="file" id="importFile" accept=".owl,.rdf,.ttl,.n3,.jsonld,.json" style="flex:1"></div>';
    html += '<div class="onto-go-prop"><span class="k">模式</span>';
    html += '<select id="importMode" style="flex:1">';
    html += '<option value="merge">合并（追加）</option>';
    html += '<option value="replace">替换（清空后写入）</option>';
    html += '</select></div>';
    html += '<div class="onto-go-prop"><span class="k">或粘贴内容</span><textarea id="importContent" placeholder="粘贴 RDF/Turtle/OWL 内容..." style="flex:1;height:100px"></textarea></div>';
    html += '<div class="onto-go-actions" style="margin-top:10px;display:flex;gap:6px">';
    html += '<button class="btn-sm btn-primary" onclick="OntologyGraphOverview.importOntology()">导入</button>';
    html += '<button class="btn-sm" onclick="OntologyGraphOverview.cancelEdit()">取消</button>';
    html += '</div>';
    html += '</div>';
    el.innerHTML = html;
  }

  async function importOntology() {
    var fileEl = document.getElementById('importFile');
    var contentEl = document.getElementById('importContent');
    var modeEl = document.getElementById('importMode');
    var mode = modeEl ? modeEl.value : 'merge';

    var file = fileEl ? fileEl.files[0] : null;
    var content = contentEl ? contentEl.value.trim() : '';

    if (!file && !content) {
      alert('请选择文件或粘贴内容');
      return;
    }

    var url = '/api/ontology/import?scope=' + encodeURIComponent(_state.scope || 'personal/test') +
      '&namespace=' + encodeURIComponent(_state.namespace || 'schema-kg') +
      '&mode=' + encodeURIComponent(mode);

    try {
      var options = { method: 'POST' };
      if (file) {
        var formData = new FormData();
        formData.append('file', file);
        formData.append('scope', _state.scope || 'personal/test');
        formData.append('namespace', _state.namespace || 'schema-kg');
        formData.append('mode', mode);
        options.body = formData;
      } else {
        options.headers = { 'Content-Type': 'application/json' };
        options.body = JSON.stringify({ 
          content: content, 
          format: 'turtle',
          scope: _state.scope || 'personal/test',
          namespace: _state.namespace || 'schema-kg',
          mode: mode
        });
      }
      await _api(url, options);
      alert('导入成功');
      refresh();
    } catch (e) { alert(e.message); }
  }

  async function runReasoning() {
    try {
      var r = await fetch(_resolveUrl('/api/ontology/reason'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          scope: _state.scope || 'personal/test',
          namespace: _state.namespace || 'schema-kg'
        })
      });
      if (!r.ok) {
        var data = await r.json();
        throw new Error(data.error || '推理失败');
      }
      var data = await r.json();
      showReasoningResult(data);
    } catch (e) { alert(e.message); }
  }

  function showReasoningResult(result) {
    var el = document.getElementById('ontoGoSide');
    if (!el) return;

    var html = '<div class="onto-go-props">';
    html += '<div class="onto-section-title">推理结果</div>';
    
    if (!result.ok) {
      html += '<div style="color:#ff6b6b">推理失败: ' + (result.error || '未知错误') + '</div>';
      html += '</div>';
      el.innerHTML = html;
      return;
    }

    html += '<div class="onto-go-prop"><span class="k">一致性</span>';
    html += result.consistent 
      ? '<span style="color:#52c41a;font-weight:bold">✓ 一致</span>' 
      : '<span style="color:#ff6b6b;font-weight:bold">✗ 不一致</span>';
    html += '</div>';

    html += '<div class="onto-go-prop"><span class="k">统计信息</span></div>';
    html += '<div style="padding-left:20px">';
    html += '<div>原始三元组: ' + result.statistics.original_triples + '</div>';
    html += '<div>推理后三元组: ' + result.statistics.inferred_triples + '</div>';
    html += '<div>新增推理结论: ' + result.statistics.new_triples + '</div>';
    html += '</div>';

    if (result.classification && result.classification.class_hierarchy) {
      html += '<div class="onto-go-prop"><span class="k">类层次结构</span></div>';
      html += '<div style="padding-left:20px;max-height:200px;overflow:auto">';
      var hierarchy = result.classification.class_hierarchy;
      for (var cls in hierarchy) {
        if (hierarchy[cls].length > 0) {
          html += '<div>' + cls + ' ⊂ ' + hierarchy[cls].join(', ') + '</div>';
        }
      }
      html += '</div>';
    }

    if (result.inferences && result.inferences.type_inferences) {
      html += '<div class="onto-go-prop"><span class="k">类型推断</span></div>';
      html += '<div style="padding-left:20px;max-height:200px;overflow:auto">';
      var types = result.inferences.type_inferences;
      for (var ind in types) {
        html += '<div>' + ind + ' : ' + types[ind].join(', ') + '</div>';
      }
      html += '</div>';
    }

    if (result.inconsistencies && result.inconsistencies.length > 0) {
      html += '<div class="onto-go-prop"><span class="k">不一致性</span></div>';
      html += '<div style="padding-left:20px">';
      result.inconsistencies.forEach(function(inc) {
        html += '<div style="color:#ff6b6b;margin-top:4px">[' + inc.severity + '] ' + inc.message + '</div>';
        if (inc.individuals) {
          html += '<div style="margin-left:10px">个体: ' + inc.individuals.join(', ') + '</div>';
        }
      });
      html += '</div>';
    }

    html += '<div class="onto-go-actions" style="margin-top:10px;display:flex;gap:6px">';
    html += '<button class="btn-sm" onclick="OntologyGraphOverview.cancelEdit()">关闭</button>';
    html += '</div>';
    html += '</div>';
    el.innerHTML = html;
  }

  function cancelEdit() {
    if (_selectedNode) {
      _renderSidePanel();
    } else if (_selectedEdge) {
      _renderSidePanel();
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
    _scale = 1;
    _translateX = 0;
    _translateY = 0;
    _renderVisualization();
  }

  // ── 层次化布局算法（类似Protege OntoGraf） ─────────────────────────────────
  function _layoutHierarchical(nodes, links) {
    var nodeMap = {};
    nodes.forEach(function(n) { 
      nodeMap[n.uri] = n; 
      n._children = [];
      n.x = undefined;
      n.y = undefined;
    });
    
    links.forEach(function(l) {
      var source = nodeMap[l.source];
      var target = nodeMap[l.target];
      if (!source || !target) return;
      
      if (l.predicate === 'http://www.w3.org/2000/01/rdf-schema#subClassOf') {
        target._children.push(source);
      } else if (l.predicate === 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type') {
        if (source.type === 'individual') {
          target._children.push(source);
        }
      } else if (l.predicate === 'http://www.w3.org/2000/01/rdf-schema#domain') {
        target._children.push(source);
      }
    });
    
    var classNodes = nodes.filter(function(n) { return n.type === 'class'; });
    var rootNodes = classNodes.filter(function(n) {
      return !n.parent || !nodeMap[n.parent] || n.parent === 'http://www.w3.org/2002/07/owl#Thing';
    });
    
    rootNodes.sort(function(a, b) {
      var la = a.label || _shortUri(a.uri);
      var lb = b.label || _shortUri(b.uri);
      return la.localeCompare(lb);
    });
    
    var horizontalGap = 200;
    var verticalGap = 80;
    var startX = 100;
    
    rootNodes.forEach(function(rootNode, ri) {
      var treeHeight = _calculateTreeHeight(rootNode, verticalGap);
      var y = 100 + ri * (treeHeight + 60);
      _placeNodeTree(rootNode, startX, y, horizontalGap, verticalGap);
    });
    
    var remainingNodes = nodes.filter(function(n) {
      return n.x === undefined || n.y === undefined;
    });
    if (remainingNodes.length) {
      var bottomY = _height - 80;
      remainingNodes.sort(function(a, b) {
        var la = a.label || _shortUri(a.uri);
        var lb = b.label || _shortUri(b.uri);
        return la.localeCompare(lb);
      });
      remainingNodes.forEach(function(n, i) {
        n.x = 100 + i * 120;
        n.y = bottomY;
      });
    }
  }
  
  function _calculateTreeHeight(node, verticalGap) {
    var children = node._children || [];
    if (!children.length) return verticalGap;
    var totalHeight = 0;
    children.forEach(function(child) {
      totalHeight += _calculateTreeHeight(child, verticalGap);
    });
    return Math.max(totalHeight, verticalGap);
  }
  
  function _placeNodeTree(node, x, y, horizontalGap, verticalGap) {
    node.x = x;
    node.y = y;
    
    var children = node._children || [];
    children.sort(function(a, b) {
      var typeOrder = { class: 0, property: 1, individual: 2, other: 3 };
      var ta = typeOrder[a.type] || 3;
      var tb = typeOrder[b.type] || 3;
      if (ta !== tb) return ta - tb;
      var la = a.label || _shortUri(a.uri);
      var lb = b.label || _shortUri(b.uri);
      return la.localeCompare(lb);
    });
    
    if (!children.length) return;
    
    var childX = x + horizontalGap;
    var childHeights = children.map(function(c) { return _calculateTreeHeight(c, verticalGap); });
    var totalHeight = childHeights.reduce(function(a, b) { return a + b; }, 0);
    var startY = y - totalHeight / 2;
    
    var currentY = startY;
    children.forEach(function(child, i) {
      var childHeight = childHeights[i];
      var childY = currentY + childHeight / 2;
      _placeNodeTree(child, childX, childY, horizontalGap, verticalGap);
      currentY += childHeight;
    });
  }
  
  function _layoutRadial(nodes, links) {
    var nodeMap = {};
    nodes.forEach(function(n) { 
      nodeMap[n.uri] = n; 
      n.x = undefined;
      n.y = undefined;
    });
    
    var classNodes = nodes.filter(function(n) { return n.type === 'class'; });
    var propertyNodes = nodes.filter(function(n) { return n.type === 'property'; });
    var individualNodes = nodes.filter(function(n) { return n.type === 'individual'; });
    var otherNodes = nodes.filter(function(n) { return n.type === 'other'; });
    
    var centerX = _width / 2;
    var centerY = _height / 2;
    
    var classRadius = Math.min(_width, _height) * 0.25;
    var propertyRadius = Math.min(_width, _height) * 0.38;
    var individualRadius = Math.min(_width, _height) * 0.5;
    
    if (classNodes.length > 0) {
      classNodes.forEach(function(n, i) {
        var angle = (i / classNodes.length) * Math.PI * 2 - Math.PI / 2;
        n.x = centerX + Math.cos(angle) * classRadius;
        n.y = centerY + Math.sin(angle) * classRadius;
      });
    }
    
    if (propertyNodes.length > 0) {
      propertyNodes.forEach(function(n, i) {
        var angle = (i / propertyNodes.length) * Math.PI * 2 - Math.PI / 2;
        n.x = centerX + Math.cos(angle) * propertyRadius;
        n.y = centerY + Math.sin(angle) * propertyRadius;
      });
    }
    
    if (individualNodes.length > 0) {
      individualNodes.forEach(function(n, i) {
        var angle = (i / individualNodes.length) * Math.PI * 2 - Math.PI / 2;
        n.x = centerX + Math.cos(angle) * individualRadius;
        n.y = centerY + Math.sin(angle) * individualRadius;
      });
    }
    
    if (otherNodes.length > 0) {
      var otherRadius = Math.min(_width, _height) * 0.58;
      otherNodes.forEach(function(n, i) {
        var angle = (i / otherNodes.length) * Math.PI * 2 - Math.PI / 2;
        n.x = centerX + Math.cos(angle) * otherRadius;
        n.y = centerY + Math.sin(angle) * otherRadius;
      });
    }
    
    var remainingNodes = nodes.filter(function(n) {
      return n.x === undefined || n.y === undefined;
    });
    if (remainingNodes.length) {
      var extraRadius = Math.min(_width, _height) * 0.65;
      remainingNodes.forEach(function(n, i) {
        var angle = (i / remainingNodes.length) * Math.PI * 2 - Math.PI / 2;
        n.x = centerX + Math.cos(angle) * extraRadius;
        n.y = centerY + Math.sin(angle) * extraRadius;
      });
    }
  }

  function _buildLayoutClassTree(nodes) {
    var root = { uri: 'owl:Thing', label: 'owl:Thing', children: [], node: null };
    var nodeMap = {};

    nodes.forEach(function(n) {
      if (n.type !== 'class') return;
      nodeMap[n.uri] = { uri: n.uri, label: n.label, children: [], node: n };
    });
    
    var visited = {};
    nodes.forEach(function(n) {
      if (n.type !== 'class') return;
      var parentUri = n.parent || '';
      if (parentUri && nodeMap[parentUri]) {
        if (visited[n.uri]) return;
        visited[n.uri] = true;
        nodeMap[parentUri].children.push(nodeMap[n.uri]);
      } else if (!parentUri || parentUri.indexOf('owl#Thing') >= 0 || parentUri.indexOf('rdfs:Resource') >= 0) {
        if (!visited[n.uri]) {
          visited[n.uri] = true;
          root.children.push(nodeMap[n.uri]);
        }
      } else {
        if (!visited[n.uri]) {
          visited[n.uri] = true;
          root.children.push(nodeMap[n.uri]);
        }
      }
    });
    
    root.children.sort(function(a, b) {
      return (a.label || a.uri).localeCompare(b.label || b.uri);
    });
    
    return root;
  }

  function _computeTreePositions(node, parentX, y, nodeWidth, nodeHeight, verticalGap, level) {
    level = level || 0;
    if (level > 20) {
      node.x = parentX;
      node.y = y;
      return { width: nodeWidth, height: nodeHeight };
    }
    
    var children = node.children || [];
    var totalWidth = children.length * nodeWidth;
    
    if (children.length === 0) {
      node.x = parentX;
      node.y = y;
      return { width: nodeWidth, height: nodeHeight };
    }
    
    var startX = parentX - totalWidth / 2 + nodeWidth / 2;
    
    var maxChildHeight = 0;
    var childY = y + nodeHeight + verticalGap;
    
    children.forEach(function(child, i) {
      var childX = startX + i * nodeWidth;
      var result = _computeTreePositions(child, childX, childY, nodeWidth, nodeHeight, verticalGap, level + 1);
      maxChildHeight = Math.max(maxChildHeight, result.height);
    });
    
    node.x = parentX;
    node.y = y;
    
    return {
      width: totalWidth,
      height: nodeHeight + verticalGap + maxChildHeight
    };
  }

  function _applyTreePositions(node, placedUris, level) {
    level = level || 0;
    if (level > 20) return;
    
    if (node.node && !node.isRoot) {
      if (node.node.fx === null && node.node.fy === null) {
        node.node.x = node.x;
        node.node.y = node.y;
      }
      placedUris[node.uri] = true;
    }
    (node.children || []).forEach(function(child) {
      _applyTreePositions(child, placedUris, level + 1);
    });
  }

  function _layoutSimple(nodes, cx, cy) {
    var maxRadius = Math.min(_width, _height) * 0.42;
    nodes.forEach(function(n, i) {
      if (n.fx !== null || n.fy !== null) {
        n.x = n.fx;
        n.y = n.fy;
        return;
      }
      if (i === 0) { n.x = cx; n.y = cy; return; }
      var ring = Math.floor(i / 20) + 1;
      var angle = ((i % 20) / 20) * 2 * Math.PI;
      var radius = (ring / Math.ceil(nodes.length / 20)) * maxRadius;
      n.x = cx + Math.cos(angle) * radius;
      n.y = cy + Math.sin(angle) * radius;
    });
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
      '.onto-go-canvas-wrap { position:relative; border-right:1px solid var(--border); overflow:hidden; }',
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
      '.onto-edit-btn { background:var(--accent); color:#fff; border:none; border-radius:4px; padding:3px 8px; font-size:10px; cursor:pointer; }',
      '.onto-edit-btn:hover { opacity:0.8; }',
      '.onto-delete-btn { background:#c44; color:#fff; border:none; border-radius:4px; padding:4px 10px; font-size:10px; cursor:pointer; }',
      '.onto-delete-btn:hover { background:#a33; }',
      '.onto-go-actions { display:flex; gap:6px; }',
      '.onto-hierarchy { padding:16px; font-size:13px; }',
      '.onto-hierarchy-list { list-style:none; margin:0; padding:0; }',
      '.onto-hierarchy-item { margin:2px 0; }',
      '.onto-hierarchy-node { display:flex; align-items:center; gap:6px; padding:4px 8px; border-radius:4px; cursor:pointer; }',
      '.onto-hierarchy-node:hover { background:var(--accent); color:#fff; }',
      '.onto-hierarchy-node:hover .onto-hierarchy-label { color:#fff; }',
      '.onto-hierarchy-expand { font-size:10px; color:var(--muted); cursor:pointer; }',
      '.onto-hierarchy-placeholder { font-size:10px; color:var(--muted); }',
      '.onto-hierarchy-label { font-family:monospace; }',
      '.onto-hierarchy-children { display:block; }',
      '.onto-go-layout-btn { position:absolute; bottom:12px; left:12px; z-index:100; background:var(--accent); color:#fff; border:none; border-radius:4px; padding:6px 12px; font-size:12px; cursor:pointer; box-shadow:0 2px 8px rgba(0,0,0,0.3); }',
      '.onto-go-layout-btn:hover { opacity:0.9; }',
    ].join('\n');
    document.head.appendChild(style);
  }

  // ── Public API ───────────────────────────────────────────────────────────
  window.OntologyGraphOverview = {
    render: render,
    refresh: refresh,
    resetVis: resetVis,
    zoomIn: zoomIn,
    zoomOut: zoomOut,
    _handleWheel: function(e) {
      e.preventDefault();
      e.stopPropagation();
      
      var canvas = document.getElementById('ontoGoCanvas');
      if (!canvas) return;
      
      var rect = canvas.getBoundingClientRect();
      var mouseX = e.clientX - rect.left;
      var mouseY = e.clientY - rect.top;
      
      var delta = e.deltaY || e.detail || e.wheelDelta;
      
      var container = canvas.children[0];
      if (!container) return;
      
      var currentTransform = container.style.transform;
      var scaleMatch = currentTransform.match(/scale\(([^)]+)\)/);
      var translateXMatch = currentTransform.match(/translate\(([^,]+)px/);
      var translateYMatch = currentTransform.match(/,\s*([^,]+)px/);
      
      var currentScale = scaleMatch ? parseFloat(scaleMatch[1]) : 1;
      var currentTx = translateXMatch ? parseFloat(translateXMatch[1]) : 0;
      var currentTy = translateYMatch ? parseFloat(translateYMatch[1]) : 0;
      
      var scaleFactor = delta < 0 ? 1.1 : 0.9;
      var newScale = Math.max(0.1, Math.min(5, currentScale * scaleFactor));
      var scaleDiff = newScale / currentScale;
      
      var newTx = mouseX - (mouseX - currentTx) * scaleDiff;
      var newTy = mouseY - (mouseY - currentTy) * scaleDiff;
      
      container.style.transform = 'translate(' + newTx + 'px, ' + newTy + 'px) scale(' + newScale + ')';
    },
    onQuickSearch: onQuickSearch,
    toggleAdvancedSearch: toggleAdvancedSearch,
    runSparql: runSparql,
    clickResultUri: clickResultUri,
    editNode: editNode,
    saveNode: saveNode,
    deleteNode: deleteNode,
    editEdge: editEdge,
    saveEdge: saveEdge,
    deleteEdgeTriple: deleteEdgeTriple,
    cancelEdit: cancelEdit,
    showCreateForm: showCreateForm,
    onCreateTypeChange: onCreateTypeChange,
    createEntity: createEntity,
    showAddPropertyValueForm: showAddPropertyValueForm,
    addPropertyValue: addPropertyValue,
    removePropertyValue: removePropertyValue,
    _loadIndividualProperties: _loadIndividualProperties,
    toggleHierarchyView: toggleHierarchyView,
    _selectHierarchyNode: _selectHierarchyNode,
    _toggleHierarchyExpand: _toggleHierarchyExpand,
    showExportForm: showExportForm,
    exportOntology: exportOntology,
    showImportForm: showImportForm,
    importOntology: importOntology,
    runReasoning: runReasoning,
    toggleLayoutMode: toggleLayoutMode,
    get layoutMode() { return _layoutMode; },
    set layoutMode(value) { _layoutMode = value; },
    // Test/debug exposure
    getState: function () {
      return {
        nodes: (_graphData.nodes || []).length,
        links: (_graphData.links || []).length,
        limit: _limit,
        highlightCount: Object.keys(_highlightUris).length,
      };
    },
    testTreeLayout: function() {
      _graphData = {
        nodes: [
          { uri: 'http://example.com/Person', label: 'Person', type: 'class' },
          { uri: 'http://example.com/Employee', label: 'Employee', type: 'class', parent: 'http://example.com/Person' },
          { uri: 'http://example.com/Manager', label: 'Manager', type: 'class', parent: 'http://example.com/Employee' },
          { uri: 'http://example.com/Student', label: 'Student', type: 'class', parent: 'http://example.com/Person' },
          { uri: 'http://example.com/Course', label: 'Course', type: 'class' },
          { uri: 'http://example.com/MathCourse', label: 'MathCourse', type: 'class', parent: 'http://example.com/Course' },
          { uri: 'http://example.com/hasName', label: 'hasName', type: 'property' },
          { uri: 'http://example.com/worksAt', label: 'worksAt', type: 'property' },
          { uri: 'http://example.com/John', label: 'John', type: 'individual' },
          { uri: 'http://example.com/CS101', label: 'CS101', type: 'individual' },
        ],
        links: [
          { source: 'http://example.com/Employee', target: 'http://example.com/Person', predicate: 'http://www.w3.org/2000/01/rdf-schema#subClassOf' },
          { source: 'http://example.com/Manager', target: 'http://example.com/Employee', predicate: 'http://www.w3.org/2000/01/rdf-schema#subClassOf' },
          { source: 'http://example.com/Student', target: 'http://example.com/Person', predicate: 'http://www.w3.org/2000/01/rdf-schema#subClassOf' },
          { source: 'http://example.com/MathCourse', target: 'http://example.com/Course', predicate: 'http://www.w3.org/2000/01/rdf-schema#subClassOf' },
          { source: 'http://example.com/hasName', target: 'http://example.com/Person', predicate: 'http://www.w3.org/2000/01/rdf-schema#domain' },
          { source: 'http://example.com/worksAt', target: 'http://example.com/Employee', predicate: 'http://www.w3.org/2000/01/rdf-schema#domain' },
          { source: 'http://example.com/John', target: 'http://example.com/Person', predicate: 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type' },
          { source: 'http://example.com/CS101', target: 'http://example.com/Course', predicate: 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type' },
        ]
      };
      _renderVisualization();
    },
  };
})();
