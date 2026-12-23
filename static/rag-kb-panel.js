/** RAG knowledge-base catalog + detail view (migrated from Settings). */

let _ragKbCatalog = null;
let _ragKbSelected = null;
let _ragKbExpandedDocs = {};

function _ragKbT(key, fallback) {
  return typeof t === 'function' ? (t(key) || fallback) : fallback;
}

function _ragKbEsc(value) {
  return typeof esc === 'function' ? esc(value) : String(value == null ? '' : value);
}

function _ragKbApiError(data) {
  if (!data || typeof data !== 'object') return null;
  if (data.code != null && Number(data.code) !== 0) {
    return new Error(data.message || data.error || 'RAG request failed');
  }
  if (data.success === false) {
    return new Error(data.error || data.message || 'RAG request failed');
  }
  return null;
}

function _ragKbFind(id) {
  if (!_ragKbCatalog || !id) return null;
  const groups = [
    _ragKbCatalog.personal || [],
    _ragKbCatalog.global || []
  ];
  (_ragKbCatalog.teams || []).forEach(g => groups.push(g.kbs || []));
  (_ragKbCatalog.projects || []).forEach(g => groups.push(g.kbs || []));
  for (const list of groups) {
    const hit = (list || []).find(kb => String(kb.id || '') === String(id));
    if (hit) return hit;
  }
  return null;
}

function _ragKbFirst() {
  if (!_ragKbCatalog || _ragKbCatalog.available === false) return null;
  if ((_ragKbCatalog.personal || []).length) return _ragKbCatalog.personal[0];
  for (const group of (_ragKbCatalog.teams || [])) {
    if (group.kbs && group.kbs.length) return group.kbs[0];
  }
  for (const group of (_ragKbCatalog.projects || [])) {
    if (group.kbs && group.kbs.length) return group.kbs[0];
  }
  if ((_ragKbCatalog.global || []).length) return _ragKbCatalog.global[0];
  return null;
}

function selectFirstRagKb() {
  const kb = _ragKbFirst();
  if (kb) {
    selectRagKb(kb.id);
    return true;
  }
  _hideWikiViewerStates();
  _ragKbSelected = null;
  renderRagKbCatalog();
  const detail = document.getElementById('ragViewerDetail');
  const empty = document.getElementById('ragViewerEmpty');
  const error = document.getElementById('ragViewerError');
  const createBtn = document.getElementById('ragCreateBtn');
  if (detail) detail.hidden = true;
  if (error) error.hidden = true;
  if (createBtn) {
    createBtn.hidden = true;
    createBtn.style.display = 'none';
  }
  if (empty) empty.hidden = false;
  return false;
}

function _ragKbRow(kb) {
  const id = kb.id || '';
  const name = kb.name || id;
  let sub = id;
  if (kb.doc_num != null) sub += ' · ' + _ragKbT('settings_rag_kb_documents', 'Documents') + ' ' + kb.doc_num;
  if (kb.chunk_num != null) sub += ' · chunks ' + kb.chunk_num;
  const active = _ragKbSelected && String(_ragKbSelected.id || '') === String(id);
  return '<button type="button" class="side-menu-item wiki-catalog-item' + (active ? ' active' : '') + '"'
    + ' role="treeitem" aria-selected="' + (active ? 'true' : 'false') + '"'
    + ' data-rag-kb-id="' + _ragKbEsc(id) + '">'
    + '<span class="wiki-catalog-item-main">'
    + '<span class="wiki-catalog-item-label">' + _ragKbEsc(name) + '</span>'
    + '<span class="wiki-catalog-item-sub">' + _ragKbEsc(sub) + '</span>'
    + '</span></button>';
}

function _ragKbGroupTitle(label) {
  return '<div class="side-menu-group-title">' + _ragKbEsc(label) + '</div>';
}

function renderRagKbCatalog() {
  const el = document.getElementById('ragCatalog');
  if (!el) return;
  _ragKbSyncSidebarCreateBtn();
  if (!_ragKbCatalog) {
    el.innerHTML = '<div style="padding:12px;color:var(--muted);font-size:12px">' + _ragKbT('loading', 'Loading…') + '</div>';
    return;
  }
  if (_ragKbCatalog.available === false) {
    el.innerHTML = '<div style="padding:12px;color:var(--danger,#d33);font-size:12px">'
      + _ragKbEsc(_ragKbCatalog.error || _ragKbT('rag_kb_unavailable', 'RAG knowledge base is unavailable')) + '</div>';
    return;
  }
  const personal = _ragKbCatalog.personal || [];
  const teams = _ragKbCatalog.teams || [];
  const projects = _ragKbCatalog.projects || [];
  const global = _ragKbCatalog.global || [];
  let html = '<div class="wiki-catalog" role="tree">';
  if (personal.length) {
    html += _ragKbGroupTitle(_ragKbT('wiki_catalog_personal', 'Personal'));
    html += personal.map(_ragKbRow).join('');
  }
  teams.forEach(group => {
    if (!group.kbs || !group.kbs.length) return;
    html += _ragKbGroupTitle(_ragKbT('wiki_catalog_teams', 'Teams'));
    html += '<div class="side-menu-group-title">' + _ragKbEsc(group.label || group.scope_id) + '</div>';
    html += group.kbs.map(_ragKbRow).join('');
  });
  projects.forEach(group => {
    if (!group.kbs || !group.kbs.length) return;
    html += _ragKbGroupTitle(_ragKbT('wiki_catalog_projects', 'Projects'));
    html += '<div class="side-menu-group-title">' + _ragKbEsc(group.label || group.scope_id) + '</div>';
    html += group.kbs.map(_ragKbRow).join('');
  });
  if (global.length) {
    html += _ragKbGroupTitle(_ragKbT('wiki_catalog_global', 'Organization'));
    html += global.map(_ragKbRow).join('');
  }
  if (!personal.length && !teams.length && !projects.length && !global.length) {
    html += '<div style="padding:12px;color:var(--muted);font-size:12px">' + _ragKbT('rag_kb_empty', 'No knowledge bases') + '</div>';
    html += '<div style="padding:0 12px 12px"><button type="button" class="btn-tiny" data-rag-kb-create="organization">' + _ragKbT('settings_rag_kb_create', 'Create KB') + '</button></div>';
  }
  html += '</div>';
  el.innerHTML = html;
  _bindRagCatalogClicks();
}

function _ragKbSyncSidebarCreateBtn() {
  const btn = document.getElementById('ragKbCreateSidebarBtn');
  if (!btn) return;
  const ragWrap = document.getElementById('ragCatalogWrap');
  const showRag = ragWrap && ragWrap.style.display !== 'none';
  const canCreate = showRag && (!_ragKbCatalog || _ragKbCatalog.available !== false);
  btn.style.display = canCreate ? '' : 'none';
  btn.hidden = !canCreate;
}

async function loadRagKbCatalog(force) {
  const el = document.getElementById('ragCatalog');
  if (!el) return;
  if (!force && _ragKbCatalog) {
    renderRagKbCatalog();
    return;
  }
  el.innerHTML = '<div style="padding:12px;color:var(--muted);font-size:12px">' + _ragKbT('loading', 'Loading…') + '</div>';
  try {
    const data = await api('/api/rag/kb/catalog');
    const apiErr = _ragKbApiError(data);
    if (apiErr) throw apiErr;
    if (!data || data.available === false) {
      _ragKbCatalog = {
        available: false,
        error: (data && data.error) || _ragKbT('rag_kb_unavailable', 'RAG knowledge base is unavailable')
      };
    } else {
      _ragKbCatalog = data;
    }
  } catch (e) {
    _ragKbCatalog = { available: false, error: e.message || String(e) };
  }
  renderRagKbCatalog();
  _ragKbSyncSidebarCreateBtn();
}

function _hideWikiViewerStates() {
  const wikiBody = document.getElementById('wikiViewerBody');
  if (wikiBody) wikiBody.style.display = 'none';
  [
    'wikiViewerLoading', 'wikiViewerEmpty', 'wikiViewerMissingWiki',
    'wikiViewerNoVault', 'wikiViewerBuilding', 'wikiViewerFailed', 'wikiViewerReady'
  ].forEach(function (id) {
    const node = document.getElementById(id);
    if (node) node.hidden = true;
  });
  ['wikiInitBtn', 'wikiRebuildBtn', 'wikiOpenTabBtn', 'ragCreateBtn'].forEach(function (id) {
    const node = document.getElementById(id);
    if (node) {
      node.hidden = true;
      node.style.display = 'none';
    }
  });
  if (typeof _wikiStopBuildPoll === 'function') _wikiStopBuildPoll();
}

function selectRagKb(kbId) {
  const kb = _ragKbFind(kbId);
  if (!kb) return;
  _ragKbSelected = kb;
  renderRagKbCatalog();
  renderRagKbDetail(kb);
}

async function renderRagKbDetail(kb) {
  _hideWikiViewerStates();
  ['ragViewerEmpty', 'ragViewerError'].forEach(function (id) {
    const node = document.getElementById(id);
    if (node) node.hidden = true;
  });
  const detail = document.getElementById('ragViewerDetail');
  if (!detail) return;
  detail.hidden = false;
  const createBtn = document.getElementById('ragCreateBtn');
  if (createBtn) {
    createBtn.hidden = false;
    createBtn.style.display = '';
  }
  if (typeof _setKbHeaderMode === 'function') _setKbHeaderMode('rag');
  const title = document.getElementById('ragViewerTitle');
  const meta = document.getElementById('ragViewerMeta');
  if (title) title.textContent = kb.name || kb.id || '';
  if (meta) {
    let text = kb.id || '';
    if (kb.visibility) text += ' · ' + kb.visibility;
    if (kb.doc_num != null) text += ' · ' + _ragKbT('settings_rag_kb_documents', 'Documents') + ' ' + kb.doc_num;
    if (kb.chunk_num != null) text += ' · chunks ' + kb.chunk_num;
    meta.textContent = text;
  }
  await refreshRagKbDocuments(kb.id);
}

function _ragKbDocsContainer(kbId) {
  return document.getElementById('ragDocumentsList');
}

async function refreshRagKbDocuments(kbId) {
  const box = _ragKbDocsContainer(kbId);
  if (!box) return;
  box.innerHTML = '<div style="padding:12px;color:var(--muted);font-size:12px">' + _ragKbT('loading', 'Loading…') + '</div>';
  try {
    const data = await api('/api/rag/kb/' + encodeURIComponent(kbId) + '/documents');
    const apiErr = _ragKbApiError(data);
    if (apiErr) throw apiErr;
    // The RAG App returns {"code":0,"data":{"docs":[...]}} (documents nested
    // under data.docs). Tolerate array, .documents and .data.data/docs shapes.
    let docs = [];
    if (Array.isArray(data)) docs = data;
    else if (data && Array.isArray(data.documents)) docs = data.documents;
    else if (data && Array.isArray(data.data)) docs = data.data;
    else if (data && data.data && Array.isArray(data.data.docs)) docs = data.data.docs;
    else if (data && data.data && Array.isArray(data.data.documents)) docs = data.data.documents;
    else if (data && data.data && Array.isArray(data.data.data)) docs = data.data.data;
    if (!docs.length) {
      box.innerHTML = '<div style="padding:12px;color:var(--muted);font-size:12px">' + _ragKbT('settings_rag_kb_empty', 'No knowledge bases found.') + '</div>';
      return;
    }
    box.innerHTML = docs.map(function (doc) {
      const docId = doc.id || doc.document_id || '';
      const name = doc.name || doc.filename || docId;
      const status = doc.status || '';
      return '<div class="rag-document-row">'
        + '<span class="rag-document-name">' + _ragKbEsc(name) + (status ? ' <span style="color:var(--muted)">(' + _ragKbEsc(status) + ')</span>' : '') + '</span>'
        + '<button type="button" class="btn-tiny" onclick="deleteRagKbDocument('
        + JSON.stringify(kbId).replace(/"/g,'&quot;') + ',' + JSON.stringify(docId).replace(/"/g,'&quot;') + ')">'
        + _ragKbEsc(_ragKbT('settings_rag_kb_delete', 'Delete')) + '</button>'
        + '</div>';
    }).join('');
  } catch (e) {
    box.innerHTML = '<div style="color:var(--danger,#d33);padding:12px">' + _ragKbEsc(e.message || String(e)) + '</div>';
  }
}

async function uploadSelectedRagKbDocument(event) {
  const input = event && event.target;
  const file = input && input.files && input.files[0];
  if (!file || !_ragKbSelected) return;
  const kbId = _ragKbSelected.id;
  const fd = new FormData();
  fd.append('file', file, file.name);
  try {
    const relPath = '/api/rag/kb/' + encodeURIComponent(kbId) + '/documents';
    const uploadUrl = (typeof window._resolveUrl === 'function')
      ? window._resolveUrl(relPath)
      : new URL(relPath.replace(/^\//, ''), document.baseURI || window.location.href).href;
    const res = await fetch(
      uploadUrl,
      { method: 'POST', credentials: 'include', body: fd }
    );
    if (!res.ok) {
      let msg = await res.text();
      try { msg = JSON.parse(msg).error || msg; } catch (_) {}
      throw new Error(msg);
    }
    const result = await res.json();
    const apiErr = _ragKbApiError(result);
    if (apiErr) throw apiErr;
    if (typeof showToast === 'function') showToast(_ragKbT('settings_rag_kb_uploaded', 'Uploaded'));
    await refreshRagKbDocuments(kbId);
  } catch (e) {
    if (typeof showToast === 'function') showToast(String(e.message || e));
  } finally {
    if (input) input.value = '';
  }
}

async function deleteRagKbDocument(kbId, docId) {
  if (!kbId || !docId) return;
  if (!window.confirm((_ragKbT('settings_rag_kb_confirm_delete', 'Delete') || 'Delete') + '?')) return;
  try {
    const data = await api(
      '/api/rag/kb/' + encodeURIComponent(kbId) + '/documents/' + encodeURIComponent(docId),
      { method: 'DELETE' }
    );
    const apiErr = _ragKbApiError(data);
    if (apiErr) throw apiErr;
    if (typeof showToast === 'function') showToast(_ragKbT('settings_rag_kb_deleted', 'Deleted'));
    await refreshRagKbDocuments(kbId);
  } catch (e) {
    if (typeof showToast === 'function') showToast(String(e.message || e));
  }
}

async function showSelectedRagKbStats() {
  if (!_ragKbSelected) return;
  try {
    const data = await api('/api/rag/kb/' + encodeURIComponent(_ragKbSelected.id) + '/stats');
    const apiErr = _ragKbApiError(data);
    if (apiErr) throw apiErr;
    const text = typeof data === 'string' ? data : JSON.stringify(data);
    if (typeof showToast === 'function') showToast(text);
    else window.alert(text);
  } catch (e) {
    if (typeof showToast === 'function') showToast(String(e.message || e));
  }
}

async function deleteSelectedRagKb() {
  if (!_ragKbSelected) return;
  const kb = _ragKbSelected;
  if (!window.confirm((_ragKbT('settings_rag_kb_confirm_delete', 'Delete') || 'Delete') + ' ' + (kb.name || kb.id) + '?')) return;
  try {
    const data = await api('/api/rag/kb/' + encodeURIComponent(kb.id), { method: 'DELETE' });
    const apiErr = _ragKbApiError(data);
    if (apiErr) throw apiErr;
    if (typeof showToast === 'function') showToast(_ragKbT('settings_rag_kb_deleted', 'Deleted'));
    _ragKbSelected = null;
    await loadRagKbCatalog(true);
    const empty = document.getElementById('ragViewerEmpty');
    const detail = document.getElementById('ragViewerDetail');
    if (empty) empty.hidden = false;
    if (detail) detail.hidden = true;
  } catch (e) {
    if (typeof showToast === 'function') showToast(String(e.message || e));
  }
}

function _ragKbCurrentScope() {
  const fallback = { scopeType: 'organization', scopeId: '' };
  if (!_ragKbCatalog || !_ragKbSelected) return fallback;
  const id = _ragKbSelected.id;
  const personal = _ragKbCatalog.personal || [];
  if (personal.some(kb => String(kb.id || '') === String(id))) {
    return { scopeType: 'member', scopeId: '' };
  }
  for (const group of (_ragKbCatalog.teams || [])) {
    if ((group.kbs || []).some(kb => String(kb.id || '') === String(id))) {
      return { scopeType: 'team', scopeId: group.scope_id || '' };
    }
  }
  for (const group of (_ragKbCatalog.projects || [])) {
    if ((group.kbs || []).some(kb => String(kb.id || '') === String(id))) {
      return { scopeType: 'project', scopeId: group.scope_id || '' };
    }
  }
  const global = _ragKbCatalog.global || [];
  if (global.some(kb => String(kb.id || '') === String(id))) {
    return { scopeType: 'organization', scopeId: '' };
  }
  return fallback;
}

async function createRagKbForCurrentScope() {
  const scope = _ragKbCurrentScope();
  await createRagKbForScope(scope.scopeType, scope.scopeId);
}

function _ragKbScopeLabel(scopeType, scopeId) {
  const scopeKeyMap = {
    member: 'wiki_catalog_personal',
    team: 'wiki_catalog_teams',
    project: 'wiki_catalog_projects',
    organization: 'wiki_catalog_global'
  };
  if ((scopeType === 'team' || scopeType === 'project') && _ragKbCatalog) {
    const groups = scopeType === 'team'
      ? (_ragKbCatalog.teams || [])
      : (_ragKbCatalog.projects || []);
    const group = groups.find(function (g) {
      return String(g.scope_id || '') === String(scopeId || '');
    });
    if (group && group.label) return group.label;
  }
  const key = scopeKeyMap[scopeType] || 'wiki_catalog_global';
  return _ragKbT(key, scopeType || '');
}

async function createRagKbForScope(scopeType, scopeId) {
  const title = _ragKbT('rag_kb_create', 'Create KB');
  const defaultScope = (scopeType || 'organization') + '|' + (scopeId || '');
  const selectOptions = [
    { value: 'member|', label: _ragKbT('wiki_catalog_personal', 'Personal') }
  ];
  if (_wikiCatalog) {
    (_wikiCatalog.teams || []).forEach(function (group) {
      selectOptions.push({
        value: 'team|' + (group.scope_id || ''),
        label: group.label || group.scope_id || _ragKbT('wiki_catalog_teams', 'Teams')
      });
    });
    (_wikiCatalog.projects || []).forEach(function (group) {
      selectOptions.push({
        value: 'project|' + (group.scope_id || ''),
        label: group.label || group.scope_id || _ragKbT('wiki_catalog_projects', 'Projects')
      });
    });
  }
  selectOptions.push({
    value: 'organization|',
    label: _ragKbT('wiki_catalog_global', 'Organization')
  });

  let name;
  let chosenScopeType = scopeType || 'organization';
  let chosenScopeId = scopeId || '';
  if (typeof showPromptDialog === 'function') {
    const result = await showPromptDialog({
      title: title,
      message: _ragKbT('rag_kb_create_scope_hint', 'Choose where to create the knowledge base'),
      placeholder: _ragKbT('rag_kb_name_placeholder', 'Knowledge base name'),
      confirmLabel: title,
      selectOptions: selectOptions,
      selectValue: defaultScope
    });
    if (!result) return;
    name = typeof result === 'object' ? result.value : result;
    if (typeof result === 'object' && result.selectValue) {
      const parts = String(result.selectValue).split('|');
      chosenScopeType = parts[0] || chosenScopeType;
      chosenScopeId = parts[1] || '';
    }
  } else {
    name = window.prompt(_ragKbScopeLabel(chosenScopeType, chosenScopeId) + ':', '');
  }
  if (name == null) return;
  const trimmed = String(name).trim();
  if (!trimmed) return;
  const visibilityMap = {
    member: 'private',
    team: 'team',
    project: 'project',
    organization: 'tenant'
  };
  const visibility = visibilityMap[chosenScopeType] || 'tenant';
  const params = new URLSearchParams();
  if (chosenScopeType) params.set('scope', chosenScopeType);
  if (chosenScopeId) params.set('scope_id', chosenScopeId);
  const qs = params.toString();
  try {
    const data = await api('/api/rag/kb' + (qs ? '?' + qs : ''), {
      method: 'POST',
      body: JSON.stringify({ name: trimmed, visibility: visibility })
    });
    const apiErr = _ragKbApiError(data);
    if (apiErr) throw apiErr;
    if (typeof showToast === 'function') showToast(_ragKbT('settings_rag_kb_created', 'Created'));
    await loadRagKbCatalog(true);
    if (typeof selectFirstRagKb === 'function') {
      selectFirstRagKb();
      if (typeof _setKbHeaderMode === 'function') _setKbHeaderMode('rag');
    }
  } catch (e) {
    if (typeof showToast === 'function') showToast(String(e.message || e));
  }
}

function _bindRagCatalogClicks() {
  const el = document.getElementById('ragCatalog');
  if (!el || el.dataset.ragBound === '1') return;
  el.dataset.ragBound = '1';
  el.addEventListener('click', function (ev) {
    const createBtn = ev.target && ev.target.closest ? ev.target.closest('[data-rag-kb-create]') : null;
    if (createBtn) {
      createRagKbForScope(createBtn.getAttribute('data-rag-kb-create') || 'organization', '');
      return;
    }
    const btn = ev.target && ev.target.closest ? ev.target.closest('[data-rag-kb-id]') : null;
    if (!btn) return;
    selectRagKb(btn.getAttribute('data-rag-kb-id'));
  });
}

if (typeof window !== 'undefined') {
  window.loadRagKbCatalog = loadRagKbCatalog;
  window.renderRagKbCatalog = renderRagKbCatalog;
  window.selectRagKb = selectRagKb;
  window.selectFirstRagKb = selectFirstRagKb;
  window.uploadSelectedRagKbDocument = uploadSelectedRagKbDocument;
  window.deleteRagKbDocument = deleteRagKbDocument;
  window.showSelectedRagKbStats = showSelectedRagKbStats;
  window.deleteSelectedRagKb = deleteSelectedRagKb;
  window.createRagKbForCurrentScope = createRagKbForCurrentScope;
  window.createRagKbForScope = createRagKbForScope;
}

_bindRagCatalogClicks();
