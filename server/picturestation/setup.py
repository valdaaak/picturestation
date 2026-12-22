# SPDX-License-Identifier: GPL-3.0-or-later
"""First start in the browser: the owner creates the administrator and names the gallery.

Only with PICTURESTATION_SETUP=wizard (the Synology package sets it), only in the main gallery and only
while it has no user at all. Without the setting the old way stays: the container or the installer
creates `admin` with a random password.

The wizard is refused from the internet: the first visitor would become the administrator, so it
must be someone on the owner's own network. A request that came through a proxy with a public address
in X-Forwarded-For is refused even when the proxy is not trusted (an attacker can only refuse himself).
"""
import ipaddress
import json
import logging
import threading

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import config, i18n, store

log = logging.getLogger("picturestation.setup")
ENABLED = config.env("SETUP", "") == "wizard"
_lock = threading.Lock()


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


def _create(body: dict) -> str:
    name = (body.get("username") or "").strip()
    pw = body.get("password") or ""
    title = (body.get("title") or "").strip()[:100]
    lang = body.get("language")
    if not store.valid_name(name):
        raise ValueError("Invalid name.")
    if len(pw) < 8:
        raise ValueError("Password must have at least 8 characters.")
    with _lock:
        if not needed():
            raise PermissionError("The gallery is already set up.")
        store.db().execute("INSERT INTO users(username, pw_hash, admin, note) VALUES (?,?,1,?)",
                           (name, store.hash_pw(pw), "created by the setup wizard"))
        store.set_setting("title", title or None)
        store.set_setting("language", lang if lang in i18n.LANGS else "auto")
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
