# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a Synology DSM 7.2.1+ package (.spk) that runs Picturestation in Container Manager.

    python build_spk.py --name PicturestationTest --port 18080 --image ghcr.io/valdaaak/picturestation:0.5.3

The package holds no Python: Container Manager pulls the image and runs the compose project
(docker-project worker). The install wizard asks for the administrator and for the shared folder with the
photos; DSM gives the package read access to that folder (data-share), the database stays in the package's
private folder.
Needs Pillow (icons).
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
        "photos_step": "Photos",
        "photos_intro": "Picturestation shows the photos from one shared folder and only reads it: it never changes, "
                        "moves or deletes your photos. Choose the shared folder from the list. "
                        "Photos you add to it later show up in the gallery on their own.",
        "share": "Shared folder with photos", "badshare": "Choose a shared folder, or type its name without slashes.",
        "upgrade_intro": "The gallery keeps showing the photos from this shared folder.",
        "uninstall_step": "Gallery data",
        "uninstall_intro": "Your photos in the shared folder are never deleted. The gallery's own data (users, "
                           "albums' settings, thumbnails) stays unless you tick the box, so a reinstall finds "
                           "the gallery as it was.",
        "uninstall_delete": "Delete the gallery's data too",
    },
    "csy": {
        "step": "Správce galerie",
        "intro": "Picturestation má vlastní uživatele, oddělené od DSM. Vytvořte správce galerie: tímto jménem "
                 "a heslem se do galerie přihlásíte a budete spravovat uživatele, alba a nastavení.",
        "title": "Název galerie", "admin": "Jméno správce", "password": "Heslo",
        "password2": "Heslo znovu", "short": "Alespoň 8 znaků.",
        "badname": "Použijte písmena, číslice, tečku, pomlčku nebo podtržítko.", "mismatch": "Hesla se neshodují.",
        "default_title": "Fotky",
        "photos_step": "Fotky",
        "photos_intro": "Picturestation zobrazuje fotky z jedné sdílené složky a pouze je čte: vaše fotky nikdy "
                        "nemění, nepřesouvá ani nemaže. Vyberte sdílenou složku ze seznamu. "
                        "Fotky, které do ní později přidáte, se v galerii objeví samy.",
        "share": "Sdílená složka s fotkami", "badshare": "Vyberte sdílenou složku, nebo zadejte její název bez lomítek.",
        "upgrade_intro": "Galerie bude dál zobrazovat fotky z této sdílené složky.",
        "uninstall_step": "Data galerie",
        "uninstall_intro": "Vaše fotky ve sdílené složce se nikdy nemažou. Vlastní data galerie (uživatelé, "
                           "nastavení alb, náhledy) zůstanou, pokud políčko nezaškrtnete, takže nová instalace "
                           "najde galerii tak, jak byla.",
        "uninstall_delete": "Smazat i data galerie",
    },
}


SHARE_RE = '/^[^\\\\/:*?"<>|.][^\\\\/:*?"<>|]*$/'


def share_step(w, default, intro):
    return {"step_title": w["photos_step"], "items": [
        {"desc": intro},
        {"type": "textfield", "subitems": [
            {"key": "wizard_photo_share", "desc": w["share"], "defaultValue": default,
             "validator": {"allowBlank": False, "maxLength": 32,
                           "regex": {"expr": SHARE_RE, "errorText": w["badshare"]}}}]},
    ]}


def share_choice(w, intro):
    """Install step: a list of the NAS's shared folders, filled in by install_uifile.sh (@LIST@, @DEFAULT@)."""
    return {"step_title": w["photos_step"], "items": [
        {"desc": intro},
        {"type": "combobox", "subitems": [
            {"key": "wizard_photo_share", "desc": w["share"], "defaultValue": "@DEFAULT@",
             "editable": True, "mode": "local", "displayField": "display", "valueField": "value",
             "store": {"xtype": "arraystore", "fields": ["display", "value"], "data": "@LIST@"},
             "validator": {"allowBlank": False, "maxLength": 32,
                           "regex": {"expr": SHARE_RE, "errorText": w["badshare"]}}}]},
    ]}


INSTALL_SH = r"""#!/bin/sh
# Generates the install wizard with the shared folders of this NAS to choose from. DSM lists its shared
# folders in smb.share.conf (one [name] section each; readable by any user). A folder left on a volume after
# its shared folder was deleted is not offered: choosing it would make DSM register a share nobody can see.
# homes is left out: it holds every user's home folder.
CONF=/etc/samba/smb.share.conf
L=''
D=''
add() {
  case "$1" in ''|homes|@*|'#'*|.*) return ;; esac
  case "$1" in *[\\/:*?\"\<\>\|]*) return ;; esac
  case ",$L," in *",[\"$1\",\"$1\"],"*) return ;; esac
  L="$L${L:+,}[\"$1\",\"$1\"]"
  [ "$1" = '@DEFAULTSHARE@' ] && D="$1"
}
if [ -r "$CONF" ]; then
  while IFS= read -r line; do
    case "$line" in '['*']') n=${line#\[}; add "${n%\]}" ;; esac
  done < "$CONF"
fi
if [ -z "$L" ]; then
  # no readable list: the folders at the top of the volumes (DSM's own start with @ or #)
  for d in /volume[0-9]*/*/; do
    [ -d "$d" ] || continue
    n=${d%/}
    add "${n##*/}"
  done
fi
case "$SYNOPKG_DSM_LANGUAGE" in
  csy) J=$(cat <<'JSON'
@CSY@
JSON
) ;;
  *) J=$(cat <<'JSON'
@ENU@
JSON
) ;;
esac
J="${J%%\"@LIST@\"*}[$L]${J#*\"@LIST@\"}"
J="${J%%@DEFAULT@*}$D${J#*@DEFAULT@}"
printf '%s\n' "$J" > "$SYNOPKG_TEMP_LOGFILE"
exit 0
"""


def uninstall_wizard(lang):
    """Uninstall wizard: keep or delete the gallery's data (scripts/preuninst does the deleting)."""
    w = WIZARD_TEXT[lang]
    return [{"step_title": w["uninstall_step"], "items": [
        {"desc": w["uninstall_intro"]},
        {"type": "multiselect", "subitems": [
            {"key": "wizard_delete_data", "desc": w["uninstall_delete"], "defaultValue": False}]},
    ]}]


def install_script(default):
    """install_uifile.sh: the install wizard, generated on the NAS with its shared folders."""
    return (INSTALL_SH.replace("@DEFAULTSHARE@", default)
            .replace("@CSY@", json.dumps(wizard("csy"), ensure_ascii=False))
            .replace("@ENU@", json.dumps(wizard("enu"), ensure_ascii=False)))


def upgrade_script(default):
    """upgrade_uifile.sh: the same field, filled with the folder saved at install time (DSM does not
    remember wizard answers, and the data-share resource needs the name again)."""
    steps = {lang: json.dumps([share_step(w, "@SHARE@", w["upgrade_intro"])], ensure_ascii=False)
             for lang, w in WIZARD_TEXT.items()}
    return f"""#!/bin/sh
S=$(head -c 64 "/var/packages/$SYNOPKG_PKGNAME/etc/photo-share" 2>/dev/null | tr -d '\\r\\n')
case "$S" in ''|*[\\\\/:*?\\"\\<\\>\\|]*) S='{default}' ;; esac
case "$SYNOPKG_DSM_LANGUAGE" in
  csy) J='{steps["csy"]}' ;;
  *) J='{steps["enu"]}' ;;
esac
printf '%s\\n' "${{J%%@SHARE@*}}$S${{J#*@SHARE@}}" > "$SYNOPKG_TEMP_LOGFILE"
exit 0
"""


def wizard(lang):
    w = WIZARD_TEXT[lang]
    # compare with the first password field; if DSM's form API differs, let it through (never block the install)
    # (the form lookup did not work on DSM 7.4; the DOM lookup is the fallback; preinst checks again anyway)
    same = ("{try{var v=null,f=this.findParentByType&&this.findParentByType('form');"
            "var o=f&&f.getForm().findField('wizard_password');if(o){v=o.getValue();}"
            "if(v===null){var e=document.getElementsByName('wizard_password');if(e&&e.length){v=e[0].value;}}"
            "if(v!==null&&v!==arguments[0]){return '" + w["mismatch"] + "';}}catch(e){}return true;}")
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
    }, share_choice(w, w["photos_intro"])]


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
        add_dir(t, "ui")
        add_dir(t, "ui/images")
        for s in (16, 24, 32, 48, 64, 72, 256):
            add(t, f"ui/images/icon_{s}.png", png(s))
        ui = {".url": {f"SYNO.SDS._ThirdParty.App.{pkg}": {
            "type": "url", "title": a.title, "desc": "Photo gallery",
            "icon": "images/icon_{0}.png", "allUsers": True,
            # listed in Control Panel > Application Privileges and in each user's Applications tab
            # (keys as in Synology's own packages; not in the developer guide)
            "grantPrivilege": "all", "advanceGrantPrivilege": True,
            "protocol": "http", "port": str(port), "url": "/"}}}
        add(t, "ui/config", text(json.dumps(ui, indent=2) + "\n"))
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
        # the owner's photo folder from the wizard: kept if it exists, only read access for the package user
        "data-share": {"shares": [{"name": "{{wizard_photo_share}}", "permission": {"ro": [pkg]}}]},
        # no port-config: Container Manager registers the container's port itself (docker_<project>.sc);
        # a second section with the same port makes its registration fail and the install with it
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
        add(t, "WIZARD_UIFILES/install_uifile.sh", text(install_script(share)), 0o755)
        add(t, "WIZARD_UIFILES/upgrade_uifile.sh", text(upgrade_script(share)), 0o755)
        add(t, "WIZARD_UIFILES/uninstall_uifile",
            text(json.dumps(uninstall_wizard("enu"), ensure_ascii=False, indent=2) + "\n"))
        add(t, "WIZARD_UIFILES/uninstall_uifile_csy",
            text(json.dumps(uninstall_wizard("csy"), ensure_ascii=False, indent=2) + "\n"))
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
    p.add_argument("--share", default="photo", help="shared folder with the photos offered in the install wizard")
    p.add_argument("--port", type=int, default=18080)
    p.add_argument("--image", default="ghcr.io/valdaaak/picturestation:latest")
    p.add_argument("--version", default="0.5.3-0001")
    p.add_argument("--out", default=os.path.join(HERE, "dist"))
    a = p.parse_args()
    a.title = a.title or a.name
    build(a)
