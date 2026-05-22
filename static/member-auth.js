/**
 * Member account chrome (title bar) and login redirects for multi-user mode.
 * Primary sign-in is /login — not the in-app overlay.
 */

const WEBUI_ACTIVE_TEAM_KEY = 'intellect_webui_active_team';

let _memberStatusCache = null;

function getWebuiActiveTeamId() {
    try { return localStorage.getItem(WEBUI_ACTIVE_TEAM_KEY) || ''; } catch (e) { return ''; }
}

function setWebuiActiveTeamId(teamId) {
    try {
        if (teamId) localStorage.setItem(WEBUI_ACTIVE_TEAM_KEY, teamId);
        else localStorage.removeItem(WEBUI_ACTIVE_TEAM_KEY);
    } catch (e) { /* ignore */ }
}

async function fetchMembersStatus() {
    try {
        const data = await api('/api/members/status');
        _memberStatusCache = data;
        return data;
    } catch (e) {
        _memberStatusCache = null;
        return null;
    }
}

function _isLoginPagePath() {
    try {
        return /(^|\/)login(?:\?|$)/.test(window.location.pathname || '');
    } catch (e) {
        return false;
    }
}

function memberLoginRedirectUrl(message) {
    const url = new URL('login', document.baseURI || window.location.href);
    url.searchParams.set('signed_out', '1');
    url.searchParams.set('next', window.location.pathname + window.location.search);
    if (message) url.searchParams.set('error', message);
    return url.href;
}

function redirectToMemberLogin(message) {
    if (_isLoginPagePath()) return;
    window.location.replace(memberLoginRedirectUrl(message || ''));
}

function hideMemberLoginOverlay() {
    const el = document.getElementById('memberLoginOverlay');
    if (el) el.hidden = true;
    document.body.classList.remove('member-login-active');
}

async function memberSignOut() {
    if (typeof clearChatUiForSignOut === 'function') clearChatUiForSignOut();
    setWebuiActiveTeamId(null);
    _memberStatusCache = null;
    try {
        await api('/api/members/session', { method: 'DELETE' });
    } catch (e) { /* ignore */ }
    try {
        await api('/api/auth/logout', { method: 'POST', body: '{}' });
    } catch (e) { /* ignore */ }
    redirectToMemberLogin();
}

async function setActiveTeam(teamId, opts) {
    opts = opts || {};
    if (!teamId) {
        await api('/api/members/active-team', { method: 'DELETE' });
        setWebuiActiveTeamId(null);
    } else {
        await api('/api/members/active-team', { method: 'POST', body: JSON.stringify({ team_id: teamId }) });
        setWebuiActiveTeamId(teamId);
    }
    await refreshMemberChrome();
    const refresh = typeof refreshChatAfterMemberContextChange === 'function'
        ? refreshChatAfterMemberContextChange
        : (typeof window !== 'undefined' && typeof window.refreshChatAfterMemberContextChange === 'function'
            ? window.refreshChatAfterMemberContextChange
            : null);
    if (refresh) {
        await refresh({ showToast: opts.silent !== true });
    }
}

async function refreshMemberChrome() {
    const status = await fetchMembersStatus();
    hideMemberLoginOverlay();

    if (!status || !status.enabled) {
        if (typeof refreshUserProfileChrome === 'function') await refreshUserProfileChrome();
        return;
    }

    if (!status.actor_member_id) {
        redirectToMemberLogin();
        return;
    }

    if (typeof refreshUserProfileChrome === 'function') await refreshUserProfileChrome();
}

async function initMemberAuth() {
    if (typeof initUserProfileMenu === 'function') initUserProfileMenu();
    await refreshMemberChrome();
}
