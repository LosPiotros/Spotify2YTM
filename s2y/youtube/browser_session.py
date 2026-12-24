"""One-click YouTube Music login: reuse the session of a Firefox-family browser on THIS computer.

What happens (only after the user clicks the button):
  * the browser's cookies.sqlite is copied to a temp folder (the browser may stay open),
  * ONLY cookies of youtube.com are read (SQL filter on host) - nothing else is touched,
  * the temp copy is deleted immediately, the session is encrypted with Windows DPAPI.

Chrome / Edge / Brave / Opera are deliberately NOT read: since 2024 Chromium protects
cookies with "App-Bound Encryption", a security feature against cookie-stealing malware.
Getting around it would mean bypassing a security mechanism, so for those browsers the
program uses the manual "copy request headers" method instead (works in every browser).
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

YT_HOSTS = (".youtube.com", "youtube.com", "music.youtube.com", ".music.youtube.com", "www.youtube.com")
FIREFOX_FAMILY = {
    "Firefox": "Mozilla/Firefox",
    "LibreWolf": "librewolf",
    "Waterfox": "Waterfox",
    "Zen": "zen",
    "Floorp": "Floorp",
}


@dataclass
class FoundSession:
    browser: str
    profile: str
    cookies: dict[str, str]
    last_used: int


class NoSession(RuntimeError):
    pass


def _profiles() -> list[tuple[str, Path]]:
    appdata = Path(os.environ.get("APPDATA", ""))
    out = []
    for browser, rel in FIREFOX_FAMILY.items():
        root = appdata / rel
        for db in root.glob("Profiles/*/cookies.sqlite"):
            out.append((browser, db))
    return out


def _read(db: Path) -> tuple[dict[str, str], int]:
    tmp = Path(tempfile.mkdtemp(prefix="s2y-"))
    try:
        for suffix in ("", "-wal", "-shm"):
            src = Path(str(db) + suffix)
            if src.exists():
                shutil.copy2(src, tmp / ("cookies.sqlite" + suffix))
        con = sqlite3.connect(str(tmp / "cookies.sqlite"))
        try:
            marks = ",".join("?" * len(YT_HOSTS))
            # only "?" placeholders are interpolated; the values are bound parameters
            rows = con.execute(
                f"SELECT name, value, originAttributes, lastAccessed FROM moz_cookies "  # nosec B608
                f"WHERE host IN ({marks}) ORDER BY lastAccessed",
                YT_HOSTS,
            ).fetchall()
        finally:
            con.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # prefer the normal (non-container, non-private) cookie jar
    cookies: dict[str, str] = {}
    last = 0
    for name, value, origin, accessed in rows:
        if origin:
            continue
        cookies[name] = value
        if name in ("__Secure-3PAPISID", "SAPISID"):
            last = max(last, int(accessed or 0))
    return cookies, last


def find_firefox_sessions() -> list[FoundSession]:
    found = []
    for browser, db in _profiles():
        try:
            cookies, last = _read(db)
        except OSError, sqlite3.Error:
            continue
        if "__Secure-3PAPISID" in cookies or "SAPISID" in cookies:
            found.append(FoundSession(browser, db.parent.name, cookies, last))
    return sorted(found, key=lambda s: s.last_used, reverse=True)


def headers_from_cookies(cookies: dict[str, str], authuser: int = 0) -> dict:
    from ytmusicapi.helpers import get_authorization, initialize_headers

    sapisid = cookies.get("__Secure-3PAPISID") or cookies.get("SAPISID")
    if not sapisid:
        raise NoSession("Brak ciasteczka logowania YouTube")
    origin = "https://music.youtube.com"
    headers = dict(initialize_headers())
    headers.update(
        {
            "cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
            "x-goog-authuser": str(authuser),
            "origin": origin,
            # value is recomputed on every request by ytmusicapi; it only marks the auth type
            "authorization": get_authorization(sapisid + " " + origin),
        }
    )
    return headers


def any_firefox_installed() -> bool:
    return bool(_profiles())
