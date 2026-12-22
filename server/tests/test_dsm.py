# SPDX-License-Identifier: GPL-3.0-or-later
"""Sign-in with DSM accounts (PICTURESTATION_AUTH=dsm) against a fake DSM.
Run: python server/tests/test_dsm.py <work folder>"""
import json
import os
import shutil
import sys
import threading
import urllib.parse
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WORK = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "_test_dsm")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(os.path.join(WORK, "photo", "album"))
APP = "SYNO.SDS._ThirdParty.App.Picturestation"

# fake DSM: name -> (password, may use the app, DSM admin, 2-step code)
ACCOUNTS = {"eva": ("evino-heslo", True, False, ""), "jano": ("janovo-heslo", False, False, ""),
            "boss": ("bossovo-heslo", True, True, ""), "otp": ("otp-heslo", True, False, "123456"),
            "stary": ("stare-heslo", True, False, ""), "admin": ("dsm-admin-heslo", True, False, "")}
SLOW = {"on": False}
SEEN = {"login": 0, "logout": 0, "get_password": 0}


class DSM(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        SEEN["get_password"] += "passwd" in self.path
        self.send_response(405)
        self.end_headers()

    def do_POST(self):
        q = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        out = {"success": False, "error": {"code": 101}}
        if q.get("api") == "SYNO.API.Auth" and q.get("method") == "login":
            SEEN["login"] += 1
            if SLOW["on"]:
                time.sleep(0.3)
            a = ACCOUNTS.get(q.get("account"))
            if q.get("account") == "stary":
                out = {"success": False, "error": {"code": 410}}
            elif a is None or a[0] != q.get("passwd"):
                out = {"success": False, "error": {"code": 400}}
            elif a[3] and not q.get("otp_code"):
                out = {"success": False, "error": {"code": 403}}
            elif a[3] and q.get("otp_code") != a[3]:
                out = {"success": False, "error": {"code": 404}}
            else:
                # like DSM 7.4: a session opened with enable_syno_token gets no AppPrivilege from Initdata
                tok = "T" if q.get("enable_syno_token") == "yes" else "N"
                out = {"success": True, "data": {"sid": "sid" + tok + q["account"], "synotoken": "tok"}}
        elif q.get("api") == "SYNO.Core.Desktop.Initdata":
            name = q.get("_sid", "")[4:]
            a = ACCOUNTS[name]
            priv = {"SYNO.Desktop": True}
            if q.get("_sid", "")[3] == "T":
                priv = {}
            elif a[1]:
                priv[APP] = True
            out = {"success": True, "data": {"AppPrivilege": priv, "Session": {"is_admin": a[2]}}}
        elif q.get("api") == "SYNO.API.Auth" and q.get("method") == "logout":
            SEEN["logout"] += 1
            out = {"success": True}
        body = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


srv = ThreadingHTTPServer(("127.0.0.1", 0), DSM)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(PICTURESTATION_ROOT=os.path.join(WORK, "photo"), PICTURESTATION_DATA=os.path.join(WORK, "data"),
                  PICTURESTATION_INDEX_INTERVAL="0", PICTURESTATION_AUTH="dsm", PICTURESTATION_DSM_APP=APP,
                  PICTURESTATION_DSM_URL=f"http://127.0.0.1:{srv.server_address[1]}")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from starlette.testclient import TestClient  # noqa: E402
from picturestation import app as appmod, dsm, store  # noqa: E402

fails = 0
W = "/photo/webapi/"


def check(name, cond, info=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + ("" if cond else f"  -> {info}"))
    fails += 0 if cond else 1


def client(ip="192.168.1.20"):
    return TestClient(appmod.app, client=(ip, 50000))


def login(c, user, pw, **extra):
    r = c.post(W + "auth.php", data=dict(api="SYNO.PhotoStation.Auth", method="login", version="1",
                                         username=user, password=pw, **extra))
    return r.json()


def code(r):
    return (r.get("error") or {}).get("code")


# a gallery user from before (the install wizard's administrator) with the name of a DSM account
store.db().execute("INSERT INTO users(username, pw_hash, admin, note) VALUES ('admin', ?, 1, 'wizard')",
                   (store.hash_pw("lokalne-heslo"),))
c = client()
info = c.post(W + "info.php", data=dict(api="SYNO.PhotoStation.Info", method="getinfo", version="1")).json()
check("info tells the page to sign in with DSM", info["data"].get("dsm_login") is True, info)

r = login(c, "eva", "evino-heslo")
check("allowed DSM user signs in", r.get("success") and r["data"]["username"] == "eva", r)
u = store.get_user("eva")
check("eva created in the gallery, not admin", u is not None and u["admin"] == 0 and u["note"] == "DSM account", dict(u) if u else u)
check("DSM session closed again", SEEN["logout"] == 1, SEEN)
check("password sent by POST, never in a URL", SEEN["get_password"] == 0, SEEN)
check("eva's local password is not her DSM password", not store.check_pw("evino-heslo", u["pw_hash"]))

r = login(client(), "jano", "janovo-heslo")
check("user without Allow refused (406)", code(r) == 406, r)
check("jano not created", store.get_user("jano") is None)

r = login(client(), "boss", "bossovo-heslo")
check("DSM admin signs in", r.get("success"), r)
check("DSM admin is gallery admin", store.get_user("boss")["admin"] == 1)

c2 = client("192.168.1.30")
r = login(c2, "otp", "otp-heslo")
check("2-step account asks for the code (408)", code(r) == 408, r)
r = login(c2, "otp", "otp-heslo", otp_code="000000")
check("wrong code refused (409)", code(r) == 409, r)
r = login(c2, "otp", "otp-heslo", otp_code="123456")
check("right code signs in", r.get("success"), r)

r = login(client(), "stary", "stare-heslo")
check("expired DSM password refused (412)", code(r) == 412, r)

store.db().execute("UPDATE users SET disabled=1 WHERE username='eva'")
r = login(client("192.168.1.40"), "eva", "evino-heslo")
check("account disabled in the gallery stays refused", code(r) == 407, r)
store.db().execute("UPDATE users SET disabled=0 WHERE username='eva'")

store.db().execute("UPDATE users SET admin=1, dsm_admin=0 WHERE username='eva'")
login(client(), "eva", "evino-heslo")
check("gallery admin rights of a non-DSM-admin stay", store.get_user("eva")["admin"] == 1)
cb = client("192.168.1.50")
login(cb, "boss", "bossovo-heslo")
check("boss's admin right is marked as from DSM", store.get_user("boss")["dsm_admin"] == 1)
ACCOUNTS["boss"] = ("bossovo-heslo", True, False, "")
login(client("192.168.1.51"), "boss", "bossovo-heslo")
check("DSM withdrew admin: gallery admin right gone", store.get_user("boss")["admin"] == 0)
chk = cb.post(W + "auth.php", data=dict(api="SYNO.PhotoStation.Auth", method="checkauth", version="1")).json()
check("and boss's other sign-ins ended", chk["data"]["username"] == "", chk)

before = SEEN["login"]
r = login(client("192.168.1.60"), "admin", "dsm-admin-heslo")
u = store.get_user("admin")
check("the gallery's own user 'admin' is not taken over by the DSM account", code(r) == 407 and u["dsm"] == 0, r)
check("and DSM was not asked for it", SEEN["login"] == before, SEEN["login"] - before)
r = login(client("192.168.1.61"), "admin", "lokalne-heslo")
check("the gallery's own user signs in with its own password", r.get("success") and r["data"]["is_admin"], r)

# saving a user's form with the admin box unchanged keeps the right DSM's
from picturestation import admin as adminmod, setup as setupmod  # noqa: E402
ACCOUNTS["boss"] = ("bossovo-heslo", True, True, "")
login(client("192.168.1.70"), "boss", "bossovo-heslo")
adminmod.user_update(None, {"username": "boss", "admin": True, "note": "x"})
check("unchanged admin box keeps the right from DSM", store.get_user("boss")["dsm_admin"] == 1)

# DSM accepts the password but no longer allows the app: DSM's admin right and the sign-ins go
cd2 = client("192.168.1.71")
login(cd2, "boss", "bossovo-heslo")
ACCOUNTS["boss"] = ("bossovo-heslo", False, True, "")
r = login(client("192.168.1.72"), "boss", "bossovo-heslo")
u = store.get_user("boss")
check("app right withdrawn: 406", code(r) == 406, r)
check("and the admin right from DSM is gone", u["admin"] == 0 and u["dsm_admin"] == 0, dict(u))
chk = cd2.post(W + "auth.php", data=dict(api="SYNO.PhotoStation.Auth", method="checkauth", version="1")).json()
check("and boss's sign-ins ended", chk["data"]["username"] == "", chk)
r = login(client("192.168.1.73"), "boss", "zle")
check("wrong password: 407", code(r) == 407, r)

# the install wizard's reset of a name that is a DSM account: DSM decides again at the next sign-in
ACCOUNTS["boss"] = ("bossovo-heslo", True, False, "")
setupmod._reset_admin({"username": "boss", "password": "wizard-heslo"})
check("reset makes boss a local admin", store.get_user("boss")["dsm"] == 0 and store.get_user("boss")["admin"] == 1)
r = login(client("192.168.1.74"), "boss", "wizard-heslo")
check("then boss signs in with the wizard's password, not DSM's", r.get("success") and r["data"]["is_admin"], r)

# parallel wrong passwords from ONE visitor: no more than DSM_VISITOR_FAILS reach DSM
appmod._fails.clear()
dsm._fails.clear()
SLOW["on"] = True
before = SEEN["login"]
out1 = []
ths = [threading.Thread(target=lambda: out1.append(code(login(client("10.8.8.8"), "eva", "zle"))))
       for _ in range(8)]
[t.start() for t in ths]
[t.join() for t in ths]
SLOW["on"] = False
check(f"8 parallel from one visitor: at most {appmod.DSM_VISITOR_FAILS} reach DSM",
      SEEN["login"] - before <= appmod.DSM_VISITOR_FAILS, (SEEN["login"] - before, out1))
check("no pending sign-ins left behind", not appmod._dsm_pending, appmod._dsm_pending)

# one visitor: at most DSM_VISITOR_FAILS wrong passwords, the rest of the budget stays for others
dsm._fails.clear()
before = SEEN["login"]
cv = client("10.9.9.9")
vc = [code(login(cv, "eva", "zle")) for _ in range(5)]
check(f"one visitor sends at most {appmod.DSM_VISITOR_FAILS} to DSM", SEEN["login"] - before == appmod.DSM_VISITOR_FAILS,
      (SEEN["login"] - before, vc))
check("then that visitor gets 'too many'", vc[-1] == 410, vc)

# parallel wrong passwords cannot slip past the cap
dsm._fails.clear()
SLOW["on"] = True
before = SEEN["login"]
out = []
ths = [threading.Thread(target=lambda i=i: out.append(code(login(client(f"10.7.0.{i}"), "eva", "zle"))))
       for i in range(12)]
[t.start() for t in ths]
[t.join() for t in ths]
SLOW["on"] = False
check(f"12 parallel wrong passwords: at most {dsm.FAIL_CAP} reach DSM", SEEN["login"] - before <= dsm.FAIL_CAP,
      (SEEN["login"] - before, out))

# wrong passwords: at most FAIL_CAP reach DSM within the window, whoever sends them
dsm._fails.clear()
before = SEEN["login"]
codes = [code(login(client(f"10.0.0.{i}"), "eva", "zle")) for i in range(10)]
sent = SEEN["login"] - before
check(f"only {dsm.FAIL_CAP} wrong passwords reach DSM", sent == dsm.FAIL_CAP, (sent, codes))
check("then the gallery answers 'too many' itself", codes[-1] == 410, codes)
r = login(client("10.0.1.1"), "eva", "evino-heslo")
check("while capped even a right password waits (DSM is protected)", code(r) == 410, r)
dsm._fails.clear()
r = login(client("10.0.1.1"), "eva", "evino-heslo")
check("after the window the right password works", r.get("success"), r)

srv.shutdown()
os.environ["PICTURESTATION_DSM_URL"] = "http://127.0.0.1:9"
r = login(client("10.0.2.1"), "eva", "evino-heslo")
check("DSM not reachable: 411, not a wrong password", code(r) == 411, r)

print("\nCHYB:", fails)
sys.exit(1 if fails else 0)
