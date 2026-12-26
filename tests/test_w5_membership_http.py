"""W-5 batch 1: membership auth chain over gateway HTTP (no team-package imports).

Covers TC-W5M-02 C8/C9 (mode detection), C13 (grep guard), plus client and
cookie/identity unit contracts.  Hermetic: no live gateway required.
"""
import http.server
import inspect
import json
import threading
from pathlib import Path
import unittest
from unittest import mock

from api import gateway_members_client as gmc
from api.gateway_members_client import (
    GatewayMembersError,
    GatewayMembersUnavailable,
    login_member,
    member_me,
    logout_member,
    probe_members_surface,
)


# ── stub gateway (hermetic) ────────────────────────────────────────────
class _StubGateway(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):  # silence
        pass

    def do_GET(self):
        self.server.calls += 1
        if self.path == "/api/members/me":
            auth = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            if auth == "imt_good" and auth not in getattr(self.server, "revoked", set()):
                body = json.dumps({"id": "mem_1", "display_name": "E2E", "role": "member",
                                   "enabled": 1, "email": None, "teams": []}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                body = json.dumps({"error": "missing_token"}).encode()
                self.send_response(401)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        self.server.calls += 1
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/api/members/login":
            if payload.get("password") == "right":
                body = json.dumps({"token": "imt_good", "member": {"id": "mem_1"},
                                   "email": None}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                body = json.dumps({"error": "invalid_credentials"}).encode()
                self.send_response(401)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        elif self.path == "/api/members/logout":
            auth = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            if auth:
                self.server.revoked.add(auth)
            self.send_response(204)
            self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()


def _serve():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StubGateway)
    server.calls = 0
    server.revoked = set()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


class GatewayMembersClientTest(unittest.TestCase):
    def setUp(self):
        gmc.invalidate_probe_cache()
        gmc.invalidate_me_cache()
        self.server, self.base = _serve()
        patcher = mock.patch("api.config.remote_agent_url", return_value=self.base)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.server.shutdown)

    def test_login_me_logout_roundtrip(self):
        result = login_member("e2e_w5m_user", "right")
        self.assertEqual(result["token"], "imt_good")
        me = member_me(result["token"])
        self.assertEqual(me["id"], "mem_1")

    def test_me_cache_single_http_hit(self):
        member_me("imt_good")
        first = self.server.calls
        member_me("imt_good")
        self.assertEqual(self.server.calls, first, "second /me must hit cache")

    def test_me_invalid_token_none(self):
        self.assertIsNone(member_me("imt_bad"))

    def test_login_wrong_password_raises_401(self):
        with self.assertRaises(GatewayMembersError) as ctx:
            login_member("e2e_w5m_user", "wrong")
        self.assertEqual(ctx.exception.status, 401)

    def test_probe_alive_on_401(self):
        self.assertTrue(probe_members_surface())

    def test_probe_unreachable_false(self):
        with mock.patch("api.config.remote_agent_url", return_value="http://127.0.0.1:9"):
            gmc.invalidate_probe_cache()
            self.assertFalse(probe_members_surface())

    def test_error_code_preserved_for_mapping(self):
        # 登录错误映射依赖 .error 原样透传（如 too_many_attempts/account_disabled）
        with mock.patch.object(
            gmc, "_request",
            side_effect=GatewayMembersError(429, "too_many_attempts", "slow down"),
        ):
            with self.assertRaises(GatewayMembersError) as ctx:
                login_member("u", "p")
            self.assertEqual(ctx.exception.status, 429)
            self.assertEqual(ctx.exception.error, "too_many_attempts")

    def test_transient_error_not_cached(self):
        # 网关瞬时故障（503）不得把 None 缓存为身份——恢复后下一次即成功
        with mock.patch.object(
            gmc, "_request",
            side_effect=[
                GatewayMembersUnavailable("blip"),
                (200, {"id": "mem_1", "display_name": "E2E"}),
            ],
        ):
            self.assertIsNone(member_me("imt_good"))
            self.assertEqual(member_me("imt_good")["id"], "mem_1")

    def test_definitive_401_cached(self):
        # 401 是确定性拒绝——缓存 None（60s 内不重复打网关）
        with mock.patch.object(
            gmc, "_request",
            side_effect=[
                GatewayMembersError(401, "missing_token", ""),
                (200, {"id": "mem_1"}),
            ],
        ):
            self.assertIsNone(member_me("imt_good"))
            self.assertIsNone(member_me("imt_good"))

    def test_logout_revokes(self):
        self.assertTrue(logout_member("imt_good"))
        self.assertIsNone(member_me("imt_good"), "me cache must be invalidated on logout")


class MultiUserDetectionTest(unittest.TestCase):
    """C8/C9: _multi_user_members_enabled drives the mode badge / login gate."""

    def _call(self):
        from api.auth import _multi_user_members_enabled

        gmc.invalidate_probe_cache()
        return _multi_user_members_enabled()

    def test_enabled_when_gateway_alive(self):
        server, base = _serve()
        self.addCleanup(server.shutdown)
        with mock.patch.dict("os.environ", {"INTELLECT_WEBUI_MEMBERS_ENABLED": "1"}), \
                mock.patch("api.config.remote_agent_url", return_value=base):
            self.assertTrue(self._call())

    def test_falls_back_when_unreachable(self):
        with mock.patch.dict("os.environ", {"INTELLECT_WEBUI_MEMBERS_ENABLED": "1"}), \
                mock.patch("api.config.remote_agent_url", return_value="http://127.0.0.1:9"):
            self.assertFalse(self._call())

    def test_env_switch_off(self):
        server, base = _serve()
        self.addCleanup(server.shutdown)
        with mock.patch.dict("os.environ", {"INTELLECT_WEBUI_MEMBERS_ENABLED": "0"}), \
                mock.patch("api.config.remote_agent_url", return_value=base):
            self.assertFalse(self._call())


class GuardTest(unittest.TestCase):
    """C13: the batch-1 auth chain must not import the team package."""

    def test_client_module_has_no_team_imports(self):
        src = inspect.getsource(gmc)
        self.assertNotIn("from agent", src)
        self.assertNotIn("import agent", src)
        self.assertNotIn("intellect_cli", src)

    def test_multi_user_detection_has_no_team_imports(self):
        from api.auth import _multi_user_members_enabled

        imports = [ln for ln in inspect.getsource(_multi_user_members_enabled).splitlines()
                   if ln.strip().startswith(("from agent", "import agent"))]
        self.assertEqual(imports, [])

    def test_login_handler_has_no_team_imports(self):
        from api import members

        imports = [ln for ln in inspect.getsource(members._post_member_login).splitlines()
                   if ln.strip().startswith(("from agent", "import agent"))]
        self.assertEqual(imports, [])
        self.assertNotIn("_load_config", inspect.getsource(members._post_member_login))


class SessionCookieTest(unittest.TestCase):
    def test_gateway_cookie_lines_carry_token(self):
        from api import members

        lines = members._gateway_session_cookie_lines("imt_tok123", "mem_1", ttl_hours=1)
        joined = "\n".join(lines)
        self.assertIn("intellect_member_session=imt_tok123", joined)
        self.assertIn("intellect_member=mem_1", joined)
        self.assertIn("HttpOnly", joined)
        self.assertIn("SameSite=Lax", joined)
        self.assertNotIn("Secure", joined, "plain-HTTP (dev) must not set Secure")

    def test_gateway_cookie_lines_secure_flag(self):
        # 评审 D：HTTPS 请求（直连或 X-Forwarded-Proto）必须带 Secure
        from api import members

        lines = members._gateway_session_cookie_lines(
            "imt_tok123", "mem_1", ttl_hours=1, secure=True
        )
        joined = "\n".join(lines)
        for line in lines:
            self.assertTrue(line.endswith("; Secure"), line)
        self.assertIn("intellect_member_session=imt_tok123", joined)


class CookieNameCanonicalDriftTest(unittest.TestCase):
    """评审 G：webui 硬编码 cookie 名必须与 team 包 canonical 定义一致。

    team 包源码可用时做真实比对（AST 提取返回字面量）；不可用时跳过——
    守卫在两个仓并存的开发/CI 环境生效，防止单侧改名造成静默漂移。
    """

    def _team_repo(self):
        import os
        from pathlib import Path

        root = os.environ.get("INTELLECT_TEAM_SRC") or str(
            Path(__file__).resolve().parent.parent.parent / "intellect-team"
        )
        return Path(root)

    @staticmethod
    def _literal_return(path, func_name):
        import ast

        tree = ast.parse(Path(path).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == func_name:
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Return) and isinstance(sub.value, ast.Constant):
                        return sub.value.value
        return None

    def test_cookie_names_match_team_canonical(self):
        from pathlib import Path

        from api import members

        repo = self._team_repo()
        members_http = repo / "intellect_cli" / "members_http.py"
        member_session = repo / "agent" / "member_session.py"
        if not (members_http.exists() and member_session.exists()):
            self.skipTest("team repo source not available")
        canonical = {
            self._literal_return(members_http, "member_cookie_name"): members.MEMBER_COOKIE_NAME,
            self._literal_return(member_session, "member_session_cookie_name"):
                members.MEMBER_SESSION_COOKIE_NAME,
            self._literal_return(members_http, "team_cookie_name"): members.TEAM_COOKIE_NAME,
            self._literal_return(members_http, "project_cookie_name"): members.PROJECT_COOKIE_NAME,
        }
        for expected, actual in canonical.items():
            self.assertIsNotNone(expected, "canonical literal not found in team source")
            self.assertEqual(actual, expected, "cookie name drifted from team canonical")


class ResolveMemberIdTest(unittest.TestCase):
    def _handler_with_cookie(self, cookie_value):
        import email.message

        class H:
            path = "/api/session"
            client_address = ("127.0.0.1", 0)

            def __init__(self):
                self.headers = email.message.Message()
                self.command = "GET"

        h = H()
        if cookie_value:
            h.headers["Cookie"] = (
                f"intellect_member_session={cookie_value}; intellect_member=mem_1"
            )
        return h

    def test_resolve_via_gateway_token(self):
        server, base = _serve()
        self.addCleanup(server.shutdown)
        from api import members

        with mock.patch("api.config.remote_agent_url", return_value=base):
            h = self._handler_with_cookie("imt_good")
            parsed = mock.Mock()
            parsed.path = "/api/session"
            self.assertEqual(members.resolve_member_id(h, parsed), "mem_1")

    def test_resolve_invalid_token_none(self):
        server, base = _serve()
        self.addCleanup(server.shutdown)
        from api import members

        with mock.patch("api.config.remote_agent_url", return_value=base):
            h = self._handler_with_cookie("imt_bad")
            parsed = mock.Mock()
            parsed.path = "/api/session"
            self.assertIsNone(members.resolve_member_id(h, parsed))


if __name__ == "__main__":
    unittest.main()


class CommitMessagesTest(unittest.TestCase):
    """K-1: commit_session_memory 携带 WebUI 自有历史（gateway ≥2 合约）。"""

    def test_client_commit_sends_messages(self):
        from api.remote_agent_client import RemoteAgentClient
        import inspect

        src = inspect.getsource(RemoteAgentClient.session_commit)
        self.assertIn("messages", src)
        self.assertIn("params[\"messages\"] = messages", src)

    def test_load_commit_messages_filters_roles(self):
        from api.session_lifecycle import _load_commit_messages

        with mock.patch("api.models.get_session") as gs:
            session = mock.Mock()
            session.messages = [
                {"role": "user", "content": "问题"},
                {"role": "assistant", "content": "回答"},
                {"role": "tool", "content": "工具结果"},
                {"role": "assistant", "content": ""},
            ]
            gs.return_value = session
            msgs = _load_commit_messages("sess-x")
        self.assertEqual(
            msgs,
            [{"role": "user", "content": "问题"}, {"role": "assistant", "content": "回答"}],
        )

    def test_load_commit_messages_none_without_pair(self):
        from api.session_lifecycle import _load_commit_messages

        with mock.patch("api.models.get_session") as gs:
            session = mock.Mock()
            session.messages = [{"role": "user", "content": "只有问题"}]
            gs.return_value = session
            self.assertIsNone(_load_commit_messages("sess-x"))





# ── W-5 C 方案轮 1: invite CRUD + registration approval client contracts ──
class CPlanRound1ClientTest(unittest.TestCase):
    """Client methods hit the exact gateway paths with the exact payloads."""

    def _capture(self):
        calls = []

        def _fake_request(method, path, *, token=None, body=None, timeout=0):
            calls.append({"method": method, "path": path, "body": body})
            return 200, {"ok": True}

        return calls, _fake_request

    def test_create_invite_posts_admin_body(self):
        from api import gateway_members_client as gmc

        calls, fake = self._capture()
        with mock.patch.object(gmc, "_request", side_effect=fake):
            gmc.create_invite("imt_t", reserved_member_id="abc123def456", ttl_hours=24.0)
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["path"], "/api/members/invites")
        self.assertEqual(calls[0]["body"], {"member_id": "abc123def456", "ttl_hours": 24.0})

    def test_create_invite_minimal_body_omitted(self):
        from api import gateway_members_client as gmc

        calls, fake = self._capture()
        with mock.patch.object(gmc, "_request", side_effect=fake):
            gmc.create_invite("imt_t")
        self.assertIsNone(calls[0]["body"], "无参创建不携带 body")

    def test_list_invites_gets(self):
        from api import gateway_members_client as gmc

        calls, fake = self._capture()
        with mock.patch.object(gmc, "_request", side_effect=fake):
            gmc.list_invites("imt_t")
        self.assertEqual(calls[0]["method"], "GET")
        self.assertEqual(calls[0]["path"], "/api/members/invites")

    def test_approve_registration_posts(self):
        from api import gateway_members_client as gmc

        calls, fake = self._capture()
        with mock.patch.object(gmc, "_request", side_effect=fake):
            gmc.approve_registration("imt_t", "mem_abc123")
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["path"], "/api/members/mem_abc123/registration/approve")

    def test_reject_registration_posts(self):
        from api import gateway_members_client as gmc

        calls, fake = self._capture()
        with mock.patch.object(gmc, "_request", side_effect=fake):
            gmc.reject_registration("imt_t", "mem_abc123")
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["path"], "/api/members/mem_abc123/registration/reject")

    def test_create_member_token_posts(self):
        from api import gateway_members_client as gmc

        calls, fake = self._capture()
        with mock.patch.object(gmc, "_request", side_effect=fake):
            gmc.create_member_token("imt_t", "mem_abc123", "ci")
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["path"], "/api/members/mem_abc123/token")
        self.assertEqual(calls[0]["body"], {"label": "ci"})


class CPlanRound1PathGateTest(unittest.TestCase):
    """_gateway_managed_member_path 放行面：轮 1 新路径 + 既有路径不回退。"""

    def _gate(self):
        from api import members

        return members._gateway_managed_member_path

    def test_get_allowlist(self):
        gate = self._gate()
        self.assertTrue(gate("/api/members", "GET"))
        self.assertTrue(gate("/api/members/registrations/pending", "GET"))
        self.assertTrue(gate("/api/members/tokens", "GET"))
        self.assertTrue(gate("/api/members/me/identities/link", "GET"))

    def test_post_allowlist_round1(self):
        gate = self._gate()
        self.assertTrue(gate("/api/members/invites", "POST"))
        self.assertTrue(gate("/api/members/tokens", "POST"))
        self.assertTrue(gate("/api/members/mem_x/registration/approve", "POST"))
        self.assertTrue(gate("/api/members/mem_x/registration/reject", "POST"))

    def test_post_allowlist_regression(self):
        gate = self._gate()
        self.assertTrue(gate("/api/members/mem_x/activate", "POST"))
        self.assertTrue(gate("/api/members/mem_x/deactivate", "POST"))
        self.assertTrue(gate("/api/members/mem_x/set-admin", "POST"))
        self.assertTrue(gate("/api/members/mem_x/set-owner", "POST"))
        self.assertTrue(gate("/api/members/me/identities/link", "POST"))

    def test_negatives(self):
        gate = self._gate()
        self.assertFalse(gate("/api/members/invites/xyz", "POST"))
        self.assertFalse(gate("/api/members/mem_x/registration", "POST"))
        self.assertFalse(gate("/api/members/mem_x/registration/other", "POST"))
        self.assertFalse(gate("/api/teams", "POST"), "团队域属轮 2，不放行")

    def test_delete_allowlist_regression(self):
        gate = self._gate()
        self.assertTrue(gate("/api/members/tokens/tok_1", "DELETE"))
        self.assertTrue(gate("/api/members/mem_x", "DELETE"))
        self.assertFalse(gate("/api/members/session", "DELETE"))

    def test_delete_identity_unlink_gate(self):
        gate = self._gate()
        self.assertTrue(
            gate("/api/members/me/identities/oauth:wust-sso/1234567890", "DELETE")
        )
        self.assertFalse(gate("/api/members/me/identities/wust-sso", "DELETE"))
