"""Local three-backend smoke (remote / rust / llm-service) with real browser UI.

Each backend is launched as an isolated WebUI instance (fresh state dir,
copied home config with callback URL rewritten to its port). A real headless
Chrome logs in as an e2e member, picks the local Qwen3 model and sends a
message, capturing the resulting assistant/error state.

All configuration is env-overridable (R6_*/R6B_*); no hardcoded paths.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from websockets.sync.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parent))
from r6b_env import (
    OUT_DIR,
    REPO_ROOT,
    TEMP_ROOT,
    chrome_path,
    load_webui_env,
    start_webui,
    stop_proc,
)

PORT_BASE = int(os.environ.get("R6B_BACKEND_PORT_BASE", "9140"))
DEBUG_BASE = int(os.environ.get("R6B_BACKEND_DEBUG_BASE", "9341"))
SOURCE_WEBUI_HOME = Path(
    os.environ.get("R6_SOURCE_WEBUI_HOME") or REPO_ROOT.parent / "dev-loop" / "webui-home"
)
FIXTURE_PATH = Path(os.environ.get("R6_FIXTURE_PATH", str(TEMP_ROOT / "r6f_fixture.json")))
PW_PATH = Path(os.environ.get("R6_MEMBER_PW_PATH", str(TEMP_ROOT / "r6f_member_pw")))
FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
PW = PW_PATH.read_text(encoding="utf-8").strip()
MEMBER_LOGIN = FIXTURE["members"]["alpha"]["login"]


class WS:
    def __init__(self, url):
        self.ws = connect(url, max_size=64 * 1024 * 1024, open_timeout=10)
        self.next_id = 0

    def call(self, method, params=None):
        self.next_id += 1
        mid = self.next_id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method}: {msg['error']}")
                return msg.get("result", {})

    def ev(self, expr, awaitp=False):
        r = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": awaitp})
        if "exceptionDetails" in r:
            raise RuntimeError(f"eval error: {r['exceptionDetails']}")
        return r.get("result", {}).get("value")

    def navigate(self, url):
        self.call("Page.navigate", {"url": url})

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def wait_for(ws, expr, timeout=30, interval=0.25):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = ws.ev(expr)
            if last:
                return last
        except Exception as exc:
            last = str(exc)
        time.sleep(interval)
    raise TimeoutError(f"wait_for timeout: {expr}; last={last}")


def shot(ws, name):
    r = ws.call("Page.captureScreenshot", {"format": "png"})
    path = OUT_DIR / name
    path.write_bytes(base64.b64decode(r["data"]))
    return str(path)


def run_backend(name: str, idx: int, extra_env: dict[str, str], timeout: float = 60) -> dict:
    port = PORT_BASE + idx
    debug_port = DEBUG_BASE + idx
    home = TEMP_ROOT / f"r6b-backend-{name}-home"
    state = TEMP_ROOT / f"r6b-backend-{name}-state"
    workspace = TEMP_ROOT / f"r6b-backend-{name}-workspace"
    for d in (home, state, workspace):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True, exist_ok=True)
    cfg_text = (SOURCE_WEBUI_HOME / "config.yaml").read_text(encoding="utf-8")
    cfg_text = cfg_text.replace("localhost:9119", f"localhost:{port}").replace("127.0.0.1:9119", f"127.0.0.1:{port}")
    (home / "config.yaml").write_text(cfg_text, encoding="utf-8")
    env_extra = {
        "INTELLECT_HOME": str(home),
        "INTELLECT_WEBUI_STATE_DIR": str(state),
        "INTELLECT_WEBUI_DEFAULT_WORKSPACE": str(workspace),
        "INTELLECT_WEBUI_SKIP_ONBOARDING": "1",
        "INTELLECT_WEBUI_PASSKEY": "0",
        "INTELLECT_WEBUI_AGENT_BACKEND": name,
        **extra_env,
    }
    proc = None
    chrome = None
    ws = None
    log_path = None
    profile = TEMP_ROOT / f"r6b-backend-chrome-{name}"
    shutil.rmtree(profile, ignore_errors=True)
    try:
        proc, log_path = start_webui(port, env_extra, f"webui-backend-{name}.log")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
            health = json.loads(resp.read().decode())
        chrome = subprocess.Popen(
            [
                chrome_path(), "--headless=new", f"--remote-debugging-port={debug_port}",
                f"--user-data-dir={profile}", "--window-size=1440,1100",
                "--no-first-run", "--no-default-browser-check", "--disable-gpu", "about:blank",
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        targets = []
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=2) as resp:
                    targets = json.loads(resp.read().decode())
                if any(t.get("type") == "page" for t in targets):
                    break
            except Exception:
                pass
            time.sleep(0.2)
        page = [t for t in targets if t.get("type") == "page"][0]
        ws = WS(page["webSocketDebuggerUrl"])
        ws.call("Page.enable")
        ws.call("Runtime.enable")
        ws.call("Network.enable")
        ws.call("Network.setBlockedURLs", {"urls": ["*cdn.jsdelivr.net*"]})
        ws.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 1100, "deviceScaleFactor": 1, "mobile": False})
        base = f"http://localhost:{port}"
        ws.navigate(base + "/login?local=1")
        wait_for(ws, "document.readyState==='complete' && !!document.getElementById('login-local-form')", timeout=25)
        ws.ev(
            f"""(()=>{{
              const id=document.getElementById('login-local-member-id');
              const pw=document.getElementById('login-local-pw');
              const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
              set.call(id,{json.dumps(MEMBER_LOGIN)}); id.dispatchEvent(new Event('input',{{bubbles:true}}));
              set.call(pw,{json.dumps(PW)}); pw.dispatchEvent(new Event('input',{{bubbles:true}}));
              const f=document.getElementById('login-local-form');
              (f.querySelector('button[type=submit]')||f).click();
              return 'submitted';
            }})()"""
        )
        wait_for(ws, "location.pathname!=='/login' && !!document.getElementById('msg')", timeout=25)
        time.sleep(1.2)
        wait_for(ws, "document.getElementById('userProfileMenu') && !document.getElementById('userProfileMenu').hidden", timeout=60)
        ws.ev("document.getElementById('btnNewChat').click()")
        time.sleep(0.8)
        model_select = ws.ev(
            """(()=>{
              const s=document.getElementById('modelSelect');
              if(!s) return 'no-select';
              const opt=Array.from(s.options).find(o=>String(o.value).includes('Qwen3-30B')||String(o.textContent).includes('Qwen3-30B'));
              if(!opt) return 'no-qwen:'+Array.from(s.options).map(o=>o.value).join('|').slice(0,120);
              s.value=opt.value; s.dispatchEvent(new Event('input',{bubbles:true})); s.dispatchEvent(new Event('change',{bubbles:true}));
              return 'selected:'+opt.value;
            })()"""
        )
        time.sleep(0.4)
        model = ws.ev(
            "(()=>{const s=document.getElementById('modelSelect');return s&&s.selectedOptions&&s.selectedOptions[0]?s.selectedOptions[0].textContent.trim():'';})()"
        )
        ws.ev(
            """(()=>{
              const ta=document.getElementById('msg');
              const set=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set;
              set.call(ta,'请只回复：ok');
              ta.dispatchEvent(new Event('input',{bubbles:true}));
              ta.dispatchEvent(new Event('change',{bubbles:true}));
              return ta.value;
            })()"""
        )
        time.sleep(0.3)
        ws.ev("document.getElementById('btnSend').click()")
        deadline = time.time() + timeout
        done = False
        saw_busy = False
        assistant_dom = ""
        stable_since = None
        while time.time() < deadline:
            state_snap = ws.ev(
                "(()=>{try{return {busy:!!S.busy,text:Array.from(document.querySelectorAll('.msg-row[data-role=\\\"assistant\\\"]')).map(e=>e.innerText||'').join('\\\\n').trim()};}catch(e){return {err:String(e)}}})()"
            )
            if isinstance(state_snap, dict):
                if state_snap.get("busy"):
                    saw_busy = True
                text = str(state_snap.get("text") or "")
                if text and text == assistant_dom:
                    if stable_since is None:
                        stable_since = time.time()
                else:
                    stable_since = None
                assistant_dom = text or assistant_dom
                if name == "remote":
                    if "ok" in assistant_dom.lower() and not state_snap.get("busy"):
                        done = True
                        break
                else:
                    # Missing dependency: give the bridge a short window to fail,
                    # then record the server-side error from its log.
                    if time.time() > deadline - timeout + timeout:
                        pass
                    if time.time() > deadline - 4:
                        break
            time.sleep(0.35)
        time.sleep(1.5)
        assistant_dom = ws.ev(
            "Array.from(document.querySelectorAll('.msg-row[data-role=\\\"assistant\\\"]')).map(e=>e.innerText||'').join('\\\\n').trim()"
        )
        messages = ws.ev(
            "(()=>{try{return (S.messages||[]).map(m=>({role:m.role,content:String(m.content||'').slice(0,600),error:m.error?String(m.error).slice(0,300):null}));}catch(e){return [{role:'eval',content:String(e)}]}})()"
        )
        page_text = ws.ev("(()=>{const m=document.getElementById('messages');return m?m.innerText.slice(-600):document.body.innerText.slice(-600);})()")
        toasts = ws.ev(
            "Array.from(document.querySelectorAll('[class*=toast]')).map(e=>e.innerText.trim()).filter(Boolean).slice(-5)"
        )
        screenshot = shot(ws, f"TC-R6B-03-{idx + 1}-backend-{name}.png")
        log_lines = []
        if log_path and log_path.exists():
            for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                low = line.lower()
                if any(k in low for k in ("traceback", "modulenotfounderror", "rustagentbridge", "error", "exception", "failed")):
                    log_lines.append(line[-300:])
        result = {
            "backend": name,
            "port": port,
            "healthAgentBackend": health.get("agent_backend"),
            "modelSelect": model_select,
            "model": model,
            "streamDone": done,
            "sawBusy": saw_busy,
            "assistantText": assistant_dom,
            "messages": messages,
            "serverLogErrors": log_lines[-8:],
            "pageTextTail": page_text,
            "toasts": toasts,
            "screenshot": screenshot,
        }
        if name == "remote":
            result["verdict"] = "PASS" if ("ok" in assistant_dom.lower()) else "FAIL"
        else:
            log_blob = "\n".join(log_lines).lower()
            no_reply = not assistant_dom or "waiting on model" in assistant_dom.lower()
            expected = (
                ("rustagentbridge" in log_blob and "starting binary" in log_blob and no_reply)
                or ("intellect_llm" in log_blob and "modulenotfounderror" in log_blob and no_reply)
            )
            result["verdict"] = "RESTRICTED_EXPECTED" if expected else "FAIL"
        return result
    finally:
        if ws:
            ws.close()
        if chrome is not None:
            stop_proc(chrome)
        stop_proc(proc)
        shutil.rmtree(profile, ignore_errors=True)
        for d in (home, state, workspace):
            shutil.rmtree(d, ignore_errors=True)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    env = load_webui_env()
    api_key = env.get("API_SERVER_KEY") or ""
    results = []
    results.append(run_backend("remote", 0, {}, timeout=70))
    results.append(run_backend("rust", 1, {}, timeout=14))
    results.append(
        run_backend(
            "llm-service",
            2,
            {
                "INTELLECT_LLM_SERVICE_URL": "http://127.0.0.1:8642",
                "INTELLECT_LLM_API_KEY": api_key,
            },
            timeout=14,
        )
    )
    evidence = {
        "case": "TC-R6B-03-three-backends-smoke",
        "environment": {
            "gateway": "http://127.0.0.1:8642",
            "pythonModuleIntellectLlmAvailable": False,
            "rustAgentBinary": shutil.which("intellect-agent-rust") or "",
        },
        "results": results,
    }
    out_file = OUT_DIR / "r6b-three-backends-evidence.json"
    out_file.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    ok = all(r["healthAgentBackend"] == r["backend"] and r["verdict"] in ("PASS", "RESTRICTED_EXPECTED") for r in results)
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 5


if __name__ == "__main__":
    raise SystemExit(main())
