// ── D-03 WebUI status bar (composer footer status/metrics) ──────────────────
// Field contract mirrors `display.status_bar.fields` (CLI/TUI):
//   * [] / unset => default set; non-empty => filter only, fixed order;
//   * unknown/unsupported fields are preserved in storage but not rendered;
//   * total_tokens / git_branch are opt-in (only when explicitly listed);
//   * member preferences live in the member profile (not settings.json).
(() => {
  const STATUS_BAR_FIELD_ORDER = [
    'model', 'total_tokens', 'duration', 'context_pct', 'cache_hit',
    'tps', 'latency', 'context_detail', 'bg_tasks', 'queue_depth',
    'git_branch',
  ];
  const STATUS_BAR_SUPPORTED_FIELDS = STATUS_BAR_FIELD_ORDER.slice();
  const STATUS_BAR_DEFAULT_FIELDS = [
    'model', 'duration', 'context_pct', 'cache_hit', 'tps', 'latency',
    'context_detail', 'bg_tasks', 'queue_depth',
  ];
  const STATUS_BAR_OPT_IN_FIELDS = ['total_tokens', 'git_branch'];
  const STATUS_BAR_METRIC_FIELDS = [
    'total_tokens', 'duration', 'cache_hit', 'tps', 'latency', 'git_branch',
  ];
  const STATUS_BAR_DELEGATED_FIELDS = [
    'model', 'context_pct', 'context_detail', 'bg_tasks', 'queue_depth',
  ];
  const STATUS_BAR_LS_KEY = 'intellect-webui-status-bar-fields';
  const STATUS_BAR_FIELD_LABELS = {
    model: 'Model',
    total_tokens: 'Total tokens',
    duration: 'Duration',
    context_pct: 'Context usage',
    cache_hit: 'Cache hit',
    tps: 'Throughput',
    latency: 'Latency',
    context_detail: 'Context detail',
    bg_tasks: 'Background tasks',
    queue_depth: 'Queued messages',
    git_branch: 'Git branch',
  };

  let _statusBarSavedFields = [];
  let _statusBarEffectiveFields = STATUS_BAR_DEFAULT_FIELDS.slice();
  let _statusBarSource = 'default';
  let _statusBarPrefsLoaded = false;
  let _statusBarInitPromise = null;
  let _statusBarRenderScheduled = false;
  let _statusBarFallbackStartSec = null;
  let _statusBarDurationTimer = null;
  let _statusBarGitBranchCache = { key: '', branch: '', ts: 0, loadingKey: '' };
  let _statusBarSavePromise = null;
  let _statusBarPendingSave = null;
  let _statusBarConfirmedState = null;

  function _statusBarT(key, fallback, ...args) {
    if (typeof t === 'function') {
      try {
        const v = t(key, ...args);
        if (v !== undefined && v !== null && v !== key) return String(v);
      } catch (_) { /* fall through */ }
    }
    let text = String(fallback == null ? key : fallback);
    args.forEach((arg, idx) => {
      text = text.split('{' + idx + '}').join(String(arg));
    });
    return text;
  }

  function _statusBarFieldLabel(field) {
    return _statusBarT(
      'status_field_' + field,
      STATUS_BAR_FIELD_LABELS[field] || field,
    );
  }

  function _statusBarNormalizeFields(raw) {
    const set = new Set(Array.isArray(raw) ? raw : []);
    return STATUS_BAR_FIELD_ORDER.filter((field) => set.has(field));
  }

  function _statusBarState() {
    return {
      savedFields: _statusBarSavedFields.slice(),
      effectiveFields: _statusBarEffectiveFields.slice(),
      source: _statusBarSource,
      prefsLoaded: _statusBarPrefsLoaded,
    };
  }

  function _statusBarFieldOn(field) {
    return _statusBarEffectiveFields.indexOf(field) !== -1;
  }

  function _statusBarUsage() {
    try {
      return (typeof S !== 'undefined' && S && S.lastUsage) ? S.lastUsage : {};
    } catch (_) { return {}; }
  }

  function _statusBarMetering() {
    try {
      return (typeof S !== 'undefined' && S && S.lastMetering) ? S.lastMetering : {};
    } catch (_) { return {}; }
  }

  function _statusBarFmtTokens(n) {
    const value = Number(n);
    if (!Number.isFinite(value) || value <= 0) return '0';
    if (typeof _fmtTokens === 'function') {
      try { return _fmtTokens(value); } catch (_) { /* fall through */ }
    }
    if (value >= 1e6) return (value / 1e6).toFixed(1) + 'M';
    if (value >= 1e3) return (value / 1e3).toFixed(1) + 'k';
    return String(Math.round(value));
  }

  function _statusBarContextInfo() {
    const usage = _statusBarUsage();
    const postCompression = Number(usage.post_compression_context_tokens_estimate) || 0;
    const lastPrompt = Number(usage.last_prompt_tokens) || 0;
    const promptTok = postCompression > 0 ? postCompression : lastPrompt;
    const ctxWindow = Number(usage.context_length) || (128 * 1024);
    const pct = promptTok > 0
      ? Math.min(100, Math.round((promptTok / ctxWindow) * 100))
      : null;
    return { promptTok, ctxWindow, pct, hasPrompt: promptTok > 0 };
  }

  function _statusBarFormatLatency(ms) {
    if (ms === null || ms === undefined || ms === '') return '';
    const n = Number(ms);
    if (!Number.isFinite(n) || n < 0) return '';
    if (n < 1000) {
      return _statusBarT('status_latency_ms_fmt', '{0} ms', Math.round(n));
    }
    return _statusBarT('status_latency_s_fmt', '{0} s', (n / 1000).toFixed(1));
  }

  function _statusBarFormatTps(tps) {
    const n = Number(tps);
    if (!Number.isFinite(n) || n <= 0) return '';
    const num = n >= 100 ? String(Math.round(n)) : n.toFixed(1);
    return _statusBarT('status_tps_fmt', '{0} tok/s', num);
  }

  function _statusBarFormatDuration(seconds) {
    const n = Number(seconds);
    if (!Number.isFinite(n) || n < 0) return '';
    const total = Math.floor(n);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const mm = String(m).padStart(2, '0');
    const ss = String(s).padStart(2, '0');
    return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
  }

  function _statusBarSessionElapsedSeconds() {
    let start = null;
    try {
      if (typeof S !== 'undefined' && S && S.session) {
        const created = Number(S.session.created_at);
        if (Number.isFinite(created) && created > 0) start = created;
      }
    } catch (_) { /* ignore */ }
    if (start == null) {
      if (_statusBarFallbackStartSec == null) {
        _statusBarFallbackStartSec = Date.now() / 1000;
      }
      start = _statusBarFallbackStartSec;
    }
    return Math.max(0, Math.floor((Date.now() / 1000) - start));
  }

  function _statusBarCurrentSessionKey() {
    try {
      if (typeof S === 'undefined' || !S || !S.session) return '';
      return String(S.session.session_id || '') + '|' + String(S.session.workspace || '');
    } catch (_) { return ''; }
  }

  function _statusBarGitBranchForCurrentSession() {
    const key = _statusBarCurrentSessionKey();
    if (!key) return '';
    if (_statusBarGitBranchCache.key !== key) {
      _statusBarEnsureGitBranch();
      return '';
    }
    if (Date.now() - (_statusBarGitBranchCache.ts || 0) >= 60000) {
      _statusBarEnsureGitBranch();
    }
    return _statusBarGitBranchCache.branch || '';
  }

  async function _statusBarEnsureGitBranch() {
    if (!_statusBarFieldOn('git_branch')) return;
    if (typeof api !== 'function') return;
    const key = _statusBarCurrentSessionKey();
    if (!key) return;
    const now = Date.now();
    if (_statusBarGitBranchCache.key === key &&
        (now - (_statusBarGitBranchCache.ts || 0)) < 60000) return;
    if (_statusBarGitBranchCache.loadingKey === key) return;
    let sid = '';
    try { sid = String(S.session.session_id || ''); } catch (_) { sid = ''; }
    if (!sid) return;
    _statusBarGitBranchCache.loadingKey = key;
    let branch = '';
    try {
      const data = await api(
        '/api/git-info?session_id=' + encodeURIComponent(sid),
        { noAuthRedirect: true },
      );
      branch = (data && data.git && data.git.branch) ? String(data.git.branch) : '';
    } catch (_) {
      branch = '';
    }
    _statusBarGitBranchCache = { key, branch, ts: Date.now(), loadingKey: '' };
    _scheduleStatusBarRender();
  }

  function _statusBarBgTaskCount() {
    try {
      if (typeof _bgActiveTasks !== 'undefined' && _bgActiveTasks && typeof _bgActiveTasks.size === 'number') {
        return _bgActiveTasks.size;
      }
    } catch (_) { /* ignore */ }
    return 0;
  }

  function _statusBarQueueDepth() {
    try {
      const n = Number(window._statusBarQueueDepth || 0);
      return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
    } catch (_) { return 0; }
  }

  function _statusBarFieldValue(field) {
    const usage = _statusBarUsage();
    const metering = _statusBarMetering();
    switch (field) {
      case 'model': {
        let model = '';
        try {
          model = (typeof S !== 'undefined' && S && S.session && S.session.model)
            || (typeof document !== 'undefined' && document.getElementById
              ? String((document.getElementById('modelSelect') || {}).value || '')
              : '')
            || (typeof window !== 'undefined' && window._defaultModel)
            || '';
        } catch (_) { model = ''; }
        return model ? String(model) : '';
      }
      case 'context_pct': {
        const ctx = _statusBarContextInfo();
        return ctx.pct == null ? '' : String(ctx.pct) + '%';
      }
      case 'context_detail': {
        const ctx = _statusBarContextInfo();
        const totalTok = (Number(usage.input_tokens) || 0) + (Number(usage.output_tokens) || 0);
        if (!ctx.hasPrompt && totalTok <= 0) return '';
        const parts = [];
        if (ctx.hasPrompt) {
          parts.push(_statusBarFmtTokens(ctx.promptTok) + ' / ' + _statusBarFmtTokens(ctx.ctxWindow));
        } else {
          parts.push(_statusBarFmtTokens(totalTok) + ' tok');
        }
        const cost = Number(usage.estimated_cost) || 0;
        if (cost > 0) {
          parts.push('$' + (cost < 0.01 ? cost.toFixed(4) : cost.toFixed(2)));
        }
        if (usage.cache_hit_percent != null && Number.isFinite(Number(usage.cache_hit_percent))) {
          parts.push(_statusBarT(
            'status_cache_hit_fmt',
            'cache {0}%',
            Math.round(Number(usage.cache_hit_percent)),
          ));
        }
        return parts.join(' \u00b7 ');
      }
      case 'cache_hit': {
        let pct = null;
        if (typeof metering.cacheHitPercent === 'number' && Number.isFinite(metering.cacheHitPercent)) {
          pct = metering.cacheHitPercent;
        } else if (usage.cache_hit_percent != null && Number.isFinite(Number(usage.cache_hit_percent))) {
          pct = Number(usage.cache_hit_percent);
        }
        if (pct == null) return '';
        return _statusBarT('status_cache_hit_fmt', 'cache {0}%', Math.round(pct));
      }
      case 'tps': {
        let tps = null;
        if (typeof metering.tokensPerSec === 'number' && Number.isFinite(metering.tokensPerSec)) {
          tps = metering.tokensPerSec;
        } else if (typeof usage.tokens_per_sec === 'number' && Number.isFinite(usage.tokens_per_sec)) {
          tps = usage.tokens_per_sec;
        } else if (typeof usage.tps === 'number' && Number.isFinite(usage.tps)) {
          tps = usage.tps;
        }
        return _statusBarFormatTps(tps);
      }
      case 'latency': {
        let ms = null;
        if (typeof metering.latencyMs === 'number' && Number.isFinite(metering.latencyMs)) {
          ms = metering.latencyMs;
        } else if (usage.latency_ms != null && Number.isFinite(Number(usage.latency_ms))) {
          ms = Number(usage.latency_ms);
        }
        return _statusBarFormatLatency(ms);
      }
      case 'duration':
        return _statusBarFormatDuration(_statusBarSessionElapsedSeconds());
      case 'total_tokens': {
        const totalTok = (Number(usage.input_tokens) || 0) + (Number(usage.output_tokens) || 0);
        if (totalTok <= 0) return '';
        return _statusBarT('status_total_tokens_fmt', '{0} tok', _statusBarFmtTokens(totalTok));
      }
      case 'git_branch': {
        const branch = _statusBarGitBranchForCurrentSession();
        if (!branch) return '';
        return _statusBarT('status_git_branch_fmt', '\u2387 {0}', branch);
      }
      case 'bg_tasks': {
        const count = _statusBarBgTaskCount();
        if (count <= 0) return '';
        return _statusBarT('status_bg_tasks_fmt', '{0} bg', count);
      }
      case 'queue_depth': {
        const depth = _statusBarQueueDepth();
        if (depth <= 0) return '';
        return _statusBarT('status_queue_fmt', '{0} queued', depth);
      }
      default:
        return '';
    }
  }

  function _statusBarSetHidden(selector, hidden) {
    if (typeof document === 'undefined' || !document.querySelectorAll) return;
    try {
      document.querySelectorAll(selector).forEach((el) => {
        el.classList.toggle('composer-status-slot-hidden', !!hidden);
      });
    } catch (_) { /* ignore */ }
  }

  function _statusBarSetClass(selector, cls, on) {
    if (typeof document === 'undefined' || !document.querySelectorAll) return;
    try {
      document.querySelectorAll(selector).forEach((el) => {
        el.classList.toggle(cls, !!on);
      });
    } catch (_) { /* ignore */ }
  }

  function _statusBarApplySlotVisibility() {
    _statusBarSetHidden('.composer-model-wrap, #composerMobileModelAction', !_statusBarFieldOn('model'));
    _statusBarSetHidden('#ctxIndicatorWrap, #composerMobileContextAction', !_statusBarFieldOn('context_pct'));
    _statusBarSetHidden('#bgBadge', !_statusBarFieldOn('bg_tasks'));
    _statusBarSetHidden('#queuePill', !_statusBarFieldOn('queue_depth'));
    _statusBarSetClass('#ctxIndicatorWrap, #composerMobileContextAction', 'ctx-detail-off', !_statusBarFieldOn('context_detail'));
  }

  function _statusBarClear(el) {
    if (!el) return;
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function _statusBarRender() {
    if (typeof document === 'undefined' || !document.getElementById) return;
    const bar = document.getElementById('composerStatusBar');
    const explicit = _statusBarSource !== 'default';
    if (bar) {
      if (bar.classList) bar.classList.toggle('status-bar-explicit', explicit);
      _statusBarClear(bar);
      let shown = 0;
      STATUS_BAR_FIELD_ORDER.forEach((field) => {
        if (_statusBarEffectiveFields.indexOf(field) === -1) return;
        if (STATUS_BAR_METRIC_FIELDS.indexOf(field) === -1) {
          // context_detail normally lives inside the ctx tooltip; if context_pct
          // is hidden but detail is requested, surface detail as a metric so the
          // explicit field is never silently dropped.
          if (!(field === 'context_detail' && !_statusBarFieldOn('context_pct'))) return;
        }
        const value = _statusBarFieldValue(field);
        if (!value) return;
        const span = document.createElement('span');
        span.className = 'status-metric ' + (explicit ? 'status-explicit-field' : 'status-default-field');
        span.setAttribute('data-status-field', field);
        span.textContent = value;
        const label = _statusBarFieldLabel(field);
        span.setAttribute('aria-label', label + ': ' + value);
        span.title = label + ': ' + value;
        bar.appendChild(span);
        shown += 1;
      });
      if (shown > 0) {
        bar.hidden = false;
        bar.style.display = '';
      } else {
        bar.hidden = true;
        bar.style.display = 'none';
      }
    }

    const mobileSection = document.getElementById('composerMobileStatusSection');
    const mobileRows = document.getElementById('composerMobileStatusRows');
    if (mobileSection && mobileRows) {
      _statusBarClear(mobileRows);
      let count = 0;
      STATUS_BAR_FIELD_ORDER.forEach((field) => {
        if (_statusBarEffectiveFields.indexOf(field) === -1) return;
        const value = _statusBarFieldValue(field);
        if (!value) return;
        const row = document.createElement('div');
        row.className = 'composer-mobile-status-row';
        row.setAttribute('data-status-field', field);
        const label = document.createElement('span');
        label.className = 'composer-mobile-status-label';
        label.textContent = _statusBarFieldLabel(field);
        const val = document.createElement('span');
        val.className = 'composer-mobile-status-value';
        val.textContent = value;
        row.appendChild(label);
        row.appendChild(val);
        mobileRows.appendChild(row);
        count += 1;
      });
      mobileSection.style.display = count > 0 ? '' : 'none';
    }

    _statusBarSyncDurationTimer();
    if (_statusBarFieldOn('git_branch')) _statusBarEnsureGitBranch();
  }

  function _scheduleStatusBarRender() {
    if (_statusBarRenderScheduled) return;
    _statusBarRenderScheduled = true;
    const run = () => {
      _statusBarRenderScheduled = false;
      try { _statusBarRender(); } catch (_) { /* keep chat responsive */ }
    };
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(run);
    } else {
      setTimeout(run, 0);
    }
  }

  function _statusBarSyncDurationTimer() {
    const need = _statusBarFieldOn('duration');
    if (need && !_statusBarDurationTimer && typeof setInterval === 'function') {
      _statusBarDurationTimer = setInterval(() => {
        try {
          if (typeof document !== 'undefined' && document.hidden) return;
          _statusBarRender();
        } catch (_) { /* ignore */ }
      }, 1000);
    } else if (!need && _statusBarDurationTimer) {
      try { clearInterval(_statusBarDurationTimer); } catch (_) { /* ignore */ }
      _statusBarDurationTimer = null;
    }
  }

  function _resetStatusBarSessionState() {
    try {
      if (typeof S !== 'undefined' && S) S.lastMetering = {};
    } catch (_) { /* ignore */ }
    _statusBarFallbackStartSec = null;
    try { if (typeof window !== 'undefined') window._statusBarQueueDepth = 0; } catch (_) { /* ignore */ }
    _statusBarGitBranchCache = { key: '', branch: '', ts: 0, loadingKey: '' };
    _statusBarRender();
  }

  function _recordStatusBarMetering(d, activeSid) {
    if (!d || typeof d !== 'object') return;
    try {
      if (typeof S === 'undefined' || !S || !S.session) return;
      if (activeSid && d.session_id && d.session_id !== activeSid) return;
      const next = Object.assign({}, S.lastMetering || {});
      if (typeof d.cache_hit_rate === 'number' && Number.isFinite(d.cache_hit_rate)) {
        next.cacheHitPercent = Math.round(Math.max(0, Math.min(1, d.cache_hit_rate)) * 100);
      }
      if (typeof d.latency_ms === 'number' && Number.isFinite(d.latency_ms)) {
        next.latencyMs = d.latency_ms;
      }
      if (typeof d.tokens_per_sec === 'number' && Number.isFinite(d.tokens_per_sec)) {
        next.tokensPerSec = d.tokens_per_sec;
      }
      if (typeof d.context_tokens === 'number' && Number.isFinite(d.context_tokens)) {
        next.contextTokens = d.context_tokens;
      }
      if (d.usage && typeof d.usage === 'object') {
        if (d.usage.cache_hit_percent != null && Number.isFinite(Number(d.usage.cache_hit_percent))) {
          next.cacheHitPercent = Number(d.usage.cache_hit_percent);
        }
        if (d.usage.latency_ms != null && Number.isFinite(Number(d.usage.latency_ms))) {
          next.latencyMs = Number(d.usage.latency_ms);
        }
        if (d.usage.tokens_per_sec != null && Number.isFinite(Number(d.usage.tokens_per_sec))) {
          next.tokensPerSec = Number(d.usage.tokens_per_sec);
        }
      }
      S.lastMetering = next;
      _scheduleStatusBarRender();
    } catch (_) { /* ignore malformed events */ }
  }

  function _applyStatusBarPrefsPayload(payload, cacheOnly) {
    const display = payload && payload.display;
    const displaySb = display && display.status_bar;
    const rawSaved = Array.isArray(payload && payload.saved_fields)
      ? payload.saved_fields
      : (Array.isArray(displaySb && displaySb.fields) ? displaySb.fields : []);
    const saved = rawSaved.filter((x) => typeof x === 'string');
    let effective;
    if (payload && Array.isArray(payload.effective_fields)) {
      effective = _statusBarNormalizeFields(payload.effective_fields);
    } else if (saved.length) {
      effective = _statusBarNormalizeFields(saved);
    } else {
      effective = STATUS_BAR_DEFAULT_FIELDS.slice();
    }
    _statusBarSavedFields = saved;
    _statusBarEffectiveFields = effective;
    _statusBarSource = (payload && payload.source) || (saved.length ? 'member' : 'default');
    const profileKey = String((payload && payload.profile_key) || '');
    if (!cacheOnly) {
      try {
        localStorage.setItem(STATUS_BAR_LS_KEY, JSON.stringify({
          profile_key: profileKey,
          fields: saved,
          effective,
          source: _statusBarSource,
        }));
      } catch (_) { /* ignore */ }
      _statusBarConfirmedState = {
        saved: saved.slice(),
        effective: effective.slice(),
        source: _statusBarSource,
      };
    } else if (!_statusBarConfirmedState) {
      _statusBarConfirmedState = {
        saved: saved.slice(),
        effective: effective.slice(),
        source: _statusBarSource,
      };
    }
    _statusBarApplySlotVisibility();
    _statusBarRender();
    _statusBarRenderSettingsChips();
  }

  async function _statusBarCurrentProfileKey() {
    try {
      if (typeof _userProfileCache !== 'undefined' && _userProfileCache && _userProfileCache.profile_key) {
        return String(_userProfileCache.profile_key);
      }
    } catch (_) { /* ignore */ }
    try {
      if (typeof api === 'function') {
        const profile = await api('/api/user/profile', { noAuthRedirect: true });
        if (profile && profile.profile_key) return String(profile.profile_key);
      }
    } catch (_) { /* ignore */ }
    return '';
  }

  function _applyStatusBarConfirmedState() {
    const confirmed = _statusBarConfirmedState;
    if (!confirmed) return;
    _statusBarSavedFields = confirmed.saved.slice();
    _statusBarEffectiveFields = confirmed.effective.slice();
    _statusBarSource = confirmed.source;
    _statusBarApplySlotVisibility();
    _statusBarRender();
    _statusBarRenderSettingsChips();
  }

  function _clearStatusBarPrefsCache() {
    try { localStorage.removeItem(STATUS_BAR_LS_KEY); } catch (_) { /* ignore */ }
    _statusBarInitPromise = null;
  }

  function _initStatusBarPrefs(force) {
    if (_statusBarInitPromise && !force) return _statusBarInitPromise;
    _statusBarInitPromise = (async () => {
      try {
        if (typeof api !== 'function') throw new Error('api unavailable');
        const res = await api('/api/user/profile/preferences', { noAuthRedirect: true });
        _statusBarPrefsLoaded = true;
        _applyStatusBarPrefsPayload(res);
        return res;
      } catch (_) {
        let cached = null;
        try { cached = JSON.parse(localStorage.getItem(STATUS_BAR_LS_KEY) || 'null'); } catch (_) { cached = null; }
        const currentKey = await _statusBarCurrentProfileKey();
        const usableCache = cached && Array.isArray(cached.fields) && cached.profile_key &&
          currentKey && String(cached.profile_key) === currentKey;
        if (usableCache) {
          _applyStatusBarPrefsPayload({
            profile_key: cached.profile_key,
            saved_fields: cached.fields,
            effective_fields: _statusBarNormalizeFields(cached.fields),
            source: cached.source || (cached.fields.length ? 'member' : 'default'),
          }, true);
        } else {
          _applyStatusBarPrefsPayload({
            profile_key: currentKey,
            saved_fields: [],
            effective_fields: STATUS_BAR_DEFAULT_FIELDS.slice(),
            source: 'default',
          }, true);
        }
        _statusBarPrefsLoaded = true;
        return null;
      }
    })();
    return _statusBarInitPromise;
  }

  function saveStatusBarFields(fields) {
    const clean = (Array.isArray(fields) ? fields : []).filter((x) => typeof x === 'string');
    _statusBarPendingSave = clean;
    if (_statusBarSavePromise) return _statusBarSavePromise;
    _statusBarSavePromise = (async () => {
      let lastRes = null;
      try {
        while (_statusBarPendingSave !== null) {
          const toSave = _statusBarPendingSave;
          _statusBarPendingSave = null;
          const res = await api('/api/user/profile/preferences', {
            method: 'POST',
            body: JSON.stringify({ display: { status_bar: { fields: toSave } } }),
          });
          lastRes = res;
          // Only the response matching the latest queued state may replace UI state.
          if (_statusBarPendingSave === null) {
            _statusBarPrefsLoaded = true;
            _applyStatusBarPrefsPayload(res);
            _statusBarInitPromise = Promise.resolve(res);
          }
        }
        return lastRes;
      } catch (err) {
        _statusBarPendingSave = null;
        _applyStatusBarConfirmedState();
        if (typeof showToast === 'function') {
          try {
            showToast(_statusBarT('status_bar_save_failed', 'Could not save status bar preferences.'), 4000);
          } catch (_) { /* ignore */ }
        }
        throw err;
      } finally {
        _statusBarSavePromise = null;
      }
    })();
    return _statusBarSavePromise;
  }

  async function resetStatusBarFields() {
    try {
      await saveStatusBarFields([]);
    } catch (_) { /* toast already shown */ }
  }

  function _statusBarRenderSettingsChips() {
    if (typeof document === 'undefined' || !document.getElementById) return;
    const container = document.getElementById('statusBarFieldChips');
    if (!container) return;
    _statusBarClear(container);
    STATUS_BAR_SUPPORTED_FIELDS.forEach((field) => {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'tab-visibility-chip';
      const on = _statusBarFieldOn(field);
      if (!on) chip.classList.add('chip-off');
      chip.setAttribute('data-status-field', field);
      chip.setAttribute('role', 'switch');
      chip.setAttribute('aria-checked', on ? 'true' : 'false');
      chip.textContent = _statusBarFieldLabel(field);
      chip.onclick = () => { _toggleStatusBarFieldChip(field); };
      container.appendChild(chip);
    });
  }

  function _toggleStatusBarFieldChip(field) {
    let next;
    if (_statusBarSource === 'member' && _statusBarSavedFields.length) {
      // Preserve unknown/unsupported names stored by newer clients while
      // toggling a known field; backend sanitization keeps them in order.
      if (_statusBarSavedFields.indexOf(field) !== -1) {
        next = _statusBarSavedFields.filter((f) => f !== field);
      } else {
        next = _statusBarSavedFields.concat([field]);
      }
    } else {
      // First explicit save starts from the active (config/default) view.
      const current = _statusBarEffectiveFields.slice();
      if (current.indexOf(field) !== -1) next = current.filter((f) => f !== field);
      else next = current.concat([field]);
    }
    if (!_statusBarNormalizeFields(next).length) {
      if (typeof showToast === 'function') {
        try {
          showToast(
            _statusBarT('status_bar_min_one_field', 'Keep at least one field; use Reset to default to restore defaults.'),
            4000,
          );
        } catch (_) { /* ignore */ }
      }
      return;
    }
    // Optimistic local update keeps rapid chip clicks based on the latest state;
    // saveStatusBarFields serializes/coalesces POSTs and ignores stale replies.
    _statusBarSavedFields = next.slice();
    _statusBarEffectiveFields = _statusBarNormalizeFields(next);
    _statusBarSource = 'member';
    _statusBarApplySlotVisibility();
    _statusBarRender();
    _statusBarRenderSettingsChips();
    saveStatusBarFields(next).catch(() => {});
  }

  // Expose a small surface for static/DOM tests and boot wiring.
  const _statusBarExports = {
    order: STATUS_BAR_FIELD_ORDER,
    supportedFields: STATUS_BAR_SUPPORTED_FIELDS,
    defaultFields: STATUS_BAR_DEFAULT_FIELDS,
    optInFields: STATUS_BAR_OPT_IN_FIELDS,
    metricFields: STATUS_BAR_METRIC_FIELDS,
    delegatedFields: STATUS_BAR_DELEGATED_FIELDS,
    state: _statusBarState,
    normalizeFields: _statusBarNormalizeFields,
    applyPrefs: _applyStatusBarPrefsPayload,
    render: _statusBarRender,
    renderSettingsChips: _statusBarRenderSettingsChips,
    formatLatency: _statusBarFormatLatency,
    formatTps: _statusBarFormatTps,
    formatDuration: _statusBarFormatDuration,
    fieldValue: _statusBarFieldValue,
    recordMetering: _recordStatusBarMetering,
    resetSession: _resetStatusBarSessionState,
    toggleField: _toggleStatusBarFieldChip,
    save: saveStatusBarFields,
    reset: resetStatusBarFields,
    init: _initStatusBarPrefs,
    clearCache: _clearStatusBarPrefsCache,
  };
  const _statusBarGlobals = {
    _initStatusBarPrefs,
    _recordStatusBarMetering,
    _scheduleStatusBarRender,
    _resetStatusBarSessionState,
    resetStatusBarFields,
    _clearStatusBarPrefsCache,
  };
  const _statusBarTargets = [];
  if (typeof window !== 'undefined') _statusBarTargets.push(window);
  if (typeof globalThis !== 'undefined') _statusBarTargets.push(globalThis);
  _statusBarTargets.forEach((target) => {
    target._statusBar = _statusBarExports;
    Object.keys(_statusBarGlobals).forEach((name) => {
      target[name] = _statusBarGlobals[name];
    });
  });

  // Auto-init in a browser after DOM is ready (deferred script => usually
  // already interactive).  Skipped in headless/Node harnesses (no document).
  if (typeof window !== 'undefined' && typeof document !== 'undefined' &&
      typeof document.addEventListener === 'function' &&
      typeof window.addEventListener === 'function') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', () => {
        _initStatusBarPrefs().catch(() => {});
      });
    } else {
      setTimeout(() => { _initStatusBarPrefs().catch(() => {}); }, 0);
    }
    window.addEventListener('storage', (ev) => {
      if (ev && ev.key === STATUS_BAR_LS_KEY) {
        _statusBarInitPromise = null;
        _initStatusBarPrefs().catch(() => {});
      }
    });
  }
})();
