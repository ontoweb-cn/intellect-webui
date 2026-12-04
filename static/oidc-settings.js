/** Settings → Auth Services → OIDC group (multi-provider). */

var _oidcProviders = [];
var _oidcEditingId = null;

function _oidcText(key, fallback) {
  var value = '';
  try { value = typeof t === 'function' ? t(key) : ''; } catch (e) { value = ''; }
  // t() 在缺键时返回 key 本身，此时应回退到 fallback，避免页面出现原始 i18n 键
  return (value && value !== key) ? value : (fallback || key);
}

function _oidcEsc(value) {
  if (typeof esc === 'function') return esc(value == null ? '' : String(value));
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function _oidcCallbackUri() {
  try {
    return new URL('api/members/oauth/callback', document.baseURI || window.location.href).href;
  } catch (e) {
    return '';
  }
}

function _oidcIsOidc(p) {
  return p && p.auth_flow === 'oidc_discovery' && (p.usage || 'login') === 'login';
}

async function loadOIDCSettings() {
  var container = document.getElementById('oidcSettingsCard');
  if (!container) return;
  container.innerHTML = '<div style="padding:12px;color:var(--muted)">' +
    _oidcEsc(_oidcText('loading', 'Loading...')) + '</div>';
  try {
    var res = await api('/api/oauth/providers');
    _oidcProviders = ((res && res.providers) || []).filter(_oidcIsOidc);
  } catch (e) {
    _oidcProviders = [];
  }
  renderOIDCSettings();
}

function _oidcStatus(p) {
  if (!p.has_client_id) return { label: _oidcText('oidc_status_not_configured', 'Not configured'), cls: 'oauth-disconnected' };
  if (!p.has_client_secret) return { label: _oidcText('oidc_status_missing_secret', 'Missing secret'), cls: 'oauth-disconnected' };
  if (!p.authorize_url || !p.token_url) return { label: _oidcText('oidc_status_not_ready', 'Not ready'), cls: 'oauth-disconnected' };
  return { label: _oidcText('oidc_status_ready', 'Ready'), cls: 'oauth-connected' };
}

function renderOIDCSettings() {
  var container = document.getElementById('oidcSettingsCard');
  if (!container) return;
  var enabledCount = _oidcProviders.filter(function (p) { return !!p.enabled; }).length;
  var html = '<div class="oidc-card">';
  html += '<div class="settings-section-head" style="margin-bottom:8px">';
  html += '<div><div class="settings-section-title">' + _oidcEsc(_oidcText('oidc_group_title', 'OIDC / 企业单点登录')) + '</div>';
  html += '<div class="settings-section-meta">' + _oidcEsc(_oidcText('oidc_group_meta', '管理多个 OIDC 身份提供商；每个 Provider 可独立启用。')) + '</div></div>';
  html += '<button class="sm-btn" onclick="showOIDCForm(null)" style="padding:6px 12px;white-space:nowrap">' +
    _oidcEsc(_oidcText('oidc_provider_add', '+ Add OIDC Provider')) + '</button>';
  html += '</div>';
  html += '<div class="oidc-summary">' + _oidcEsc(
    _oidcText('oidc_summary', '已启用 {n} 个 OIDC 登录入口').replace('{n}', String(enabledCount))
  ) + '</div>';
  html += '<div class="oidc-redirect"><span>' + _oidcEsc(_oidcText('oidc_redirect_uri', 'Redirect URI')) + ':</span> <code>' +
    _oidcEsc(_oidcCallbackUri()) + '</code> <button class="sm-btn" onclick="_copyOIDCRedirect()">' +
    _oidcEsc(_oidcText('oidc_copy', 'Copy')) + '</button></div>';

  if (!_oidcProviders.length) {
    html += '<div class="oidc-empty">' + _oidcEsc(_oidcText('oidc_provider_empty', '尚未配置 OIDC Provider。')) + '</div>';
  } else {
    _oidcProviders.forEach(function (p) { html += _oidcProviderCard(p); });
  }
  html += '<div id="oidc-provider-form"></div>';
  html += '</div>';
  container.innerHTML = html;
}

function _oidcProviderCard(p) {
  var status = _oidcStatus(p);
  var enabled = !!p.enabled;
  var html = '<div class="oidc-provider-row">';
  html += '<div class="oidc-provider-main">';
  html += '<div class="oidc-provider-name">' + _oidcEsc(p.name || p.id) + '</div>';
  html += '<div class="oidc-provider-meta">' + _oidcEsc(p.issuer || p.oidc_discovery_url || '—') + '</div>';
  html += '<div class="oidc-provider-badges">';
  html += '<span class="oauth-badge ' + status.cls + '">' + _oidcEsc(status.label) + '</span>';
  html += '<span class="oauth-badge ' + (enabled ? 'oauth-connected' : 'oauth-disconnected') + '">' +
    _oidcEsc(enabled ? _oidcText('oidc_enabled', 'Enabled') : _oidcText('oidc_disabled', 'Disabled')) + '</span>';
  if (p.client_source === 'dcr') {
    html += '<span class="oauth-badge">DCR</span>';
  }
  html += '</div></div>';
  html += '<div class="oidc-provider-actions">';
  html += '<button class="sm-btn" onclick="toggleOIDCProvider(\'' + _oidcEsc(p.id) + '\',' + (enabled ? 'false' : 'true') + ')">' +
    _oidcEsc(enabled ? _oidcText('oidc_disable', 'Disable') : _oidcText('oidc_enable', 'Enable')) + '</button>';
  html += '<button class="sm-btn" onclick="showOIDCForm(\'' + _oidcEsc(p.id) + '\')">' + _oidcEsc(_oidcText('edit', 'Edit')) + '</button>';
  html += '<button class="sm-btn" onclick="resolveOIDCProvider(\'' + _oidcEsc(p.id) + '\')">' + _oidcEsc(_oidcText('oidc_resolve', '重新解析')) + '</button>';
  html += '<button class="sm-btn provider-card-btn-danger" onclick="deleteOIDCProvider(\'' + _oidcEsc(p.id) + '\')">' + _oidcEsc(_oidcText('delete', 'Delete')) + '</button>';
  html += '</div></div>';
  return html;
}

function _oidcField(label, id, value, type, placeholder) {
  return '<div><label class="oidc-field-label">' + _oidcEsc(label) + '</label>' +
    '<input id="' + id + '" type="' + (type || 'text') + '" value="' + _oidcEsc(value || '') +
    '" placeholder="' + _oidcEsc(placeholder || '') + '" class="oidc-input"></div>';
}

function _oidcCheck(label, id, checked) {
  return '<label class="oidc-check"><input id="' + id + '" type="checkbox"' + (checked ? ' checked' : '') + '> ' +
    _oidcEsc(label) + '</label>';
}

function showOIDCForm(id) {
  var container = document.getElementById('oidc-provider-form');
  if (!container) return;
  var p = null;
  if (id) {
    for (var i = 0; i < _oidcProviders.length; i++) {
      if (_oidcProviders[i].id === id) { p = _oidcProviders[i]; break; }
    }
  }
  _oidcEditingId = p ? p.id : null;
  var rm = (p && p.role_mapping) || {};
  var rules = (rm.rules || []).map(function (r) { return r.group + ':' + r.role; }).join('\n');
  var html = '<div class="oidc-form">';
  html += '<div class="oidc-form-title">' + _oidcEsc(p ? _oidcText('oidc_edit_title', '编辑 OIDC Provider') : _oidcText('oidc_add_title', '添加 OIDC Provider')) + '</div>';
  html += '<div class="oidc-grid">';
  html += _oidcField(_oidcText('oidc_field_id', 'Provider ID'), 'oidc-f-id', p ? p.id : '', 'text', 'corp-okta');
  html += _oidcField(_oidcText('oidc_field_name', 'Display Name'), 'oidc-f-name', p ? p.name : '', 'text', '公司 SSO');
  html += _oidcField(_oidcText('oidc_field_issuer', 'Issuer'), 'oidc-f-issuer', p ? p.issuer : '', 'text', 'https://ai.example.edu/auth');
  html += _oidcField(_oidcText('oidc_field_discovery', 'Discovery URL'), 'oidc-f-discovery', p ? p.oidc_discovery_url : '', 'text', '自动推导');
  html += _oidcField(_oidcText('oidc_field_client_id', 'Client ID'), 'oidc-f-client-id', '', 'text', p && p.has_client_id ? _oidcText('oidc_configured_keep', '已配置，留空保持不变') : '');
  html += _oidcField(_oidcText('oidc_field_client_secret', 'Client Secret'), 'oidc-f-client-secret', '', 'password', p && p.has_client_secret ? _oidcText('oidc_secret_keep', '留空保持不变') : '');
  html += _oidcField(_oidcText('oidc_field_scopes', 'Scopes'), 'oidc-f-scopes', p && p.scopes ? p.scopes.join(' ') : 'openid profile email', 'text', 'openid profile email');
  html += _oidcField(_oidcText('oidc_field_claim_sub', 'sub Claim'), 'oidc-f-claim-sub', p ? p.claim_sub : 'sub');
  html += _oidcField(_oidcText('oidc_field_claim_email', 'email Claim'), 'oidc-f-claim-email', p ? p.claim_email : 'email');
  html += _oidcField(_oidcText('oidc_field_claim_name', 'name Claim'), 'oidc-f-claim-name', p ? p.claim_name : 'name');
  html += _oidcField(_oidcText('oidc_field_claim_username', 'username Claim'), 'oidc-f-claim-username', p ? p.claim_username : 'unified_id');
  html += _oidcField(_oidcText('oidc_field_claim_groups', 'groups Claim'), 'oidc-f-claim-groups', p ? p.claim_groups : 'groups');
  html += '</div>';
  html += '<div><label class="oidc-field-label">' + _oidcEsc(_oidcText('oidc_field_redirect_uris', '回调白名单（每行一个，留空不修改）')) + '</label>';
  html += '<textarea id="oidc-f-redirect-uris" class="oidc-input" rows="3" placeholder="https://ai.example.edu/api/bff/auth/oauth/callback">' + _oidcEsc(((p && p.redirect_uris) || []).join('\n')) + '</textarea></div>';
  html += '<div class="oidc-check-row">' + _oidcCheck(_oidcText('oidc_pkce', 'PKCE (S256)'), 'oidc-f-pkce', !p || p.pkce !== false) +
    _oidcCheck(_oidcText('oidc_allow_private', '允许私网 IdP'), 'oidc-f-private', !!(p && p.allow_private_network)) +
    _oidcCheck(_oidcText('oidc_verify_tls', '校验 TLS 证书'), 'oidc-f-verify-tls', !p || p.verify_tls !== false) + '</div>';
  html += '<div class="oidc-grid">';
  html += _oidcField(_oidcText('oidc_field_auth_method', 'Token 端点认证'), 'oidc-f-auth-method', p ? p.token_endpoint_auth_method : 'client_secret_basic', 'text', 'client_secret_basic');
  html += _oidcField(_oidcText('oidc_field_ca_bundle', '自定义 CA（路径）'), 'oidc-f-ca-bundle', p ? (p.tenant_config && p.tenant_config.ca_bundle) || '' : '');
  html += '</div>';
  html += '<div class="oidc-role-map">';
  html += '<div class="oidc-form-title">' + _oidcEsc(_oidcText('oidc_role_mapping', '角色映射（groups → 成员角色）')) + '</div>';
  html += _oidcCheck(_oidcText('oidc_role_enable', '启用角色映射'), 'oidc-f-role-enabled', !!rm.enabled);
  html += '<div class="oidc-grid">';
  html += _oidcField(_oidcText('oidc_role_default', '默认角色'), 'oidc-f-role-default', rm.default_role || 'member', 'text', 'member');
  html += _oidcField(_oidcText('oidc_role_missing', '无 groups 时'), 'oidc-f-role-missing', rm.on_missing_groups || 'keep', 'text', 'keep / default');
  html += '</div>';
  html += _oidcCheck(_oidcText('oidc_role_allow_owner', '允许映射 owner（高风险）'), 'oidc-f-role-allow-owner', !!rm.allow_owner);
  html += '<div><label class="oidc-field-label">' + _oidcEsc(_oidcText('oidc_role_rules', '规则：每行 group:role')) + '</label>';
  html += '<textarea id="oidc-f-role-rules" class="oidc-input" rows="4" placeholder="intellect-admins:admin">' + _oidcEsc(rules) + '</textarea></div>';
  html += '</div>';
  html += '<div id="oidc-discovery-result" class="oidc-result"></div>';
  html += '<div class="oidc-form-actions">';
  html += '<button class="sm-btn" onclick="testOIDCDiscovery()">' + _oidcEsc(_oidcText('oidc_test', '测试 Discovery')) + '</button>';
  html += '<button class="sm-btn" onclick="toggleOIDCConfigSheet()">' + _oidcEsc(_oidcText('oidc_config_sheet', '接入配置单')) + '</button>';
  html += '<button class="sm-btn" onclick="hideOIDCForm()">' + _oidcEsc(_oidcText('cancel', 'Cancel')) + '</button>';
  html += '<button class="sm-btn" style="background:var(--accent);color:#fff" onclick="saveOIDCProvider()">' + _oidcEsc(_oidcText('save', 'Save')) + '</button>';
  html += '</div><div id="oidc-config-sheet" class="oidc-result" style="display:none"></div>';
  html += '</div>';
  container.innerHTML = html;
  if (p) {
    var idInput = document.getElementById('oidc-f-id');
    if (idInput) { idInput.readOnly = true; idInput.style.opacity = '0.7'; }
  }
  container.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function hideOIDCForm() {
  var container = document.getElementById('oidc-provider-form');
  if (container) container.innerHTML = '';
  _oidcEditingId = null;
}

function _oidcFormBody() {
  var val = function (id) {
    var el = document.getElementById(id);
    return el ? String(el.value || '').trim() : '';
  };
  var checked = function (id) {
    var el = document.getElementById(id);
    return !!(el && el.checked);
  };
  var scopes = val('oidc-f-scopes').split(/\s+/).filter(Boolean);
  var rules = [];
  val('oidc-f-role-rules').split('\n').forEach(function (line) {
    var idx = line.lastIndexOf(':');
    if (idx <= 0) return;
    var group = line.slice(0, idx).trim();
    var role = line.slice(idx + 1).trim().toLowerCase();
    if (group && ['owner', 'admin', 'member', 'guest'].indexOf(role) >= 0) {
      rules.push({ group: group, role: role });
    }
  });
  var body = {
    name: val('oidc-f-name'),
    issuer: val('oidc-f-issuer'),
    discovery_url: val('oidc-f-discovery'),
    scopes: scopes,
    pkce: checked('oidc-f-pkce'),
    claim_sub: val('oidc-f-claim-sub') || 'sub',
    claim_email: val('oidc-f-claim-email') || 'email',
    claim_name: val('oidc-f-claim-name') || 'name',
    claim_username: val('oidc-f-claim-username') || 'unified_id',
    claim_groups: val('oidc-f-claim-groups') || 'groups',
    allow_private_network: checked('oidc-f-private'),
    verify_tls: checked('oidc-f-verify-tls'),
    ca_bundle: val('oidc-f-ca-bundle'),
    token_endpoint_auth_method: val('oidc-f-auth-method') || 'client_secret_basic',
    role_mapping: {
      enabled: checked('oidc-f-role-enabled'),
      default_role: val('oidc-f-role-default') || 'member',
      on_missing_groups: val('oidc-f-role-missing') || 'keep',
      allow_owner: checked('oidc-f-role-allow-owner'),
      rules: rules
    }
  };
  var clientId = val('oidc-f-client-id');
  if (clientId) body.client_id = clientId;
  var secret = val('oidc-f-client-secret');
  if (secret) body.client_secret = secret;
  // 回调白名单：留空表示不修改（PUT 为整体替换，空数组会清空网关白名单）
  var redirectUris = val('oidc-f-redirect-uris').split('\n')
    .map(function (line) { return line.trim(); })
    .filter(Boolean);
  if (redirectUris.length) body.redirect_uris = redirectUris;
  return body;
}

function _oidcDiscoveryBody() {
  return {
    issuer: (document.getElementById('oidc-f-issuer') || {}).value || '',
    discovery_url: (document.getElementById('oidc-f-discovery') || {}).value || '',
    allow_private_network: !!((document.getElementById('oidc-f-private') || {}).checked),
    verify_tls: !!((document.getElementById('oidc-f-verify-tls') || {}).checked),
    ca_bundle: (document.getElementById('oidc-f-ca-bundle') || {}).value || ''
  };
}

async function testOIDCDiscovery() {
  var out = document.getElementById('oidc-discovery-result');
  if (out) out.textContent = _oidcText('oidc_testing', '解析中...');
  try {
    var res = await api('/api/oauth/providers/discovery-preview', {
      method: 'POST', body: JSON.stringify(_oidcDiscoveryBody())
    });
    var endpoints = res.endpoints || {};
    var lines = [
      'issuer: ' + (res.issuer || ''),
      'authorize: ' + (endpoints.authorization_endpoint || ''),
      'token: ' + (endpoints.token_endpoint || ''),
      'userinfo: ' + (endpoints.userinfo_endpoint || ''),
      'jwks: ' + (endpoints.jwks_uri || ''),
      'end_session: ' + (endpoints.end_session_endpoint || ''),
      'warnings: ' + ((res.warnings || []).join(', ') || 'none')
    ];
    if (out) out.textContent = lines.join('\n');
  } catch (e) {
    if (out) out.textContent = (e && e.message) || String(e);
  }
}

function toggleOIDCConfigSheet() {
  var sheet = document.getElementById('oidc-config-sheet');
  if (!sheet) return;
  if (sheet.style.display === 'block') { sheet.style.display = 'none'; return; }
  var body = _oidcFormBody();
  var app = {
    owner: 'admin',
    name: body.name || 'intellect-team',
    displayName: body.name || 'Intellect Team',
    clientId: body.client_id || 'ia-intellect-team',
    clientSecret: '<通过安全渠道填写>',
    grantTypes: ['authorization_code'],
    redirectUris: [_oidcCallbackUri()],
    tokenFormat: 'JWT',
    tokenFields: [],
    scopes: (body.scopes || ['openid', 'profile', 'email']).map(function (s) { return { name: s }; }),
    expireInHours: 8,
    cert: 'cert-built-in',
    tokenSigningMethod: 'RS256',
    isShared: false
  };
  sheet.textContent = JSON.stringify(app, null, 2) + '\n\n' +
    _oidcText('oidc_config_sheet_hint', '请在 intellect-auth 目标组织创建应用，并把上面的 Redirect URI 原样登记。');
  sheet.style.display = 'block';
}

async function saveOIDCProvider() {
  var body = _oidcFormBody();
  if (!body.name) {
    if (typeof showToast === 'function') showToast(_oidcText('oidc_err_name', '请填写显示名称'), 3000);
    return;
  }
  try {
    if (_oidcEditingId) {
      await api('/api/oauth/providers/' + encodeURIComponent(_oidcEditingId), {
        method: 'PUT', body: JSON.stringify(body)
      });
    } else {
      body.id = ((document.getElementById('oidc-f-id') || {}).value || '').trim();
      body.auth_flow = 'oidc_discovery';
      body.usage = 'login';
      body.enabled = false;
      await api('/api/oauth/providers', { method: 'POST', body: JSON.stringify(body) });
    }
    if (typeof showToast === 'function') showToast(_oidcText('oidc_saved', '已保存'), 2000);
    hideOIDCForm();
    await loadOIDCSettings();
  } catch (e) {
    if (typeof showToast === 'function') showToast((e && e.message) || String(e), 4000);
  }
}

async function toggleOIDCProvider(id, enabled) {
  try {
    await api('/api/oauth/providers/' + encodeURIComponent(id), {
      method: 'PUT', body: JSON.stringify({ enabled: !!enabled })
    });
    await loadOIDCSettings();
  } catch (e) {
    if (typeof showToast === 'function') showToast((e && e.message) || String(e), 3000);
  }
}

async function resolveOIDCProvider(id) {
  try {
    var res = await api('/api/oauth/providers/' + encodeURIComponent(id) + '/resolve', {
      method: 'POST', body: '{}'
    });
    var endpoints = res.endpoints || {};
    if (typeof showToast === 'function') {
      showToast('JWKS: ' + (endpoints.jwks_uri || '—') + '\nToken: ' + (endpoints.token_endpoint || '—'), 4000);
    }
    await loadOIDCSettings();
  } catch (e) {
    if (typeof showToast === 'function') showToast((e && e.message) || String(e), 4000);
  }
}

async function deleteOIDCProvider(id) {
  var ok = typeof showConfirmDialog === 'function'
    ? await showConfirmDialog({
        title: _oidcText('oidc_delete_title', '删除 OIDC Provider'),
        message: _oidcText('oidc_delete_msg', '删除后该登录入口立即失效，确认继续？'),
        confirmLabel: _oidcText('delete', 'Delete'), danger: true, focusCancel: true
      })
    : confirm('Delete OIDC provider ' + id + '?');
  if (!ok) return;
  try {
    await api('/api/oauth/providers/' + encodeURIComponent(id), { method: 'DELETE' });
    await loadOIDCSettings();
  } catch (e) {
    if (typeof showToast === 'function') showToast((e && e.message) || String(e), 3000);
  }
}

function _copyOIDCRedirect() {
  var value = _oidcCallbackUri();
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(value).then(function () {
      if (typeof showToast === 'function') showToast(_oidcText('oidc_copied', '已复制'), 1500);
    });
    return;
  }
  if (typeof showToast === 'function') showToast(value, 3000);
}
