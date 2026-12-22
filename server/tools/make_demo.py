# SPDX-License-Identifier: GPL-3.0-or-later
"""Demo photo library for trying Picturestation out: copies demo-photos/ (CC0 photos from Wikimedia
Commons, dates and GPS in EXIF, see demo-photos/CREDITS.md) into a folder.

    python3 make_demo.py /tmp/picturestation-demo
"""
import os
import shutil
import sys

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "demo-photos")


def main(root):
    n = 0
    for dirpath, _dirs, files in os.walk(SRC):
        for f in sorted(files):
            if not f.lower().endswith(".jpg"):
                continue
            rel = os.path.relpath(os.path.join(dirpath, f), SRC)
            dst = os.path.join(root, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(dirpath, f), dst)
            n += 1
    print(f"{n} photos in {root}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "picturestation-demo")
