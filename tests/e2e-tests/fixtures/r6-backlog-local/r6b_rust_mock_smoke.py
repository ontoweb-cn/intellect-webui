"""Rust backend real-browser smoke against a local OpenAI-compatible mock.

R6B-02 follow-up: verifies the real WebUI + real ``intellect-agent-rust``
binary can complete a chat turn without external network or API key, using
an isolated legacy WebUI instance and headless Chrome. Evidence:
``results/r6-backlog-local/r6b-rust-local-mock-evidence.json``.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from r6b_env import OUT_DIR, REPO_ROOT, chrome_path

TMP_ROOT = Path(os.environ.get("R6_TMP_DIR") or tempfile.gettempdir()) / "r6b-rust-mock"
PYTHON = os.environ.get("R6B_PYTHON") or str(REPO_ROOT / ".venv" / "bin" / "python")
PORT = int(os.environ.get("R6B_PORT", "9151"))
DEBUG_PORT = int(os.environ.get("R6B_DEBUG_PORT", "9361"))


def _team_repo() -> Path:
    return Path(os.environ.get("R6_TEAM_REPO") or (REPO_ROOT.parent / "intellect-team")).resolve()


def _rust_binary() -> Path:
    raw = os.environ.get("R6B_RUST_AGENT_BINARY") or os.environ.get("RUST_AGENT_BINARY")
    if raw:
        return Path(raw)
    return _team_repo() / "target" / "debug" / "intellect-agent-rust"


class _MockState:
    def __init__(self):
        self.requests: list[str] = []
        self.lock = threading.Lock()


class _MockHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: _MockState | None = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        with self.state.lock:
            self.state.requests.append(f"{self.path} len={len(body)}")
        chunks = [
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "mock-model",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": "ok"},
                        "finish_reason": None,
                    }
                ],
            },
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "mock-model",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            },
            {
                "id": "chatcmpl-mock",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "mock-model",
                "choices": [],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            },
        ]
        payload = (
            "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        self.wfile.flush()


class _CDP:
    def __init__(self, url: str):
        from websockets.sync.client import connect

        self.ws = connect(url, max_size=64 * 1024 * 1024, open_timeout=10)
        self.next_id = 0

    def call(self, method: str, params: dict | None = None):
        self.next_id += 1
        mid = self.next_id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method}: {msg['error']}")
                return msg.get("result", {})

    def ev(self, expr: str):
        result = self.call(
            "Runtime.evaluate", {"expression": expr, "returnByValue": True}
        )
        if "exceptionDetails" in result:
            raise RuntimeError(f"eval error: {result['exceptionDetails']}")
        return result.get("result", {}).get("value")

    def wait_for(self, expr: str, timeout: float = 30):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                last = self.ev(expr)
                if last:
                    return last
            except Exception as exc:
                last = str(exc)
            time.sleep(0.3)
        raise TimeoutError(f"wait_for timeout: {expr}; last={last}")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def _stop(proc):
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=8)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


_OK_REPLY_RE = re.compile(r"(?<![A-Za-z0-9])ok(?![A-Za-z0-9])", re.IGNORECASE)


def _reply_is_ok(text: str) -> bool:
    """判定 assistant 文本含独立单词 ok，避免 token/broken/lookup 等子串误判。"""
    return bool(_OK_REPLY_RE.search(text or ""))


def main() -> int:
    if not Path(PYTHON).exists():
        print(f"ERROR: python not found: {PYTHON} (set R6B_PYTHON)", file=sys.stderr)
        return 2
    binary = _rust_binary()
    if not binary.exists():
        print(f"ERROR: rust agent binary not found: {binary} (set R6B_RUST_AGENT_BINARY)", file=sys.stderr)
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(TMP_ROOT, ignore_errors=True)
    home = TMP_ROOT / "home"
    state = TMP_ROOT / "state"
    workspace = TMP_ROOT / "workspace"
    for path in (home, state, workspace):
        path.mkdir(parents=True, exist_ok=True)

    mock_state = _MockState()

    class Handler(_MockHandler):
        pass

    Handler.state = mock_state
    mock_server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    mock_port = mock_server.server_address[1]
    threading.Thread(target=mock_server.serve_forever, daemon=True).start()

    mock_base = f"http://127.0.0.1:{mock_port}/v1"
    (home / "config.yaml").write_text(
        "members:\n"
        "  enabled: false\n"
        "model:\n"
        "  default: mock-model\n"
        f"  base_url: {mock_base}\n"
        "  api_key: test-key\n"
        "  model: mock-model\n",
        encoding="utf-8",
    )

    # 仅透传非敏感基础环境，避免把宿主 API key/token 带入隔离 WebUI 与 Rust 子进程。
    env = {
        key: os.environ[key]
        for key in (
            "PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TEMP", "TMP",
            "USER", "LOGNAME", "SHELL", "SYSTEMROOT", "WINDIR",
        )
        if key in os.environ
    }
    env.update(
        {
            "INTELLECT_HOME": str(home),
            "INTELLECT_WEBUI_STATE_DIR": str(state),
            "INTELLECT_WEBUI_DEFAULT_WORKSPACE": str(workspace),
            "INTELLECT_WEBUI_SKIP_ONBOARDING": "1",
            "INTELLECT_WEBUI_PASSKEY": "0",
            "INTELLECT_WEBUI_PASSWORD": "",
            "INTELLECT_WEBUI_AGENT_BACKEND": "rust",
            "RUST_AGENT_BINARY": str(binary),
            "AGENT_BASE_URL": mock_base,
            "AGENT_API_KEY": "test-key",
            "AGENT_MODEL": "mock-model",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "INTELLECT_WEBUI_PORT": str(PORT),
            "INTELLECT_WEBUI_HOST": "127.0.0.1",
            "INTELLECT_CONFIG_PATH": str(home / "config.yaml"),
        }
    )
    log_path = TMP_ROOT / "webui.log"
    log_file = open(log_path, "w", encoding="utf-8")
    webui = None
    chrome = None
    cdp = None
    try:
        webui = subprocess.Popen(
            [PYTHON, "server.py"],
            cwd=str(REPO_ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        deadline = time.time() + 45
        health = {}
        while time.time() < deadline:
            if webui.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=2) as resp:
                    if resp.status == 200:
                        health = json.loads(resp.read().decode())
                        break
            except Exception:
                pass
            time.sleep(0.4)
        if not health:
            raise RuntimeError(f"isolated WebUI failed to start; log={log_path}")
        if health.get("agent_backend") != "rust":
            raise RuntimeError(f"unexpected health.agent_backend={health.get('agent_backend')!r}")

        # 预热慢端点（首次 onboarding/models 探测可达十余秒），避免前端 api() 请求超时。
        for warm_path in (
            "/api/onboarding/status",
            "/api/models",
            "/api/sessions",
            "/api/projects",
        ):
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{PORT}{warm_path}", timeout=60
                ) as warm_resp:
                    warm_resp.read()
            except Exception:
                pass

        profile = TMP_ROOT / "chrome-profile"
        profile.mkdir(parents=True, exist_ok=True)
        chrome = subprocess.Popen(
            [
                chrome_path(),
                "--headless=new",
                f"--remote-debugging-port={DEBUG_PORT}",
                f"--user-data-dir={profile}",
                "--window-size=1440,1100",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-gpu",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        targets = []
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{DEBUG_PORT}/json/list", timeout=2) as resp:
                    targets = json.loads(resp.read().decode())
                if any(t.get("type") == "page" for t in targets):
                    break
            except Exception:
                pass
            time.sleep(0.2)
        page = [t for t in targets if t.get("type") == "page"][0]
        cdp = _CDP(page["webSocketDebuggerUrl"])
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Network.enable")
        cdp.call("Network.setBlockedURLs", {"urls": ["*cdn.jsdelivr.net*"]})
        cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 1100, "deviceScaleFactor": 1, "mobile": False},
        )
        cdp.call("Page.navigate", {"url": f"http://localhost:{PORT}/"})
        cdp.wait_for("document.readyState==='complete' && !!document.getElementById('msg')", timeout=40)
        cdp.wait_for("!!document.getElementById('userProfileMenu')", timeout=40)
        time.sleep(2)
        cdp.ev("document.getElementById('btnNewChat').click()")
        # 新建会话受 onboarding/工作区探测影响可能需要数秒；等待会话真正创建完成。
        cdp.wait_for(
            "typeof S !== 'undefined' && S.session && S.session.session_id",
            timeout=60,
        )
        time.sleep(0.8)
        cdp.ev(
            """(()=>{const s=document.getElementById('modelSelect'); if(s && s.options.length){ s.selectedIndex=0; s.dispatchEvent(new Event('input',{bubbles:true})); s.dispatchEvent(new Event('change',{bubbles:true}));} return s && s.value;})()"""
        )
        time.sleep(0.8)
        cdp.ev(
            """(()=>{const ta=document.getElementById('msg'); const set=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set; set.call(ta,'请只回复：ok'); ta.dispatchEvent(new Event('input',{bubbles:true})); ta.dispatchEvent(new Event('change',{bubbles:true})); return ta.value;})()"""
        )
        time.sleep(0.3)
        cdp.ev("document.getElementById('btnSend').click()")

        deadline = time.time() + 35
        assistant = ""
        busy = False
        while time.time() < deadline:
            snap = cdp.ev(
                "(()=>{try{return {busy:!!S.busy,text:Array.from(document.querySelectorAll('.msg-row[data-role=\\\"assistant\\\"]')).map(e=>e.innerText||'').join('\\n').trim()};}catch(e){return {err:String(e)}}})()"
            )
            if isinstance(snap, dict):
                busy = bool(snap.get("busy"))
                assistant = str(snap.get("text") or "")
                if _reply_is_ok(assistant) and not busy:
                    break
            time.sleep(0.4)
        time.sleep(1.0)
        assistant = cdp.ev(
            "Array.from(document.querySelectorAll('.msg-row[data-role=\\\"assistant\\\"]')).map(e=>e.innerText||'').join('\\n').trim()"
        )
        screenshot = OUT_DIR / "TC-R6B-03-2-backend-rust-local-mock.png"
        shot = cdp.call("Page.captureScreenshot", {"format": "png"})
        screenshot.write_bytes(base64.b64decode(shot["data"]))

        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        relevant_logs = [
            line
            for line in log_text.splitlines()
            if any(k in line.lower() for k in ("rustagentbridge", "error", "traceback", "modulenotfound"))
        ]
        passed = (
            _reply_is_ok(assistant)
            and bool(mock_state.requests)
            and not busy
            and health.get("agent_backend") == "rust"
        )
        try:
            screenshot_ref = str(screenshot.relative_to(REPO_ROOT))
        except ValueError:
            screenshot_ref = str(screenshot)
        evidence = {
            "case": "TC-R6B-03-rust-local-mock-smoke",
            "environment": {
                "agentBackend": health.get("agent_backend"),
                "rustAgentBinary": str(binary),
                "mockProvider": mock_base,
                "headlessChrome": chrome_path(),
            },
            "result": {
                "verdict": "PASS" if passed else "FAIL",
                "mockRequests": list(mock_state.requests),
                "assistantText": assistant,
                "screenshot": screenshot_ref,
                "serverLogs": relevant_logs[-8:],
            },
        }
        out_file = OUT_DIR / "r6b-rust-local-mock-evidence.json"
        out_file.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
        return 0 if passed else 5
    finally:
        if cdp:
            cdp.close()
        _stop(chrome)
        _stop(webui)
        try:
            log_file.close()
        except Exception:
            pass
        mock_server.shutdown()
        mock_server.server_close()
        shutil.rmtree(TMP_ROOT, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
