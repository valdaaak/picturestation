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
open(os.path.join(PHOTO, "old-data", "picturestation.sqlite"), "wb").close()
open(os.path.join(PHOTO, "nested", "data", "dsphoto.sqlite"), "wb").close()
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
check("normal photo served", ids.abs_path("album/a.jpg").endswith("a.jpg"))
walked = []
for root, d, _f in os.walk(PHOTO):
    d[:] = [x for x in d if not ids.is_data_dir(os.path.join(root, x))]
    walked.append(os.path.relpath(root, PHOTO).replace(os.sep, "/"))
check("walk skips data folders", sorted(walked) == [".", "album", "nested"], walked)

print("CHYB", fails)
sys.exit(1 if fails else 0)
