# SPDX-License-Identifier: GPL-3.0-or-later
"""Private galleries: several photo archives served by one server, managed from the main gallery.

Each gallery has its own database, users, thumbnails and photo folder; code and GeoNames are shared.
A request belongs to a gallery by its host name (photos.example.com) or by the path prefix /~name/.
"""
import os
import re
import shutil
import threading
import time

import logging

from . import config, store

log = logging.getLogger("picturestation.galleries")

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
CACHE_TTL = 5

_lock = threading.Lock()
_cache = (0.0, {}, {})   # (time, name -> row, host -> name)


class GalleryError(ValueError):
    def __init__(self, msg, **kw):
        super().__init__(msg)
        self.msg, self.kw = msg, kw


def _rows():
    global _cache
    with _lock:
        t, by_name, by_host = _cache
        if time.time() - t < CACHE_TTL:
            return by_name, by_host
    by_name, by_host = {}, {}
    for r in store.main_db().execute("SELECT * FROM galleries"):
        r = dict(r)
        by_name[r["name"]] = r
        if r["enabled"]:
            for h in hostnames(r["hostnames"]):
                by_host[h] = r["name"]
    with _lock:
        _cache = (time.time(), by_name, by_host)
    return by_name, by_host


def invalidate():
    global _cache
    with _lock:
        _cache = (0.0, {}, {})


def hostnames(text: str) -> list:
    return [h for h in re.split(r"[\s,;]+", (text or "").strip().lower()) if h]


def _gallery(row, prefix=""):
    if row.get("owner"):
        if not _personal_root_ok(row):
            return None
        # the stored folder exactly, never resolved again: a link swapped in later fails ids.abs_path
        g = config.Gallery(row["name"], row["root"], os.path.join(config.GALLERIES_DIR, row["name"]), row["title"])
        return config.Gallery(g.name, g.root, g.data_dir, g.title, prefix) if prefix else g
    g = config.private(row["name"], row["root"], row["title"])
    return config.Gallery(g.name, g.root, g.data_dir, g.title, prefix) if prefix else g


def _personal_root_ok(row) -> bool:
    """The Photos folder of a personal gallery still is the folder it was made over, inside its owner's home
    (the owner could replace it with a link to someone else's)."""
    if not config.HOMES:
        return False
    real = os.path.realpath(row["root"])
    return real == row["root"] and real.startswith(config.HOMES + os.sep)


def all_databases() -> list:
    """Every gallery that has a database, enabled or not, whatever its folder (for ending sign-ins)."""
    out = []
    for r in store.main_db().execute("SELECT name, title FROM galleries"):
        d = os.path.join(config.GALLERIES_DIR, r["name"])
        if os.path.exists(os.path.join(d, "picturestation.sqlite")):
            out.append(config.Gallery(r["name"], "", d, r["title"]))
    return out


def by_name(name: str, prefix: str = ""):
    """Enabled gallery of this name, or None."""
    row = _rows()[0].get(name)
    return _gallery(row, prefix) if row and row["enabled"] else None


def by_host(host: str):
    host = (host or "").split(":")[0].strip().lower().rstrip(".")
    by_name_, by_host_ = _rows()
    name = by_host_.get(host)
    return _gallery(by_name_[name]) if name else None


def all_enabled() -> list:
    return [g for g in (_gallery(r) for r in _rows()[0].values() if r["enabled"]) if g is not None]


# ---------------- validation ----------------
def check_root(path: str) -> str:
    """Photo folder of a gallery: an existing, readable folder below one of the allowed roots."""
    path = (path or "").strip()
    if not path.startswith("/"):
        raise GalleryError("The folder must be an absolute path.")
    try:
        real = _probe(os.path.realpath, path)
    except Exception:
        raise GalleryError("The folder does not exist or cannot be read.")
    if config.HOMES and (real == config.HOMES or real.startswith(config.HOMES + os.sep)):
        raise GalleryError("The folder must be inside: {roots}.", roots=", ".join(config.GALLERY_ROOTS))
    if not any(real == r or real.startswith(r + os.sep) for r in config.GALLERY_ROOTS):
        raise GalleryError("The folder must be inside: {roots}.", roots=", ".join(config.GALLERY_ROOTS))
    if not root_available(real) or not os.access(real, os.R_OK | os.X_OK):
        raise GalleryError("The folder does not exist or cannot be read.")
    return real


def check_hosts(text: str, name: str) -> str:
    hosts = hostnames(text)
    for h in hosts:
        if not HOST_RE.match(h):
            raise GalleryError("Invalid domain: {host}.", host=h)
        other = _rows()[1].get(h)
        if other and other != name:
            raise GalleryError("The domain {host} already belongs to another gallery.", host=h)
    return " ".join(hosts)


# ---------------- management (main gallery's admin) ----------------
_probe_neg = {}   # path -> time of last failed/timed-out probe (short TTL, so a dead mount is not re-probed)
_probe_neg_lock = threading.Lock()
PROBE_NEG_TTL = 30


def _probe(fn, path, timeout: float = 3.0):
    """Run a filesystem call in a throwaway daemon thread with a time limit. A dead hard NFS mount blocks
    the worker in an uninterruptible syscall forever, so we must NOT use a fixed pool whose workers drain;
    a leaked daemon thread is harmless. A failure/timeout is remembered briefly so we stop re-probing."""
    with _probe_neg_lock:
        if path in _probe_neg and time.time() - _probe_neg[path] < PROBE_NEG_TTL:
            raise TimeoutError(path)
    box = {}
    t = threading.Thread(target=lambda: box.__setitem__("r", fn(path)), daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive() or "r" not in box:
        with _probe_neg_lock:
            _probe_neg[path] = time.time()
        raise TimeoutError(path)
    return box["r"]


def root_available(path: str, timeout: float = 3.0) -> bool:
    """Is the photo folder there? With a time limit: a dead NFS mount must not hang the Settings page."""
    try:
        return bool(_probe(os.path.isdir, path, timeout))
    except Exception:
        return False


def info(row) -> dict:
    root_ok = root_available(row["root"])
    files = None
    g = _gallery(row)
    root_ok = root_ok and g is not None
    if root_ok:
        tok = config.use(g)
        try:
            files = store.db().execute("SELECT COUNT(*) FROM meta").fetchone()[0]
            admins = [r["username"] for r in store.db().execute(
                "SELECT username FROM users WHERE admin=1 ORDER BY username COLLATE NOCASE")]
        finally:
            config.reset(tok)
    else:
        admins = []
    return {"name": row["name"], "title": row["title"], "root": row["root"], "hostnames": hostnames(row["hostnames"]),
            "enabled": bool(row["enabled"]), "created": row["created"], "root_ok": root_ok, "files": files,
            "admins": admins, "path": "/~" + row["name"] + "/"}


def listing() -> list:
    rows = store.main_db().execute("SELECT * FROM galleries ORDER BY name").fetchall()
    return [info(dict(r)) for r in rows]


def create(name, title, root, hosts, admin_user, admin_pw):
    name = (name or "").strip().lower()
    if not NAME_RE.match(name):
        raise GalleryError("The name may contain lower-case letters, digits and dashes (max. 31).")
    if store.main_db().execute("SELECT 1 FROM galleries WHERE name=?", (name,)).fetchone():
        raise GalleryError("Such a gallery already exists.")
    _forget_lists(name)   # nothing left over from an earlier gallery of this name
    root = check_root(root)
    hosts = check_hosts(hosts, name)
    admin_user = (admin_user or "").strip()
    if not store.valid_name(admin_user):
        raise GalleryError("Invalid name.")
    if len(admin_pw or "") < 8:
        raise GalleryError("Password must have at least 8 characters.")
    data_dir = os.path.join(config.GALLERIES_DIR, name)
    if os.path.exists(data_dir):
        raise GalleryError("Data of a gallery with this name already exist.")
    store.main_db().execute("INSERT INTO galleries(name, title, root, hostnames, enabled, created) VALUES (?,?,?,?,1,?)",
                            (name, (title or "").strip()[:100] or name, root, hosts, int(time.time())))
    invalidate()
    set_admin(name, admin_user, admin_pw)


def _not_personal(row):
    if row["owner"]:
        raise GalleryError("A personal gallery is managed by its owner.")


def update(name, title=None, root=None, hosts=None, enabled=None):
    row = store.main_db().execute("SELECT * FROM galleries WHERE name=?", (name,)).fetchone()
    if row is None:
        raise GalleryError("No such gallery.")
    if root is not None:
        _not_personal(row)
    sets, vals = [], []
    if title is not None:
        sets.append("title=?"); vals.append(title.strip()[:100] or name)
    if root is not None:
        sets.append("root=?"); vals.append(check_root(root))
    if hosts is not None:
        sets.append("hostnames=?"); vals.append(check_hosts(hosts, name))
    if enabled is not None:
        sets.append("enabled=?"); vals.append(1 if enabled else 0)
    if sets:
        store.main_db().execute(f"UPDATE galleries SET {', '.join(sets)} WHERE name=?", (*vals, name))
        invalidate()


def delete(name):
    """Removes the gallery; its database and thumbnails go to galleries/.deleted, the photos stay."""
    if store.main_db().execute("DELETE FROM galleries WHERE name=?", (name,)).rowcount == 0:
        raise GalleryError("No such gallery.")
    invalidate()
    store.forget_connections()
    _forget_lists(name)
    src = os.path.join(config.GALLERIES_DIR, name)
    if os.path.isdir(src):
        dst = os.path.join(config.GALLERIES_DIR, ".deleted", f"{name}-{time.strftime('%Y%m%d-%H%M%S')}")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        store.forget_connections()  # also those opened while it was moving
        _forget_lists(name)


def _forget_lists(name):
    from . import catalog
    catalog.forget(name)


def _in_gallery(name):
    row = store.main_db().execute("SELECT * FROM galleries WHERE name=?", (name,)).fetchone()
    if row is None:
        raise GalleryError("No such gallery.")
    _not_personal(row)  # its administrators are its owner's business
    g = _gallery(dict(row))
    if g is None:
        raise GalleryError("No such gallery.")
    return g


# ---------------- personal galleries (Synology package) ----------------
def _home_photos(username: str) -> str:
    """homes/<user>/Photos of this account, resolved; '' when there is none or it leads out of the home."""
    if not config.HOMES or not store.valid_name(username):
        return ""
    for home_name in dict.fromkeys((username, username.lower())):
        home = os.path.join(config.HOMES, home_name)
        root = os.path.join(home, "Photos")
        if not root_available(root):
            continue
        real, real_home = os.path.realpath(root), os.path.realpath(home)
        if real.startswith(real_home + os.sep) and os.access(real, os.R_OK | os.X_OK):
            return real
    return ""


def personal_name(username: str) -> str:
    n = (username or "").strip().lower()
    return n if NAME_RE.match(n) else ""


def ensure_personal(username: str) -> str:
    """The personal gallery of a DSM account that has just signed in: created over homes/<user>/Photos the
    first time, with the account as its administrator. Returns its path ("/~name/") or ""."""
    name = personal_name(username)
    if not name or not config.HOMES:
        return ""
    row = store.main_db().execute("SELECT * FROM galleries WHERE name=?", (name,)).fetchone()
    if row is not None:
        # a gallery of this name made in Settings is not taken over
        return personal_for(username)
    root = _home_photos(username)
    if not root:
        return ""
    if os.path.exists(os.path.join(config.GALLERIES_DIR, name)):
        log.warning("personal gallery %s not made: data of a gallery of that name already exist", name)
        return ""
    try:
        store.main_db().execute(
            "INSERT INTO galleries(name, title, root, hostnames, enabled, created, owner) VALUES (?,?,?,'',1,?,?)",
            (name, username, root, int(time.time()), username))
    except Exception:  # signed in twice at once: the other request made it
        return personal_for(username)
    invalidate()
    g = _gallery(dict(store.main_db().execute("SELECT * FROM galleries WHERE name=?", (name,)).fetchone()))
    if g is None:
        return ""
    tok = config.use(g)
    try:
        # the owner is the gallery's administrator by the gallery's own right, not DSM's
        store.db().execute("INSERT OR IGNORE INTO users(username, pw_hash, admin, note, dsm_admin, dsm) "
                           "VALUES (?,?,1,?,0,1)", (username, store.hash_pw(os.urandom(24).hex()), "owner"))
    finally:
        config.reset(tok)
    return "/~" + name + "/"


def may_add_users() -> bool:
    """May the current gallery get users of its own (name and password)? Always, except in a personal gallery
    whose owner the NAS administrator has not allowed it (main gallery, Settings > Users)."""
    g = config.current()
    if g.is_main:
        return True
    row = store.main_db().execute("SELECT owner FROM galleries WHERE name=?", (g.name,)).fetchone()
    if row is None or not row["owner"]:
        return True
    u = store.main_db().execute("SELECT personal_users FROM users WHERE username=? COLLATE NOCASE AND dsm=1",
                                (row["owner"],)).fetchone()
    return bool(u and u["personal_users"])


def personal_for(username: str) -> str:
    """Path of the account's personal gallery, or ""."""
    name = personal_name(username)
    row = _rows()[0].get(name) if name else None
    if row and row["enabled"] and row["owner"].lower() == (username or "").lower() and _personal_root_ok(row):
        return "/~" + name + "/"
    return ""


def set_admin(name, user, pw):
    """Adds an administrator to the gallery, or sets a new password for an existing one."""
    user = (user or "").strip()
    if not store.valid_name(user):
        raise GalleryError("Invalid name.")
    if len(pw or "") < 8:
        raise GalleryError("Password must have at least 8 characters.")
    tok = config.use(_in_gallery(name))
    try:
        d = store.db()
        if store.get_user(user):
            d.execute("UPDATE users SET pw_hash=?, admin=1, disabled=0 WHERE username=?", (store.hash_pw(pw), user))
            d.execute("DELETE FROM sessions WHERE username=?", (user,))
        else:
            d.execute("INSERT INTO users(username, pw_hash, admin, note) VALUES (?,?,1,?)",
                      (user, store.hash_pw(pw), "administrator"))
    finally:
        config.reset(tok)


def remove_admin(name, user):
    tok = config.use(_in_gallery(name))
    try:
        d = store.db()
        if store.get_user(user) is None:
            raise GalleryError("User does not exist.")
        enabled_admins = [r["username"] for r in d.execute("SELECT username FROM users WHERE admin=1 AND disabled=0")]
        if enabled_admins == [user]:
            raise GalleryError("At least one administrator must remain.")
        d.execute("DELETE FROM users WHERE username=?", (user,))
        d.execute("DELETE FROM access WHERE username=?", (user,))
        d.execute("DELETE FROM sessions WHERE username=?", (user,))
    finally:
        config.reset(tok)
