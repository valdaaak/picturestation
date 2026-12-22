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



def answers(**kw):
    d = os.path.join(WORK, "data", "initial-admin")
    os.makedirs(d, exist_ok=True)
    for k, v in kw.items():
        with open(os.path.join(d, k), "w", encoding="utf-8") as fh:
            fh.write(v + "\n")
    return d


# gallery kept from an earlier install (DSM keeps the package's data): the wizard's admin is set, nothing else
title_before = store.get_setting("title")
d = answers(username="druhy", password="druheheslo1", title="X")
check("reinstall: new name becomes an administrator", setup.init_from_dir(d) == 0)
row = store.db().execute("SELECT admin, pw_hash FROM users WHERE username='druhy'").fetchone()
check("reinstall: druhy is admin with the wizard password", row and row[0] == 1 and store.check_pw("druheheslo1", row[1]))
check("reinstall: title kept", store.get_setting("title") == title_before, store.get_setting("title"))
check("reinstall: answers deleted", not os.path.exists(d))
store.db().execute("UPDATE users SET admin=0, disabled=1 WHERE username='druhy'")
d = answers(username="druhy", password="noveheslo22", title="X")
check("reinstall: existing user reset", setup.init_from_dir(d) == 0)
row = store.db().execute("SELECT admin, disabled, pw_hash FROM users WHERE username='druhy'").fetchone()
check("reinstall: admin again, enabled, new password",
      row and row[0] == 1 and row[1] == 0 and store.check_pw("noveheslo22", row[2])
      and not store.check_pw("druheheslo1", row[2]))
n_users = store.db().execute("SELECT COUNT(*) FROM users").fetchone()[0]
d = answers(username="druhy", password="kratke", title="X")
check("reinstall: short password refused, nothing changed", setup.init_from_dir(d) == 1
      and store.check_pw("noveheslo22", store.get_user("druhy")["pw_hash"]))
check("reinstall: answers deleted after a refusal", not os.path.exists(d))
check("reinstall: no users added", store.db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == n_users)
store.db().execute("DELETE FROM users")
d = answers(username="eva", password="kratke", title="X")
check("install wizard: short password refused", setup.init_from_dir(d) == 1 and not setup._has_users())
d = answers(username="eva", password="evineheslo1", title="Evine fotky")
check("install wizard: administrator created", setup.init_from_dir(d) == 0)
row = store.db().execute("SELECT admin, pw_hash FROM users WHERE username='eva'").fetchone()
check("install wizard: eva is an administrator", row is not None and row[0] == 1)
check("install wizard: password works", row is not None and store.check_pw("evineheslo1", row[1]))
check("install wizard: title saved", store.get_setting("title") == "Evine fotky", store.get_setting("title"))
check("install wizard: answers deleted", not os.path.exists(d))
check("install wizard: no folder is fine", setup.init_from_dir(os.path.join(WORK, "nic")) == 0)

print("\nCHYB:", fails)
sys.exit(1 if fails else 0)
