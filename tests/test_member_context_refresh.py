"""Static guards for member/team context chat refresh (phase 2)."""

from pathlib import Path

REPO = Path(__file__).parent.parent
MEMBER_AUTH_JS = (REPO / "static" / "member-auth.js").read_text(encoding="utf-8")
SESSIONS_JS = (REPO / "static" / "sessions.js").read_text(encoding="utf-8")
TEAMS_JS = (REPO / "static" / "teams.js").read_text(encoding="utf-8")
PROJECTS_JS = (REPO / "static" / "projects.js").read_text(encoding="utf-8")
WORKSPACE_JS = (REPO / "static" / "workspace.js").read_text(encoding="utf-8")
MEMBERS_PY = (REPO / "api" / "members.py").read_text(encoding="utf-8")


def _function_body(src: str, signature: str) -> str:
    start = src.index(signature)
    paren = src.index(")", start)
    brace = src.index("{", paren)
    depth = 0
    for i in range(brace, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return src[start : i + 1]
    raise AssertionError(f"function body not found: {signature}")


class TestMemberContextChatRefresh:
    def test_set_active_team_triggers_chat_refresh_when_team_changes(self):
        body = _function_body(MEMBER_AUTH_JS, "async function setActiveTeam")
        assert "refreshChatAfterMemberContextChange" in body
        assert "prevTeam !== nextTeam" not in body

    def test_member_sign_out_clears_saved_session_id(self):
        body = _function_body(MEMBER_AUTH_JS, "async function memberSignOut")
        assert "clearChatUiForSignOut" in body
        assert "memberScopedSessionStorageKey" in SESSIONS_JS
        assert "clearSavedWebuiSessionIds" in SESSIONS_JS
        assert "allMembers:true" in SESSIONS_JS.replace(" ", "")
        assert "api/auth/logout" in body
        assert "location.replace" in MEMBER_AUTH_JS
        assert "signed_out" in MEMBER_AUTH_JS
        assert "_memberLoginNextAfterSignOut" in MEMBER_AUTH_JS

    def test_member_sign_out_redirects_when_actor_missing(self):
        body = _function_body(MEMBER_AUTH_JS, "async function refreshMemberChrome")
        assert "actor_member_id" in body
        assert "rememberWebuiActorMemberId" in body
        assert "refreshChatAfterMemberContextChange" in body
        assert "invalidateMembersStatusCache" in body
        profile_body = (REPO / "static" / "user-profile.js").read_text(encoding="utf-8")
        refresh_profile = _function_body(profile_body, "async function refreshUserProfileChrome")
        assert "redirectToMemberLogin" in refresh_profile

    def test_refresh_chat_helper_reload_or_new_session(self):
        body = _function_body(SESSIONS_JS, "async function refreshChatAfterMemberContextChange")
        assert "renderSessionList" in body
        assert "loadSession(sid,{force:true})" in body or "loadSession(sid, {force:true})" in body
        assert "newSession(false)" in body
        assert "loadDir('.')" in body

    def test_load_session_supports_force_reload(self):
        body = _function_body(SESSIONS_JS, "async function loadSession")
        assert "options={}" in body or "options = {}" in body
        assert "options.force" in body
        assert "force && currentSid === sid" in body

    def test_teams_panel_defers_to_set_active_team(self):
        body = _function_body(TEAMS_JS, "async function teamsUseTeam")
        assert "setActiveTeam(teamId" in body
        assert "refreshMemberChrome" not in body

    def test_teams_use_buttons_use_data_attribute_not_inline_onclick(self):
        body = _function_body(TEAMS_JS, "async function renderTeamsPaneMine")
        assert "data-team-use" in body
        assert "querySelectorAll('button[data-team-use]')" in body
        assert "onclick=\"teamsUseTeam(" not in body
        assert "onclick=\"teamsUseTeam(" not in TEAMS_JS

    def test_set_active_project_triggers_chat_refresh(self):
        body = _function_body(MEMBER_AUTH_JS, "async function setActiveProject")
        assert "refreshChatAfterMemberContextChange" in body

    def test_projects_panel_defers_to_set_active_project(self):
        body = _function_body(PROJECTS_JS, "async function projectsUseProject")
        assert "setActiveProject(projectId" in body

    def test_api_client_sends_project_header(self):
        assert "X-Intellect-Project" in WORKSPACE_JS
        assert "getWebuiActiveProjectId" in WORKSPACE_JS

    def test_bind_request_member_context_resolves_project(self):
        assert "project_id=pid" in MEMBERS_PY or "project_id=pid," in MEMBERS_PY
        assert "build_runtime_context" in MEMBERS_PY
        assert "apply_runtime_context_to_agent" in MEMBERS_PY
