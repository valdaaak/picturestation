# SPDX-License-Identifier: GPL-3.0-or-later
"""Package source for Synology Package Center (Settings > Package Sources): a folder with index.json, the
.spk files and their icons, served at a URL such as https://picturestation.eu/spk/.

DSM 7 asks the source with arch, build and language and expects {"packages": [...]}; it needs no signature.
The package is noarch (the Docker image is multi-arch), so one static list fits every NAS. The web server
must answer DSM's POST with index.json (nginx: error_page 405 =200 $uri).

Run: python publish_source.py <source folder> <base URL> <package.spk> [<package.spk> ...]
The folder keeps every .spk put there; index.json lists the newest version of each package.
"""
import hashlib
import json
import os
import shutil
import sys
import tarfile


def info_of(spk: str) -> dict:
    with tarfile.open(spk) as t:
        text = t.extractfile("INFO").read().decode("utf-8")
        icon = t.extractfile("PACKAGE_ICON_256.PNG").read()
    info = {}
    for line in text.splitlines():
        k, sep, v = line.partition("=")
        if sep:
            info[k.strip()] = v.strip().strip('"')
    return info, icon


def version_key(v: str):
    """0.5.3-0015 -> (0, 5, 3, 15): DSM orders package versions by these numbers."""
    main, _, build = v.partition("-")
    return tuple(int(x) for x in main.split(".") if x.isdigit()) + (int(build) if build.isdigit() else 0,)


def main():
    out, base, spks = sys.argv[1], sys.argv[2].rstrip("/") + "/", sys.argv[3:]
    os.makedirs(out, exist_ok=True)
    for spk in spks:
        shutil.copy2(spk, os.path.join(out, os.path.basename(spk)))
    newest = {}
    for name in sorted(os.listdir(out)):
        if not name.endswith(".spk"):
            continue
        info, icon = info_of(os.path.join(out, name))
        cur = newest.get(info["package"])
        if cur is None or version_key(info["version"]) > version_key(cur[0]["version"]):
            newest[info["package"]] = (info, icon, name)
    packages = []
    for pkg, (info, icon, name) in sorted(newest.items()):
        icon_name, icon72 = pkg + "-256.png", pkg + "-72.png"
        with open(os.path.join(out, icon_name), "wb") as f:
            f.write(icon)
        with tarfile.open(os.path.join(out, name)) as t:
            with open(os.path.join(out, icon72), "wb") as f:
                f.write(t.extractfile("PACKAGE_ICON.PNG").read())
        path = os.path.join(out, name)
        with open(path, "rb") as f:
            md5 = hashlib.md5(f.read()).hexdigest()
        packages.append({
            "package": pkg, "version": info["version"], "dname": info.get("displayname", pkg),
            "desc": info.get("description", ""), "link": base + name, "thumbnail": [base + icon72, base + icon_name],
            "thumbnail_retina": [base + icon_name, base + icon_name],
            "md5": md5, "size": os.path.getsize(path),
            # the install, upgrade and uninstall wizards must be shown, so no quick install
            "qinst": False, "qupgrade": False, "qstart": False,
            "deppkgs": info.get("install_dep_packages") or None, "conflictpkgs": None,
            "maintainer": info.get("maintainer", ""), "maintainer_url": info.get("maintainer_url", ""),
            "distributor": info.get("maintainer", ""), "distributor_url": info.get("maintainer_url", ""),
            "changelog": info["version"], "download_count": 0, "recent_download_count": 0, "snapshot": [],
            "startable": "yes",
        })
        print(f"{pkg} {info['version']} -> {base + name}")
    with open(os.path.join(out, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"packages": packages}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
