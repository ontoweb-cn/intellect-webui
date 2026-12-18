"""Real-browser acceptance for member-mode passkey registration/login.

Requires an isolated member-mode WebUI started by the runner with
INTELLECT_WEBUI_PASSKEY=1 and R6B_PASSKEY_STATE_DIR pointing at its state dir.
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
from r6b_env import OUT_DIR, TEMP_ROOT, chrome_path

BASE = os.environ.get("R6B_PASSKEY_BASE_URL", "http://localhost:9138").rstrip("/")
DEBUG_PORT = int(os.environ.get("R6B_PASSKEY_DEBUG_PORT", "9340"))
STATE_DIR = Path(os.environ.get("R6B_PASSKEY_STATE_DIR", str(TEMP_ROOT / "passkey-state")))
FIXTURE_PATH = Path(os.environ.get("R6_FIXTURE_PATH", str(TEMP_ROOT / "r6f_fixture.json")))
PW_PATH = Path(os.environ.get("R6_MEMBER_PW_PATH", str(TEMP_ROOT / "r6f_member_pw")))
FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
PW = PW_PATH.read_text(encoding="utf-8").strip()
MEMBER_LOGIN = FIXTURE["members"]["alpha"]["login"]
MEMBER_ID = FIXTURE["members"]["alpha"]["id"]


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
    path = OUT_DIR / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(r["data"]))
    return str(path)


def wait_for(ws, expr, timeout=25, interval=0.2):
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
    raise TimeoutError(f"wait_for timed out: {expr}; last={last}")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    profile = TEMP_ROOT / f"r6b-passkey-chrome-{os.getpid()}"
    if profile.exists():
        shutil.rmtree(profile, ignore_errors=True)
    proc = subprocess.Popen(
        [
            chrome_path(), "--headless=new", f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={profile}", "--window-size=1440,1100",
            "--no-first-run", "--no-default-browser-check", "--disable-gpu",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    ws = None
    try:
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
        ws = WS(page["webSocketDebuggerUrl"])
        ws.call("Page.enable")
        ws.call("Runtime.enable")
        ws.call("Network.enable")
        # Headless CI has no outbound CDN access; fail external assets fast so
        # render-blocking CSS does not stall DOM parsing.
        ws.call("Network.setBlockedURLs", {"urls": ["*cdn.jsdelivr.net*"]})
        ws.navigate(BASE + "/login?local=1")
        ws.call("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 1100, "deviceScaleFactor": 1, "mobile": False})
        ws.call("WebAuthn.enable")
        auth = ws.call(
            "WebAuthn.addVirtualAuthenticator",
            {"options": {
                "protocol": "ctap2", "ctba": "internal", "transport": "internal",
                "hasResidentKey": True, "hasUserVerification": True,
                "isUserVerified": True, "automaticPresenceSimulation": True,
            }},
        )
        authenticator_id = auth.get("authenticatorId")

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
        wait_for(ws, "location.pathname!=='/login' && !!document.getElementById('msg')", timeout=30)
        time.sleep(1.0)
        wait_for(ws, "document.getElementById('userProfileMenu') && !document.getElementById('userProfileMenu').hidden", timeout=60)
        wait_for(
            ws,
            """(()=>{const d=document.getElementById('userProfileDropdown');if(!d)return false;if(d.hidden){document.getElementById('userProfileTrigger').click();}return !d.hidden;})()""",
            timeout=15,
        )
        wait_for(
            ws,
            """(()=>{const b=document.getElementById('btnRegisterPasskey');const p=document.getElementById('userProfilePasskeyBlock');return !!(b&&b.offsetParent!==null&&p&&!p.hidden);})()""",
            timeout=15,
        )
        pre = ws.ev(
            """(()=>{const b=document.getElementById('btnRegisterPasskey');const p=document.getElementById('userProfilePasskeyBlock');const pw=document.getElementById('userProfilePasswordBlock');return {visible:!!(b&&b.offsetParent!==null),blockVisible:!!(p&&!p.hidden),passwordBlockHidden:!!(pw&&pw.hidden)};})()"""
        )
        shot_before = shot(ws, "TC-R6B-01-01-member-passkey-entry.png")
        ws.ev("document.getElementById('btnRegisterPasskey').click()")

        status_after = None
        deadline = time.time() + 30
        while time.time() < deadline:
            status_after = ws.ev("(async()=>await (await fetch('/api/auth/status')).json())()", awaitp=True)
            if isinstance(status_after, dict) and status_after.get("passkeys_count", 0) >= 1:
                break
            time.sleep(0.25)
        if not status_after or status_after.get("passkeys_count", 0) < 1:
            raise RuntimeError(f"member passkey registration did not persist: {status_after}")
        profile_after = ws.ev("(async()=>await (await fetch('/api/user/profile')).json())()", awaitp=True)
        creds = ws.call("WebAuthn.getCredentials", {"authenticatorId": authenticator_id})
        shot_registered = shot(ws, "TC-R6B-01-02-member-passkey-registered.png")
        ws.ev("document.getElementById('userProfileTrigger').click()")

        # Clear session cookies and return to the member login page.
        ws.call("Network.clearBrowserCookies")
        ws.navigate(BASE + "/login?local=1")
        wait_for(
            ws,
            "document.readyState==='complete' && !!document.getElementById('passkey-login-multi') && document.getElementById('passkey-login-multi').offsetParent!==null",
            timeout=25,
        )
        login_ui = ws.ev(
            """(()=>{const b=document.getElementById('passkey-login-multi');const m=document.getElementById('login-multi');const s=document.getElementById('login-single');const f=document.getElementById('login-member-form');return {url:location.href,passkeyMultiVisible:!!(b&&b.offsetParent!==null),multiVisible:!!(m&&m.offsetParent!==null),singleVisible:!!(s&&s.offsetParent!==null),memberFormVisible:!!(f&&f.offsetParent!==null),label:b?b.textContent.trim():''};})()"""
        )
        shot_login_page = shot(ws, "TC-R6B-01-03-member-passkey-login-page.png")
        ws.ev("document.getElementById('passkey-login-multi').click()")
        wait_for(ws, "location.pathname!=='/login' && !!document.getElementById('msg')", timeout=30)
        time.sleep(1.0)
        status_login = ws.ev("(async()=>await (await fetch('/api/auth/status')).json())()", awaitp=True)
        member_status = ws.ev("(async()=>await (await fetch('/api/members/status')).json())()", awaitp=True)
        post_login = ws.ev(
            """(()=>{return {url:location.href,hasComposer:!!document.getElementById('msg'),loginVisible:!!(document.getElementById('login-multi')&&document.getElementById('login-multi').offsetParent!==null)};})()"""
        )
        shot_home = shot(ws, "TC-R6B-01-04-member-passkey-login-home.png")

        records = []
        cred_file = STATE_DIR / "passkeys.json"
        if cred_file.exists():
            records = json.loads(cred_file.read_text(encoding="utf-8"))
        bound = [r for r in records if r.get("member_id") == MEMBER_ID]
        result = {
            "case": "TC-R6B-01-member-passkey",
            "environment": {"base": BASE, "stateDir": str(STATE_DIR), "member": MEMBER_LOGIN, "memberId": MEMBER_ID},
            "preRegisterUi": pre,
            "statusAfterRegister": status_after,
            "profileAfterRegister": profile_after,
            "authenticatorCredentialCount": len((creds or {}).get("credentials") or []),
            "storedCredentialsBoundToMember": len(bound),
            "loginPageUi": login_ui,
            "statusAfterLogin": status_login,
            "actorMemberIdAfterLogin": member_status.get("actor_member_id") if isinstance(member_status, dict) else None,
            "postLogin": post_login,
            "screenshots": [shot_before, shot_registered, shot_login_page, shot_home],
        }
        out_file = OUT_DIR / "r6b-member-passkey-evidence.json"
        out_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        ok = (
            pre.get("visible")
            and pre.get("passwordBlockHidden")
            and len(bound) == 1
            and login_ui.get("passkeyMultiVisible")
            and login_ui.get("memberFormVisible")
            and status_login.get("logged_in") is True
            and result["actorMemberIdAfterLogin"] == MEMBER_ID
            and post_login.get("hasComposer")
        )
        print("RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 5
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
        shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
