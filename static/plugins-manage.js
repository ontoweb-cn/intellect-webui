/**
 * Plugins Manager panel logic — spec/webui-plugin-manager.md
 *
 * Renders the plugin list, handles enable/disable/install/uninstall/config
 * via /api/plugins/manage/* endpoints. Loaded lazily by panels.js
 * switchPanel('plugins').
 */
(function () {
  'use strict';

  // ── State ──────────────────────────────────────────────────────────────
  let _pluginsCache = [];          // last fetched list
  let _currentFilter = 'all';      // active category filter
  let _currentSearch = '';         // active search query
  let _loading = false;            // prevent concurrent loads
  let _lastDetailKey = null;       // last opened detail key
  let _currentPluginKey = null;    // currently selected plugin in main view
  let _currentView = 'list';       // 'list' or 'tree'
  let _currentTreePath = null;     // selected tree path filter (null = all)
  let _currentTab = 'detail';      // 'detail', 'config', 'logs'
  let _expandedTreeNodes = new Set(); // expanded tree node paths

  // ── Helpers ────────────────────────────────────────────────────────────
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));

  function _tt(key, fallback) {
    try { return (typeof t === 'function') ? (t(key) || fallback || key) : (fallback || key); }
    catch (_) { return fallback || key; }
  }

  async function _api(path, opts = {}) {
    if (typeof api !== 'function') throw new Error('api() helper not available');
    return api(path, opts);
  }

  function _toast(msg, type) {
    if (typeof showToast === 'function') showToast(msg, type);
    else console.log('[plugins]', msg);
  }

  // Map backend ``status`` enum to a short user-readable label.
  // Returns '' when no status badge should be shown (e.g. enabled & loaded).
  // The label is intentionally short so it fits in the card meta row; the
  // full explanation is in the title tooltip.
  function _statusLabel(status, enabled) {
    if (!status) return '';
    switch (status) {
      case 'loaded':
        // Enabled & loaded — no extra badge needed (enabledBadge covers it).
        return '';
      case 'skipped_disabled':
      case 'skipped_not_enabled':
        // Covered by the enabledBadge ("disabled") — no extra badge needed.
        return '';
      case 'skipped_exclusive':
        return _tt('plugins_status_skipped_exclusive', 'activate via config');
      case 'exclusive_active':
        // Active provider — covered by the provider badge below.
        return '';
      case 'skipped_subsystem':
        return _tt('plugins_status_skipped_subsystem', 'subsystem-managed');
      case 'skipped_no_register':
        return _tt('plugins_status_skipped_no_register', 'no register()');
      case 'failed':
        // Failed is surfaced via the error badge; no duplicate status badge.
        return '';
      default:
        return status;
    }
  }

  // ── Public API (exposed on window for onclick handlers) ────────────────

  /**
   * Load the plugin list from /api/plugins/manage/list and render cards.
   * Called by switchPanel('plugins') and by reloadPluginsList().
   */
  async function loadPluginsManage() {
    if (_loading) return;
    _loading = true;
    const list = $('pluginsManageList');
    const empty = $('pluginsManageEmpty');
    try {
      if (list) list.innerHTML = `<div class="plugins-list-placeholder">${esc(_tt('loading', 'Loading...'))}</div>`;
      const data = await _api('/api/plugins/manage/list');
      _pluginsCache = (data && data.plugins) || [];
      _renderPluginList();
      if (_currentView === 'tree') _renderPluginTree();
      // If a plugin is currently selected, refresh its main view too
      if (_currentPluginKey) {
        try {
          const detail = await _api(`/api/plugins/manage/${encodeURIComponent(_currentPluginKey)}`);
          _renderPluginMainView(detail);
        } catch (_) { /* ignore detail refresh errors */ }
      }
    } catch (e) {
      if (list) list.innerHTML = `<div class="plugins-list-error">${esc(_tt('error_prefix', 'Error: ') + (e.message || e))}</div>`;
      if (empty) empty.style.display = 'none';
    } finally {
      _loading = false;
    }
  }

  function reloadPluginsList() {
    return loadPluginsManage();
  }

  /**
   * Return the subset of _pluginsCache matching the current filter +
   * search + tree path. Shared by _renderPluginList (renders cards) and
   * bulkTogglePlugins (collects keys for the bulk endpoint) so the bulk
   * action always applies to exactly what the user sees.
   */
  function _getFilteredPlugins() {
    return _pluginsCache.filter((p) => {
      // Tree path filter
      if (_currentTreePath) {
        const pluginPath = _getPluginTreePath(p);
        if (!pluginPath || !pluginPath.startsWith(_currentTreePath)) return false;
      }
      // Category filter
      if (_currentFilter !== 'all') {
        if (_currentFilter === 'enabled' && !p.enabled) return false;
        if (_currentFilter === 'disabled' && p.enabled) return false;
        if (_currentFilter === 'bundled' && p.source !== 'bundled') return false;
        if (_currentFilter === 'user' && p.source !== 'user') return false;
        // Kind-based filters — values must match PluginManifest.kind in
        // intellect_cli/plugins.py. Note: memory providers have kind='exclusive'
        // (not 'memory'); model providers have kind='model-provider'.
        if (_currentFilter === 'standalone' && p.kind !== 'standalone') return false;
        if (_currentFilter === 'memory' && p.kind !== 'exclusive') return false;
        if (_currentFilter === 'rag' && p.kind !== 'rag') return false;
        if (_currentFilter === 'platform' && p.kind !== 'platform') return false;
        if (_currentFilter === 'backend' && p.kind !== 'backend') return false;
        if (_currentFilter === 'model-provider' && p.kind !== 'model-provider') return false;
      }
      // Search filter
      if (_currentSearch) {
        const q = _currentSearch.toLowerCase();
        const hay = `${p.name || ''} ${p.key || ''} ${p.description || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  /**
   * Render the cached plugin list, applying current filter + search.
   */
  function _renderPluginList() {
    const list = $('pluginsManageList');
    const empty = $('pluginsManageEmpty');
    if (!list) return;

    const filtered = _getFilteredPlugins();

    if (!filtered.length) {
      list.innerHTML = '';
      if (empty) empty.style.display = 'block';
      return;
    }
    if (empty) empty.style.display = 'none';
    list.innerHTML = filtered.map(_renderPluginCard).join('');
  }

  // Extract relative directory path from the plugin's source_path or key.
  // Returns the category portion (e.g. "memory", "platforms", "image_gen")
  // so plugins group under their on-disk directory in the tree view.
  // Returns "" for top-level plugins (e.g. disk-cleanup).
  function _getPluginTreePath(p) {
    // Prefer source_path — it contains the full on-disk directory path
    // and correctly categorizes platforms/ (scanned separately, no prefix
    // in key). Normalize backslashes for Windows paths.
    const sp = (p.source_path || '').replace(/\\/g, '/');
    if (sp) {
      const idx = sp.indexOf('/plugins/');
      if (idx >= 0) {
        const rel = sp.slice(idx + '/plugins/'.length);
        const parts = rel.split('/').filter(Boolean);
        if (parts.length > 1) {
          parts.pop(); // remove plugin name (last segment)
          return parts.join('/');
        }
      }
    }
    // Fallback: derive from key (path-derived, forward slashes).
    // Key format: "category/plugin_name" or "plugin_name".
    const key = p.key || p.name || '';
    if (key) {
      const parts = key.split('/').filter(Boolean);
      if (parts.length > 1) {
        parts.pop(); // remove plugin name
        return parts.join('/');
      }
    }
    return '';
  }

  function _renderPluginCard(p) {
    const key = esc(p.key || p.name);
    const enabled = !!p.enabled;
    const isExclusive = p.kind === 'exclusive';
    const providerActive = isExclusive && p.provider_active === true;
    const kind = esc(p.kind || 'standalone');
    const source = esc(p.source || 'unknown');
    const version = p.version ? `<span class="plugin-manage-card-version">v${esc(p.version)}</span>` : '';
    const isSelected = _currentPluginKey === (p.key || p.name);
    const toggleable = p.toggleable !== false;
    const managementReason = p.management_reason || '';
    // Error badge: only for genuine errors (failed status). Configuration
    // states (disabled, not-enabled, subsystem-loaded, exclusive) are NOT
    // errors and are surfaced via the status/provider badge below.
    const errorBadge = p.status === 'failed' && p.error
      ? `<span class="plugin-badge plugin-badge-error" title="${esc(p.error)}">${esc(_tt('plugins_status_error', 'error'))}</span>`
      : '';
    // Status badge: surfaces why a plugin is not active. Maps the backend
    // status enum to a short, user-readable label. Hidden when enabled and
    // loaded with no special status.
    const statusLabel = _statusLabel(p.status, enabled);
    const statusBadge = statusLabel
      ? `<span class="plugin-badge plugin-badge-status" title="${esc(statusLabel)}">${esc(statusLabel)}</span>`
      : '';
    const enabledBadge = providerActive
      ? `<span class="plugin-badge plugin-badge-enabled">${esc(_tt('plugins_status_exclusive_active', 'active provider'))}</span>`
      : enabled
        ? `<span class="plugin-badge plugin-badge-enabled">${esc(_tt('plugins_status_enabled', 'enabled'))}</span>`
        : `<span class="plugin-badge plugin-badge-disabled">${esc(_tt('plugins_status_disabled', 'disabled'))}</span>`;
    const sourceBadge = `<span class="plugin-badge plugin-badge-source">${esc(source)}</span>`;
    const kindBadge = `<span class="plugin-badge plugin-badge-kind">${esc(kind)}</span>`;
    // Stats: always derived from plugin.yaml declarations, independent of
    // runtime load status. Numbers reflect what the plugin declares it
    // provides, not what was actually registered.
    const tools = p.tools || 0;
    const hooks = p.hooks || 0;
    const commands = p.commands || 0;
    const stats = [
      `<span title="${esc(_tt('plugins_stat_tools', 'Tools'))}">🔧 ${tools}</span>`,
      `<span title="${esc(_tt('plugins_stat_hooks', 'Hooks'))}">🪝 ${hooks}</span>`,
      `<span title="${esc(_tt('plugins_stat_cli', 'CLI Commands'))}">⌨️ ${commands}</span>`,
    ].join(' ');
    const statsHtml = `<div class="plugin-manage-card-stats" title="${esc(_tt('plugins_stats_tooltip', 'Declared in plugin.yaml'))}">${stats}</div>`;
    return `
      <div class="plugin-manage-card${isSelected ? ' plugin-manage-card-selected' : ''}" data-plugin-key="${key}"
           data-plugin-kind="${kind}" data-plugin-source="${source}"
           data-plugin-enabled="${(enabled || providerActive) ? 'true' : 'false'}"
           onclick="selectPlugin('${key}')" style="cursor:pointer">
        <div class="plugin-manage-card-header">
          <div class="plugin-manage-card-info">
            <div class="plugin-manage-card-name">${esc(p.name || key)} ${version}</div>
            <div class="plugin-manage-card-meta">${kindBadge}${sourceBadge}${enabledBadge}${statusBadge}${errorBadge}</div>
          </div>
          <div class="plugin-manage-card-actions" onclick="event.stopPropagation()">
            <label class="plugin-toggle" title="${esc(toggleable ? _tt('plugins_toggle', 'Toggle plugin') : managementReason)}"
                   style="${toggleable ? '' : 'opacity:.45;cursor:not-allowed'}">
              <input type="checkbox" ${enabled ? 'checked' : ''} ${toggleable ? '' : 'disabled'}
                     onchange="togglePlugin('${key}')" aria-label="Toggle plugin">
              <span class="plugin-toggle-slider"></span>
            </label>
          </div>
        </div>
        <div class="plugin-manage-card-body">
          <div class="plugin-manage-card-desc">${esc(p.description || '')}</div>
          ${statsHtml}
        </div>
      </div>`;
  }

  // ── Filter / search handlers ───────────────────────────────────────────

  window.filterPluginsByCategory = function (cat) {
    _currentFilter = cat || 'all';
    document.querySelectorAll('#pluginsFilters .filter-chip').forEach((chip) => {
      chip.classList.toggle('active', chip.dataset.filter === _currentFilter);
    });
    _renderPluginList();
  };

  window.filterPluginsList = function () {
    const input = $('pluginsSearchInput');
    _currentSearch = (input && input.value || '').trim();
    if (_currentView === 'tree') {
      _renderPluginTree();
    } else {
      _renderPluginList();
    }
  };

  // ── View switching (list / tree) ───────────────────────────────────────

  window.switchPluginsView = function (view) {
    _currentView = view || 'list';
    document.querySelectorAll('#pluginsViewTabs .plugins-view-tab').forEach((tab) => {
      tab.classList.toggle('active', tab.dataset.view === _currentView);
    });
    const treeEl = $('pluginsTree');
    const listEl = $('pluginsManageList');
    const filtersEl = $('pluginsFilters');
    if (_currentView === 'tree') {
      if (treeEl) treeEl.style.display = 'flex';
      if (listEl) listEl.style.display = 'none';
      if (filtersEl) filtersEl.style.display = 'none';
      _renderPluginTree();
    } else {
      if (treeEl) treeEl.style.display = 'none';
      if (listEl) listEl.style.display = 'flex';
      if (filtersEl) filtersEl.style.display = 'flex';
      _renderPluginList();
    }
  };

  // ── Tree view rendering ────────────────────────────────────────────────
  // Maps the on-disk plugins/ directory structure. Each plugin's relative
  // directory path is derived from source_path. Builds a nested tree and
  // renders expandable nodes + leaf plugins.

  function _buildPluginTree() {
    // root: { name: 'plugins', path: '', children: {}, plugins: [] }
    const root = { name: 'plugins', path: '', children: {}, plugins: [] };
    _pluginsCache.forEach((p) => {
      // Apply search filter: in tree view, matching plugins are kept along
      // with their ancestor directories so the tree path stays visible.
      if (_currentSearch) {
        const q = _currentSearch.toLowerCase();
        const hay = `${p.name || ''} ${p.key || ''} ${p.description || ''}`.toLowerCase();
        if (!hay.includes(q)) return;
      }
      const relPath = _getPluginTreePath(p);
      const parts = relPath ? relPath.split('/').filter(Boolean) : [];
      let node = root;
      parts.forEach((part, i) => {
        const childPath = parts.slice(0, i + 1).join('/');
        if (!node.children[part]) {
          node.children[part] = {
            name: part,
            path: childPath,
            children: {},
            plugins: [],
          };
        }
        node = node.children[part];
      });
      node.plugins.push(p);
    });
    return root;
  }

  function _countPluginsInSubtree(node) {
    let count = node.plugins.length;
    Object.values(node.children || {}).forEach((c) => {
      count += _countPluginsInSubtree(c);
    });
    return count;
  }

  function _renderPluginTree() {
    const treeEl = $('pluginsTree');
    if (!treeEl) return;
    const root = _buildPluginTree();
    const total = _countPluginsInSubtree(root);
    const rootActive = _currentTreePath === null || _currentTreePath === '';
    let html = `<div class="plugins-tree-node">
      <div class="plugins-tree-row${rootActive ? ' active' : ''}" onclick="selectTreePath('')">
        <span class="plugins-tree-toggle" style="visibility:hidden"></span>
        <svg class="plugins-tree-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
        <span class="plugins-tree-label">${esc(_tt('plugins_tree_all', 'All Plugins'))}</span>
        <span class="plugins-tree-count">${total}</span>
      </div>
      <div class="plugins-tree-children expanded">${_renderTreeRootChildren(root)}</div>
    </div>`;
    treeEl.innerHTML = html;
  }

  // Root-level rendering: includes both top-level leaf plugins (e.g.
  // knowledge-graph, disk-cleanup) and sub-directory nodes. Sub-folders
  // come first (alphabetical), then leaf plugins (alphabetical).
  function _renderTreeRootChildren(node) {
    const childrenHtml = _renderTreeChildren(node);
    const leafsHtml = (node.plugins || [])
      .slice()
      .sort((a, b) => (a.name || a.key || '').localeCompare(b.name || b.key || ''))
      .map((p) => _renderTreeLeaf(p))
      .join('');
    return childrenHtml + leafsHtml;
  }

  function _renderTreeChildren(node) {
    const children = Object.values(node.children || {}).sort((a, b) =>
      a.name.localeCompare(b.name)
    );
    return children.map((child) => _renderTreeNode(child)).join('');
  }

  function _renderTreeNode(node) {
    const count = _countPluginsInSubtree(node);
    const isExpanded = _expandedTreeNodes.has(node.path);
    const isActive = _currentTreePath === node.path;
    const hasChildren = (Object.keys(node.children || {}).length > 0) || node.plugins.length > 0;
    const toggleSvg = hasChildren
      ? `<svg class="plugins-tree-toggle${isExpanded ? ' expanded' : ''}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>`
      : `<span class="plugins-tree-toggle" style="visibility:hidden"></span>`;
    const folderSvg = `<svg class="plugins-tree-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`;
    // Sub-folders first (alphabetical), then leaf plugins (alphabetical).
    const childrenHtml = _renderTreeChildren(node);
    const leafsHtml = node.plugins
      .slice()
      .sort((a, b) => (a.name || a.key || '').localeCompare(b.name || b.key || ''))
      .map((p) => _renderTreeLeaf(p))
      .join('');
    return `<div class="plugins-tree-node">
      <div class="plugins-tree-row${isActive ? ' active' : ''}" onclick="onTreeNodeClick(event, '${_jsAttr(node.path)}')">
        ${toggleSvg}
        ${folderSvg}
        <span class="plugins-tree-label">${esc(node.name)}</span>
        <span class="plugins-tree-count">${count}</span>
      </div>
      <div class="plugins-tree-children${isExpanded ? ' expanded' : ''}">${childrenHtml}${leafsHtml}</div>
    </div>`;
  }

  function _renderTreeLeaf(p) {
    const key = p.key || p.name;
    const isActive = _currentPluginKey === key;
    const enabled = !!p.enabled;
    const providerActive = p.provider_active === true;
    const badges = [];
    if (enabled || providerActive) badges.push(`<span class="plugins-tree-leaf-badge">on</span>`);
    if (p.error && p.status === 'failed') badges.push(`<span class="plugins-tree-leaf-badge">!</span>`);
    return `<div class="plugins-tree-leaf${isActive ? ' active' : ''}" onclick="selectPlugin('${_jsAttr(key)}'); event.stopPropagation();">
      <svg class="plugins-tree-leaf-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
      <span class="plugins-tree-leaf-label">${esc(p.name || key)}</span>
      <span class="plugins-tree-leaf-badges">${badges.join('')}</span>
    </div>`;
  }

  window.toggleTreeNode = function (path) {
    if (_expandedTreeNodes.has(path)) {
      _expandedTreeNodes.delete(path);
    } else {
      _expandedTreeNodes.add(path);
    }
    _renderPluginTree();
  };

  // Click on a folder row: toggle expand AND select the path (filter list).
  // This is more intuitive than separate toggle/select targets.
  window.onTreeNodeClick = function (event, path) {
    // Toggle expand state
    if (_expandedTreeNodes.has(path)) {
      _expandedTreeNodes.delete(path);
    } else {
      _expandedTreeNodes.add(path);
    }
    // Select the path (filter list view when switching back)
    _currentTreePath = path || null;
    _renderPluginTree();
    _renderPluginList();
  };

  window.selectTreePath = function (path) {
    _currentTreePath = path || null;
    // Auto-expand the path so children are visible
    if (path) _expandedTreeNodes.add(path);
    _renderPluginTree();
    _renderPluginList();
  };

  // ── Select plugin → render main view ───────────────────────────────────

  window.selectPlugin = async function (key) {
    _currentPluginKey = key;
    _currentTab = 'detail';
    // Update list selection highlight
    _renderPluginList();
    if (_currentView === 'tree') _renderPluginTree();
    // Show main view
    const titleEl = $('pluginDetailTitle');
    const actionsEl = $('pluginDetailActions');
    const bodyEl = $('pluginDetailBody');
    const emptyEl = $('pluginDetailEmpty');
    if (bodyEl) bodyEl.style.display = 'none';
    if (emptyEl) emptyEl.style.display = 'flex';
    if (titleEl) titleEl.textContent = key;
    if (actionsEl) actionsEl.innerHTML = '';
    // Fetch detail and render
    try {
      const data = await _api(`/api/plugins/manage/${encodeURIComponent(key)}`);
      _renderPluginMainView(data);
    } catch (e) {
      _toast(_tt('error_prefix', 'Error: ') + (e.message || e), 'error');
    }
  };

  function _renderPluginMainView(data) {
    const key = data.key || data.name;
    const titleEl = $('pluginDetailTitle');
    const actionsEl = $('pluginDetailActions');
    const bodyEl = $('pluginDetailBody');
    const emptyEl = $('pluginDetailEmpty');
    if (emptyEl) emptyEl.style.display = 'none';
    if (bodyEl) bodyEl.style.display = 'block';
    // Title
    if (titleEl) {
      titleEl.innerHTML = `<span>${esc(data.name || key)}</span>${data.version ? `<span class="plugin-main-version">v${esc(data.version)}</span>` : ''}`;
    }
    if (actionsEl) {
      const enabled = !!data.enabled;
      const isExclusive = data.kind === 'exclusive';
      const isBundled = data.source === 'bundled';
      const toggleBtn = isExclusive
        ? `<button class="plugin-main-action-btn primary" onclick="openMemoryProviderSettings()">
             <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
             ${esc(_tt('plugins_configure_provider', 'Configure Provider'))}
           </button>`
        : `<button class="plugin-main-action-btn ${enabled ? '' : 'primary'}" onclick="togglePlugin('${_jsAttr(key)}')">
             <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${enabled ? '<path d="M18.36 6.64a9 9 0 1 1-12.73 0"/><line x1="12" y1="2" x2="12" y2="12"/>' : '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>'}</svg>
             ${enabled ? esc(_tt('plugins_disable', 'Disable')) : esc(_tt('plugins_enable', 'Enable'))}
           </button>`;
      actionsEl.innerHTML = `
        ${toggleBtn}
        <button class="plugin-main-action-btn" onclick="reloadPlugin('${_jsAttr(key)}')">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
          ${esc(_tt('plugins_reload', 'Reload'))}
        </button>${isBundled ? '' : `
        <button class="plugin-main-action-btn danger" onclick="uninstallPlugin('${_jsAttr(key)}')">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
          ${esc(_tt('plugins_uninstall', 'Uninstall'))}
        </button>`}`;
    }
    // Body: tabs + content
    if (bodyEl) {
      bodyEl.innerHTML = `
        <div class="plugin-main-detail">
          <div class="plugin-main-tabs">
            <button class="plugin-main-tab active" data-tab="detail" onclick="switchPluginTab('detail')">${esc(_tt('plugins_tab_detail', 'Detail'))}</button>
            <button class="plugin-main-tab" data-tab="config" onclick="switchPluginTab('config')">${esc(_tt('plugins_tab_config', 'Config'))}</button>
            <button class="plugin-main-tab" data-tab="logs" onclick="switchPluginTab('logs')">${esc(_tt('plugins_tab_logs', 'Logs'))}</button>
          </div>
          <div class="plugin-main-tab-content active" id="pluginTabDetail">${_renderMainDetailTab(data)}</div>
          <div class="plugin-main-tab-content" id="pluginTabConfig"><div class="muted">${esc(_tt('loading', 'Loading...'))}</div></div>
          <div class="plugin-main-tab-content" id="pluginTabLogs"><div class="muted">${esc(_tt('loading', 'Loading...'))}</div></div>
        </div>`;
    }
  }

  function _renderMainDetailTab(data) {
    const key = data.key || data.name;
    const stats = data.stats || {};
    const tools = data.declared_tools || [];
    const hooks = data.declared_hooks || [];
    const cli = data.declared_commands || [];
    const renderItems = (list, kind) => {
      if (!list || list.length === 0) return `<span class="muted">—</span>`;
      if (kind === 'tools') return list.map((t) => `<span class="plugin-detail-tool">${esc(t)}</span>`).join('');
      if (kind === 'hooks') return list.map((h) => `<span class="plugin-hook-badge">${esc(h)}</span>`).join('');
      return list.map((c) => `<code>${esc(c)}</code>`).join(' ');
    };
    const isExclusive = data.kind === 'exclusive';
    const errorBlock = data.error && data.status === 'failed'
      ? `<div class="plugin-main-error">${esc(data.error)}</div>` : '';
    const noteBlock = isExclusive && data.management_reason
      ? `<div class="plugin-main-note">${esc(data.management_reason)}</div>` : '';
    const statusText = isExclusive
      ? (data.provider_active
          ? _tt('plugins_status_exclusive_active', 'active provider')
          : _tt('plugins_status_skipped_exclusive', 'activate via config'))
      : data.enabled
        ? _tt('plugins_status_enabled', 'enabled')
        : _tt('plugins_status_disabled', 'disabled');
    const metaItems = [
      `<div class="plugin-main-meta-item"><div class="plugin-main-meta-label">${esc(_tt('plugins_detail_version', 'Version'))}</div><div class="plugin-main-meta-value">${esc(data.version || '—')}</div></div>`,
      `<div class="plugin-main-meta-item"><div class="plugin-main-meta-label">${esc(_tt('plugins_detail_kind', 'Kind'))}</div><div class="plugin-main-meta-value">${esc(data.kind || '—')}</div></div>`,
      `<div class="plugin-main-meta-item"><div class="plugin-main-meta-label">${esc(_tt('plugins_detail_source', 'Source'))}</div><div class="plugin-main-meta-value">${esc(data.source || '—')}</div></div>`,
      `<div class="plugin-main-meta-item"><div class="plugin-main-meta-label">${esc(_tt('plugins_detail_status', 'Status'))}</div><div class="plugin-main-meta-value">${esc(statusText)}</div></div>`,
    ];
    if (data.source_path) {
      metaItems.push(`<div class="plugin-main-meta-item"><div class="plugin-main-meta-label">${esc(_tt('plugins_detail_source_path', 'Source Path'))}</div><div class="plugin-main-meta-value"><code>${esc(data.source_path)}</code></div></div>`);
    }
    return `
      ${errorBlock}${noteBlock}
      <div class="plugin-main-meta-grid">${metaItems.join('')}</div>
      <div class="plugin-main-section">
        <div class="plugin-main-section-title">${esc(_tt('plugins_detail_description', 'Description'))}</div>
        <div class="plugin-detail-desc">${esc(data.description || '—')}</div>
      </div>
      <div class="plugin-main-section">
        <div class="plugin-main-section-title">${esc(_tt('plugins_detail_tools', 'Tools'))} <span class="plugin-main-section-count">${stats.tools || 0}</span></div>
        <div class="plugin-detail-tools">${renderItems(tools, 'tools')}</div>
      </div>
      <div class="plugin-main-section">
        <div class="plugin-main-section-title">${esc(_tt('plugins_detail_hooks', 'Hooks'))} <span class="plugin-main-section-count">${stats.hooks || 0}</span></div>
        <div class="plugin-detail-hooks">${renderItems(hooks, 'hooks')}</div>
      </div>
      <div class="plugin-main-section">
        <div class="plugin-main-section-title">${esc(_tt('plugins_detail_cli', 'CLI Commands'))} <span class="plugin-main-section-count">${stats.commands || 0}</span></div>
        <div class="plugin-detail-cli">${renderItems(cli, 'commands')}</div>
      </div>`;
  }

  window.switchPluginTab = function (tab) {
    _currentTab = tab;
    document.querySelectorAll('.plugin-main-tab').forEach((t) => {
      t.classList.toggle('active', t.dataset.tab === tab);
    });
    document.querySelectorAll('.plugin-main-tab-content').forEach((c) => {
      c.classList.remove('active');
    });
    const target = $(`pluginTab${tab.charAt(0).toUpperCase() + tab.slice(1)}`);
    if (target) target.classList.add('active');
    // Lazy-load content
    if (tab === 'config' && _currentPluginKey && !target.dataset.loaded) {
      _loadPluginConfigTab(_currentPluginKey);
    } else if (tab === 'logs' && _currentPluginKey && !target.dataset.loaded) {
      _loadPluginLogsTab(_currentPluginKey);
    }
  };

  async function _loadPluginConfigTab(key) {
    const el = $('pluginTabConfig');
    if (!el) return;
    try {
      const data = await _api(`/api/plugins/manage/${encodeURIComponent(key)}/config`);
      const schema = data.schema || { type: 'object', properties: {} };
      const current = data.config || {};
      const effective = data.effective || {};
      const sources = data.sources || {};
      const envVars = data.env_vars || {};
      const props = schema.properties || {};

      // Build a single field element.  Recognizes:
      //   prop.group         → group label for visual grouping
      //   prop.readOnly      → renders disabled input (value still submitted)
      //   prop.readOnlyWhen  → {field: value} condition; field is readOnly
      //                        only when the referenced field equals value.
      //                        The frontend re-evaluates on store_backend change.
      //   prop.enum          → <select>
      //   prop.format==='password' / prop.secret / name==='password' → secret
      //                        (never backfilled; placeholder shows "(set)")
      //   sources[name]==='env' → env override: readonly + `via env: VAR` badge
      //   prop.type==='number' → number input
      const buildField = (name) => {
        const prop = props[name] || {};
        const source = sources[name] || '';
        const envVar = envVars[name] || prop.env_var || '';
        const envLocked = source === 'env';
        const isSecret = prop.secret === true || prop.format === 'password' || name === 'password';
        const storedVal = current[name];
        const effVal = effective[name];
        const secretSet = isSecret && (storedVal === '(set)' || effVal === '(set)' || envLocked);
        let val;
        if (isSecret) {
          // Never backfill secrets — leave blank; server keeps existing when empty.
          val = '';
        } else if (envLocked) {
          val = effVal !== undefined ? effVal : (storedVal !== undefined ? storedVal : '');
        } else if (storedVal !== undefined) {
          val = storedVal;
        } else if (effVal !== undefined) {
          val = effVal;
        } else {
          val = prop.default !== undefined ? prop.default : '';
        }
        // For fields that are readOnly-when-graphdb (base_url, repository,
        // …), don't show the graphdb built-in default on initial render
        // when a different backend is selected and the user hasn't saved
        // a value.  The default only applies to the graphdb backend.
        if (prop.readOnlyWhen && prop.readOnlyWhen.store_backend === 'graphdb') {
          const sbVal = current.store_backend !== undefined
            ? current.store_backend
            : (props.store_backend && props.store_backend.default);
          if (sbVal !== 'graphdb' && current[name] === undefined) {
            val = '';
          }
        }
        const label = esc(prop.description || name);
        // readOnly can be static (prop.readOnly) or conditional (prop.readOnlyWhen).
        // For conditional readOnly, initial state depends on the referenced
        // field's current value; we resolve it here and re-evaluate via
        // _syncConditionalReadOnly() after rendering.
        // readOnlyWhen supports either a literal value {k: v} (matched by
        // equality) or an operator object {k: {"$ne": v}} (matched by
        // inequality).  Other operators can be added as needed.
        const isCondReadOnly = prop.readOnlyWhen && Object.keys(prop.readOnlyWhen).length > 0;
        const _condMatched = (cond) => Object.entries(cond).every(([k, v]) => {
          const cur = current[k] !== undefined ? current[k] : (props[k] && props[k].default);
          if (v && typeof v === 'object' && !Array.isArray(v)) {
            if (v.$ne !== undefined) return String(cur) !== String(v.$ne);
            if (v.$in !== undefined) return v.$in.map(String).includes(String(cur));
            return false;
          }
          return String(cur) === String(v);
        });
        const condMatched = isCondReadOnly && _condMatched(prop.readOnlyWhen);
        // When a field has readOnlyWhen, its readOnly state is governed
        // entirely by the condition (prop.readOnly is just a default
        // hint).  Without this, a field with both readOnly:true and
        // readOnlyWhen would stay locked forever.
        const readOnly = isCondReadOnly ? condMatched : !!prop.readOnly;
        const disabledAttr = (readOnly || envLocked) ? ' disabled' : '';
        const readOnlyBadge = readOnly && !envLocked
          ? `<span class="config-readonly-badge" title="${esc(_tt('plugins_config_readonly_hint', 'Bundled default — edit config.json to override'))}">${esc(_tt('plugins_config_readonly', 'built-in'))}</span>`
          : '';
        const envBadge = envLocked
          ? `<span class="config-env-badge" title="${esc(_tt('plugins_config_env_hint', 'Environment variable overrides the saved value'))}">${esc(_tt('plugins_config_env_badge', 'via env:'))} ${esc(envVar || 'env')}</span>`
          : '';
        let control;
        if (Array.isArray(prop.enum) && prop.enum.length) {
          // Use options_meta for friendly labels + implementation status.
          // Backends marked status:"unavailable" get a "（未实现）" suffix.
          const meta = prop.options_meta || {};
          const opts = prop.enum.map((opt) => {
            const selected = (String(val) === String(opt)) ? ' selected' : '';
            const m = meta[opt] || {};
            let optLabel = m.label || opt;
            if (m.status === 'unavailable') optLabel += '（未实现）';
            return `<option value="${esc(opt)}"${selected}>${esc(optLabel)}</option>`;
          }).join('');
          control = `<select name="${esc(name)}"${disabledAttr}>${opts}</select>`;
        } else if (prop.type === 'file') {
          // File upload field: a text input holding the saved file path
          // (server-side path) plus a file picker that uploads via the
          // plugin's custom-rules upload endpoint.  Validation (type +
          // format) happens on the server; we also guard client-side by
          // setting the accept attribute from prop.accept.
          const acceptAttr = prop.accept ? ` accept="${esc(prop.accept)}"` : '';
          const placeholderAttr = prop.placeholder ? ` placeholder="${esc(prop.placeholder)}"` : '';
          const pathVal = esc(val || '');
          control = `<div class="config-file-field">
            <input type="text" name="${esc(name)}" value="${pathVal}"${disabledAttr}${placeholderAttr} class="config-file-path">
            <input type="file" class="config-file-picker"${acceptAttr}${disabledAttr}
                   data-field="${esc(name)}" data-plugin-key="${esc(key)}"
                   data-max-size-mb="${esc(prop.max_size_mb || 5)}">
            <button type="button" class="config-file-clear" data-field="${esc(name)}"
                    onclick="clearPluginFileField('${_jsAttr(name)}')">×</button>
          </div>`;
        } else {
          const inputType = (prop.type === 'number') ? 'number'
            : isSecret ? 'password'
            : 'text';
          let placeholder = prop.placeholder ? String(prop.placeholder) : '';
          if (isSecret) {
            placeholder = secretSet
              ? _tt('plugins_config_secret_set_placeholder', '(set) — leave blank to keep existing')
              : _tt('plugins_config_secret_empty_placeholder', 'Not set');
          }
          const placeholderAttr = placeholder ? ` placeholder="${esc(placeholder)}"` : '';
          const secretAttr = isSecret ? ' data-secret="1"' : '';
          const valueAttr = isSecret ? '' : ` value="${esc(val)}"`;
          control = `<input type="${inputType}" name="${esc(name)}"${valueAttr}${disabledAttr}${placeholderAttr}${secretAttr}>`;
        }
        // readOnly fields still need to submit their value — mirror the
        // value into a hidden input so savePluginConfig() picks it up.
        // For conditional readOnly, the hidden input is always present so
        // that when the field becomes editable, the last-pinned value is
        // still submitted if the user doesn't override it.  When the field
        // is editable, the visible input takes precedence (same name).
        // NOTE: when both visible and hidden inputs share a name and the
        // visible one is enabled, browsers submit only the visible one.
        // When the visible one is disabled, browsers skip it and submit
        // the hidden one.  This gives the desired behaviour.
        // Env-locked fields are NOT submitted: env always wins and saving
        // them would only pollute config.yaml.
        const hidden = (readOnly && !envLocked)
          ? `<input type="hidden" name="${esc(name)}" value="${esc(val)}">`
          : '';
        // Mark conditional fields so we can toggle them on store_backend change.
        const condAttr = isCondReadOnly
          ? ` data-cond-readonly='${esc(JSON.stringify(prop.readOnlyWhen))}'`
          : '';
        const envAttr = envLocked ? ' data-env-locked="1"' : '';
        return `<div class="config-field${readOnly ? ' config-field-readonly' : ''}${envLocked ? ' config-field-env-locked' : ''}"${condAttr}${envAttr}>
          <label>${label} ${readOnlyBadge}${envBadge}</label>
          ${control}${hidden}
        </div>`;
      };

      // Group fields by prop.group (preserve declaration order within a group).
      // Fields without a group go into an implicit "General" bucket rendered first.
      const groupOrder = [];
      const groupMap = new Map();
      Object.keys(props).forEach((name) => {
        let g = props[name].group || '';
        // Auto-group dot-notation keys (e.g. server.base_url → "Server")
        // when no explicit group is set.  This keeps RAG plugin forms tidy
        // without requiring every plugin.yaml to declare group metadata.
        if (!g && name.includes('.')) {
          const head = name.split('.')[0].replace(/_/g, ' ');
          // KB is an acronym — keep it uppercase.
          g = head.toLowerCase() === 'kb'
            ? 'KB'
            : head.replace(/\b\w/g, (c) => c.toUpperCase());
        }
        if (!groupMap.has(g)) {
          groupMap.set(g, []);
          groupOrder.push(g);
        }
        groupMap.get(g).push(name);
      });

      const hasGroups = groupOrder.filter(Boolean).length > 0;
      let fieldsHtml;
      if (hasGroups) {
        fieldsHtml = groupOrder.map((g) => {
          const names = groupMap.get(g);
          const inner = names.map(buildField).join('');
          const label = g
            ? `<div class="config-group-title">${esc(g)}</div>`
            : '';
          return `<div class="config-group">${label}<div class="config-group-body">${inner}</div></div>`;
        }).join('');
      } else {
        fieldsHtml = Object.keys(props).map(buildField).join('')
          || `<div class="muted">${esc(_tt('plugins_config_no_fields', 'No configurable fields.'))}</div>`;
      }

      el.innerHTML = `
        <div class="plugin-main-config-form" id="pluginConfigForm">${fieldsHtml}</div>
        <div class="plugin-main-config-actions">
          <button onclick="resetPluginConfig()" class="plugin-main-action-btn">${esc(_tt('plugins_config_reset', 'Reset'))}</button>
          <button onclick="savePluginConfig('${_jsAttr(key)}')" class="plugin-main-action-btn primary">${esc(_tt('plugins_config_save', 'Save'))}</button>
        </div>`;
      el.dataset.loaded = '1';

      // Wire up conditional readOnly: when a field referenced in
      // data-cond-readonly changes, re-evaluate all conditional fields.
      // Currently only store_backend triggers this, but the mechanism is
      // generic — any field can be a trigger.
      _wireConditionalReadOnly(props, current);
    } catch (e) {
      el.innerHTML = `<div class="plugin-main-error">${esc(e.message || e)}</div>`;
    }
  }

  // Re-evaluate conditional readOnly for all fields marked with
  // data-cond-readonly.  Called on trigger field change.
  function _syncConditionalReadOnly(props, current) {
    const form = $('pluginConfigForm');
    if (!form) return;
    const _matched = (cond) => Object.entries(cond).every(([k, v]) => {
      const el = form.querySelector(`[name="${k}"]`);
      const curVal = el ? el.value : (current[k] !== undefined ? current[k] : (props[k] && props[k].default));
      if (v && typeof v === 'object' && !Array.isArray(v)) {
        if (v.$ne !== undefined) return String(curVal) !== String(v.$ne);
        if (v.$in !== undefined) return v.$in.map(String).includes(String(curVal));
        return false;
      }
      return String(curVal) === String(v);
    });
    form.querySelectorAll('[data-cond-readonly]').forEach((field) => {
      // Env-locked fields always stay read-only, regardless of conditions.
      if (field.getAttribute('data-env-locked') === '1') return;
      const cond = JSON.parse(field.getAttribute('data-cond-readonly') || '{}');
      const matched = _matched(cond);
      // Toggle ALL visible inputs (text + file + button), not just the
      // first one — file fields have both a text path input and a file
      // picker that must be enabled/disabled together.
      const visibleInputs = field.querySelectorAll('input:not([type=hidden]), select, button');
      const hiddenInput = field.querySelector('input[type=hidden]');
      const badge = field.querySelector('.config-readonly-badge');
      if (matched) {
        // Lock down: disable all visible controls, ensure hidden mirrors current visible value.
        visibleInputs.forEach((vi) => {
          vi.setAttribute('disabled', 'disabled');
          if (hiddenInput && vi.value && vi.type !== 'file') hiddenInput.value = vi.value;
        });
        field.classList.add('config-field-readonly');
        if (!badge) {
          const label = field.querySelector('label');
          if (label) label.insertAdjacentHTML('beforeend',
            `<span class="config-readonly-badge" title="${esc(_tt('plugins_config_readonly_hint', 'Bundled default — edit config.json to override'))}">${esc(_tt('plugins_config_readonly', 'built-in'))}</span>`);
        }
      } else {
        // Unlock: enable all visible controls, remove hidden (so visible value is submitted).
        visibleInputs.forEach((vi) => vi.removeAttribute('disabled'));
        if (hiddenInput) hiddenInput.remove();
        field.classList.remove('config-field-readonly');
        if (badge) badge.remove();
      }
    });
  }

  // Attach change listeners to all trigger fields (any field referenced in
  // any data-cond-readonly attribute).
  function _wireConditionalReadOnly(props, current) {
    const form = $('pluginConfigForm');
    if (!form) return;
    const triggers = new Set();
    form.querySelectorAll('[data-cond-readonly]').forEach((field) => {
      const cond = JSON.parse(field.getAttribute('data-cond-readonly') || '{}');
      Object.keys(cond).forEach((k) => triggers.add(k));
    });
    triggers.forEach((name) => {
      const el = form.querySelector(`[name="${name}"]`);
      if (el) {
        el.addEventListener('change', () => _syncConditionalReadOnly(props, current));
      }
    });

    // When store_backend changes, sync the built-in default values for
    // fields that are readOnly-when-graphdb (base_url, repository, …).
    // Switching TO graphdb restores the bundled defaults; switching AWAY
    // clears them so the user sees a blank field (not the graphdb default)
    // and can enter the new backend's connection params.  If the user has
    // already typed a custom value, it is preserved.
    if (triggers.has('store_backend')) {
      const sbEl = form.querySelector('[name="store_backend"]');
      if (sbEl) {
        sbEl.addEventListener('change', () => {
          const backend = sbEl.value;
          Object.keys(props).forEach((fname) => {
            const prop = props[fname];
            const cond = prop.readOnlyWhen;
            if (!cond || cond.store_backend !== 'graphdb') return;
            const input = form.querySelector(
              `input[name="${fname}"], select[name="${fname}"]`);
            if (!input) return;
            const defVal = (prop.default !== undefined) ? String(prop.default) : '';
            if (backend === 'graphdb') {
              // Restore bundled default.
              input.value = defVal;
            } else if (input.value === defVal) {
              // Only clear if the value is still the untouched default.
              input.value = '';
            }
          });
        });
      }
    }

    // Wire up file pickers for any prop.type === 'file' fields.  When the
    // user picks a file, we upload it to the plugin's custom-rules
    // upload endpoint; on success we set the path input to the returned
    // server path.  Client-side guards: accept extension + max size.
    form.querySelectorAll('.config-file-picker').forEach((picker) => {
      picker.addEventListener('change', async (ev) => {
        const file = ev.target.files && ev.target.files[0];
        if (!file) return;
        const field = picker.getAttribute('data-field');
        const pluginKey = picker.getAttribute('data-plugin-key');
        const maxMb = parseFloat(picker.getAttribute('data-max-size-mb') || '5');
        const accept = picker.getAttribute('accept') || '';
        // Client-side extension guard (server still validates)
        const allowed = accept.split(',').map((s) => s.trim().toLowerCase()).filter(Boolean);
        const fname = file.name.toLowerCase();
        if (allowed.length && !allowed.some((ext) => fname.endsWith(ext))) {
          _toast(`不支持的文件类型；仅接受 ${allowed.join(', ')}`, 'error');
          picker.value = '';
          return;
        }
        // Client-side size guard (server still validates)
        if (file.size > maxMb * 1024 * 1024) {
          _toast(`文件过大（${(file.size / 1024 / 1024).toFixed(2)} MB）；上限 ${maxMb} MB`, 'error');
          picker.value = '';
          return;
        }
        // Upload via multipart
        try {
          const fd = new FormData();
          fd.append('file', file);
          fd.append('field', field);
          const resp = await fetch(
            `/api/plugins/manage/${encodeURIComponent(pluginKey)}/upload-rules-file`,
            { method: 'POST', body: fd }
          );
          const data = await resp.json();
          if (!resp.ok || data.error) {
            throw new Error(data.error || `上传失败 (${resp.status})`);
          }
          // Set the path input
          const pathInput = form.querySelector(`input[name="${field}"]`);
          if (pathInput) pathInput.value = data.path || '';
          _toast(data.message || '推理文件上传成功', 'success');
        } catch (e) {
          _toast(e.message || '上传失败', 'error');
          picker.value = '';
        }
      });
    });
  }

  // Clear a file-field's saved path (the × button).
  window.clearPluginFileField = function (field) {
    const form = $('pluginConfigForm');
    if (!form) return;
    const pathInput = form.querySelector(`input[name="${field}"]`);
    if (pathInput) pathInput.value = '';
    const picker = form.querySelector(`.config-file-picker[data-field="${field}"]`);
    if (picker) picker.value = '';
  };

  async function _loadPluginLogsTab(key) {
    const el = $('pluginTabLogs');
    if (!el) return;
    try {
      const data = await _api(`/api/plugins/manage/${encodeURIComponent(key)}/logs?limit=200`);
      const logs = data.logs || [];
      const logHtml = logs.length
        ? logs.map((l) => `<div class="plugin-main-log-line">${esc(l)}</div>`).join('')
        : `<div class="plugin-main-log-empty">${esc(_tt('plugins_logs_empty', 'No logs available.'))}</div>`;
      el.innerHTML = `
        <div class="muted" style="margin-bottom:8px">${esc(_tt('plugins_logs_count', 'Lines'))}: ${logs.length} / ${data.total || 0}</div>
        <div class="plugin-main-logs-box">${logHtml}</div>`;
      el.dataset.loaded = '1';
    } catch (e) {
      el.innerHTML = `<div class="plugin-main-error">${esc(e.message || e)}</div>`;
    }
  }

  // Override savePluginConfig to use main view form
  window.savePluginConfig = async function (key) {
    const form = $('pluginConfigForm');
    if (!form) return;
    const config = _collectFormValues(form);
    // T094: save with reload=false.  The previous default (reload=true)
    // triggered PluginManager.discover_and_load(force=True) which rescans
    // and re-imports ALL plugins — easily exceeding server.py's 30s
    // socket timeout (verified: KG save at 2026-06-22T13:45:43Z returned
    // 500 after 30153ms, traceback "cannot read from timed out object").
    // Although _write_config_yaml runs before the reload and would have
    // persisted the entries, the 500 response made the frontend show an
    // error toast and skip refetching, leaving stale defaults visible.
    // Worse, on some paths the request body read itself times out, so
    // the handler never reaches set_plugin_config and entries stays {}.
    //
    // Plugins that need config to take effect at runtime:
    //   - knowledge-graph: already reads load_config() live per call
    //     (see tools.py:556, hooks.py:130, 316) → no reload needed.
    //   - discord / google_chat: read os.getenv() at adapter init;
    //     they require an agent restart regardless of reload.
    //   - graphiti / mem0 (MemoryProvider): don't read entries at all;
    //     reload has no effect on their config.
    // So forcing reload on save helps no plugin and breaks all of them.
    // Users who want to force a hot reload can click the existing
    // "Reload" button (window.reloadPlugin).
    try {
      const resp = await _api(`/api/plugins/manage/${encodeURIComponent(key)}/config`, {
        method: 'POST',
        body: JSON.stringify({ config, reload: false }),
      });
      let msg = _tt('plugins_config_saved', 'Plugin configuration saved');
      // env-overridden fields are read-only and never submitted; tell the
      // user saving did not (and cannot) override the env value.
      const envLocked = Array.from(form.querySelectorAll('[data-env-locked="1"]'));
      if (envLocked.length) {
        const names = envLocked.map((f) => {
          const badge = f.querySelector('.config-env-badge');
          return badge ? badge.textContent.trim() : 'env';
        });
        msg += ' — ' + _tt('plugins_config_env_unchanged', 'env overrides kept:') + ' ' + names.join(', ');
      }
      if (resp && Array.isArray(resp.ignored_fields) && resp.ignored_fields.length) {
        msg += ' — ' + _tt('plugins_config_ignored_fields', 'ignored read-only fields:') + ' ' + resp.ignored_fields.join(', ');
      }
      _toast(msg, 'success');
    } catch (e) {
      _toast(_tt('error_prefix', 'Error: ') + (e.message || e), 'error');
    }
  };

  window.resetPluginConfig = function () {
    const form = $('pluginConfigForm');
    if (form) form.reset();
  };

  // ── Plugin actions ─────────────────────────────────────────────────────

  window.togglePlugin = async function (key) {
    const plugin = _pluginsCache.find((p) => (p.key || p.name) === key);
    if (plugin && plugin.toggleable === false) {
      _toast(plugin.management_reason || _tt('plugins_toggle_unavailable', 'This plugin cannot be toggled here.'), 'info');
      _renderPluginList();
      return;
    }
    const currentlyEnabled = !!(plugin && plugin.enabled);
    try {
      if (currentlyEnabled) {
        await _api(`/api/plugins/manage/${encodeURIComponent(key)}/disable`, { method: 'POST' });
        _toast(_tt('plugins_disabled_toast', `Plugin '${key}' disabled`), 'info');
      } else {
        const result = await _api(`/api/plugins/manage/${encodeURIComponent(key)}/enable`, { method: 'POST' });
        if (!result || result.status === 'failed') {
          throw new Error((result && result.error) || `Plugin '${key}' could not be loaded`);
        }
        _toast(_tt('plugins_enabled_toast', `Plugin '${key}' enabled`), 'success');
      }
      await loadPluginsManage();
    } catch (e) {
      _toast(_tt('error_prefix', 'Error: ') + (e.message || e), 'error');
      // Revert checkbox state by re-rendering.
      _renderPluginList();
    }
  };

  // Exclusive plugins (memory providers) are activated in Settings → System
  // → Memory Provider rather than through the general plugin toggle.
  window.openMemoryProviderSettings = function () {
    if (typeof switchPanel === 'function') switchPanel('settings');
    if (typeof switchSettingsSection === 'function') switchSettingsSection('system');
    const card = $('memoryProviderCard');
    if (card && card.scrollIntoView) {
      card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  };

  window.reloadPlugin = async function (key) {
    try {
      await _api(`/api/plugins/manage/${encodeURIComponent(key)}/reload`, { method: 'POST' });
      _toast(_tt('plugins_reloaded_toast', `Plugin '${key}' reloaded`), 'success');
      await loadPluginsManage();
    } catch (e) {
      _toast(_tt('error_prefix', 'Error: ') + (e.message || e), 'error');
    }
  };

  // Bulk enable/disable: applies to the currently filtered subset.
  // Sends one POST /bulk request instead of N single toggles, so the
  // backend does a single discover_and_load(force=True) and avoids N×30s
  // socket timeouts. Skips plugins already in the target state to keep
  // the operation idempotent and the toast count meaningful.
  window.bulkTogglePlugins = async function (action) {
    const filtered = _getFilteredPlugins();
    if (!filtered.length) {
      _toast(_tt('plugins_bulk_empty', 'No plugins in current filter'), 'info');
      return;
    }
    const targetEnabled = action === 'enable';
    const toggleable = filtered.filter((p) => p.toggleable !== false);
    if (!toggleable.length) {
      _toast(_tt('plugins_bulk_unavailable', 'No toggleable plugins in the current filter'), 'info');
      return;
    }
    const keys = toggleable
      .filter((p) => Boolean(p.enabled) !== targetEnabled)
      .map((p) => p.key || p.name)
      .filter(Boolean);
    if (!keys.length) {
      _toast(
        _tt('plugins_bulk_noop', `All filtered plugins are already ${targetEnabled ? 'enabled' : 'disabled'}`),
        'info'
      );
      return;
    }
    const verb = targetEnabled
      ? _tt('plugins_bulk_enable', '全部启用')
      : _tt('plugins_bulk_disable', '全部禁用');
    if (typeof showConfirmDialog === 'function') {
      const ok = await showConfirmDialog({
        title: verb,
        message: _tt('plugins_bulk_confirm_msg', `${verb}: ${keys.length} plugin(s)?`).replace('${verb}', verb).replace('${n}', keys.length),
        confirmLabel: verb,
        danger: !targetEnabled,
      });
      if (!ok) return;
    }
    const enableBtn = $('pluginsBulkEnableBtn');
    const disableBtn = $('pluginsBulkDisableBtn');
    if (enableBtn) enableBtn.disabled = true;
    if (disableBtn) disableBtn.disabled = true;
    try {
      const res = await _api('/api/plugins/manage/bulk', {
        method: 'POST',
        body: JSON.stringify({ keys, action }),
      });
      const appliedCount = (res && typeof res.count === 'number') ? res.count : 0;
      if (appliedCount === 0) {
        _toast(_tt('plugins_bulk_noop', 'No plugins were updated'), 'info');
      } else {
        _toast(
          _tt('plugins_bulk_done', `${verb}: ${appliedCount} plugin(s) updated`).replace('${verb}', verb).replace('${n}', appliedCount),
          'success'
        );
      }
      await loadPluginsManage();
    } catch (e) {
      _toast(_tt('error_prefix', 'Error: ') + (e.message || e), 'error');
    } finally {
      if (enableBtn) enableBtn.disabled = false;
      if (disableBtn) disableBtn.disabled = false;
    }
  };

  window.uninstallPlugin = async function (key) {
    if (typeof showConfirmDialog === 'function') {
      const ok = await showConfirmDialog({
        title: _tt('plugins_uninstall_confirm_title', 'Uninstall plugin'),
        message: _tt('plugins_uninstall_confirm_msg', `Uninstall plugin '${key}'? This cannot be undone.`).replace('${key}', key),
        confirmLabel: _tt('plugins_uninstall', 'Uninstall'),
        danger: true,
      });
      if (!ok) return;
    } else if (!window.confirm(_tt('plugins_uninstall_confirm_msg', `Uninstall plugin '${key}'?`).replace('${key}', key))) {
      return;
    }
    try {
      await _api(`/api/plugins/manage/${encodeURIComponent(key)}/uninstall`, {
        method: 'POST',
        body: JSON.stringify({ confirm: true, purge_config: false }),
      });
      _toast(_tt('plugins_uninstalled_toast', `Plugin '${key}' uninstalled`), 'success');
      await loadPluginsManage();
    } catch (e) {
      _toast(_tt('error_prefix', 'Error: ') + (e.message || e), 'error');
    }
  };

  window.togglePluginMenu = function (key) {
    // Legacy: menu no longer used in card, kept for backwards compat.
    const menu = $(`pluginMenu-${key}`);
    if (!menu) return;
    menu.style.display = (menu.style.display === 'none') ? 'block' : 'none';
  };

  // Detail / config / logs are now rendered in the main workspace via
  // selectPlugin() + switchPluginTab(). The modal-based versions have been
  // removed. Install/Market still use modals below.

  window.openPluginInstall = function () {
    _renderPluginInstallModal();
  };

  window.openPluginMarket = async function () {
    try {
      const data = await _api('/api/plugins/manage/market');
      _renderPluginMarketModal(data);
    } catch (e) {
      _toast(_tt('error_prefix', 'Error: ') + (e.message || e), 'error');
    }
  };

  window.submitPluginInstall = async function () {
    const sourceEl = $('pluginInstallSource');
    const urlEl = $('pluginInstallUrl');
    const packageEl = $('pluginInstallPackage');
    const enableEl = $('pluginInstallEnable');
    if (!sourceEl) return;
    const source = sourceEl.value || 'git';
    const url = (urlEl && urlEl.value || '').trim();
    const pkg = (packageEl && packageEl.value || '').trim();
    const enable = enableEl ? !!enableEl.checked : true;
    if (source !== 'pip' && !url) {
      _toast(_tt('plugins_install_need_url', 'Please provide a URL'), 'error');
      return;
    }
    if (source === 'pip' && !pkg) {
      _toast(_tt('plugins_install_need_pkg', 'Please provide a package name'), 'error');
      return;
    }
    const body = { source, enable_after: enable, install_deps: true };
    if (source === 'pip') body.package = pkg; else body.url = url;
    try {
      const submitBtn = $('pluginInstallSubmit');
      if (submitBtn) { submitBtn.disabled = true; submitBtn.textContent = _tt('plugins_installing', 'Installing...'); }
      await _api('/api/plugins/manage/install', {
        method: 'POST',
        body: JSON.stringify(body),
      });
      _toast(_tt('plugins_installed_toast', 'Plugin installed'), 'success');
      _closePluginModal();
      await loadPluginsManage();
    } catch (e) {
      _toast(_tt('error_prefix', 'Error: ') + (e.message || e), 'error');
    } finally {
      const submitBtn = $('pluginInstallSubmit');
      if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = _tt('plugins_install_btn', 'Install'); }
    }
  };

  window.closePluginModal = function () { _closePluginModal(); };

  // ── Modal rendering ────────────────────────────────────────────────────

  function _ensurePluginModal() {
    let overlay = $('pluginModalOverlay');
    if (!overlay) {
      overlay = document.createElement('div');
      overlay.id = 'pluginModalOverlay';
      overlay.className = 'plugin-modal-overlay';
      overlay.innerHTML = `
        <div class="plugin-modal" id="pluginModal" role="dialog" aria-modal="true">
          <div class="plugin-modal-head">
            <h3 id="pluginModalTitle"></h3>
            <button class="plugin-modal-close" onclick="closePluginModal()" aria-label="Close">&times;</button>
          </div>
          <div class="plugin-modal-body" id="pluginModalBody"></div>
        </div>`;
      document.body.appendChild(overlay);
      overlay.addEventListener('click', (e) => {
        if (e.target === overlay) _closePluginModal();
      });
    }
    return overlay;
  }

  function _closePluginModal() {
    const overlay = $('pluginModalOverlay');
    if (overlay) overlay.style.display = 'none';
  }

  function _openPluginModal(title, bodyHtml) {
    const overlay = _ensurePluginModal();
    $('pluginModalTitle').textContent = title;
    $('pluginModalBody').innerHTML = bodyHtml;
    overlay.style.display = 'flex';
  }

  function _renderPluginInstallModal() {
    const body = `
      <div class="plugin-install-form">
        <div class="config-field">
          <label>${esc(_tt('plugins_install_source', 'Source'))}</label>
          <select id="pluginInstallSource" onchange="document.getElementById('pluginInstallUrlRow').style.display=(this.value==='pip')?'none':'block';document.getElementById('pluginInstallPackageRow').style.display=(this.value==='pip')?'block':'none';">
            <option value="git">Git URL</option>
            <option value="path">Local Path</option>
            <option value="pip">pip package</option>
          </select>
        </div>
        <div class="config-field" id="pluginInstallUrlRow">
          <label>${esc(_tt('plugins_install_url', 'URL / Path'))}</label>
          <input type="text" id="pluginInstallUrl" placeholder="https://github.com/user/intellect-plugin-xxx.git">
        </div>
        <div class="config-field" id="pluginInstallPackageRow" style="display:none">
          <label>${esc(_tt('plugins_install_package', 'Package name'))}</label>
          <input type="text" id="pluginInstallPackage" placeholder="intellect-plugin-xxx">
        </div>
        <div class="config-field">
          <label><input type="checkbox" id="pluginInstallEnable" checked> ${esc(_tt('plugins_install_enable_after', 'Enable after install'))}</label>
        </div>
        <div class="plugin-install-actions">
          <button onclick="closePluginModal()" class="btn-secondary">${esc(_tt('cancel', 'Cancel'))}</button>
          <button onclick="submitPluginInstall()" class="btn-primary" id="pluginInstallSubmit">${esc(_tt('plugins_install_btn', 'Install'))}</button>
        </div>
      </div>`;
    _openPluginModal(_tt('plugins_install_title', 'Install Plugin'), body);
  }

  function _renderPluginMarketModal(data) {
    const plugins = (data && data.plugins) || [];
    const body = plugins.length
      ? plugins.map((p) => `<div class="plugin-market-item"><strong>${esc(p.name)}</strong> — ${esc(p.description || '')}</div>`).join('')
      : `<div class="muted">${esc(data && data.message || _tt('plugins_market_empty', 'Plugin market is not available.'))}</div>`;
    _openPluginModal(_tt('plugins_market_title', 'Plugin Market'), body);
  }

  function _collectFormValues(form) {
    const obj = {};
    form.querySelectorAll('input[name], select[name], textarea[name]').forEach((el) => {
      const name = el.getAttribute('name');
      if (!name) return;
      // Env-overridden fields are read-only and must not be written back.
      if (el.closest('[data-env-locked="1"]')) return;
      // Empty secret input means "keep existing" — do not submit.
      if (el.dataset && el.dataset.secret === '1' && el.value === '') return;
      if (el.type === 'checkbox') obj[name] = !!el.checked;
      else if (el.type === 'number') obj[name] = el.value === '' ? null : Number(el.value);
      else obj[name] = el.value;
    });
    return obj;
  }

  // Expose the load function for panels.js
  window.loadPluginsManage = loadPluginsManage;
})();
