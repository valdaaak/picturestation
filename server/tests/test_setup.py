# SPDX-License-Identifier: GPL-3.0-or-later
"""First-start wizard (PICTURESTATION_SETUP=wizard). Run: python server/tests/test_setup.py <work folder>"""
import os
import shutil
import sys

WORK = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "_test_setup")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(os.path.join(WORK, "photo"))
os.environ.update(PICTURESTATION_ROOT=os.path.join(WORK, "photo"), PICTURESTATION_DATA=os.path.join(WORK, "data"),
                  PICTURESTATION_INDEX_INTERVAL="0", PICTURESTATION_SETUP="wizard")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from starlette.testclient import TestClient  # noqa: E402
from picturestation import app as appmod, setup, store  # noqa: E402

fails = 0


def check(name, cond, info=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + ("" if cond else f"  -> {info}"))
    fails += 0 if cond else 1


def client(ip):
    return TestClient(appmod.app, client=(ip, 50000))


HOME = "192.168.1.20"
GOOD = {"username": "jana", "password": "janaheslo1", "title": "Naše fotky", "language": "sk"}

CODE = "test-setup-code-123"
os.makedirs(os.path.join(WORK, "data"), exist_ok=True)
with open(setup.code_file(), "w") as fh:
    fh.write(CODE + "\n")
J = {"X-Setup-Code": CODE}

c = client(HOME)
check("index shows the wizard", "window.PS_SETUP=true" in c.get("/").text)

r = c.post("/api/setup", json=GOOD)
check("without the setup code refused", r.status_code == 403, r.status_code)
r = c.post("/api/setup", json=GOOD, headers={"X-Setup-Code": "wrong"})
check("wrong setup code refused", r.status_code == 403, r.status_code)
r = client("8.8.8.8").post("/api/setup", json=GOOD, headers=J)
check("internet address refused", r.status_code == 403, r.status_code)
r = c.post("/api/setup", json=GOOD, headers=dict(J, **{"X-Forwarded-For": "8.8.8.8"}))
check("public address behind a proxy refused", r.status_code == 403, r.status_code)
r = c.post("/api/setup", content=b"username=jana", headers=dict(J, **{"Content-Type": "application/x-www-form-urlencoded"}))
check("form post refused (CSRF)", r.status_code == 415, r.status_code)
r = c.post("/api/setup", json=dict(GOOD, password="kratke"), headers=J)
check("short password refused", r.status_code == 400, r.status_code)
r = c.post("/api/setup", json=dict(GOOD, username="@zly"), headers=J)
check("invalid name refused", r.status_code == 400, r.status_code)
r = c.post("/api/setup", json=dict(GOOD, password="kratke"), headers=dict(J, **{"X-Lang": "sk"}))
check("error in Slovak", "Heslo musí mať aspoň 8 znakov." in r.json().get("error", ""), r.text)
check("still no user after the refusals", setup.needed())

r = c.post("/api/setup", json=GOOD, headers=J)
check("setup from the home network", r.status_code == 200 and r.json().get("username") == "jana", r.text)
check("session cookie set", any(k for k in c.cookies.keys()), dict(c.cookies))
a = c.post("/photo/webapi/auth.php", data={"api": "SYNO.PhotoStation.Auth", "method": "checkauth", "version": "1"}).json()
check("signed in as an administrator", a.get("data", {}).get("username") == "jana" and a["data"].get("is_admin"), a)
check("title saved", store.get_setting("title") == "Naše fotky", store.get_setting("title"))
check("setup code deleted", not os.path.exists(setup.code_file()))
check("language saved", store.get_setting("language") == "sk", store.get_setting("language"))

r = client("192.168.1.99").post("/api/setup", json=dict(GOOD, username="druhy"), headers=J)
check("second setup refused", r.status_code == 409, r.status_code)
check("index no longer shows the wizard", "window.PS_SETUP=false" in client(HOME).get("/").text)
check("only one user", store.db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1)

check("IPv4-mapped IPv6 home address counts as home", setup._local("::ffff:10.0.0.5"))
check("public IPv6 is not home", not setup._local("2a00:1450:4001::1"))

print("\nCHYB:", fails)
sys.exit(1 if fails else 0)
