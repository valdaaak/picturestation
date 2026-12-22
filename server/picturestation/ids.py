# SPDX-License-Identifier: GPL-3.0-or-later
"""ID poloziek presne ako Photo Station (sdk/WebAPI.php EncodeItemId, photoutil.php)."""
import os
import posixpath
import time

from . import config

# Picturestation's own data folder (database, thumbnails) must never show up as an album,
# even when someone puts it inside the photo folder.
DATA_MARKERS = ("picturestation.sqlite", "dsphoto.sqlite")
_data_dirs = {}  # absolute path -> (checked at, is data folder)
_DATA_TTL = 60


def _is_sqlite(f: str) -> bool:
    """A real SQLite database, not just a file with that name."""
    if os.path.isdir(f):
        return False
    try:
        with open(f, "rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return False
    except OSError:
        return True  # there but unreadable: hide rather than show


def is_data_dir(path: str) -> bool:
    now = time.monotonic()
    c = _data_dirs.get(path)
    if c and now - c[0] < _DATA_TTL:
        return c[1]
    hit = any(_is_sqlite(os.path.join(path, m)) for m in DATA_MARKERS)
    if len(_data_dirs) > 5000:
        _data_dirs.clear()
    _data_dirs[path] = (now, hit)
    return hit


class BadId(ValueError):
    pass


def _hex(s: str) -> str:
    return s.encode("utf-8").hex()


def _unhex(h: str) -> str:
    try:
        return bytes.fromhex(h).decode("utf-8")
    except ValueError as e:
        raise BadId(h) from e


def clean_rel(rel: str) -> str:
    """Normalizuje relativnu cestu; odmietne vystup z korena a systemove priecinky Synology."""
    rel = (rel or "").replace("\\", "/").strip("/")
    if rel in ("", "."):
        return ""
    if any(ord(c) < 32 for c in rel):  # NUL a riadiace znaky (os.stat by inak hodil ValueError)
        raise BadId(rel)
    norm = posixpath.normpath(rel)
    parts = norm.split("/")
    if norm.startswith("..") or any(p in ("", ".", "..") or p.startswith(("@", "#")) for p in parts):
        raise BadId(rel)
    return norm


def abs_path(rel: str) -> str:
    root = config.current().root
    p = os.path.realpath(os.path.join(root, clean_rel(rel)))
    if p != root and not p.startswith(root + os.sep):
        raise BadId(rel)
    d = p
    while d != root and d.startswith(root + os.sep):
        if is_data_dir(d):
            raise BadId(rel)
        d = os.path.dirname(d)
    return p


def album_id(rel: str):
    return None if rel == "" else "album_" + _hex(rel)


def item_id(kind: str, rel: str) -> str:
    d, name = posixpath.split(rel)
    return f"{kind}_{_hex(d if d else '/')}_{_hex(name)}"


def parse(id_: str):
    """Vrati (typ, relativna_cesta). Typ: album | photo | video."""
    if not id_:
        raise BadId(id_)
    if id_.startswith("album_"):
        return "album", clean_rel(_unhex(id_[6:]))
    kind, _, rest = id_.partition("_")
    if kind in ("photo", "video"):
        hd, _, hn = rest.partition("_")
        d, name = _unhex(hd), _unhex(hn)
        if not name or "/" in name:
            raise BadId(id_)
        d = "" if d == "/" else d
        return kind, clean_rel(posixpath.join(d, name))
    raise BadId(id_)
