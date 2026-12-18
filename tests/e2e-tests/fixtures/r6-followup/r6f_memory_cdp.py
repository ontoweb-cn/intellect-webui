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
)

CHROME = chrome_path()
PORT = debug_port(1)
PROFILE = str(profile_dir("memory"))
OUT_DIR = str(out_dir())
BASE = base_url("http://localhost:9119")
FIXTURE = load_fixture()
PW = load_member_password()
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
        r = self.call(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True, "awaitPromise": awaitp},
        )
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


def shot(ws, name):
    r = ws.call("Page.captureScreenshot", {"format": "png"})
    path = os.path.join(OUT_DIR, name)
    with open(path, "wb") as f:
        f.write(base64.b64decode(r["data"]))
    return path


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


HINT_JS = """(()=>{
  const el=document.getElementById('memoryStatusHint');
  if(!el) return null;
  const cs=getComputedStyle(el);
  const r=el.getBoundingClientRect();
  return {
    exists:true, hidden:!!el.hidden, visible:!!(r.width>0 && r.height>0),
    text:(el.textContent||'').trim(),
    display:cs.display, color:cs.color, bg:cs.backgroundColor, fontSize:cs.fontSize,
    rect:{x:r.x,y:r.y,w:r.width,h:r.height},
    viewport:{w:window.innerWidth,h:window.innerHeight},
    theme:document.documentElement.getAttribute('data-theme')||'',
    themeClass:document.documentElement.className,
    reason:(window.S&&S.session&&S.session.memory_status&&S.session.memory_status.reason)||''
  };
})()"""


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    if os.path.exists(PROFILE):
        shutil.rmtree(PROFILE, ignore_errors=True)
    proc = subprocess.Popen(
        [
            CHROME,
            "--headless=new",
            f"--remote-debugging-port={PORT}",
            f"--user-data-dir={PROFILE}",
            "--window-size=1440,1100",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
            BASE + "/login?local=1",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    ws = None
    try:
        targets = []
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=2) as resp:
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
        ws.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 1100, "deviceScaleFactor": 1, "mobile": False})

        wait_for(ws, "document.readyState==='complete' && !!document.getElementById('login-local-form')")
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
        time.sleep(1.0)
        ws.ev("document.getElementById('btnNewChat').click()")
        time.sleep(0.8)
        # Select the local Qwen model if it is present.
        ws.ev(
            """(()=>{
              const s=document.getElementById('modelSelect');
              if(!s) return 'no-select';
              const opt=Array.from(s.options).find(o=>String(o.value).includes('Qwen3-30B')||String(o.textContent).includes('Qwen3-30B'));
              if(!opt) return 'no-qwen';
              s.value=opt.value; s.dispatchEvent(new Event('input',{bubbles:true})); s.dispatchEvent(new Event('change',{bubbles:true}));
              return 'selected:'+opt.value;
            })()"""
        )
        time.sleep(0.4)
        model = ws.ev(
            """(()=>{const s=document.getElementById('modelSelect');return s&&s.selectedOptions&&s.selectedOptions[0]?s.selectedOptions[0].textContent.trim():'';})()"""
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

        wait_for(ws, "(()=>{const h=document.getElementById('memoryStatusHint');return !!(h && !h.hidden && h.getBoundingClientRect().width>0);})()", timeout=40)
        time.sleep(0.4)
        session_id = ws.ev("(typeof S!=='undefined'&&S.session)?S.session.session_id:''")

        ws.ev("_pickTheme('dark')")
        time.sleep(0.5)
        dark = ws.ev(HINT_JS)
        shot_dark = shot(ws, "TC-R6F-03-01-memory-hint-dark.png")

        ws.ev("_pickTheme('light')")
        time.sleep(0.5)
        light = ws.ev(HINT_JS)
        shot_light = shot(ws, "TC-R6F-03-02-memory-hint-light.png")

        ws.call("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True})
        time.sleep(0.6)
        mobile = ws.ev(HINT_JS)
        shot_mobile = shot(ws, "TC-R6F-03-03-memory-hint-mobile.png")

        result = {
            "model": model,
            "sessionId": session_id,
            "member": MEMBER_LOGIN,
            "light": light,
            "dark": dark,
            "mobile": mobile,
            "screenshots": [shot_dark, shot_light, shot_mobile],
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        if ws:
            ws.close()
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


if __name__ == "__main__":
    main()
