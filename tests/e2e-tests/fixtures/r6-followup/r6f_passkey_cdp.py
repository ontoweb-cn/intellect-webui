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
from r6f_common import base_url, chrome_path, debug_port, out_dir, profile_dir

CHROME = chrome_path()
PORT = debug_port(0)
PROFILE = str(profile_dir("passkey"))
OUT_DIR = str(out_dir())
BASE = base_url("http://localhost:9137")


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


def wait_for(ws, expr, timeout=20, interval=0.2):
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
            BASE + "/",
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
        ws.call("WebAuthn.enable")
        auth = ws.call(
            "WebAuthn.addVirtualAuthenticator",
            {
                "options": {
                    "protocol": "ctap2",
                    "ctba": "internal",
                    "transport": "internal",
                    "hasResidentKey": True,
                    "hasUserVerification": True,
                    "isUserVerified": True,
                    "automaticPresenceSimulation": True,
                }
            },
        )
        authenticator_id = auth.get("authenticatorId")

        wait_for(ws, "document.readyState==='complete' && !!document.getElementById('userProfileTrigger')")
        wait_for(ws, "document.getElementById('userProfileMenu') && !document.getElementById('userProfileMenu').hidden", timeout=20)
        # Open the profile menu and confirm the passwordless registration button is visible.
        ws.ev("document.getElementById('userProfileTrigger').click()")
        wait_for(
            ws,
            """(()=>{const dd=document.getElementById('userProfileDropdown');return !!(dd&&!dd.hidden);})()""",
            timeout=10,
        )
        visible = wait_for(
            ws,
            """(()=>{const b=document.getElementById('btnGoPasswordless');return !!(b&&b.offsetParent!==null);})()""",
            timeout=10,
        )
        pre_state = ws.ev(
            """(()=>{const b=document.getElementById('btnGoPasswordless');return {visible:!!(b&&b.offsetParent!==null), text:b?b.textContent.trim():''};})()"""
        )
        shot_before = shot(ws, "TC-R6F-01-01-passkey-before-register.png")

        ws.ev("document.getElementById('btnGoPasswordless').click()")
        # Wait until registration completes (passkey credential stored + auth enabled).
        status_after_reg = None
        deadline = time.time() + 25
        while time.time() < deadline:
            status_after_reg = ws.ev("(async()=>await (await fetch('/api/auth/status')).json())()", awaitp=True)
            if isinstance(status_after_reg, dict) and status_after_reg.get("passkeys_count", 0) >= 1:
                break
            time.sleep(0.25)
        if not status_after_reg or status_after_reg.get("passkeys_count", 0) < 1:
            raise RuntimeError(f"passkey registration did not persist: {status_after_reg}")
        toast = ws.ev("(document.querySelector('.toast,.toast-message,#toast')||{}).textContent||''")
        shot_registered = shot(ws, "TC-R6F-01-02-passkey-registered.png")
        reg_creds = ws.call("WebAuthn.getCredentials", {"authenticatorId": authenticator_id})

        # Navigate to the login page and sign in with the registered passkey.
        ws.navigate(BASE + "/login")
        wait_for(
            ws,
            """(()=>{const b=document.getElementById('passkey-login');const s=document.getElementById('login-single');return !!(b&&s&&s.offsetParent!==null&&b.offsetParent!==null);})()""",
            timeout=20,
        )
        login_ui = ws.ev(
            """(()=>{const b=document.getElementById('passkey-login');const s=document.getElementById('login-single');const m=document.getElementById('login-multi');const f=document.getElementById('login-form');const sub=document.querySelector('#login-single .sub');return {url:location.href,passkeyVisible:!!(b&&b.offsetParent!==null),singleVisible:!!(s&&s.offsetParent!==null),multiVisible:!!(m&&m.offsetParent!==null),passwordFormVisible:!!(f&&f.offsetParent!==null),subtitle:sub?sub.textContent.trim():'',label:b?b.textContent.trim():''};})()"""
        )
        shot_login = shot(ws, "TC-R6F-01-03-passkey-login-page.png")

        ws.ev("document.getElementById('passkey-login').click()")
        wait_for(ws, "location.pathname!=='/login' && !!document.getElementById('msg')", timeout=25)
        time.sleep(0.8)
        status_after_login = ws.ev("(async()=>await (await fetch('/api/auth/status')).json())()", awaitp=True)
        post_login = ws.ev(
            """(()=>{return {url:location.href,hasComposer:!!document.getElementById('msg'),loginVisible:!!(document.getElementById('login-single')&&document.getElementById('login-single').offsetParent!==null)};})()"""
        )
        shot_home = shot(ws, "TC-R6F-01-04-passkey-login-home.png")

        result = {
            "pre": pre_state,
            "statusAfterRegister": status_after_reg,
            "toast": toast,
            "credentialsCount": len((reg_creds or {}).get("credentials") or []),
            "loginUi": login_ui,
            "statusAfterLogin": status_after_login,
            "postLogin": post_login,
            "screenshots": [shot_before, shot_registered, shot_login, shot_home],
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
