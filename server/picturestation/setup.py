# SPDX-License-Identifier: GPL-3.0-or-later
"""First start in the browser: the owner creates the administrator and names the gallery.

Two ways to the first administrator:
- the Synology package asks for it in the DSM install wizard; postinst leaves the answers in the
  package's private folder and the container calls `python3 -m picturestation.setup <folder>` on
  start, which creates the administrator and deletes the folder (init_from_dir).
- with PICTURESTATION_SETUP=wizard (Docker) the browser shows a wizard in the main gallery while it has
  no user at all. Without either the old way stays: `admin` with a random password.

The browser wizard has two locks, because the first visitor would become the administrator:
- a one-time setup code in DATA_DIR/setup-code, written by the container, which prints the link with it
  to its log. A web page on the home network cannot know it, so DNS rebinding gets nowhere.
- the home network: a request from a public address, or through a proxy with a public address in
  X-Forwarded-For, is refused even when the proxy is not trusted (an attacker can only refuse himself).
The code is deleted once the administrator exists.
"""
import hmac
import ipaddress
import json
import logging
import os
import sys
import threading

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import config, i18n, store

log = logging.getLogger("picturestation.setup")
ENABLED = config.env("SETUP", "") == "wizard"
_lock = threading.Lock()


def code_file() -> str:
    return os.path.join(config.DATA_DIR, "setup-code")


def _code() -> str:
    try:
        with open(code_file(), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def code_ok(supplied: str) -> bool:
    expected = _code()
    return bool(expected) and hmac.compare_digest(supplied.strip().encode(), expected.encode())


def needed() -> bool:
    """Show the wizard: setup mode, main gallery, no user yet."""
    if not ENABLED or not config.current().is_main:
        return False
    return store.db().execute("SELECT 1 FROM users LIMIT 1").fetchone() is None


def _local(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr.strip())
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local


def from_home_network(req: Request) -> bool:
    if not req.client or not _local(req.client.host):
        return False
    fwd = req.headers.get("x-forwarded-for", "")
    return all(_local(a) for a in fwd.split(",") if a.strip())


def _has_users() -> bool:
    return store.db().execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def _insert_admin(body: dict, check, note: str) -> str:
    """Validate and create the first administrator; check() under the lock must allow it."""
    name = (body.get("username") or "").strip()
    pw = body.get("password") or ""
    title = (body.get("title") or "").strip()[:100]
    lang = body.get("language")
    if not store.valid_name(name):
        raise ValueError("Invalid name.")
    if len(pw) < 8:
        raise ValueError("Password must have at least 8 characters.")
    with _lock:
        if not check():
            raise PermissionError("The gallery is already set up.")
        store.db().execute("INSERT INTO users(username, pw_hash, admin, note) VALUES (?,?,1,?)",
                           (name, store.hash_pw(pw), note))
        store.set_setting("title", title or None)
        store.set_setting("language", lang if lang in i18n.LANGS else "auto")
    return name


def _reset_admin(body: dict) -> str:
    """The gallery already has users (DSM keeps the package's data when it is uninstalled): the name from the
    install wizard becomes an administrator with the wizard's password, created if it does not exist. Other
    users, albums and settings stay; the gallery's title is kept. Old sign-ins of that user end."""
    name = (body.get("username") or "").strip()
    pw = body.get("password") or ""
    if not store.valid_name(name):
        raise ValueError("Invalid name.")
    if len(pw) < 8:
        raise ValueError("Password must have at least 8 characters.")
    db = store.db()
    with _lock:
        u = store.get_user(name)
        if u is None:
            db.execute("INSERT INTO users(username, pw_hash, admin, note) VALUES (?,?,1,?)",
                       (name, store.hash_pw(pw), "created by the DSM install wizard"))
            return f"administrator {name} created"
        name = u["username"]
        db.execute("UPDATE users SET pw_hash=?, admin=1, disabled=0, dsm=0, dsm_admin=0 WHERE username=?", (store.hash_pw(pw), name))
        db.execute("DELETE FROM sessions WHERE username=?", (name,))
    return f"password of administrator {name} set"


def init_from_dir(path: str) -> int:
    """Answers of the DSM install wizard: one file per field (username, password, title).
    A new gallery gets the administrator and title; a gallery kept from an earlier install gets the
    administrator's password reset (see _reset_admin). Deletes the files either way."""
    body = {}
    try:
        for key in ("username", "password", "title"):
            try:
                with open(os.path.join(path, key), encoding="utf-8") as fh:
                    body[key] = fh.read().rstrip("\r\n")
            except OSError:
                pass
        if not body.get("username"):
            # the package's wizard asks only for the gallery's name (DSM's administrators manage it)
            title = (body.get("title") or "").strip()[:100]
            if title:
                store.set_setting("title", title)
                print(f"install wizard: gallery name {title!r}")
            return 0
        try:
            if _has_users():
                done = _reset_admin(body)
            else:
                done = "administrator " + _insert_admin(body, lambda: not _has_users(),
                                                        "created by the DSM install wizard") + " created"
        except (ValueError, PermissionError) as e:
            print(f"install wizard: no administrator set: {e}", file=sys.stderr)
            return 1
        print(f"install wizard: {done}")
        return 0
    finally:
        for f in os.listdir(path) if os.path.isdir(path) else []:
            try:
                os.remove(os.path.join(path, f))
            except OSError:
                pass
        try:
            os.rmdir(path)
        except OSError:
            pass


def _create(body: dict) -> str:
    name = _insert_admin(body, needed, "created by the setup wizard")
    try:
        os.remove(code_file())
    except OSError:
        pass
    log.info("setup wizard: administrator %s created", name)
    return name


async def api_setup(req: Request):
    lang = await run_in_threadpool(i18n.for_request, req)

    def fail(msg, status):
        return JSONResponse({"error": i18n.tr(msg, lang)}, status_code=status)

    if not req.headers.get("content-type", "").startswith("application/json"):
        return fail("JSON expected.", 415)
    if not from_home_network(req):
        log.warning("setup wizard refused for %s (not a home network address)", req.client.host if req.client else "?")
        return fail("Set up the gallery from a computer on your home network.", 403)
    if not await run_in_threadpool(needed):
        return fail("The gallery is already set up.", 409)
    if not code_ok(req.headers.get("x-setup-code", "")):
        log.warning("setup wizard refused for %s (setup code missing or wrong)", req.client.host if req.client else "?")
        return fail("Open the gallery with the setup link: in Synology from the DSM main menu, in Docker from the container log.", 403)
    try:
        body = json.loads(await req.body() or b"{}")
        if not isinstance(body, dict):
            raise TypeError
    except (ValueError, TypeError):
        return fail("Bad JSON.", 400)
    try:
        name = await run_in_threadpool(_create, body)
    except PermissionError as e:
        return fail(str(e), 409)
    except ValueError as e:
        return fail(str(e), 400)
    sid = await run_in_threadpool(store.new_session, name)
    resp = JSONResponse({"ok": True, "username": name})
    store.set_session_cookie(resp, req, sid)
    return resp


routes = [Route("/api/setup", api_setup, methods=["POST"])]


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 -m picturestation.setup <folder with the install wizard answers>")
    sys.exit(init_from_dir(sys.argv[1]))
