"""Performance check on a large SYNTHETIC library (no network, no account, temp database).

  .venv\\Scripts\\python tools\\benchmark.py            engine + database + memory
  .venv\\Scripts\\python tools\\benchmark.py --gui      also time building the playlist list in CustomTkinter

Search and YouTube are instant fakes, so the numbers show the program's own overhead; on real accounts the
time is dominated by YouTube Music searches (~0.5 s each + the polite delay between requests).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from s2y import transfer  # noqa: E402
from s2y.config import Settings  # noqa: E402
from s2y.db import DB  # noqa: E402
from s2y.models import Playlist, Track  # noqa: E402
from s2y.youtube.base import YouTubeBackend  # noqa: E402


class Searcher:
    def __init__(self):
        self.calls = 0
        self.queries: set[tuple[str, str]] = set()

    def search(self, q, filter=None, limit=10):
        self.calls += 1
        self.queries.add((q, filter))
        return [
            {
                "videoId": f"v{abs(hash(q)) % 10**9}",
                "title": q.split(" ", 1)[-1],
                "artists": [{"name": "Artist"}],
                "duration_seconds": 200,
                "resultType": "song",
                "videoType": "MUSIC_VIDEO_TYPE_ATV",
            }
        ]


class FastYT(YouTubeBackend):
    name = "fast"
    connected = True

    def __init__(self):
        self.pl: dict[str, list[dict]] = {}
        self.n = 0

    def account_label(self):
        return "bench"

    def disconnect(self):
        pass

    def list_playlists(self):
        return []

    def create_playlist(self, title, description, privacy):
        pid = f"YT{len(self.pl)}"
        self.pl[pid] = []
        return pid

    def playlist_items(self, pid):
        return list(self.pl[pid])

    def add_to_playlist(self, pid, vids):
        for v in vids:
            self.n += 1
            self.pl[pid].append({"video_id": v, "item_id": f"s{self.n}"})

    def move_item(self, pid, item, new_index, current):
        pass

    def liked_video_ids(self):
        return set()

    def like(self, vid):
        pass


class FakeSpotify:
    connected = True

    def __init__(self, playlists):
        self.pls = playlists

    def playlist_tracks(self, pid):
        return list(self.pls[pid])


def build(n_playlists: int, per_playlist: int, unique: int):
    """Playlists that share songs (as real libraries do): `unique` different songs in total."""
    songs = [
        Track(f"t{i}", f"Song {i}", [f"Artist {i % 400}"], f"Album {i % 900}", 180_000 + i % 120_000)
        for i in range(unique)
    ]
    pls = {f"P{p}": [songs[(p * 37 + k * 11) % unique] for k in range(per_playlist)] for p in range(n_playlists)}
    return songs, pls


def timed(label, fn):
    t0 = time.perf_counter()
    out = fn()
    print(f"  {label:52} {time.perf_counter() - t0:8.2f} s")
    return out


def engine_bench(n_playlists: int, per_playlist: int, unique: int) -> None:
    songs, pls = build(n_playlists, per_playlist, unique)
    total = n_playlists * per_playlist
    print(f"Synthetic library: {n_playlists} playlists, {total} entries, {unique} different songs")
    with tempfile.TemporaryDirectory() as d, mock.patch.object(transfer.time, "sleep"):
        db = DB(Path(d) / "bench.sqlite3")
        meta = [Playlist(pid, f"Playlist {pid}", "me", len(v), f"s{pid}") for pid, v in pls.items()]
        timed("save playlist list", lambda: db.upsert_playlists(meta))
        searcher = Searcher()
        s = Settings(request_delay_s=0)
        with mock.patch.object(transfer, "public_searcher", return_value=searcher):
            eng = transfer.TransferEngine(s, db, FakeSpotify(pls), FastYT())
        eng.matcher.delay_s = 0
        targets = [{"kind": "playlist", "id": pid, "name": pid} for pid in pls]

        tracemalloc.start()
        res = timed("fetch + match (instant fake search)", lambda: eng.run(targets, mode="match"))
        _cur, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        print(f"  {'peak Python memory during fetch + match':52} {peak / 2**20:8.1f} MB")
        print(
            f"  search calls: {searcher.calls} for {unique} songs ({searcher.calls / unique:.1f} per song), "
            f"distinct queries {len(searcher.queries)}"
        )
        print(f"  result: {res['result']}, matched {res.get('matched', 0)}, review {res.get('review', 0)}")

        calls_before = searcher.calls
        timed("second run: everything from cache", lambda: eng.run(targets, mode="match"))
        print(f"  search calls in the second run: {searcher.calls - calls_before}")

        yt = FastYT()
        with mock.patch.object(transfer, "public_searcher", return_value=searcher):
            eng2 = transfer.TransferEngine(Settings(request_delay_s=0, write_batch_size=25), db, FakeSpotify(pls), yt)
        timed("transfer (write) all playlists to fake YouTube", lambda: eng2.run(targets, mode="transfer"))
        timed("transfer again (nothing to add)", lambda: eng2.run(targets, mode="transfer"))
        timed("review list query", lambda: db.review_items())
        db.conn.close()
    # measured live on 2026-12-24: 2008 liked songs matched in 2461 s, i.e. ~49 songs/min
    print(f"  real-account estimate for matching {unique} songs: ~{unique * 2461 / 2008 / 3600:.1f} h (live rate)")


def gui_bench(n: int) -> None:
    import customtkinter as ctk

    root = ctk.CTk()
    root.withdraw()
    frame = ctk.CTkScrollableFrame(root, width=600, height=400)
    frame.pack()
    t0 = time.perf_counter()
    for i in range(n):
        ctk.CTkCheckBox(frame, text=f"Playlist {i} · 123 songs").pack(anchor="w")
    root.update()
    dt = time.perf_counter() - t0
    print(f"GUI: {n} playlist checkboxes built and drawn in {dt:.2f} s ({1000 * dt / n:.1f} ms each)")
    root.destroy()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--playlists", type=int, default=300)
    ap.add_argument("--per-playlist", type=int, default=60)
    ap.add_argument("--unique", type=int, default=10000)
    ap.add_argument("--gui", action="store_true")
    a = ap.parse_args()
    import logging

    logging.disable(logging.WARNING)
    engine_bench(a.playlists, a.per_playlist, a.unique)
    if a.gui:
        for n in (50, 300, 1000):
            gui_bench(n)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
