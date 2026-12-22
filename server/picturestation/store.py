# SPDX-License-Identifier: GPL-3.0-or-later
"""SQLite: pouzivatelia, prava na albumy, sessions, cache metadat."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time

from . import config

GUEST = "@guest"  # pseudo-pouzivatel pre pristup bez prihlasenia
GROUP_PREFIX = "#"  # prava skupiny su v tabulke access pod menom '#<skupina>'

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY COLLATE NOCASE,
    pw_hash  TEXT NOT NULL,
    admin    INTEGER NOT NULL DEFAULT 0,
    disabled INTEGER NOT NULL DEFAULT 0,
    note     TEXT
);
-- path = relativna cesta albumu; '' = cely koren. Pravo plati pre album aj vsetky podalbumy.
-- deny = 1: vylucenie albumu (najkonkretnejsie pravidlo vyhrava)
CREATE TABLE IF NOT EXISTS access (
    username TEXT NOT NULL COLLATE NOCASE,
    path     TEXT NOT NULL,
    upload   INTEGER NOT NULL DEFAULT 0,
    manage   INTEGER NOT NULL DEFAULT 0,
    deny     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (username, path)
);
CREATE TABLE IF NOT EXISTS sessions (
    sid      TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    expires  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    path     TEXT PRIMARY KEY,
    mtime    REAL NOT NULL,
    size     INTEGER NOT NULL,
    kind     TEXT NOT NULL,
    data     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS meta_kind ON meta(kind);
CREATE TABLE IF NOT EXISTS groups (
    name     TEXT PRIMARY KEY COLLATE NOCASE,
    note     TEXT
);
CREATE TABLE IF NOT EXISTS group_members (
    groupname TEXT NOT NULL COLLATE NOCASE,
    username  TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (groupname, username)
);
CREATE TABLE IF NOT EXISTS settings (
    key      TEXT PRIMARY KEY,
    value    TEXT
);
-- mode: private | password  (verejny = pravo pre @guest v tabulke access)
CREATE TABLE IF NOT EXISTS album_props (
    path        TEXT PRIMARY KEY,
    title       TEXT,
    description TEXT,
    cover       TEXT,
    mode        TEXT NOT NULL DEFAULT 'private',
    pw_hash     TEXT,
    album_order TEXT            -- zoradenie podalbumov: asc | desc (NULL = asc)
);
-- zdielanie odkazom: kind = album | photo | video, path = album alebo subor
CREATE TABLE IF NOT EXISTS shares (
    token          TEXT PRIMARY KEY,
    path           TEXT NOT NULL,
    kind           TEXT NOT NULL,
    created_by     TEXT,
    created        INTEGER NOT NULL,
    expires        INTEGER,
    allow_download INTEGER NOT NULL DEFAULT 0,
    note           TEXT
);
CREATE TABLE IF NOT EXISTS comments (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    path      TEXT NOT NULL,
    author    TEXT NOT NULL,
    username  TEXT,
    email     TEXT,
    text      TEXT NOT NULL,
    created   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS comments_path ON comments(path);
CREATE TABLE IF NOT EXISTS tags (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT NOT NULL UNIQUE COLLATE NOCASE
);
-- source: manual = pridal admin v galerii, file = klucove slovo zo suboru (IPTC/XMP), synology = tag zo Synology Photos
CREATE TABLE IF NOT EXISTS item_tags (
    path      TEXT NOT NULL,
    tag_id    INTEGER NOT NULL,
    source    TEXT NOT NULL DEFAULT 'manual',
    PRIMARY KEY (path, tag_id)
);
-- tagy zo suboru, ktore admin rucne odobral (indexer ich nema vracat)
CREATE TABLE IF NOT EXISTS tag_suppress (
    path      TEXT NOT NULL,
    tag_id    INTEGER NOT NULL,
    PRIMARY KEY (path, tag_id)
);
CREATE INDEX IF NOT EXISTS item_tags_tag ON item_tags(tag_id);
-- chytre albumy: criteria = JSON {tags:[id], places:["cc|obec"], countries:["cc"], date_from, date_to, types:[..], path}
CREATE TABLE IF NOT EXISTS smart_albums (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    criteria   TEXT NOT NULL,
    created_by TEXT,
    created    INTEGER NOT NULL
);
-- ludia zo Synology Photos (spolocny priestor), prebera synosync; id = id osoby v Synology Photos
CREATE TABLE IF NOT EXISTS people (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    face_key   TEXT,          -- cache_key vyrezu tvare zo Synology Photos (zmena = stiahnut znova)
    cover_path TEXT           -- fotka, z ktorej je vyrez tvare (ukazat len tomu, kto ju smie vidiet)
);
CREATE TABLE IF NOT EXISTS people_items (
    person_id INTEGER NOT NULL,
    path      TEXT NOT NULL,
    PRIMARY KEY (person_id, path)
);
CREATE INDEX IF NOT EXISTS people_items_path ON people_items(path);
-- co videl posledny prechod indexu (zaklad pre rozpoznanie presunov; meta sa dopisuje aj priebezne)
CREATE TABLE IF NOT EXISTS last_seen (
    path     TEXT PRIMARY KEY,
    size     INTEGER NOT NULL
);
-- historia presunov albumov/suborov (kind: auto | manual | auto-file)
CREATE TABLE IF NOT EXISTS moves (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    old      TEXT NOT NULL,
    new      TEXT NOT NULL,
    kind     TEXT NOT NULL,
    created  INTEGER NOT NULL
);
-- presuny, kde index nasiel viac kandidatov (rozhodne admin)
CREATE TABLE IF NOT EXISTS moves_pending (
    old        TEXT PRIMARY KEY,
    candidates TEXT NOT NULL,
    created    INTEGER NOT NULL
);
-- navrhy pouzivatelov na oznacenie fotky tagom Best Foto (srdiecko); schvaluje alebo zamieta admin
CREATE TABLE IF NOT EXISTS best_proposals (
    path      TEXT NOT NULL,
    username  TEXT NOT NULL,
    created   INTEGER NOT NULL,
    PRIMARY KEY (path, username)
);
CREATE TABLE IF NOT EXISTS unlocks (
    sid      TEXT NOT NULL,
    path     TEXT NOT NULL,
    PRIMARY KEY (sid, path)
);
-- paired devices (the LG TV app): a named, long-lived session; see pairing.py and Settings, TV
CREATE TABLE IF NOT EXISTS devices (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    sid       TEXT NOT NULL UNIQUE,
    name      TEXT NOT NULL,
    username  TEXT NOT NULL,
    created   INTEGER NOT NULL,
    last_seen INTEGER NOT NULL DEFAULT 0
);
-- private galleries (used in the main gallery's database only)
CREATE TABLE IF NOT EXISTS galleries (
    name      TEXT PRIMARY KEY,
    title     TEXT NOT NULL DEFAULT '',
    root      TEXT NOT NULL,
    hostnames TEXT NOT NULL DEFAULT '',
    enabled   INTEGER NOT NULL DEFAULT 1,
    created   INTEGER NOT NULL
);
"""


def valid_name(name: str) -> bool:
    """Meno pouzivatela alebo skupiny: bez specialnych prefixov a riadiacich znakov."""
    name = (name or "").strip()
    return (0 < len(name) <= 64 and not name.startswith(("@", "#"))
            and all(c.isprintable() and c not in "/\\" for c in name))


def get_setting(key: str, default=None):
    row = db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return default if row is None or row["value"] is None else row["value"]


def set_setting(key: str, value):
    db().execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))


# Prepinace obmedzeni (kluc -> predvolena hodnota). Na admina sa nevztahuju.
FLAGS = {
    "allow_download_user": True,    # prihlaseni mozu stiahnut original fotky
    "allow_download_guest": True,   # hostia mozu stiahnut original fotky
    "hide_gps": False,              # skryt polohu (GPS) pred vsetkymi okrem admina
    "hide_detail_user": False,      # skryt udaje z fotoaparatu pred prihlasenymi
    "hide_detail_guest": False,     # skryt udaje z fotoaparatu pred hostami
    "disable_timeline": False,      # vypnut casovu os
    "disable_search": False,        # vypnut vyhladavanie
    "allow_comment_user": True,     # prihlaseni mozu komentovat
    "allow_comment_guest": False,   # hostia mozu komentovat
    "root_files_public": False,     # fotky priamo v koreni (nie albumy) vidi kazdy, aj bez prihlasenia
    "people_for_guest": False,      # hostia bez prihlasenia vidia mena ludi na fotkach
    "live_photos": True,            # Live Photos: fotka a jej kratke video s rovnakym menom ako jedna polozka
}


def flag(key: str) -> bool:
    v = get_setting(key)
    return FLAGS[key] if v is None else v == "1"


def flags() -> dict:
    return {k: flag(k) for k in FLAGS}


_generation = [0]  # raised when a gallery is deleted: every thread drops its cached connections


def forget_connections():
    _generation[0] += 1


def db() -> sqlite3.Connection:
    """Database of the current gallery (one connection per gallery and thread)."""
    g = config.current()
    cons = getattr(_local, "cons", None)
    if cons is None or getattr(_local, "gen", None) != _generation[0]:
        for c in (cons or {}).values():
            try:
                c.close()
            except Exception:
                pass
        cons = _local.cons = {}
        _local.gen = _generation[0]
    con = cons.get(g.db_path)
    if con is None:
        os.makedirs(g.data_dir, exist_ok=True)
        con = sqlite3.connect(g.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.executescript(SCHEMA)
        # migracia starsich databaz
        cols = {r[1] for r in con.execute("PRAGMA table_info(item_tags)")}
        if "source" not in cols:
            con.execute("ALTER TABLE item_tags ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
        if "deny" not in {r[1] for r in con.execute("PRAGMA table_info(access)")}:
            con.execute("ALTER TABLE access ADD COLUMN deny INTEGER NOT NULL DEFAULT 0")
        if "album_order" not in {r[1] for r in con.execute("PRAGMA table_info(album_props)")}:
            con.execute("ALTER TABLE album_props ADD COLUMN album_order TEXT")
        ucols = {r[1] for r in con.execute("PRAGMA table_info(users)")}
        if "dsm_admin" not in ucols:
            # 1 = the administrator right came from DSM (sign-in with DSM accounts) and goes with it
            con.execute("ALTER TABLE users ADD COLUMN dsm_admin INTEGER NOT NULL DEFAULT 0")
        if "dsm" not in ucols:
            # 1 = a DSM account (sign-in with DSM accounts); 0 = the gallery's own user
            con.execute("ALTER TABLE users ADD COLUMN dsm INTEGER NOT NULL DEFAULT 0")
        if "personal_users" not in ucols:
            # main gallery, DSM account: may add its own users (name and password) in its personal gallery
            con.execute("ALTER TABLE users ADD COLUMN personal_users INTEGER NOT NULL DEFAULT 0")
        if "owner" not in {r[1] for r in con.execute("PRAGMA table_info(galleries)")}:
            # the DSM account whose home folder the gallery shows ('' = a gallery made in Settings)
            con.execute("ALTER TABLE galleries ADD COLUMN owner TEXT NOT NULL DEFAULT ''")
        pcols = {r[1] for r in con.execute("PRAGMA table_info(people)")}
        for col in ("face_key", "cover_path"):
            if col not in pcols:
                con.execute(f"ALTER TABLE people ADD COLUMN {col} TEXT")
        cons[g.db_path] = con
    return con


def _is_app(req) -> bool:
    """A client that keeps its session itself instead of a browser cookie: the DS photo app (User-Agent
    Synology-...) and the Picturestation app for LG webOS TVs (a packaged web app, User-Agent ...WebAppManager)."""
    ua = req.headers.get("user-agent", "").lower()
    return "mozilla" not in ua or "webappmanager" in ua


def request_sid(req, params=None):
    """Session id of a request in the current gallery: its cookie (web). The DS photo app (not a browser)
    additionally sends it in the PHPSESSID cookie, the PHPSESSID URL parameter or the X-SYNO-TOKEN header.
    Browsers only ever use the cookie, so the URL parameter cannot leak a web session via the Referer."""
    g = config.current()
    sid = req.cookies.get(g.cookie)
    if not sid and _is_app(req):
        sid = (req.cookies.get("PHPSESSID") if g.cookie != "PHPSESSID" else None) \
            or (params or {}).get("PHPSESSID") or req.headers.get("x-syno-token")
    return sid or None


def is_https(req) -> bool:
    """True when the client reached us over HTTPS (uvicorn sets scheme from X-Forwarded-Proto of a trusted proxy)."""
    return req.url.scheme == "https" or req.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"


def set_session_cookie(resp, req, sid):
    g = config.current()
    kw = dict(path=g.cookie_path, httponly=True, samesite="lax", secure=is_https(req),
              max_age=config.SESSION_DAYS * 86400)
    resp.set_cookie(g.cookie, sid, **kw)
    if g.cookie != "PHPSESSID" and _is_app(req):
        # appka DS photo hlada sid len v cookie s menom PHPSESSID (AbsConnectionManager.getSessionId)
        resp.set_cookie("PHPSESSID", sid, **kw)


def clear_session_cookie(resp, req):
    g = config.current()
    resp.delete_cookie(g.cookie, path=g.cookie_path)
    if g.cookie != "PHPSESSID" and _is_app(req):
        resp.delete_cookie("PHPSESSID", path=g.cookie_path)


def default_title() -> str:
    g = config.current()
    return g.title or (config.TITLE if g.is_main else g.name)


def main_db() -> sqlite3.Connection:
    """Database of the main gallery (the list of private galleries lives there)."""
    tok = config.use(config.MAIN)
    try:
        return db()
    finally:
        config.reset(tok)


# ---------- hesla ----------
def hash_pw(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt$14$8$1${salt.hex()}${h.hex()}"


def check_pw(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2**int(n), r=int(r), p=int(p))
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


# ---------- pouzivatelia ----------
def get_user(username: str):
    return db().execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()


def is_local_user(name: str) -> bool:
    """The gallery has its own user of this name (not a DSM account): signs in with the gallery's password,
    DSM is not asked. Such a user exists only in this gallery."""
    return db().execute("SELECT 1 FROM users WHERE username=? COLLATE NOCASE AND dsm=0",
                        ((name or "").strip(),)).fetchone() is not None


def dsm_user(name: str, dsm_admin: bool):
    """The gallery user for a DSM account DSM has just accepted: created on the first sign-in, an
    administrator while it is one in DSM. An administrator right that came from DSM goes when DSM withdraws
    it (with the user's other sign-ins); one given in the gallery's settings stays. The local password is not
    used in this mode. None when the account is disabled in the gallery or the name cannot be a gallery user
    name."""
    if not valid_name(name):
        return None
    d = db()
    u = d.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (name,)).fetchone()
    if u is None:
        d.execute("INSERT INTO users(username, pw_hash, admin, note, dsm_admin, dsm) VALUES (?,?,?,?,?,1)",
                  (name, hash_pw(secrets.token_urlsafe(24)), int(dsm_admin), "DSM account", int(dsm_admin)))
        return get_user(name)
    if u["disabled"]:
        return None
    if not u["dsm"]:
        # the gallery's own user of this name signs in with its own password (is_local_user), never as this
        # DSM account
        return None
    if dsm_admin and not u["admin"]:
        d.execute("UPDATE users SET admin=1, dsm_admin=1 WHERE username=?", (u["username"],))
    elif not dsm_admin and u["dsm_admin"]:
        d.execute("UPDATE users SET admin=0, dsm_admin=0 WHERE username=?", (u["username"],))
        d.execute("DELETE FROM sessions WHERE username=?", (u["username"],))
    return get_user(u["username"])


def dsm_revoke(name: str):
    """DSM accepted the password but no longer lets this account use the app: an administrator right that
    came from DSM goes, and so do the account's sign-ins."""
    d = db()
    u = d.execute("SELECT username FROM users WHERE username=? COLLATE NOCASE AND dsm=1", (name,)).fetchone()
    if u is not None:
        d.execute("UPDATE users SET admin=0 WHERE username=? AND dsm_admin=1", (u["username"],))
        d.execute("UPDATE users SET dsm_admin=0 WHERE username=?", (u["username"],))
        d.execute("DELETE FROM sessions WHERE username=?", (u["username"],))


def authenticate(username: str, pw: str):
    u = get_user(username)
    if u is None:
        check_pw(pw, hash_pw("x"))  # rovnaky cas odpovede pre neexistujuceho pouzivatela
        return None
    ok = check_pw(pw, u["pw_hash"])  # run scrypt first so a disabled account is not detectable by timing
    if u["disabled"] or not ok:
        return None
    return u


_exists_cache = {}  # (koren galerie, cesta) -> (cas, existuje)


def _dir_exists(rel: str) -> bool:
    """Existuje album na disku? Cache 60 s (kontroluje sa len pri zhode mena, teda zriedka)."""
    now = time.time()
    root = config.current().root
    c = _exists_cache.get((root, rel))
    if c and now - c[0] < 60:
        return c[1]
    ok = os.path.isdir(os.path.join(root, rel))
    _exists_cache[(root, rel)] = (now, ok)
    return ok


def _under(rel: str, path: str) -> bool:
    """rel je album path alebo jeho podalbum ('' = cely koren)."""
    return path == "" or rel == path or rel.startswith(path + "/")


class Perm:
    """Prava jedneho pouzivatela (alebo hosta) nad stromom albumov."""

    def __init__(self, username: str, admin: bool, grants, pw_albums=(), unlocked=()):
        """grants = riadky z access; kazdy ma path, deny a '_own' (vlastne pravidlo vs. skupiny)."""
        self.username = username
        self.admin = admin
        # pravidla: (path, deny, own)
        self.rules = [(g["path"], bool(g["deny"]), bool(g["_own"])) for g in grants]
        # cesta -> najsilnejsie pravidlo na nej (own, deny); vyhladanie podla predkov = O(hlbka), nie O(pocet pravidiel)
        self._map = {}
        for p, deny, own in self.rules:
            k = (own, deny)
            if p not in self._map or k > self._map[p]:
                self._map[p] = k
        # ochrana pri presune: meno vylucenych albumov -> ich cesty
        self._deny_names = {}
        for p, deny, _ in self.rules:
            if deny and p:
                self._deny_names.setdefault(p.rsplit("/", 1)[-1], set()).add(p)
        self.grants = {p: (False, False) for p, deny, _ in self.rules if not deny}
        self.denies = {p for p, deny, _ in self.rules if deny}
        self.pw_albums = set(pw_albums)   # albumy chranene heslom (vidi ich kazdy so zamkom)
        self.unlocked = set(unlocked)     # albumy odomknute heslom v tejto session
        self.forced = set()               # albumy zo zdielaneho odkazu (vylucenie na ne neplati)
        self.items = set()                # jednotlive subory pristupne cez zdielany odkaz
        self._folder_memo = {}            # priecinok -> can_browse (lists over 70,000 files ask per file)
        self._memo_ver = None

    def can_item(self, rel: str) -> bool:
        """Pristup k suboru: cez album, alebo priamo zdielany subor."""
        if rel in self.items:
            return True
        folder = rel.rsplit("/", 1)[0] if "/" in rel else ""
        ver = (len(self.unlocked), len(self.forced), len(self.pw_albums), self.root_public)
        if ver != self._memo_ver:
            self._folder_memo, self._memo_ver = {}, ver
        ok = self._folder_memo.get(folder)
        if ok is None:
            ok = self._folder_memo[folder] = self.can_browse(folder)
        return ok

    def best_rule(self, rel: str):
        """(cesta, vylucenie, vlastne) rozhodujuceho pravidla, alebo None.
        Najkonkretnejsie pravidlo vyhrava; pri rovnakej ceste vlastne pred skupinovym, potom vylucenie."""
        p = rel
        while True:
            k = self._map.get(p)
            if k is not None:
                return (p, k[1], k[0])
            if p == "":
                return None
            p = p.rsplit("/", 1)[0] if "/" in p else ""

    def _rule(self, rel: str):
        """True = povolene, False = vylucene, None = ziadne pravidlo."""
        b = self.best_rule(rel)
        return None if b is None else not b[1]

    def _moved_deny(self, rel: str) -> bool:
        """Album (alebo jeho predok) ma rovnake meno ako vylucany album, ktory zo svojho miesta zmizol
        (napr. presun 2026-08-08 X -> 2026/2026-08-08 X pred spracovanim indexom). Radsej skryt."""
        if not self._deny_names:
            return False
        a = rel
        while a:
            name = a.rsplit("/", 1)[-1]
            for dp in self._deny_names.get(name, ()):
                if dp != a and not _dir_exists(dp):
                    return True
            a = a.rsplit("/", 1)[0] if "/" in a else ""
        return False

    def _rule_allows(self, rel: str) -> bool:
        if self._rule(rel) is not True:
            return False
        br = self.best_rule(rel)
        # vylucenie s chybajucim povodnym miestom plati aj na novom mieste, kym ho index neprenesie
        if br and br[0] != rel and self._moved_deny(rel):
            return False
        return True

    def _excluded(self, rel: str) -> bool:
        """Vylucenie ma prednost aj pred albumom s heslom."""
        return not self.admin and self._rule(rel) is False

    root_public = False  # fotky priamo v koreni su verejne (len koren, nededi sa do albumov)

    def _pw_ok(self, rel: str) -> bool:
        """Inherited access (unlocking an ancestor, or a share link over a parent) must still stop at a
        nearer password album that was not itself unlocked or shared."""
        own = self.pw_owner(rel)
        return own is None or own in self.unlocked or own in self.forced

    def can_browse(self, rel: str) -> bool:
        if rel == "" and self.root_public:
            return True
        return (self.admin or self._rule_allows(rel)
                or (any(_under(rel, p) for p in self.unlocked) and not self._excluded(rel) and self._pw_ok(rel))
                or (any(_under(rel, p) for p in self.forced) and self._pw_ok(rel)))

    def pw_owner(self, rel: str):
        """Najblizsi album s heslom, pod ktory rel patri (None = ziadny)."""
        best = None
        for p in self.pw_albums:
            if _under(rel, p) and (best is None or len(p) > len(best)):
                best = p
        return best

    def is_locked(self, rel: str) -> bool:
        return not self.can_browse(rel) and self.pw_owner(rel) is not None and not self._excluded(rel)

    def is_ancestor(self, rel: str) -> bool:
        """Album nie je pristupny, ale lezi na ceste k pristupnemu (zobrazi sa len cesta dalej)."""
        if self.admin:
            return False
        pre = "" if rel == "" else rel + "/"
        targets = ([p for p in self.grants if p and self._rule_allows(p)]
                   + [p for p in self.pw_albums if not self._excluded(p)] + list(self.forced))
        return any(p != rel and p.startswith(pre) for p in targets if p)

    def can_see(self, rel: str) -> bool:
        return (self.can_browse(rel) or self.is_ancestor(rel)
                or (rel in self.pw_albums and not self._excluded(rel)))

    def can_upload(self, rel: str) -> bool:
        return False  # NFS je len na citanie

    def can_manage(self, rel: str) -> bool:
        return False  # zatial ziadne upravy

    def album_permission(self, rel: str) -> dict:
        return {"browse": self.can_browse(rel), "upload": self.can_upload(rel), "manage": self.can_manage(rel)}


def perm_for(username, sid=None) -> Perm:
    pw_albums = [r["path"] for r in db().execute("SELECT path FROM album_props WHERE mode='password'")]
    unlocked = [r["path"] for r in db().execute("SELECT path FROM unlocks WHERE sid=?", (sid,))] if sid else []
    p = _perm_base(username)
    p.pw_albums, p.unlocked = set(pw_albums), set(unlocked)
    p.root_public = flag("root_files_public")
    return p


def _perm_base(username) -> Perm:
    if not username:
        username = GUEST
        admin = False
    else:
        u = get_user(username)
        if u is None or u["disabled"]:
            username, admin = GUEST, False
        else:
            admin = bool(u["admin"])
    grants = list(db().execute("SELECT *, 1 AS _own FROM access WHERE username=?", (username,)).fetchall())
    if username != GUEST:
        grants += db().execute(
            "SELECT a.*, 0 AS _own FROM access a JOIN group_members m ON a.username = '" + GROUP_PREFIX + "' || m.groupname "
            "WHERE m.username=?", (username,)).fetchall()
    return Perm(username, admin, grants)


# ---------- sessions ----------
def new_session(username: str) -> str:
    sid = secrets.token_hex(16)
    db().execute("INSERT INTO sessions VALUES (?,?,?)",
                 (sid, username, int(time.time()) + config.SESSION_DAYS * 86400))
    return sid


def session_lookup(sid):
    """(platna, meno). Hostovska session (len odomknute albumy) = (True, None). Predlzuje platnost."""
    if not sid:
        return False, None
    now = int(time.time())
    row = db().execute("SELECT username, expires FROM sessions WHERE sid=?", (sid,)).fetchone()
    if row is None or row["expires"] < now:
        return False, None
    if row["username"] != GUEST:
        u = get_user(row["username"])
        if u is None or u["disabled"]:
            return False, None
    if row["expires"] - now < (config.SESSION_DAYS - 1) * 86400:
        db().execute("UPDATE sessions SET expires=? WHERE sid=?", (now + config.SESSION_DAYS * 86400, sid))
    db().execute("UPDATE devices SET last_seen=? WHERE sid=? AND last_seen<?", (now, sid, now - 3600))
    return True, (None if row["username"] == GUEST else row["username"])


def session_user(sid):
    """Vrati meno prihlaseneho, None ak nie je (alebo je to hostovska session)."""
    return session_lookup(sid)[1]


def unlock(sid, path):
    db().execute("INSERT OR IGNORE INTO unlocks VALUES (?,?)", (sid, path))


def drop_session(sid):
    if sid:
        db().execute("DELETE FROM sessions WHERE sid=?", (sid,))
        db().execute("DELETE FROM unlocks WHERE sid=?", (sid,))
        db().execute("DELETE FROM devices WHERE sid=?", (sid,))


DEVICE_DAYS = 3650  # a paired device stays signed in until the administrator removes it


def new_device_session(username: str, name: str) -> str:
    """Session of a paired device (the LG TV app), listed under Settings, TV. See pairing.py."""
    sid = secrets.token_hex(16)
    now = int(time.time())
    db().execute("INSERT INTO sessions VALUES (?,?,?)", (sid, username, now + DEVICE_DAYS * 86400))
    db().execute("INSERT INTO devices (sid, name, username, created, last_seen) VALUES (?,?,?,?,0)",
                 (sid, name, username, now))
    return sid


def device_list() -> list:
    db().execute("DELETE FROM devices WHERE sid NOT IN (SELECT sid FROM sessions)")  # user deleted, session gone
    return [{"id": r["id"], "name": r["name"], "username": r["username"], "created": r["created"],
             "last_seen": r["last_seen"]}
            for r in db().execute("SELECT * FROM devices ORDER BY created DESC")]


def device_delete(id_: int):
    row = db().execute("SELECT sid FROM devices WHERE id=?", (id_,)).fetchone()
    if row:
        drop_session(row["sid"])


def device_rename(id_: int, name: str) -> bool:
    """The administrator's own name for a device ("Living room"); False when there is no such device."""
    return db().execute("UPDATE devices SET name=? WHERE id=?", (name, id_)).rowcount > 0


def purge_sessions():
    db().execute("DELETE FROM sessions WHERE expires<?", (int(time.time()),))
    db().execute("DELETE FROM unlocks WHERE sid NOT IN (SELECT sid FROM sessions)")


# ---------- zdielanie ----------
def share_get(token):
    """Platne zdielanie alebo None."""
    if not token or len(token) > 64:
        return None
    row = db().execute("SELECT * FROM shares WHERE token=?", (token,)).fetchone()
    if row is None or (row["expires"] and row["expires"] < int(time.time())):
        return None
    return row


def share_create(path, kind, created_by, days, allow_download, note) -> str:
    token = secrets.token_urlsafe(16)  # 128 bitov
    now = int(time.time())
    db().execute("INSERT INTO shares VALUES (?,?,?,?,?,?,?,?)",
                 (token, path, kind, created_by, now, now + int(days) * 86400 if days else None,
                  int(bool(allow_download)), note or None))
    return token


# ---------- vlastnosti albumov ----------
def album_props(path: str):
    return db().execute("SELECT * FROM album_props WHERE path=?", (path,)).fetchone()


def all_album_props() -> dict:
    return {r["path"]: r for r in db().execute("SELECT * FROM album_props")}


# ---------- cache metadat ----------
def meta_get(rel: str, mtime: float, size: int):
    row = db().execute("SELECT * FROM meta WHERE path=?", (rel,)).fetchone()
    if row and row["mtime"] == mtime and row["size"] == size:
        return json.loads(row["data"])
    return None


def meta_put(rel: str, mtime: float, size: int, kind: str, data: dict):
    db().execute("INSERT OR REPLACE INTO meta VALUES (?,?,?,?,?)",
                 (rel, mtime, size, kind, json.dumps(data, ensure_ascii=False)))
