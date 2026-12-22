# SPDX-License-Identifier: GPL-3.0-or-later
"""A Picturestation data folder inside the photo folder is never shown, indexed or served.
Run: python server/tests/test_datadir.py <work folder>"""
import os
import shutil
import sys

WORK = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "_test_datadir")
shutil.rmtree(WORK, ignore_errors=True)
PHOTO = os.path.join(WORK, "photo")
for d in ("album", "old-data/thumbs", "nested/data"):
    os.makedirs(os.path.join(PHOTO, d))
JPG = (b"\xff\xd8\xff\xdb\x00C\x00" + bytes(64) + b"\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00"
       b"\xff\xc4\x00\x14\x00\x01" + bytes(15) + b"\x03\xff\xda\x00\x08\x01\x01\x00\x00?\x00\x00\xff\xd9")
for f in ("album/a.jpg", "old-data/thumbs/t.jpg", "nested/data/x.jpg", "nested/n.jpg"):
    open(os.path.join(PHOTO, f), "wb").write(JPG)
SQLITE = b"SQLite format 3\x00" + bytes(84)
open(os.path.join(PHOTO, "old-data", "picturestation.sqlite"), "wb").write(SQLITE)
open(os.path.join(PHOTO, "nested", "data", "dsphoto.sqlite"), "wb").write(SQLITE)
open(os.path.join(PHOTO, "album", "picturestation.sqlite"), "wb").close()  # empty file: not a database
os.environ.update(PICTURESTATION_ROOT=PHOTO, PICTURESTATION_DATA=os.path.join(WORK, "data"),
                  PICTURESTATION_INDEX_INTERVAL="0")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from picturestation import ids, media  # noqa: E402

fails = 0


def check(name, cond, info=""):
    global fails
    print(("OK   " if cond else "FAIL ") + name + ("" if cond else f"  -> {info}"))
    fails += 0 if cond else 1


dirs, _ = media.scan_dir("")
names = [d["name"] for d in dirs]
check("root lists album and nested", names == ["album", "nested"], names)
dirs, files = media.scan_dir("nested")
check("nested hides data folder", [d["name"] for d in dirs] == [], dirs)
check("nested keeps its photo", [f["name"] for f in files] == ["n.jpg"], files)
for rel in ("old-data", "old-data/thumbs", "old-data/thumbs/t.jpg", "nested/data/x.jpg"):
    try:
        ids.abs_path(rel)
        check("blocked " + rel, False, "served")
    except ids.BadId:
        check("blocked " + rel, True)
check("empty marker file does not hide an album", ids.abs_path("album").endswith("album"))
# a database appearing later in a listed subfolder (parent mtime unchanged): no crash, folder dropped
os.makedirs(os.path.join(PHOTO, "late"))
open(os.path.join(PHOTO, "late", "x.jpg"), "wb").write(JPG)
media._dir_cache.clear()
check("late folder listed first", "late" in [d["name"] for d in media.scan_dir("")[0]])
open(os.path.join(PHOTO, "late", "picturestation.sqlite"), "wb").write(SQLITE)
ids._data_dirs.clear()
check("cached listing drops late data folder", "late" not in [d["name"] for d in media.scan_dir("")[0]])


class Perm:
    username, admin, unlocked, rules, forced = "u", True, (), (), ()

    def can_see(self, rel):
        return True

    can_browse = can_see


check("cover of a data folder is None, no exception", media.cover("late", Perm()) is None)
_real_open = open


def _deny(f, *a, **k):
    if f.endswith("unreadable" + os.sep + "picturestation.sqlite"):
        raise PermissionError(f)
    return _real_open(f, *a, **k)


os.makedirs(os.path.join(PHOTO, "unreadable"))
_real_open(os.path.join(PHOTO, "unreadable", "picturestation.sqlite"), "wb").close()
os.makedirs(os.path.join(PHOTO, "dir-named", "picturestation.sqlite"))
ids.open = _deny
check("unreadable database hides folder", ids.is_data_dir(os.path.join(PHOTO, "unreadable")))
del ids.open
check("folder named like the database hides nothing", not ids.is_data_dir(os.path.join(PHOTO, "dir-named")))
check("normal photo served", ids.abs_path("album/a.jpg").endswith("a.jpg"))
walked = []
for root, d, _f in os.walk(PHOTO):
    d[:] = [x for x in d if not ids.is_data_dir(os.path.join(root, x))]
    walked.append(os.path.relpath(root, PHOTO).replace(os.sep, "/"))
check("walk skips data folders", sorted(walked) == [".", "album", "dir-named", "dir-named/picturestation.sqlite", "nested"], walked)

print("CHYB", fails)
sys.exit(1 if fails else 0)
