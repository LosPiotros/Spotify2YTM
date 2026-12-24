"""Command line interface - for automation (Windows Task Scheduler) and power users.

python main.py                      -> GUI (simple step-by-step wizard)
python main.py --classic            -> advanced GUI (tabs)
python main.py sync-liked           -> transfer new Liked Songs + update already-transferred playlists
python main.py transfer --all       -> everything
python main.py transfer -p "Name"   -> chosen playlists (repeatable)
python main.py match --all          -> match only, no writes
python main.py export               -> JSON + CSV backup of cached library
python main.py compare              -> compare Spotify vs YouTube Music
python main.py status               -> statistics
"""

from __future__ import annotations

import argparse
import sys

from . import library_tools
from .config import DB_PATH, Settings, setup_logging
from .db import DB
from .spotify_client import SpotifyClient
from .transfer import TransferEngine
from .youtube import make_backend


def _printer(e: dict):
    t = e["type"]
    if t == "log":
        print(e["msg"])
    elif t == "progress" and e.get("total"):
        print(f"\r{e['phase'][:50]:50} {e['current']}/{e['total']}", end="", flush=True)
        if e["current"] == e["total"]:
            print()
    elif t == "done":
        print("\nPodsumowanie:", e["summary"])


def _fix_streams() -> None:
    """pythonw (Task Scheduler) has no console; cp1252 consoles can't print Polish letters."""
    import os

    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
        elif hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _fix_streams()
    ap = argparse.ArgumentParser(prog="spotify2ytm")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--classic", action="store_true", help="stary widok zaawansowany (zakładki)")
    sub = ap.add_subparsers(dest="cmd")
    for name in ("transfer", "match", "fetch"):
        p = sub.add_parser(name)
        p.add_argument("--all", action="store_true", help="wszystkie playlisty + liked + albumy + wykonawcy")
        p.add_argument("-p", "--playlist", action="append", default=[], help="nazwa playlisty (można wiele)")
        p.add_argument("--liked", action="store_true")
        p.add_argument("--albums", action="store_true")
        p.add_argument("--artists", action="store_true")
        p.add_argument("--rematch", action="store_true", help="ponów wyszukiwanie niedopasowanych")
    sub.add_parser("sync-liked")
    sub.add_parser("export")
    sub.add_parser("compare")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    setup_logging(args.verbose)

    if args.cmd is None:
        if args.classic:
            from .gui import run
        else:
            from .wizard import run
        run()
        return 0

    s = Settings.load()
    db = DB(DB_PATH)
    if args.cmd == "status":
        print(library_tools.stats_text(db))
        return 0
    if args.cmd == "export":
        for p in library_tools.export(db):
            print(p)
        return 0
    backend = make_backend(s.youtube_backend, db)
    if args.cmd == "compare":
        print(library_tools.compare(db, backend))
        return 0

    sp = SpotifyClient(s.spotify_client_id, s.spotify_redirect_port)
    if not sp.connected:
        print("Spotify niepołączony – uruchom GUI i kliknij Connect Spotify.", file=sys.stderr)
        return 2
    if args.cmd in ("transfer", "sync-liked") and not backend.connected:
        print("YouTube niepołączony – uruchom GUI i kliknij Connect YouTube.", file=sys.stderr)
        return 2

    pls = sp.playlists()
    db.upsert_playlists(pls)
    targets: list[dict] = []
    if args.cmd == "sync-liked":
        # new liked songs + playlists that were already transferred and changed on Spotify
        targets.append({"kind": "liked", "name": "Liked Songs"})
        for p in pls:
            row = db.playlist_row(p.spotify_id)
            if row and row["yt_playlist_id"] and row["fetched_snapshot"] != p.snapshot_id:
                targets.append({"kind": "playlist", "id": p.spotify_id, "name": p.name})
        mode, rematch = "transfer", False
    else:
        wanted = {n.lower() for n in args.playlist}
        for p in pls:
            if args.all or p.name.lower() in wanted:
                targets.append({"kind": "playlist", "id": p.spotify_id, "name": p.name})
        missing = wanted - {p.name.lower() for p in pls}
        if missing:
            print("Nie znaleziono playlist:", ", ".join(missing), file=sys.stderr)
        if args.all or args.liked:
            targets.append({"kind": "liked", "name": "Liked Songs"})
        if args.all or args.albums:
            targets.append({"kind": "albums", "name": "Albumy"})
        if args.all or args.artists:
            targets.append({"kind": "artists", "name": "Wykonawcy"})
        mode, rematch = args.cmd, args.rematch
    if not targets:
        print("Brak celów. Użyj --all, --liked lub -p NAZWA.")
        return 1
    summary = TransferEngine(s, db, sp, backend, emit=_printer).run(targets, mode, rematch)
    return 0 if summary["result"] == "ok" else 1
