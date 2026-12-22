# SPDX-License-Identifier: GPL-3.0-or-later
"""Sign-in with DSM accounts (PICTURESTATION_AUTH=dsm, set by the Synology package).

The gallery asks DSM itself: SYNO.API.Auth login with the user's name and password (and a 2-step
verification code when DSM wants one), then SYNO.Core.Desktop.Initdata to see whether the user may use
this application (Control Panel > User > Applications: Allow), then logs out of DSM again.
Every sign-in reaches DSM from the container's address, so DSM's auto block would lock out everybody
after a few wrong passwords: wrong passwords are capped here (FAIL_CAP within FAIL_WINDOW) below DSM's
default limit (10 in 5 minutes), on top of the gallery's per-visitor limit.
Other installs (Docker, VM) keep the gallery's own users: AUTH defaults to local.
"""
import json
import logging
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import env

log = logging.getLogger("picturestation.dsm")

ENABLED = env("AUTH", "local").strip().lower() == "dsm"
APP = env("DSM_APP", "").strip()
FAIL_CAP, FAIL_WINDOW = 6, 300
TIMEOUT = 30

# results of login()
OK, BAD, DENIED, OTP_NEEDED, OTP_BAD, DISABLED, UNAVAILABLE, BUSY = (
    "ok", "bad", "denied", "otp", "otp_bad", "disabled", "unavailable", "busy")

_fails = []  # times of wrong passwords sent to DSM
_in_flight = 0  # sign-ins sent to DSM and not answered yet: each may still turn out wrong
_lock = threading.Lock()


def _gateway() -> str:
    """The container's default gateway: the Docker host, i.e. DSM."""
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                p = line.split()
                if len(p) > 2 and p[1] == "00000000":
                    return socket.inet_ntoa(struct.pack("<L", int(p[2], 16)))
    except (OSError, ValueError):
        pass
    return "127.0.0.1"


def base_url() -> str:
    u = env("DSM_URL", "").strip().rstrip("/")
    return u or f"http://{_gateway()}:5000"


def _call(params: dict) -> dict:
    url = base_url() + "/webapi/entry.cgi"
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(url, data=data, timeout=TIMEOUT) as r:  # POST: the password stays out of DSM's logs
        return json.loads(r.read())


def _reserve() -> bool:
    """Take a place within FAIL_CAP before asking DSM, so parallel wrong passwords cannot slip past it."""
    global _in_flight
    now = time.time()
    with _lock:
        _fails[:] = [t for t in _fails if now - t < FAIL_WINDOW]
        if len(_fails) + _in_flight >= FAIL_CAP:
            return False
        _in_flight += 1
        return True


def _release(failed: bool):
    global _in_flight
    with _lock:
        _in_flight -= 1
        if failed:
            _fails.append(time.time())


def login(username: str, password: str, otp: str = ""):
    """(result, is_dsm_admin). result is one of the constants above."""
    if not username or not password:
        return BAD, False
    if not _reserve():
        return BUSY, False
    failed = False
    try:
        return _login(username, password, otp)
    except _OtpFailed:
        failed = True
        return OTP_BAD, False
    except _Failed:
        failed = True
        return BAD, False
    finally:
        _release(failed)


class _Failed(Exception):
    pass


class _OtpFailed(_Failed):
    pass


def _login(username: str, password: str, otp: str):
    q = {"api": "SYNO.API.Auth", "version": "6", "method": "login", "account": username,
         "passwd": password, "format": "sid", "enable_syno_token": "yes"}
    if otp:
        q["otp_code"] = otp.strip()
    try:
        a = _call(q)
    except (OSError, ValueError, urllib.error.URLError) as e:
        log.warning("DSM sign-in not reachable at %s: %s", base_url(), e)
        return UNAVAILABLE, False
    if not a.get("success"):
        code = (a.get("error") or {}).get("code")
        if code == 403:
            return OTP_NEEDED, False
        if code == 404:
            raise _OtpFailed()
        if code in (401, 408, 409, 410):  # disabled, password expired or must be changed in DSM
            return DISABLED, False
        if code == 407:
            log.error("DSM blocked this gallery's address (auto block): nobody can sign in until it is "
                      "removed in Control Panel > Security > Protection > Allow/Block List")
            return UNAVAILABLE, False
        if code != 400:
            log.warning("DSM sign-in for %r: error %s", username, code)
        raise _Failed()
    d = a.get("data") or {}
    sid, token = d.get("sid", ""), d.get("synotoken", "")
    try:
        x = _call({"api": "SYNO.Core.Desktop.Initdata", "version": "1", "method": "get",
                   "_sid": sid, "SynoToken": token})
        data = x.get("data") or {}
        allowed = bool((data.get("AppPrivilege") or {}).get(APP)) if APP else True
        sess = data.get("Session") or {}
        admin = bool(sess.get("is_admin") or sess.get("isAdmin"))
        log.info("DSM sign-in %s: allowed=%s, admin keys %s", username, allowed,
                 {k: v for k, v in sess.items() if "admin" in k.lower()})
    except (OSError, ValueError, urllib.error.URLError) as e:
        log.warning("DSM application privileges not readable: %s", e)
        allowed, admin = False, False
    finally:
        try:
            _call({"api": "SYNO.API.Auth", "version": "6", "method": "logout", "_sid": sid})
        except (OSError, ValueError, urllib.error.URLError):
            pass
    if not allowed:
        return DENIED, admin
    return OK, admin
