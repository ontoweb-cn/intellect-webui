/* Login page — single-user (WebUI password) vs multi-user (Member OAuth). */
document.addEventListener('DOMContentLoaded', function () {
  var I18N = window.__LOGIN_I18N__ || {};
  function L(key, fallback) {
    var v = I18N[key];
    return (v && String(v)) || fallback || '';
  }

  var errEl = document.getElementById('err');
  var singleEl = document.getElementById('login-single');
  var multiEl = document.getElementById('login-multi');
  var continueEl = document.getElementById('login-continue');
  var continueText = document.getElementById('login-continue-text');
  var continueBtn = document.getElementById('login-continue-btn');
  var form = document.getElementById('login-form');
  var pwInput = document.getElementById('pw');
  var localForm = document.getElementById('login-local-form');
  var localDevEl = document.getElementById('login-local-dev');
  var oauthHost = document.getElementById('login-oauth-providers');
  var inviteInput = document.getElementById('login-invite-code');
  var redeemBtn = document.getElementById('login-redeem-btn');
  var memberIdInput = document.getElementById('login-member-id');
  var localPwInput = document.getElementById('login-local-pw');

  var invalidPw = (form && form.getAttribute('data-invalid-pw')) || L('invalid_pw', 'Invalid password');
  var connFailed = (form && form.getAttribute('data-conn-failed')) || L('conn_failed', 'Connection failed');
  var loginSignedOut = false;

  function _loginApi(path) {
    return new URL(path, document.baseURI || window.location.href).href;
  }

  function showErr(msg) {
    if (!errEl) return;
    errEl.textContent = msg;
    errEl.style.display = 'block';
  }

  function hideErr() {
    if (errEl) errEl.style.display = 'none';
  }

  function _safeNextPath() {
    try {
      var raw = new URL(window.location.href).searchParams.get('next');
      if (!raw) return './';
      if (raw.charAt(0) !== '/') return './';
      if (raw.charAt(1) === '/' || raw.charAt(1) === '\\') return './';
      if (/[\x00-\x1f\x7f\s]/.test(raw)) return './';
      return raw;
    } catch (_) {
      return './';
    }
  }

  function _isSessionDeeplinkPath(path) {
    if (!path || path.indexOf('/session/') !== 0) return false;
    var tail = path.slice('/session/'.length).split('?')[0].replace(/^\/+|\/+$/g, '');
    if (!tail || tail === 'login' || tail === 'manifest.json' || tail === 'manifest.webmanifest') return false;
    if (tail.indexOf('static/') === 0) return false;
    return tail.indexOf('/') === -1;
  }

  function _clientIsLocalhost() {
    var h = window.location.hostname || '';
    return h === 'localhost' || h === '127.0.0.1' || h === '[::1]';
  }

  function _memberOAuthUrl(providerId) {
    var q = new URLSearchParams({
      provider: providerId,
      return_to: _safeNextPath(),
    });
    var invite = inviteInput && inviteInput.value.trim();
    if (invite) q.set('invite', invite);
    var mid = memberIdInput && memberIdInput.value.trim();
    if (mid) q.set('member_id', mid);
    return _loginApi('api/members/oauth/authorize?' + q.toString());
  }

  function renderOAuth(providers) {
    if (!oauthHost) return;
    oauthHost.innerHTML = '';
    if (!providers || !providers.length) {
      var p = document.createElement('p');
      p.className = 'hint';
      p.textContent = L('no_oauth_providers', 'No OAuth providers configured.');
      oauthHost.appendChild(p);
      return;
    }
    for (var i = 0; i < providers.length; i++) {
      var prov = providers[i];
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'oauth-btn';
      btn.textContent = prov.display_name || prov.id;
      btn.addEventListener('click', function (id) {
        return function () {
          window.location.href = _memberOAuthUrl(id);
        };
      }(prov.id));
      oauthHost.appendChild(btn);
    }
  }

  function showContinue(ctx) {
    if (!continueEl) return;
    var id = ctx.actor_member_id || '';
    if (continueText) {
      continueText.textContent = L('signed_in_as', 'Signed in as {id}').replace('{id}', id);
    }
    continueEl.classList.remove('hidden');
    if (singleEl) singleEl.classList.add('hidden');
    if (multiEl) multiEl.classList.add('hidden');
    if (continueBtn) {
      continueBtn.onclick = function () {
        window.location.href = _safeNextPath();
      };
    }
  }

  function applyContext(ctx) {
    hideErr();
    if (!ctx) {
      showErr(connFailed);
      return;
    }
    if (ctx.login_complete && !loginSignedOut) {
      showContinue(ctx);
      return;
    }
    if (continueEl) continueEl.classList.add('hidden');

    if (ctx.mode === 'legacy') {
      if (multiEl) multiEl.classList.add('hidden');
      if (ctx.members && ctx.members.config_enabled && ctx.agent_available === false) {
        showErr(L('members_agent_unavailable', 'Members are enabled in config.yaml but intellect-agent is unavailable. Restart WebUI with intellect-agent on PYTHONPATH.'));
      }
      if (!ctx.webui_auth_enabled) {
        // Only skip the login form when auth is genuinely complete. After sign-out
        // (signed_out=1) login_complete may still be true for legacy/no-password
        // installs — never bounce back to ?next= (e.g. /session/<id>) or the
        // browser enters a redirect loop with the app shell.
        if (!loginSignedOut && ctx.login_complete) {
          var nextPath = _safeNextPath();
          // Server sends unauthenticated session URLs here as ?next=/session/<id>.
          // Never auto-bounce to them or login ↔ app shell loops forever.
          if (!_isSessionDeeplinkPath(nextPath)) {
            window.location.href = nextPath;
            return;
          }
        }
      }
      if (singleEl) singleEl.classList.remove('hidden');
      if (pwInput) pwInput.focus();
      return;
    }

    if (singleEl) singleEl.classList.add('hidden');
    if (multiEl) multiEl.classList.remove('hidden');
    var members = ctx.members || {};
    renderOAuth(members.oauth_providers || []);
    if (members.oauth_callback_uri && oauthHost) {
      var hint = document.createElement('p');
      hint.className = 'hint';
      hint.style.marginTop = '10px';
      hint.appendChild(document.createTextNode(
        L('oauth_callback_register', 'Register this callback URL in your OAuth app (e.g. Gitee):') + ' '
      ));
      var codeEl = document.createElement('code');
      codeEl.style.wordBreak = 'break-all';
      codeEl.textContent = members.oauth_callback_uri;
      hint.appendChild(codeEl);
      oauthHost.appendChild(hint);
    }

    var showLocal = Boolean(ctx.show_local_dev_form && _clientIsLocalhost());
    if (localDevEl) {
      if (showLocal) localDevEl.classList.remove('hidden');
      else localDevEl.classList.add('hidden');
    }
    if (localPwInput) {
      if (!ctx.webui_auth_enabled) {
        localPwInput.hidden = true;
      } else {
        localPwInput.hidden = false;
      }
    }
    if (memberIdInput && showLocal) memberIdInput.focus();
  }

  async function loadContext() {
    try {
      loginSignedOut = new URL(window.location.href).searchParams.has('signed_out');
    } catch (_) {
      loginSignedOut = false;
    }
    var embedded = !loginSignedOut ? window.__LOGIN_CONTEXT__ : null;
    if (embedded && typeof embedded === 'object') {
      applyContext(embedded);
      return embedded;
    }
    try {
      var res = await fetch(_loginApi('api/auth/login-context'), { credentials: 'include' });
      var data = {};
      try { data = await res.json(); } catch (_) {}
      if (!res.ok) {
        if (res.status === 404) {
          applyContext({
            mode: 'legacy',
            webui_auth_enabled: true,
            login_complete: false,
            members: { enabled: false },
          });
          return null;
        }
        throw new Error(data.error || connFailed);
      }
      applyContext(data);
      return data;
    } catch (ex) {
      showErr(ex.message || connFailed);
      if (form && singleEl) {
        singleEl.classList.remove('hidden');
      }
      return null;
    }
  }

  async function doSingleLogin(e) {
    e.preventDefault();
    if (!pwInput) return;
    hideErr();
    try {
      var res = await fetch(_loginApi('api/auth/login'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: pwInput.value }),
        credentials: 'include',
      });
      var data = {};
      try { data = await res.json(); } catch (_) {}
      if (res.ok && data.ok) {
        window.location.href = _safeNextPath();
      } else {
        showErr(data.error || invalidPw);
      }
    } catch (ex) {
      showErr(connFailed);
    }
  }

  async function doLocalDevLogin(e) {
    e.preventDefault();
    hideErr();
    var mid = memberIdInput ? memberIdInput.value.trim() : '';
    if (!mid) {
      showErr(L('member_id_required', 'Enter a member id'));
      return;
    }
    var ctx = window.__LOGIN_CONTEXT__ || null;
    if (!ctx) {
      try {
        var res = await fetch(_loginApi('api/auth/login-context'), { credentials: 'include' });
        ctx = await res.json();
      } catch (_) {
        ctx = null;
      }
    }
    var needPw = ctx && ctx.webui_auth_enabled;
    var password = localPwInput ? localPwInput.value : '';
    if (needPw && !password) {
      showErr(L('invalid_pw', invalidPw));
      return;
    }
    try {
      if (needPw) {
        var res = await fetch(_loginApi('api/auth/login'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ password: password, member_id: mid }),
          credentials: 'include',
        });
        var data = {};
        try { data = await res.json(); } catch (_) {}
        if (!res.ok || !data.ok) {
          showErr(data.error || invalidPw);
          return;
        }
      } else {
        var res2 = await fetch(_loginApi('api/members/session'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ member_id: mid }),
          credentials: 'include',
        });
        var data2 = {};
        try { data2 = await res2.json(); } catch (_) {}
        if (!res2.ok) {
          showErr(data2.error || connFailed);
          return;
        }
      }
      window.location.href = _safeNextPath();
    } catch (ex) {
      showErr(connFailed);
    }
  }

  async function doRedeem() {
    hideErr();
    var code = inviteInput ? inviteInput.value.trim() : '';
    if (!code) {
      showErr(L('redeem_code_required', 'Enter an invite code'));
      return;
    }
    try {
      var res = await fetch(_loginApi('api/members/redeem'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code: code }),
        credentials: 'include',
      });
      var data = {};
      try { data = await res.json(); } catch (_) {}
      if (!res.ok) {
        showErr(data.error || connFailed);
        return;
      }
      window.location.href = _safeNextPath();
    } catch (ex) {
      showErr(connFailed);
    }
  }

  if (form) form.addEventListener('submit', doSingleLogin);
  if (localForm) localForm.addEventListener('submit', doLocalDevLogin);
  if (redeemBtn) redeemBtn.addEventListener('click', function () { void doRedeem(); });

  try {
    var params = new URLSearchParams(window.location.search);
    var oauthErr = params.get('error');
    if (oauthErr) {
      showErr(oauthErr);
      params.delete('error');
      var clean = window.location.pathname + (params.toString() ? '?' + params.toString() : '');
      window.history.replaceState({}, '', clean);
    }
  } catch (_) {}

  void loadContext();

  (function checkConnectivity() {
    var retryTimer = null;
    function setDisabled(disabled) {
      [pwInput, memberIdInput, localPwInput, inviteInput].forEach(function (el) {
        if (el) el.disabled = disabled;
      });
      [form, localForm, redeemBtn, continueBtn].forEach(function (el) {
        if (el) el.disabled = disabled;
      });
    }
    function probe() {
      fetch(_loginApi('health'), { method: 'GET', credentials: 'same-origin' })
        .then(function (r) {
          if (r.ok) {
            if (retryTimer !== null) {
              clearInterval(retryTimer);
              retryTimer = null;
              window.location.reload();
            }
          } else {
            showErr(connFailed + ' (server error ' + r.status + ')');
          }
        })
        .catch(function () {
          showErr('Cannot reach server — check your VPN / Tailscale connection.');
          setDisabled(true);
          if (retryTimer === null) retryTimer = setInterval(probe, 3000);
        });
    }
    probe();
  })();
});
