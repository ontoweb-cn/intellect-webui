"""INTELLECT_BASE_PATH 子路径部署的回归测试。"""

from __future__ import annotations

import io
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]


class BasePathConfigTests(unittest.TestCase):
    """验证部署环境变量的标准化、拼接与请求路径剥离规则。"""

    def test_normalize_base_path_accepts_common_deployment_forms(self):
        from api.config import normalize_base_path

        self.assertEqual(normalize_base_path(""), "")
        self.assertEqual(normalize_base_path("/"), "")
        self.assertEqual(normalize_base_path("intellect"), "/intellect")
        self.assertEqual(normalize_base_path("/intellect/"), "/intellect")

    def test_normalize_base_path_rejects_unsafe_or_ambiguous_values(self):
        from api.config import normalize_base_path

        # 这些字符会改变 URL 语义或绕过反向代理的路径边界，启动时必须直接拒绝。
        for value in (
            "../intellect",
            "/intellect/../admin",
            "/intellect?debug=1",
            "/intellect#fragment",
            "https://example.com/intellect",
            r"\intellect",
            "/intellect//admin",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_base_path(value)

    def test_public_and_cookie_paths_follow_configured_mount(self):
        import api.config as config

        with patch.object(config, "BASE_PATH", "/intellect"):
            self.assertEqual(config.public_path("/api/health/agent"), "/intellect/api/health/agent")
            self.assertEqual(config.public_path("/"), "/intellect/")
            self.assertEqual(config.cookie_path(), "/intellect")

        with patch.object(config, "BASE_PATH", ""):
            self.assertEqual(config.public_path("/api/health/agent"), "/api/health/agent")
            self.assertEqual(config.cookie_path(), "/")

    def test_remote_agent_url_follows_configured_mount_without_duplication(self):
        import api.config as config

        with patch.object(config, "BASE_PATH", "/intellect"), patch.dict(
            "os.environ", {"INTELLECT_REMOTE_AGENT_URL": "http://gateway:9091"}, clear=False
        ):
            # 未设置 Gateway 专用前缀时回退到 WebUI 自身挂载点（历史行为）。
            os.environ.pop("INTELLECT_REMOTE_AGENT_BASE_PATH", None)
            self.assertEqual(config.remote_agent_url(), "http://gateway:9091/intellect")

        with patch.object(config, "BASE_PATH", "/intellect"), patch.dict(
            "os.environ", {"INTELLECT_REMOTE_AGENT_URL": "http://gateway:9091/intellect/"}, clear=False
        ):
            os.environ.pop("INTELLECT_REMOTE_AGENT_BASE_PATH", None)
            self.assertEqual(config.remote_agent_url(), "http://gateway:9091/intellect")

    def test_remote_agent_url_uses_gateway_specific_prefix(self):
        import api.config as config

        # WebUI 挂 /intellect，Gateway 挂 /intellect-gateway：心跳必须打到后者。
        with patch.object(config, "BASE_PATH", "/intellect"), patch.dict(
            "os.environ",
            {
                "INTELLECT_REMOTE_AGENT_URL": "http://gateway:9091",
                "INTELLECT_REMOTE_AGENT_BASE_PATH": "/intellect-gateway/",
            },
            clear=False,
        ):
            self.assertEqual(
                config.remote_agent_url(), "http://gateway:9091/intellect-gateway"
            )

        with patch.object(config, "BASE_PATH", "/intellect"), patch.dict(
            "os.environ",
            {
                "INTELLECT_REMOTE_AGENT_URL": "http://gateway:9091/intellect-gateway",
                "INTELLECT_REMOTE_AGENT_BASE_PATH": "/intellect-gateway",
            },
            clear=False,
        ):
            self.assertEqual(
                config.remote_agent_url(), "http://gateway:9091/intellect-gateway"
            )

        # 显式空值表示 Gateway 直接挂在源站根路径。
        with patch.object(config, "BASE_PATH", "/intellect"), patch.dict(
            "os.environ",
            {
                "INTELLECT_REMOTE_AGENT_URL": "http://gateway:9091",
                "INTELLECT_REMOTE_AGENT_BASE_PATH": "",
            },
            clear=False,
        ):
            self.assertEqual(config.remote_agent_url(), "http://gateway:9091")

    def test_strip_base_path_is_strict_when_mount_is_enabled(self):
        from api.config import strip_base_path

        self.assertEqual(strip_base_path("/intellect/api/models", "/intellect"), "/api/models")
        self.assertEqual(strip_base_path("/intellect/", "/intellect"), "/")
        self.assertIsNone(strip_base_path("/api/models", "/intellect"))
        self.assertIsNone(strip_base_path("/intellectual/api/models", "/intellect"))
        self.assertEqual(strip_base_path("/api/models", ""), "/api/models")


class BasePathHandlerTests(unittest.TestCase):
    """验证 HTTP 入口只把合法外部路径交给现有根路由表。"""

    @staticmethod
    def _handler(path: str, command: str = "GET"):
        from server import Handler

        handler = Handler.__new__(Handler)
        handler.path = path
        handler.command = command
        handler.wfile = io.BytesIO()
        handler.responses = []
        handler.headers_sent = []
        handler.send_response = lambda status: handler.responses.append(status)
        handler.send_header = lambda key, value: handler.headers_sent.append((key, value))
        handler.end_headers = lambda: None
        return handler

    def test_prefixed_request_is_rewritten_for_internal_routes(self):
        import server

        handler = self._handler("/intellect/api/models?live=1")
        with patch.object(server, "BASE_PATH", "/intellect"):
            parsed = handler._prepare_base_path_request()

        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.path, "/api/models")
        self.assertEqual(parsed.query, "live=1")
        self.assertEqual(handler.path, "/api/models?live=1")
        self.assertEqual(handler._external_path, "/intellect/api/models?live=1")

    def test_mount_root_redirects_to_trailing_slash(self):
        import server

        handler = self._handler("/intellect?from=bookmark")
        with patch.object(server, "BASE_PATH", "/intellect"):
            parsed = handler._prepare_base_path_request()

        self.assertIsNone(parsed)
        self.assertEqual(handler.responses, [308])
        self.assertIn(("Location", "/intellect/?from=bookmark"), handler.headers_sent)

    def test_wrong_prefix_returns_404(self):
        import server

        handler = self._handler("/api/models")
        with patch.object(server, "BASE_PATH", "/intellect"):
            parsed = handler._prepare_base_path_request()

        self.assertIsNone(parsed)
        self.assertEqual(handler.responses, [404])
        self.assertEqual(json.loads(handler.wfile.getvalue()), {"error": "not found"})

    def test_default_mode_keeps_root_routes_unchanged(self):
        import server

        handler = self._handler("/api/models?live=1")
        with patch.object(server, "BASE_PATH", ""):
            parsed = handler._prepare_base_path_request()

        self.assertEqual(parsed.path, "/api/models")
        self.assertEqual(handler.path, "/api/models?live=1")


class BasePathGeneratedUrlTests(unittest.TestCase):
    """验证服务端生成的浏览器可见 URL 全部位于配置前缀下。"""

    def test_csp_report_urls_use_public_path(self):
        import server

        with patch.object(server, "BASE_PATH", "/intellect"):
            policy = server.Handler.csp_report_only_policy()
            report_to = json.loads(server.Handler.csp_report_to())

        self.assertIn("report-uri /intellect/api/csp-report", policy)
        self.assertEqual(report_to["endpoints"], [{"url": "/intellect/api/csp-report"}])

    def test_cookie_paths_are_scoped_to_mount(self):
        import api.config as config
        from api.auth import clear_auth_cookie, webui_auth_cookie_line, webui_auth_cookie_lines
        from api.helpers import build_profile_cookie, build_profile_cookie_lines
        from api.members import _legacy_root_cookie_clear_lines, _morsel

        handler = SimpleNamespace(request=SimpleNamespace(), headers={})
        with patch.object(config, "BASE_PATH", "/intellect"):
            self.assertIn("Path=/intellect", webui_auth_cookie_line(handler, "token.sig"))
            self.assertIn("Path=/intellect", build_profile_cookie("default"))
            self.assertIn("Path=/intellect", _morsel("member", "alice"))

            # 登录和成员身份切换必须先清理旧版本遗留的 Path=/ 同名 Cookie，避免
            # 浏览器同时发送新旧值后由解析顺序决定实际身份。
            auth_lines = webui_auth_cookie_lines(handler, "token.sig")
            self.assertEqual(len(auth_lines), 2)
            self.assertTrue(auth_lines[0].endswith("Path=/"))
            self.assertIn("Max-Age=0", auth_lines[0])
            self.assertIn("Path=/intellect", auth_lines[1])
            member_lines = _legacy_root_cookie_clear_lines(
                "member", "member_session", "team", "project"
            )
            self.assertEqual(len(member_lines), 4)
            self.assertTrue(all("Path=/;" in line and "Max-Age=0" in line for line in member_lines))

            profile_lines = build_profile_cookie_lines("default")
            self.assertEqual(len(profile_lines), 2)
            self.assertTrue(profile_lines[0].endswith("Path=/; SameSite=Lax"))
            self.assertIn("Max-Age=0", profile_lines[0])
            self.assertIn("Path=/intellect", profile_lines[1])

            sent: list[tuple[str, str]] = []
            clear_handler = SimpleNamespace(
                send_header=lambda key, value: sent.append((key, value))
            )
            clear_auth_cookie(clear_handler)
            self.assertEqual(len(sent), 2)
            self.assertTrue(any("Path=/intellect" in value for _, value in sent))
            self.assertTrue(any(value.endswith("Path=/") and "Max-Age=0" in value for _, value in sent))

        with patch.object(config, "BASE_PATH", ""):
            self.assertEqual(len(webui_auth_cookie_lines(handler, "token.sig")), 1)
            self.assertEqual(len(build_profile_cookie_lines("default")), 1)
            self.assertEqual(_legacy_root_cookie_clear_lines("member"), [])

    def test_oauth_authorize_failure_redirect_uses_public_login_path(self):
        import api.config as config
        from api.members import _oauth_authorize_fail_redirect

        handler = SimpleNamespace(
            send_response=lambda status: setattr(handler, "status", status),
            send_header=lambda key, value: handler.headers_sent.append((key, value)),
            end_headers=lambda: None,
            headers_sent=[],
        )
        with patch.object(config, "BASE_PATH", "/intellect"):
            self.assertTrue(
                _oauth_authorize_fail_redirect(
                    handler,
                    "Missing provider",
                    return_to="/intellect/?panel=members",
                )
            )

        self.assertEqual(handler.status, 302)
        location = dict(handler.headers_sent)["Location"]
        self.assertTrue(location.startswith("/intellect/login?"))
        self.assertIn("error=Missing+provider", location)

    def test_oauth_callback_uses_public_path(self):
        import api.config as config
        from api.members import webui_oauth_callback_uri

        handler = SimpleNamespace(
            headers={"Host": "example.com", "X-Forwarded-Proto": "https"},
            client_address=("203.0.113.10", 50000),
        )
        oauth = {"callback_base_url": "https://example.com"}
        with (
            patch.object(config, "BASE_PATH", "/intellect"),
            patch("agent.members_oauth.get_oauth_config", return_value=oauth),
            patch("api.auth.is_loopback_client", return_value=False),
        ):
            uri = webui_oauth_callback_uri({}, handler, urlparse("/api/members/oauth/authorize"))

        self.assertEqual(uri, "https://example.com/intellect/api/members/oauth/callback")

    def test_frontend_shell_and_downloads_use_injected_mount(self):
        index = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        routes = (ROOT / "api" / "routes.py").read_text(encoding="utf-8")
        boot = (ROOT / "static" / "boot.js").read_text(encoding="utf-8")
        ui = (ROOT / "static" / "ui.js").read_text(encoding="utf-8")

        self.assertIn("__INTELLECT_BASE_PATH_JSON__", index)
        self.assertIn('.replace("__INTELLECT_BASE_PATH_JSON__", json.dumps(BASE_PATH))', routes)
        self.assertIn("window._resolveUrl(`/api/session/export", boot)
        self.assertIn("window._resolveUrl('/api/folder/download", ui)

    def test_vault_links_use_injected_mount_exactly_once(self):
        """知识库链接必须读取注入的挂载前缀，避免 /intellect/intellect 重复。"""
        panels = (ROOT / "static" / "panels.js").read_text(encoding="utf-8")
        marker = "// Vault link"
        block = panels[panels.index(marker) : panels.index(marker) + 900]

        # 这里断言实现使用统一的公开路径变量，而不是把 /vault 写成根绝对地址
        # 或把 /intellect 直接拼进相对地址；后两种写法在子路径部署下容易重复前缀。
        self.assertIn("window.__INTELLECT_BASE_PATH__", block)
        self.assertIn("vaultHref", block)

    def test_first_run_login_redirect_stays_under_configured_mount(self):
        """首次初始化时从登录页返回首页也不能跳出公开部署前缀。"""
        import api.auth as auth
        import api.config as config

        handler = SimpleNamespace(
            responses=[],
            headers_sent=[],
            send_response=lambda status: handler.responses.append(status),
            send_header=lambda key, value: handler.headers_sent.append((key, value)),
            end_headers=lambda: None,
        )
        parsed = SimpleNamespace(path="/login")

        with (
            patch.object(auth, "is_auth_enabled", return_value=True),
            patch.object(auth, "_first_run_onboarding_open", return_value=True),
            patch.object(config, "BASE_PATH", "/intellect"),
            patch.dict("os.environ", {"INTELLECT_WEBUI_SKIP_ONBOARDING": ""}, clear=False),
        ):
            self.assertFalse(auth.check_auth(handler, parsed))

        self.assertEqual(handler.responses, [302])
        self.assertIn(("Location", "/intellect/"), handler.headers_sent)


class BasePathKubernetesDeploymentTests(unittest.TestCase):
    """验证独立 K8s 清单能够透传前缀，并用相同路径执行健康检查。"""

    def test_configmap_and_deployments_expose_base_path(self):
        configmap = (ROOT / "deploy" / "k8s" / "webui-configmap.yaml").read_text(
            encoding="utf-8"
        )
        shared = (ROOT / "deploy" / "k8s" / "webui-shared-deployment.yaml").read_text(
            encoding="utf-8"
        )
        remote = (ROOT / "deploy" / "k8s" / "webui-sse-deployment.yaml").read_text(
            encoding="utf-8"
        )

        self.assertIn('INTELLECT_BASE_PATH: ""', configmap)
        for deployment in (shared, remote):
            self.assertIn("- name: INTELLECT_BASE_PATH", deployment)
            self.assertIn("key: INTELLECT_BASE_PATH", deployment)
            self.assertIn('base="${INTELLECT_BASE_PATH:-}"', deployment)
            self.assertNotIn("httpGet:\n              path: /health", deployment)

    def test_ingress_preserves_the_configured_prefix(self):
        ingress = (ROOT / "deploy" / "k8s" / "webui-ingress.yaml").read_text(
            encoding="utf-8"
        )

        # 应用自身负责校验并剥离 INTELLECT_BASE_PATH，Ingress 不能提前改写为 /。
        self.assertNotIn("nginx.ingress.kubernetes.io/rewrite-target", ingress)
        self.assertIn("INTELLECT_BASE_PATH", ingress)


if __name__ == "__main__":
    unittest.main()
