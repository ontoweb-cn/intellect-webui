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
from r6f_common import (
    base_url,
    chrome_path,
    debug_port,
    load_fixture,
    load_member_password,
    out_dir,
    profile_dir,
    redis_url,
)

CHROME = chrome_path()
OUT_DIR = str(out_dir())
FIXTURE = load_fixture()
PW = load_member_password()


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
        r = self.call(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True, "awaitPromise": awaitp},
        )
        if "exceptionDetails" in r:
            raise RuntimeError(f"eval error: {r['exceptionDetails']}")
        return r.get("result", {}).get("value")

    def call_fn(self, fn, *args):
        arg_js = ",".join(json.dumps(a) for a in args)
        return self.ev(f"({fn})({arg_js})", awaitp=True)

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


class Browser:
    def __init__(self, name, base, debug_port):
        self.name = name
        self.base = base
        self.debug_port = debug_port
        self.profile = str(profile_dir(name))
        if os.path.exists(self.profile):
            shutil.rmtree(self.profile, ignore_errors=True)
        self.proc = subprocess.Popen(
            [
                CHROME,
                "--headless=new",
                f"--remote-debugging-port={debug_port}",
                f"--user-data-dir={self.profile}",
                "--window-size=1440,1050",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-gpu",
                base + "/login?local=1",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        targets = []
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=2) as resp:
                    targets = json.loads(resp.read().decode())
                pages = [t for t in targets if t.get("type") == "page"]
                if pages:
                    break
            except Exception:
                pass
            time.sleep(0.2)
        page = [t for t in targets if t.get("type") == "page"][0]
        self.ws = WS(page["webSocketDebuggerUrl"])
        self.ws.call("Page.enable")
        self.ws.call("Runtime.enable")
        self.ws.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 1050, "deviceScaleFactor": 1, "mobile": False})

    def close(self):
        self.ws.close()
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


def wait_for(ws, expr, timeout=30, interval=0.2):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = ws.ev(expr)
            if last:
                return last
        except Exception as e:
            last = str(e)
        time.sleep(interval)
    raise TimeoutError(f"wait_for timed out: {expr}; last={last}")


def shot(ws, name):
    r = ws.call("Page.captureScreenshot", {"format": "png"})
    path = os.path.join(OUT_DIR, name)
    with open(path, "wb") as f:
        f.write(base64.b64decode(r["data"]))
    return path


def login(page, login_name):
    wait_for(page.ws, "document.readyState==='complete' && !!document.getElementById('login-local-form')")
    page.ws.ev(
        f"""(()=>{{
          const id=document.getElementById('login-local-member-id');
          const pw=document.getElementById('login-local-pw');
          const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
          set.call(id,{json.dumps(login_name)}); id.dispatchEvent(new Event('input',{{bubbles:true}}));
          set.call(pw,{json.dumps(PW)}); pw.dispatchEvent(new Event('input',{{bubbles:true}}));
          const f=document.getElementById('login-local-form');
          (f.querySelector('button[type=submit]')||f).click();
          return 'submitted';
        }})()"""
    )
    wait_for(page.ws, "location.pathname!=='/login' && !!document.getElementById('msg')", timeout=25)
    time.sleep(1.0)


def new_chat_send(page, text):
    page.ws.ev("document.getElementById('btnNewChat').click()")
    time.sleep(0.8)
    page.ws.ev(
        """(()=>{
          const s=document.getElementById('modelSelect');
          if(s){
            const opt=Array.from(s.options).find(o=>String(o.value).includes('Qwen3-30B')||String(o.textContent).includes('Qwen3-30B'));
            if(opt){s.value=opt.value;s.dispatchEvent(new Event('input',{bubbles:true}));s.dispatchEvent(new Event('change',{bubbles:true}));}
          }
          return 'ok';
        })()"""
    )
    time.sleep(0.4)
    page.ws.ev(
        f"""(()=>{{
          const ta=document.getElementById('msg');
          const set=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set;
          set.call(ta,{json.dumps(text)});
          ta.dispatchEvent(new Event('input',{{bubbles:true}}));
          ta.dispatchEvent(new Event('change',{{bubbles:true}}));
          return ta.value;
        }})()"""
    )
    time.sleep(0.3)
    page.ws.ev("document.getElementById('btnSend').click()")
    sid = wait_for(
        page.ws,
        "(()=>{const sid=(typeof S!=='undefined'&&S.session)?S.session.session_id:'';return (sid && sid.length===12)?sid:'';})()",
        timeout=20,
    )
    return sid


FETCH_SESSIONS = """async()=>{
  const r=await fetch('/api/sessions'); const j=await r.json();
  return {status:r.status, sessions:(j.sessions||[]).map(s=>({id:s.session_id,title:s.title||'',team_id:s.team_id||null}))};
}"""


def fetch_sessions(page):
    return page.ws.ev(f"({FETCH_SESSIONS})()", awaitp=True)


def fetch_session(page, sid):
    expr = f"""(async()=>{{
      const r=await fetch('/api/session?session_id={sid}&messages=0');
      let j=null; try{{j=await r.json();}}catch(_){{}}
      const s=j&&j.session?j.session:null;
      return {{status:r.status, topKeys:j?Object.keys(j):[], sessionId:s?(s.session_id||null):null, error:(j&&(j.error||j.message))||null}};
    }})()"""
    return page.ws.ev(expr, awaitp=True)


RESOURCE_COUNT = """(()=>performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/sessions')&&!e.name.includes('/api/sessions/events')).length)()"""


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    a = Browser("tenant-a", base_url("http://localhost:9119"), debug_port(2))
    b = Browser("tenant-b", os.environ.get("R6_BASE_URL_B", "http://localhost:9121"), debug_port(3))
    try:
        login(a, FIXTURE["members"]["alpha"]["login"])
        login(b, FIXTURE["members"]["beta"]["login"])

        beta_sid = new_chat_send(b, "e2e beta own session")
        time.sleep(1.0)
        beta_sessions_before = fetch_sessions(b)
        alpha_sessions_before = fetch_sessions(a)

        res_b_before = b.ws.ev(RESOURCE_COUNT)
        alpha_sid = new_chat_send(a, "e2e alpha wake session")
        # Allow the Redis invalidation to reach the second WebUI instance.
        deadline = time.time() + 6
        res_b_after = res_b_before
        while time.time() < deadline:
            res_b_after = b.ws.ev(RESOURCE_COUNT)
            if res_b_after > res_b_before:
                break
            time.sleep(0.2)
        time.sleep(0.5)

        beta_sessions_after = fetch_sessions(b)
        alpha_sessions_after = fetch_sessions(a)
        beta_cross_alpha = fetch_session(b, alpha_sid)
        alpha_cross_beta = fetch_session(a, beta_sid)

        derr = None
        try:
            d = subprocess.run(["redis-cli", "--url", redis_url(), "GET", "e2e-r6f-should-not-exist"], capture_output=True, text=True, timeout=3)
        except Exception as e:
            derr = str(e)

        shot_alpha = shot(a.ws, "TC-R6F-02-01-tenant-alpha-sessions.png")
        shot_beta = shot(b.ws, "TC-R6F-02-02-tenant-beta-no-alpha-leak.png")

        result = {
            "alpha": {
                "login": FIXTURE["members"]["alpha"]["login"],
                "team": FIXTURE["teams"]["alpha"],
                "newSessionId": alpha_sid,
                "sessionsBefore": alpha_sessions_before,
                "sessionsAfter": alpha_sessions_after,
                "crossTenantSessionFetchForBeta": alpha_cross_beta,
            },
            "beta": {
                "login": FIXTURE["members"]["beta"]["login"],
                "team": FIXTURE["teams"]["beta"],
                "ownSessionId": beta_sid,
                "sessionsBefore": beta_sessions_before,
                "sessionsAfter": beta_sessions_after,
                "apiSessionsRefreshesBefore": res_b_before,
                "apiSessionsRefreshesAfter": res_b_after,
                "refreshTriggeredByAlphaSessionNew": res_b_after > res_b_before,
                "crossTenantSessionFetchForAlpha": beta_cross_alpha,
            },
            "screenshots": [shot_alpha, shot_beta],
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        try:
            a.close()
        except Exception:
            pass
        try:
            b.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
