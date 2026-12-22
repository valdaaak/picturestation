# SPDX-License-Identifier: GPL-3.0-or-later
"""Personal galleries over homes/<user>/Photos (Synology package, PICTURESTATION_HOMES) with DSM accounts.
Run: python server/tests/test_personal.py <work folder>"""
import json
import os
import shutil
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WORK = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "_test_personal")
shutil.rmtree(WORK, ignore_errors=True)
APP = "SYNO.SDS._ThirdParty.App.Picturestation"
HOMES = os.path.join(WORK, "homes")
for d in ("photo/Spolocne", "homes/eva/Photos/Dovolenka", "homes/boss/Photos/Firma", "homes/fero",
          "homes/zuza/Photos/Zuzine", "galleries/zuza"):
    os.makedirs(os.path.join(WORK, d))
for f in ("homes/eva/Photos/Dovolenka/more.jpg", "photo/Spolocne/a.jpg"):
    from PIL import Image
    Image.new("RGB", (40, 30), (200, 100, 50)).save(os.path.join(WORK, f))

# fake DSM: name -> (password, may use the app, DSM admin)
ACCOUNTS = {"eva": ("evino", True, False), "boss": ("bossovo", True, True), "fero": ("ferovo", True, False),
            "zuza": ("zuzino", True, False), "babka": ("dsm-babka", True, False)}
SEEN = {"login": 0}


class DSM(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        q = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        out = {"success": True}
        if q.get("api") == "SYNO.API.Auth" and q.get("method") == "login":
            SEEN["login"] += 1
            a = ACCOUNTS.get(q.get("account"))
            out = ({"success": True, "data": {"sid": "sid-" + q["account"]}} if a and a[0] == q.get("passwd")
                   else {"success": False, "error": {"code": 400}})
        elif q.get("api") == "SYNO.Core.Desktop.Initdata":
            a = ACCOUNTS[q["_sid"][4:]]
            out = {"success": True, "data": {"AppPrivilege": {APP: a[1]}, "Session": {"is_admin": a[2]}}}
        body = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


srv = ThreadingHTTPServer(("127.0.0.1", 0), DSM)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(PICTURESTATION_ROOT=os.path.join(WORK, "photo"), PICTURESTATION_DATA=os.path.join(WORK, "data"),
                  PICTURESTATION_INDEX_INTERVAL="0", PICTURESTATION_AUTH="dsm", PICTURESTATION_DSM_APP=APP,
                  PICTURESTATION_DSM_URL=f"http://127.0.0.1:{srv.server_address[1]}",
                  PICTURESTATION_HOMES=HOMES, PICTURESTATION_GALLERY_ROOTS=os.path.join(WORK, "galleries"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from starlette.testclient import TestClient  # noqa: E402
from picturestation import admin as adminmod, app as appmod, config, galleries, store  # noqa: E402

fails = 0


def check(name, cond, info=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + ("" if cond else f"  -> {info}"))
    fails += 0 if cond else 1


def client(ip):
    return TestClient(appmod.app, client=(ip, 50000), follow_redirects=False)


def post(c, base, script, **data):
    return c.post(base + "/photo/webapi/" + script, data=dict(version="1", **data)).json()


def login(c, user, pw, base=""):
    return post(c, base, "auth.php", api="SYNO.PhotoStation.Auth", method="login", username=user, password=pw)


def info(c, base=""):
    return post(c, base, "info.php", api="SYNO.PhotoStation.Info", method="getinfo")["data"]


def whoami(c, base=""):
    return post(c, base, "auth.php", api="SYNO.PhotoStation.Auth", method="checkauth")["data"]


def albums(c, base=""):
    r = post(c, base, "album.php", api="SYNO.PhotoStation.Album", method="list", offset="0", limit="50",
             type="album,photo")
    return [i["info"]["name"] for i in r["data"]["items"]] if r.get("success") else r


def code(r):
    return (r.get("error") or {}).get("code")


# eva signs in to the shared photos: her personal gallery appears
ce = client("10.0.0.1")
r = login(ce, "eva", "evino")
check("eva signs in", r.get("success"), r)
row = store.main_db().execute("SELECT * FROM galleries WHERE name='eva'").fetchone()
check("personal gallery eva created over her Photos", row is not None and row["owner"] == "eva"
      and row["root"] == os.path.realpath(os.path.join(HOMES, "eva", "Photos")), dict(row) if row else row)
check("info offers 'My photos'", info(ce).get("my_gallery") == "/api/my-gallery", info(ce))

# the link signs her in there too (no second password or 2-step code)
before = SEEN["login"]
r = ce.get("/api/my-gallery")
check("my-gallery goes to /~eva/", r.status_code == 302 and r.headers["location"] == "/~eva/", (r.status_code, r.headers))
check("and sets the gallery's own sign-in", "PS_EVA" in r.headers.get("set-cookie", ""), r.headers.get("set-cookie"))
check("without asking DSM again", SEEN["login"] == before)
me = whoami(ce, "/~eva")
check("eva is the administrator of her gallery", me["username"] == "eva" and me["is_admin"], me)
check("she sees her photos there", albums(ce, "/~eva") == ["Dovolenka"], albums(ce, "/~eva"))
check("and the way back to the shared photos", info(ce, "/~eva").get("main_gallery") == "/", info(ce, "/~eva"))
check("eva sees nothing in the shared photos until she is given access", albums(ce) == [], albums(ce))

# the NAS administrator is not administrator of eva's gallery and sees nothing there
cb = client("10.0.0.2")
r = login(cb, "boss", "bossovo")
check("boss (DSM admin) is admin of the shared photos", r.get("success") and r["data"]["is_admin"], r)
check("shared photos stay as they were", albums(cb) == ["Spolocne"], albums(cb))
r = login(cb, "boss", "bossovo", "/~eva")
check("boss may sign in to eva's gallery", r.get("success"), r)
check("but is not its administrator", not r["data"]["is_admin"], r)
check("and sees none of her photos", albums(cb, "/~eva") == [], albums(cb, "/~eva"))
check("boss got his own gallery too", galleries.personal_for("boss") == "/~boss/")

# no Photos folder: no gallery, no link
cf = client("10.0.0.3")
login(cf, "fero", "ferovo")
check("fero without Photos: no gallery", galleries.personal_for("fero") == "" and not info(cf).get("my_gallery"),
      info(cf))
r = cf.get("/api/my-gallery")
check("fero's my-gallery goes back to the shared photos", r.headers.get("location") == "/", r.headers)

# a gallery made in Settings is never taken over by a DSM account of the same name
store.main_db().execute("INSERT INTO galleries(name, title, root, hostnames, enabled, created) "
                        "VALUES ('zuza','Zuza z nastavení',?, '', 1, 0)", (os.path.join(WORK, "galleries", "zuza"),))
galleries.invalidate()
cz = client("10.0.0.4")
login(cz, "zuza", "zuzino")
row = store.main_db().execute("SELECT * FROM galleries WHERE name='zuza'").fetchone()
check("zuza's gallery from Settings stays as it was", row["owner"] == "" and row["title"] == "Zuza z nastavení", dict(row))
check("and zuza gets no link to it", not info(cz).get("my_gallery"), info(cz))

# eva adds her own user, who has no DSM account
g = galleries.by_name("eva")
tok = config.use(g)
try:
    check("by default eva may not add users", adminmod.state(None, {})["can_add_users"] is False)
    try:
        adminmod.user_create(None, {"username": "babka", "password": "babkine-heslo"})
        check("adding a user without the right is refused", False)
    except adminmod.AdminError:
        check("adding a user without the right is refused", store.get_user("babka") is None)
finally:
    config.reset(tok)
adminmod.user_update(None, {"username": "eva", "personal_users": True})  # the NAS admin allows it (main gallery)
tok = config.use(g)
try:
    check("then she may", adminmod.state(None, {})["can_add_users"] is True)
    adminmod.user_create(None, {"username": "babka", "password": "babkine-heslo"})
    # her own gallery cannot give itself the right: it is read from the main gallery only
    adminmod.user_update(None, {"username": "eva", "personal_users": False})
    check("the right is not changed from inside her gallery", galleries.may_add_users())
finally:
    config.reset(tok)
before = SEEN["login"]
ck = client("10.0.0.5")
r = login(ck, "babka", "babkine-heslo", "/~eva")
check("eva's own user signs in to her gallery", r.get("success") and not r["data"]["is_admin"], r)
check("with the gallery's password, DSM not asked", SEEN["login"] == before)
r = login(ck, "babka", "dsm-babka", "/~eva")
check("a DSM account of the same name does not get in as her", code(r) == 407, r)
r = login(ck, "babka", "babkine-heslo")
check("eva's user does not exist in the shared photos", code(r) == 407, r)

# a fresh DSM user of eva's gallery who is not its owner does not become its admin
cz2 = client("10.0.0.6")
r = login(cz2, "zuza", "zuzino", "/~eva")
check("another DSM user is a plain user in eva's gallery", r.get("success") and not r["data"]["is_admin"], r)

# a gallery made in Settings cannot be put over the homes, nor can the main admin add admins to eva's
try:
    galleries.check_root(os.path.join(HOMES, "eva", "Photos"))
    check("a Settings gallery over homes is refused", False)
except galleries.GalleryError:
    check("a Settings gallery over homes is refused", True)
try:
    galleries.set_admin("eva", "spion", "spionove-heslo")
    check("main admin cannot add an admin to a personal gallery", False)
except galleries.GalleryError:
    check("main admin cannot add an admin to a personal gallery", True)

# DSM withdraws eva's app right: her sign-ins end in her personal gallery too
ACCOUNTS["eva"] = ("evino", False, False)
r = login(client("10.0.0.7"), "eva", "evino")
check("eva refused when DSM withdraws the app (406)", code(r) == 406, r)
check("and her sign-in in /~eva/ ended", whoami(ce, "/~eva")["username"] == "", whoami(ce, "/~eva"))
ACCOUNTS["eva"] = ("evino", True, False)

# the owner replaces Photos with a link to someone else's photos: the gallery stops
ph = os.path.join(HOMES, "eva", "Photos")
os.rename(ph, ph + "-old")
try:
    os.symlink(os.path.join(HOMES, "boss", "Photos"), ph, target_is_directory=True)
    linked = True
except OSError:
    linked = False
    print("SKIP symlink test (no symlink right on this system)")
if linked:
    galleries.invalidate()
    r = ce.get("/~eva/")
    check("eva's gallery after a link swap is unavailable", r.status_code == 404, r.status_code)
    check("and gets no link", galleries.personal_for("eva") == "")
    os.remove(ph)
os.rename(ph + "-old", ph)
galleries.invalidate()

# deleted and made again: a fresh database, not the old one through a cached connection
if os.name == "nt":
    print("SKIP delete test (Windows cannot move a database file that is open)")
else:
    galleries.delete("eva")
    login(client("10.0.0.8"), "eva", "evino")
    g = galleries.by_name("eva")
    tok = config.use(g)
    try:
        check("a gallery made again starts empty (no babka)",
              store.get_user("babka") is None and store.get_user("eva")["admin"] == 1)
    finally:
        config.reset(tok)

print("\nCHYB:", fails)
srv.shutdown()
sys.exit(1 if fails else 0)
