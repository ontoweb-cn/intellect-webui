/**
 * Ontology Editor v2 — Neighbor visualization (mid pane).
 * Spec: intellect-team/specs/ontology-editor-v2/prd.md (FR-2.2/2.3/2.4 可视化视图)
 *
 * Renders an SVG force-directed sub-graph centered on the currently selected
 * entity (class / property / individual). Supports:
 *   - Double-click to expand/collapse a node's neighbors (lazy load)
 *   - Single-click to select node (delegates to OntologyEditor.selectNode)
 *   - Right-click context menu (locate in tree, copy URI)
 *   - Node coloring by role (current/parent/child/equivalent/disjoint/literal/related)
 *   - Node count limit (default 50, max 200)
 *
 * Uses a tiny self-contained force layout (no ECharts dependency).
 *
 * Public API: window.OntologyNeighborVis.render(canvasEl, tab, item, data, opts)
 *             window.OntologyNeighborVis.reset()
 */
(function () {
  'use strict';

  // ── State per-render ─────────────────────────────────────────────────────
  var _svg = null;
  var _nodes = [];
  var _links = [];
  var _collapsed = {};        // {uri: true} nodes whose children are hidden
  var _limit = 50;
  var _tab = 'classes';
  var _item = null;
  var _data = null;
  var _opts = {};
  var _sim = null;            // simulation handle
  var _width = 0;
  var _height = 0;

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
    // v3: 截断到最后一个分隔符（# 或 /）前
    var idx = Math.max(uri.lastIndexOf('#'), uri.lastIndexOf('/'));
    if (idx > 0) return uri.substring(idx + 1);
    return uri;
  }

  // v3: label 优先显示，否则显示截断 URI
  function _displayLabel(item) {
    if (!item) return '';
    var label = item.label || '';
    label = label.trim();
    if (label && label.toLowerCase() !== 'none') return label;
    return _shortUri(_itemUri(item));
  }

  // v3: 边的显示名称（优先 label，否则截断 predicate URI）
  function _edgeLabel(kind, predicate) {
    if (predicate && predicate.trim()) return _shortUri(predicate);
    return kind || '';
  }

  // ── Node colors by role ──────────────────────────────────────────────────
  var COLORS = {
    current: '#e44',       // red — currently selected entity
    parent: '#4af',        // blue — parent class/property
    child: '#3a9',         // green — child class/property
    equivalent: '#a3f',    // purple — equivalentClass/Property
    disjoint: '#999',      // gray — disjointWith
    inverse: '#fa3',       // orange — inverseOf
    domain: '#4af',        // blue — domain class (properties tab)
    range: '#4fa',         // teal — range class (properties tab)
    type: '#4af',          // blue — rdf:type class (individuals)
    literal: '#fc3',       // yellow — literal value
    related: '#fa3',       // orange — related instance
    other: '#888',         // default
  };

  // ── Build initial sub-graph ──────────────────────────────────────────────
  function _buildGraph() {
    _nodes = [];
    _links = [];
    _collapsed = {};
    if (!_item) return;

    var centerUri = _itemUri(_item);
    _addNode(centerUri, _itemLabel(_item), 'current');

    if (_tab === 'classes') {
      _addClassNeighbors(_item);
    } else if (_tab === 'properties') {
      _addPropertyNeighbors(_item);
    } else {
      _addIndividualNeighbors(_item);
    }
    _applyLimit();
  }

  function _itemUri(it) {
    if (_tab === 'classes') return it.class;
    if (_tab === 'properties') return it.prop;
    return it.ind;
  }
  function _itemLabel(it) {
    // v3: label 优先显示，否则截断 URI
    return _displayLabel(it);
  }

  function _addClassNeighbors(cls) {
    var uri = cls.class;
    // Parent
    if (cls.parent) {
      _addNode(cls.parent, _shortUri(cls.parent), 'parent', 'http://www.w3.org/2000/01/rdf-schema#subClassOf');
      _addLink(uri, cls.parent, 'parent', 'http://www.w3.org/2000/01/rdf-schema#subClassOf');
    }
    // Children
    var children = (_data.classes || []).filter(function (c) { return c.parent === uri; });
    children.forEach(function (c) {
      _addNode(c.class, _displayLabel(c), 'child', 'http://www.w3.org/2000/01/rdf-schema#subClassOf');
      _addLink(uri, c.class, 'child', 'http://www.w3.org/2000/01/rdf-schema#subClassOf');
    });
    // equivalentClass / disjointWith — not in v1 schema; skipped
  }

  function _addPropertyNeighbors(prop) {
    var uri = prop.prop;
    if (prop.domain) {
      _addNode(prop.domain, _shortUri(prop.domain), 'domain', 'http://www.w3.org/2000/01/rdf-schema#domain');
      _addLink(uri, prop.domain, 'domain', 'http://www.w3.org/2000/01/rdf-schema#domain');
    }
    if (prop.range) {
      var isLiteral = (prop.range || '').indexOf('http://www.w3.org/2001/XMLSchema#') === 0;
      _addNode(prop.range, _shortUri(prop.range), isLiteral ? 'literal' : 'range', 'http://www.w3.org/2000/01/rdf-schema#range');
      _addLink(uri, prop.range, 'range', 'http://www.w3.org/2000/01/rdf-schema#range');
    }
    if (prop.parent) {
      _addNode(prop.parent, _shortUri(prop.parent), 'parent', 'http://www.w3.org/2000/01/rdf-schema#subPropertyOf');
      _addLink(uri, prop.parent, 'parent', 'http://www.w3.org/2000/01/rdf-schema#subPropertyOf');
    }
  }

  function _addIndividualNeighbors(ind) {
    var uri = ind.ind;
    if (ind.type) {
      _addNode(ind.type, _shortUri(ind.type), 'type', 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type');
      _addLink(uri, ind.type, 'type', 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type');
    }
    // v3: 添加属性值节点（如 Bob → hasName → "Bob"）
    var props = (_data.individualProperties || []);
    props.forEach(function (p) {
      var predUri = p.predicate || '';
      var value = p.value || '';
      var isLiteral = p.is_literal;
      // 为属性值创建唯一节点ID：literal用值，URI用原值
      var valueNodeId = isLiteral ? (predUri + '#value#' + value) : value;
      var valueLabel = isLiteral ? ('"' + value + '"') : _shortUri(value);
      var role = isLiteral ? 'literal' : 'related';
      _addNode(valueNodeId, valueLabel, role, predUri);
      _addLink(uri, valueNodeId, role, predUri);
    });
    // Other individuals of same type (siblings) — sample 5
    if (ind.type) {
      var siblings = (_data.individuals || []).filter(function (x) {
        return x.type === ind.type && x.ind !== uri;
      }).slice(0, 5);
      siblings.forEach(function (s) {
        _addNode(s.ind, _displayLabel(s), 'related', 'sibling');
        _addLink(uri, s.ind, 'related', 'sibling');
      });
    }
  }

  // ── Expand node (double-click) ───────────────────────────────────────────
  function _expandNode(targetUri) {
    if (_collapsed[targetUri]) {
      // Was collapsed — re-expand
      _collapsed[targetUri] = false;
      _rebuild();
      return;
    }
    // Lazy-load neighbors of targetUri
    var addedAny = false;
    if (_tab === 'classes') {
      var cls = (_data.classes || []).find(function (c) { return c.class === targetUri; });
      if (cls) {
        var children = (_data.classes || []).filter(function (c) { return c.parent === targetUri; });
        children.forEach(function (c) {
          if (!_hasNode(c.class)) {
            _addNode(c.class, _displayLabel(c), 'child', 'http://www.w3.org/2000/01/rdf-schema#subClassOf');
            _addLink(targetUri, c.class, 'child', 'http://www.w3.org/2000/01/rdf-schema#subClassOf');
            addedAny = true;
          }
        });
        if (cls.parent && !_hasNode(cls.parent)) {
          _addNode(cls.parent, _shortUri(cls.parent), 'parent', 'http://www.w3.org/2000/01/rdf-schema#subClassOf');
          _addLink(targetUri, cls.parent, 'parent', 'http://www.w3.org/2000/01/rdf-schema#subClassOf');
          addedAny = true;
        }
      }
    } else if (_tab === 'properties') {
      var prop = (_data.properties || []).find(function (p) { return p.prop === targetUri; });
      if (prop) {
        if (prop.domain && !_hasNode(prop.domain)) {
          _addNode(prop.domain, _shortUri(prop.domain), 'domain', 'http://www.w3.org/2000/01/rdf-schema#domain');
          _addLink(targetUri, prop.domain, 'domain', 'http://www.w3.org/2000/01/rdf-schema#domain');
          addedAny = true;
        }
        if (prop.range && !_hasNode(prop.range)) {
          _addNode(prop.range, _shortUri(prop.range), 'range', 'http://www.w3.org/2000/01/rdf-schema#range');
          _addLink(targetUri, prop.range, 'range', 'http://www.w3.org/2000/01/rdf-schema#range');
          addedAny = true;
        }
      }
    } else {
      // individuals: expand type's other instances
      var ind = (_data.individuals || []).find(function (x) { return x.ind === targetUri; });
      if (ind && ind.type) {
        var siblings = (_data.individuals || []).filter(function (x) {
          return x.type === ind.type && x.ind !== targetUri;
        }).slice(0, 5);
        siblings.forEach(function (s) {
          if (!_hasNode(s.ind)) {
            _addNode(s.ind, _displayLabel(s), 'related', 'sibling');
            _addLink(targetUri, s.ind, 'related', 'sibling');
            addedAny = true;
          }
        });
      }
    }
    if (addedAny) {
      _applyLimit();
      _rebuild();
    } else {
      // No new neighbors — collapse instead
      _collapsed[targetUri] = true;
      _rebuild();
    }
  }

  function _rebuild() {
    // Rebuild _nodes/_links from scratch using current item + collapsed state
    _nodes = [];
    _links = [];
    if (!_item) return;
    var centerUri = _itemUri(_item);
    _addNode(centerUri, _itemLabel(_item), 'current');
    if (_tab === 'classes') _addClassNeighbors(_item);
    else if (_tab === 'properties') _addPropertyNeighbors(_item);
    else _addIndividualNeighbors(_item);
    // Hide collapsed nodes' children
    Object.keys(_collapsed).forEach(function (cu) {
      if (!_collapsed[cu]) return;
      // Remove all links from cu, and nodes that are only linked to cu
      var removed = _links.filter(function (l) { return l.source === cu || l.target === cu; });
      _links = _links.filter(function (l) { return l.source !== cu && l.target !== cu; });
      var stillReferenced = {};
      _links.forEach(function (l) { stillReferenced[l.source] = true; stillReferenced[l.target] = true; });
      stillReferenced[centerUri] = true;
      _nodes = _nodes.filter(function (n) { return stillReferenced[n.id] || n.id === centerUri; });
    });
    _applyLimit();
    _relayout();
  }

  // ── Node/Link primitives ─────────────────────────────────────────────────
  function _addNode(id, label, role, predicate) {
    if (_hasNode(id)) return;
    _nodes.push({
      id: id,
      label: label || _shortUri(id),  // v3: 已是 label 优先
      fullUri: id,                     // v3: 完整 URI，用于悬停
      role: role || 'other',
      predicate: predicate || '',
      x: _width / 2 + (Math.random() - 0.5) * 80,
      y: _height / 2 + (Math.random() - 0.5) * 80,
      vx: 0, vy: 0,
      fx: null, fy: null,              // v3: 固定坐标（拖动后设置）
    });
  }
  function _hasNode(id) {
    return _nodes.some(function (n) { return n.id === id; });
  }
  function _addLink(s, t, kind, predicate) {
    if (s === t) return;
    if (_links.some(function (l) { return (l.source === s && l.target === t) || (l.source === t && l.target === s); })) return;
    _links.push({
      source: s, target: t,
      kind: kind || 'other',
      predicate: predicate || '',     // v3: 边的 predicate URI
      label: predicate ? _shortUri(predicate) : (kind || ''),  // v3: 边的显示名称
    });
  }
  function _applyLimit() {
    if (_nodes.length <= _limit) return;
    // Keep center + first (limit-1) neighbors
    var center = _nodes[0];
    var keep = [center].concat(_nodes.slice(1, _limit));
    var keepIds = {};
    keep.forEach(function (n) { keepIds[n.id] = true; });
    _nodes = keep;
    _links = _links.filter(function (l) { return keepIds[l.source] && keepIds[l.target]; });
  }

  // ── Force simulation (tiny custom) ───────────────────────────────────────
  function _relayout() {
    if (!_svg) return;
    if (_nodes.length === 0) return;
    var W = _width, H = _height;
    var cx = W / 2, cy = H / 2;
    // Simple radial layout (deterministic, no animation needed)
    _nodes.forEach(function (n, i) {
      // v3: 尊重拖动后的固定坐标 fx/fy
      if (n.fx != null && n.fy != null) {
        n.x = n.fx; n.y = n.fy;
        return;
      }
      if (n.role === 'current') {
        n.x = cx; n.y = cy;
      } else {
        var angle = (i / Math.max(1, _nodes.length - 1)) * 2 * Math.PI;
        var radius = Math.min(W, H) * 0.35;
        n.x = cx + Math.cos(angle) * radius;
        n.y = cy + Math.sin(angle) * radius;
      }
    });
    _draw();
  }

  // ── Draw SVG ─────────────────────────────────────────────────────────────
  function _draw() {
    if (!_svg) return;
    // Clear
    while (_svg.firstChild) _svg.removeChild(_svg.firstChild);

    var svgNS = 'http://www.w3.org/2000/svg';

    // Links (with edge labels)
    _links.forEach(function (l) {
      var s = _nodes.find(function (n) { return n.id === l.source; });
      var t = _nodes.find(function (n) { return n.id === l.target; });
      if (!s || !t) return;
      var line = document.createElementNS(svgNS, 'line');
      line.setAttribute('x1', s.x); line.setAttribute('y1', s.y);
      line.setAttribute('x2', t.x); line.setAttribute('y2', t.y);
      line.setAttribute('stroke', '#666');
      line.setAttribute('stroke-width', '1');
      line.setAttribute('opacity', '0.6');
      // v3: 边的悬停 title（完整 predicate URI）
      var lineTitle = document.createElementNS(svgNS, 'title');
      lineTitle.textContent = l.predicate || l.kind || '';
      line.appendChild(lineTitle);
      _svg.appendChild(line);

      // v3: 边的 label（位于边中点）
      if (l.label) {
        var mx = (s.x + t.x) / 2;
        var my = (s.y + t.y) / 2;
        var labelText = document.createElementNS(svgNS, 'text');
        labelText.setAttribute('x', mx);
        labelText.setAttribute('y', my - 2);
        labelText.setAttribute('text-anchor', 'middle');
        labelText.setAttribute('fill', 'var(--muted, #999)');
        labelText.setAttribute('font-size', '9');
        labelText.setAttribute('font-family', 'monospace');
        // 截断长 label
        var lbl = l.label;
        if (lbl.length > 16) lbl = lbl.substring(0, 14) + '…';
        labelText.textContent = lbl;
        // 背景 rect（提升可读性）
        var bg = document.createElementNS(svgNS, 'rect');
        var bgW = lbl.length * 5.5 + 4;
        bg.setAttribute('x', mx - bgW / 2);
        bg.setAttribute('y', my - 10);
        bg.setAttribute('width', bgW);
        bg.setAttribute('height', 12);
        bg.setAttribute('fill', 'var(--bg, #1a1a1a)');
        bg.setAttribute('opacity', '0.7');
        bg.setAttribute('rx', '2');
        _svg.appendChild(bg);
        _svg.appendChild(labelText);
      }
    });

    // Nodes
    _nodes.forEach(function (n) {
      var g = document.createElementNS(svgNS, 'g');
      g.setAttribute('transform', 'translate(' + n.x + ',' + n.y + ')');
      g.setAttribute('cursor', 'pointer');
      g.setAttribute('data-uri', n.id);

      var circle = document.createElementNS(svgNS, 'circle');
      circle.setAttribute('r', n.role === 'current' ? '10' : '7');
      circle.setAttribute('fill', COLORS[n.role] || COLORS.other);
      circle.setAttribute('stroke', '#fff');
      circle.setAttribute('stroke-width', '1.5');
      g.appendChild(circle);

      var text = document.createElementNS(svgNS, 'text');
      text.setAttribute('x', '12');
      text.setAttribute('y', '4');
      text.setAttribute('fill', 'var(--text, #eee)');
      text.setAttribute('font-size', '10');
      text.setAttribute('font-family', 'monospace');
      // v3: label 优先显示（已是 _displayLabel 处理后的值），超长截断
      var displayText = n.label || _shortUri(n.id);
      if (displayText.length > 20) displayText = displayText.substring(0, 18) + '…';
      text.textContent = displayText;
      g.appendChild(text);

      // v3: Title 悬停显示完整 URI（而非截断值）
      var title = document.createElementNS(svgNS, 'title');
      title.textContent = n.fullUri || n.id;
      g.appendChild(title);

      // v3: 节点拖动支持
      _attachDragHandlers(g, n);

      // Events
      g.addEventListener('click', function (e) {
        e.stopPropagation();
        // 区分拖动与点击：拖动后会由 dragend 处理，这里仅处理纯点击
        if (n._wasDragged) { n._wasDragged = false; return; }
        if (window.OntologyEditor) window.OntologyEditor.selectNode(n.id);
      });
      g.addEventListener('dblclick', function (e) {
        e.stopPropagation();
        _expandNode(n.id);
      });
      g.addEventListener('contextmenu', function (e) {
        e.preventDefault();
        _showNodeContextMenu(e, n.id);
      });

      _svg.appendChild(g);
    });
  }

  // v3: 节点拖动处理（基于 SVG 坐标系）
  function _attachDragHandlers(g, node) {
    var dragStart = null;
    var dragging = false;

    function _getSvgPoint(evt) {
      var pt = _svg.createSVGPoint();
      pt.x = evt.clientX; pt.y = evt.clientY;
      var ctm = _svg.getScreenCTM();
      if (!ctm) return { x: evt.clientX, y: evt.clientY };
      var transformed = pt.matrixTransform(ctm.inverse());
      return { x: transformed.x, y: transformed.y };
    }

    g.addEventListener('mousedown', function (e) {
      // 不拦截右键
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
      if (!dragging && (Math.abs(dx) > 3 || Math.abs(dy) > 3)) {
        dragging = true;
      }
      if (dragging) {
        node._wasDragged = true;
        // v3: 设置固定坐标 fx/fy，节点将保持在拖动位置
        node.fx = cur.x;
        node.fy = cur.y;
        node.x = cur.x;
        node.y = cur.y;
        // 重绘整个图（边 + 边 label + 节点位置都同步更新）
        _draw();
      }
    });

    document.addEventListener('mouseup', function (e) {
      if (dragStart) {
        dragStart = null;
        // 拖动结束后保持 fx/fy，节点保持在拖动位置
        setTimeout(function () { dragging = false; }, 0);
      }
    });
  }

  // v3: 清除所有节点的固定坐标（用于 reset）
  function _clearFixedPositions() {
    _nodes.forEach(function (n) { n.fx = null; n.fy = null; });
  }

  // ── Context menu ─────────────────────────────────────────────────────────
  function _closeContextMenu() {
    var ex = document.getElementById('_ontoVisCtxMenu');
    if (ex) ex.remove();
  }
  function _showNodeContextMenu(ev, uri) {
    _closeContextMenu();
    var menu = document.createElement('div');
    menu.className = 'onto-ctx-menu';
    menu.id = '_ontoVisCtxMenu';
    menu.style.left = ev.clientX + 'px';
    menu.style.top = ev.clientY + 'px';
    var items = [
      { label: _t('ontology_locate_in_tree', '在树中定位'), action: function () {
        if (window.OntologyEditor) window.OntologyEditor.selectNode(uri);
      } },
      { label: _t('ontology_copy_uri', '复制 URI'), action: function () {
        if (navigator.clipboard) navigator.clipboard.writeText(uri);
        else prompt('Copy:', uri);
      } },
    ];
    items.forEach(function (it) {
      var el = document.createElement('div');
      el.className = 'onto-ctx-menu-item';
      el.textContent = it.label;
      el.onclick = function () { it.action(); _closeContextMenu(); };
      menu.appendChild(el);
    });
    document.body.appendChild(menu);
    setTimeout(function () { document.addEventListener('click', _closeContextMenu, { once: true }); }, 0);
  }

  // ── Public API ───────────────────────────────────────────────────────────
  function render(canvasEl, tab, item, data, opts) {
    if (!canvasEl) return;
    _tab = tab;
    _item = item;
    _data = data || {};
    _opts = opts || {};
    _limit = (opts && opts.limit) || 50;
    _width = canvasEl.clientWidth || 400;
    _height = canvasEl.clientHeight || 300;

    // Build SVG
    canvasEl.innerHTML = '';
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('width', '100%');
    svg.setAttribute('height', '100%');
    svg.setAttribute('viewBox', '0 0 ' + _width + ' ' + _height);
    svg.style.background = 'transparent';
    canvasEl.appendChild(svg);
    _svg = svg;

    if (!item) {
      var t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      t.setAttribute('x', _width / 2);
      t.setAttribute('y', _height / 2);
      t.setAttribute('text-anchor', 'middle');
      t.setAttribute('fill', 'var(--muted, #999)');
      t.setAttribute('font-size', '12');
      t.textContent = _t('ontology_vis_empty', 'Select a node to visualize.');
      svg.appendChild(t);
      return;
    }

    _buildGraph();
    _relayout();
  }

  function reset() {
    _collapsed = {};
    _clearFixedPositions(); // v3: 清除拖动产生的固定坐标
    _buildGraph();
    _relayout();
  }

  window.OntologyNeighborVis = {
    render: render,
    reset: reset,
    // Test/debug exposure (read-only)
    getState: function () { return { collapsed: _collapsed, nodes: _nodes.map(function(n){return n.id;}), item: _itemUri(_item) }; },
    expandNode: _expandNode,
  };
})();
