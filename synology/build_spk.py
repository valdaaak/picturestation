# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a Synology DSM 7.2.1+ package (.spk) that runs Picturestation in Container Manager.

    python build_spk.py --name PicturestationTest --port 18080 --image ghcr.io/valdaaak/picturestation:0.5.3

The package holds no Python: Container Manager pulls the image and runs the compose project
(docker-project worker). DSM creates a shared folder for the package with photos/ and data/.
Needs Pillow (icons and demo photos).
"""
import argparse
import hashlib
import io
import json
import os
import sys
import tarfile
import time

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SRC = os.path.join(HERE, "src")
LOGO = os.path.join(REPO, "docs", "logo", "final", "icon-1024.png")


def text(s):
    return s.replace("\r\n", "\n").encode("utf-8")


def add(tar, name, data, mode=0o644):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = mode
    info.mtime = int(time.time())
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    tar.addfile(info, io.BytesIO(data))


def add_dir(tar, name):
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
    info.mtime = int(time.time())
    tar.addfile(info)


def png(size):
    im = Image.open(LOGO).convert("RGBA").resize((size, size), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return b.getvalue()


def demo_photos():
    """Demo library from server/tools/make_demo.py, as {relative path: bytes}."""
    import tempfile
    sys.path.insert(0, os.path.join(REPO, "server", "tools"))
    import make_demo
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        make_demo.main(tmp)
        for root, _dirs, files in os.walk(tmp):
            for f in files:
                p = os.path.join(root, f)
                with open(p, "rb") as fh:
                    out[os.path.relpath(p, tmp).replace(os.sep, "/")] = fh.read()
    return out


# DSM install wizard: the gallery's first administrator. DSM passes the keys to postinst as environment
# variables; DSM has no Slovak, so English (default) and Czech.
WIZARD_TEXT = {
    "enu": {
        "step": "Gallery administrator",
        "intro": "Picturestation has its own users, separate from DSM. Create the administrator of the gallery: "
                 "with this name and password you sign in to the gallery to manage users, albums and settings.",
        "title": "Gallery name", "admin": "Administrator name", "password": "Password",
        "password2": "Password again", "short": "At least 8 characters.",
        "badname": "Use letters, digits, dot, dash or underscore.", "mismatch": "The passwords do not match.",
        "default_title": "Photos",
    },
    "csy": {
        "step": "Správce galerie",
        "intro": "Picturestation má vlastní uživatele, oddělené od DSM. Vytvořte správce galerie: tímto jménem "
                 "a heslem se do galerie přihlásíte a budete spravovat uživatele, alba a nastavení.",
        "title": "Název galerie", "admin": "Jméno správce", "password": "Heslo",
        "password2": "Heslo znovu", "short": "Alespoň 8 znaků.",
        "badname": "Použijte písmena, číslice, tečku, pomlčku nebo podtržítko.", "mismatch": "Hesla se neshodují.",
        "default_title": "Fotky",
    },
}


def wizard(lang):
    w = WIZARD_TEXT[lang]
    # compare with the first password field; if DSM's form API differs, let it through (never block the install)
    same = ("{try{var f=this.findParentByType('form');var o=f&&f.getForm().findField('wizard_password');"
            "if(o&&o.getValue()!==arguments[0]){return '" + w["mismatch"] + "';}}catch(e){}return true;}")
    return [{
        "step_title": w["step"],
        "items": [
            {"desc": w["intro"]},
            {"type": "textfield", "subitems": [
                {"key": "wizard_title", "desc": w["title"], "defaultValue": w["default_title"],
                 "validator": {"allowBlank": True, "maxLength": 100}},
                {"key": "wizard_admin", "desc": w["admin"], "defaultValue": "admin",
                 "validator": {"allowBlank": False, "maxLength": 64,
                               "regex": {"expr": "/^[A-Za-z0-9._-]+$/", "errorText": w["badname"]}}},
            ]},
            {"type": "password", "subitems": [
                {"key": "wizard_password", "desc": w["password"],
                 "validator": {"allowBlank": False, "minLength": 8, "minLengthText": w["short"]}},
                {"key": "wizard_password2", "desc": w["password2"],
                 "validator": {"allowBlank": False, "minLength": 8, "minLengthText": w["short"], "fn": same}},
            ]},
        ],
    }]


def build(a):
    pkg, share, port, image = a.name, a.share, a.port, a.image
    subst = {"@PKG@": pkg, "@PKG_LOWER@": pkg.lower(), "@SHARE@": share, "@PORT@": str(port), "@IMAGE@": image}

    def fill(s):
        for k, v in subst.items():
            s = s.replace(k, v)
        return s

    # ---- package.tgz: everything that ends up in /var/packages/<pkg>/target
    inner = io.BytesIO()
    with tarfile.open(fileobj=inner, mode="w:gz") as t:
        with open(os.path.join(SRC, "package", "compose", "compose.yaml"), encoding="utf-8") as f:
            add_dir(t, "compose")
            add(t, "compose/compose.yaml", text(fill(f.read())))
        add_dir(t, "port_conf")
        add(t, f"port_conf/{pkg}.sc", text(
            f'[{pkg}]\ntitle="{a.title}"\ndesc="{a.title} web gallery"\nport_forward="no"\ndst.ports="{port}/tcp"\n'))
        add_dir(t, "ui")
        add_dir(t, "ui/images")
        for s in (16, 24, 32, 48, 64, 72, 256):
            add(t, f"ui/images/icon_{s}.png", png(s))
        ui = {".url": {f"SYNO.SDS._ThirdParty.App.{pkg}": {
            "type": "url", "title": a.title, "desc": "Photo gallery",
            "icon": "images/icon_{0}.png", "allUsers": True,
            "protocol": "http", "port": str(port), "url": "/"}}}
        add(t, "ui/config", text(json.dumps(ui, indent=2) + "\n"))
        add_dir(t, "demo")
        made = set()
        for rel, data in sorted(demo_photos().items()):
            parts = rel.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                d = "demo/" + "/".join(parts[:i])
                if d not in made:
                    add_dir(t, d)
                    made.add(d)
            add(t, "demo/" + rel, data)
    package_tgz = inner.getvalue()

    info = {
        "package": pkg,
        "version": a.version,
        "os_min_ver": "7.2.1-69057",
        "arch": "noarch",
        "displayname": a.title,
        "description": "Photo Station style photo gallery: albums with rights for users and groups, "
                       "guest links, the DS photo app, apps for Android, Android TV and LG TVs.",
        "maintainer": "Picturestation",
        "maintainer_url": "https://picturestation.eu",
        "support_url": "https://github.com/valdaaak/picturestation",
        "install_dep_packages": "ContainerManager",
        "dsmuidir": "ui",
        "thirdparty": "yes",
        "ctl_stop": "yes",
        "checksum": hashlib.md5(package_tgz).hexdigest(),
    }
    info_txt = "".join(f'{k}="{v}"\n' for k, v in info.items())

    privilege = {"defaults": {"run-as": "package"}}
    resource = {
        "data-share": {"shares": [{"name": share, "permission": {"rw": [pkg]}}]},
        "port-config": {"protocol-file": f"port_conf/{pkg}.sc"},
        "docker-project": {"projects": [{"name": pkg.lower(), "path": "compose"}]},
    }

    os.makedirs(a.out, exist_ok=True)
    spk = os.path.join(a.out, f"{pkg}-{a.version}.spk")
    with tarfile.open(spk, "w", format=tarfile.USTAR_FORMAT) as t:
        add(t, "INFO", text(info_txt))
        add(t, "package.tgz", package_tgz)
        add(t, "PACKAGE_ICON.PNG", png(64))
        add(t, "PACKAGE_ICON_256.PNG", png(256))
        add_dir(t, "conf")
        add(t, "conf/privilege", text(json.dumps(privilege, indent=2) + "\n"))
        add(t, "conf/resource", text(json.dumps(resource, indent=2) + "\n"))
        add_dir(t, "WIZARD_UIFILES")
        add(t, "WIZARD_UIFILES/install_uifile", text(json.dumps(wizard("enu"), ensure_ascii=False, indent=2) + "\n"))
        add(t, "WIZARD_UIFILES/install_uifile_csy", text(json.dumps(wizard("csy"), ensure_ascii=False, indent=2) + "\n"))
        add_dir(t, "scripts")
        scripts = {n: os.path.join(SRC, "scripts", n) for n in os.listdir(os.path.join(SRC, "scripts"))}
        for n in ("preinst", "preuninst", "postuninst", "preupgrade", "postupgrade"):
            scripts.setdefault(n, None)
        for n, path in sorted(scripts.items()):
            body = open(path, encoding="utf-8").read() if path else "#!/bin/sh\nexit 0\n"
            add(t, f"scripts/{n}", text(body), 0o755)
    print(spk, f"{os.path.getsize(spk) // 1024} kB")
    print(info_txt, end="")
    return spk


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--name", default="Picturestation")
    p.add_argument("--title", default=None)
    p.add_argument("--share", default=None, help="shared folder name, default: lower-case name")
    p.add_argument("--port", type=int, default=18080)
    p.add_argument("--image", default="ghcr.io/valdaaak/picturestation:latest")
    p.add_argument("--version", default="0.5.3-0001")
    p.add_argument("--out", default=os.path.join(HERE, "dist"))
    a = p.parse_args()
    a.title = a.title or a.name
    a.share = a.share or a.name.lower()
    build(a)
