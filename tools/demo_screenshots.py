"""Screenshots for the README, taken from the real wizard running on a DEMO library.

  .venv\\Scripts\\python tools\\demo_screenshots.py [en|pl|de|...]   (needs: pip install pillow)

Nothing real is used: APPDATA points to a fresh temporary folder (no settings, tokens or database of the
user), Spotify and YouTube are fakes, and the library is a handful of well-known public songs.
Images go to docs/screenshots/<lang>-<n>-<step>.png.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["APPDATA"] = TMP.name  # before any s2y import: all app data goes to the temp folder
sys.path.insert(0, str(ROOT))

from PIL import ImageGrab  # noqa: E402

from s2y import config, transfer, wizard  # noqa: E402
from s2y.models import Album, Artist, Playlist, Track  # noqa: E402
from s2y.youtube.base import YouTubeBackend  # noqa: E402

LANG = sys.argv[1] if len(sys.argv) > 1 else "en"
OUT = ROOT / "docs" / "screenshots"
ATV, OMV, UGC = "MUSIC_VIDEO_TYPE_ATV", "MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_UGC"

# (title, artist, album, seconds, kind) kind: ok | review | missing
SONGS = [
    ("Blinding Lights", "The Weeknd", "After Hours", 200, "ok"),
    ("Levitating", "Dua Lipa", "Future Nostalgia", 203, "ok"),
    ("Bohemian Rhapsody - Remastered 2011", "Queen", "A Night At The Opera", 355, "ok"),
    ("Take On Me", "a-ha", "Hunting High and Low", 225, "ok"),
    ("Dreams - 2004 Remaster", "Fleetwood Mac", "Rumours", 257, "ok"),
    ("Mr. Brightside", "The Killers", "Hot Fuss", 222, "ok"),
    ("Seven Nation Army", "The White Stripes", "Elephant", 232, "ok"),
    ("Get Lucky", "Daft Punk", "Random Access Memories", 369, "ok"),
    ("Rolling in the Deep", "Adele", "21", 228, "ok"),
    ("As It Was", "Harry Styles", "Harry's House", 167, "ok"),
    ("Clocks", "Coldplay", "A Rush of Blood to the Head", 307, "ok"),
    ("Do I Wanna Know?", "Arctic Monkeys", "AM", 272, "ok"),
    ("Africa", "TOTO", "Toto IV", 295, "ok"),
    ("Smells Like Teen Spirit", "Nirvana", "Nevermind", 301, "ok"),
    ("Bad Guy", "Billie Eilish", "WHEN WE ALL FALL ASLEEP, WHERE DO WE GO?", 194, "ok"),
    ("Hotel California - 2013 Remaster", "Eagles", "Hotel California", 391, "ok"),
    ("Superstition", "Stevie Wonder", "Talking Book", 266, "ok"),
    ("Wonderwall - Remastered", "Oasis", "(What's The Story) Morning Glory?", 258, "ok"),
    ("Midnight City", "M83", "Hurry Up, We're Dreaming", 244, "ok"),
    ("Redbone", "Childish Gambino", "Awaken, My Love!", 327, "ok"),
    ("Electric Feel", "MGMT", "Oracular Spectacular", 229, "ok"),
    ("Heat Waves", "Glass Animals", "Dreamland", 238, "ok"),
    ("Strobe - Radio Edit", "deadmau5", "Strobe", 213, "review"),
    ("Cruel Summer", "Taylor Swift", "Lover", 178, "review"),
    ("Hanging On (Live Session)", "Small Indie Band", "Sessions", 241, "review"),
    ("Bedroom Demo #4", "Unknown Artist", "Tapes", 150, "missing"),
    ("Take Five", "The Dave Brubeck Quartet", "Time Out", 324, "ok"),
    ("So What", "Miles Davis", "Kind of Blue", 562, "ok"),
    ("Feeling Good", "Nina Simone", "I Put a Spell on You", 177, "ok"),
    ("Everybody Wants To Rule The World", "Tears For Fears", "Songs From The Big Chair", 251, "ok"),
]
TRACKS = [Track(f"s{i}", t, [a], al, d * 1000, f"DEMO{i:04d}") for i, (t, a, al, d, _k) in enumerate(SONGS)]
KIND = {f"s{i}": k for i, (*_r, k) in enumerate(SONGS)}

PLAYLISTS = {
    "Road Trip Classics": [3, 5, 12, 15, 17, 2, 13, 4],
    "Late Night Drive": [0, 18, 21, 19, 11, 20, 22],
    "Feel-Good Pop": [1, 9, 14, 0, 7, 23],
    "Sunday Jazz": [26, 27, 28],
    "Indie Discoveries": [20, 21, 18, 24, 11],
    "Workout Energy": [0, 1, 7, 14, 6, 5],
    "80s Forever": [3, 12, 29, 4],
    "Demo Tapes": [25],
}


class FakeSpotify:
    connected = True

    def me(self):
        return {"display_name": "Demo Listener", "id": "demo"}

    def playlists(self):
        return [
            Playlist(f"p{i}", n, "demo", len(ix), f"snap{i}", owned_by_me=i != 3)
            for i, (n, ix) in enumerate(PLAYLISTS.items())
        ]

    def playlist_tracks(self, pid, progress=None):
        time.sleep(0.3)
        return [TRACKS[i] for i in list(PLAYLISTS.values())[int(pid[1:])]]

    def liked_tracks(self, progress=None):
        return list(reversed(TRACKS))

    def saved_albums(self):
        return [Album("a1", "Rumours", ["Fleetwood Mac"]), Album("a2", "AM", ["Arctic Monkeys"])]

    def followed_artists(self):
        return [Artist("r1", "Daft Punk"), Artist("r2", "Adele")]

    def authorize(self):
        return self.me()

    def disconnect(self):
        pass


class FakeYT(YouTubeBackend):
    name = "ytmusic"
    connected = True
    supports_albums = True
    supports_artists = True

    def __init__(self, *_a):
        self.pl: dict[str, list[dict]] = {}
        self.likes: set[str] = set()

    def account_label(self):
        return "Demo Listener"

    def disconnect(self):
        pass

    def list_playlists(self):
        return []

    def create_playlist(self, title, description, privacy):
        pid = f"YT{len(self.pl)}"
        self.pl[pid] = []
        return pid

    def playlist_items(self, pid):
        return list(self.pl.get(pid, []))

    def add_to_playlist(self, pid, vids):
        time.sleep(0.2)
        self.pl[pid] += [{"video_id": v, "item_id": f"{pid}{len(self.pl[pid])}"} for v in vids]

    def move_item(self, pid, item, new_index, current):
        pass

    def liked_video_ids(self):
        return set(self.likes)

    def like(self, vid):
        time.sleep(0.05)
        self.likes.add(vid)

    def save_album(self, title, artists, searcher, year=""):
        return "album"

    def follow_artist(self, name, searcher):
        return "artist"


def result(vid, title, artist, dur, vt, album=""):
    return {
        "videoId": vid,
        "title": title,
        "artists": [{"name": artist}],
        "album": {"name": album} if album else None,
        "duration_seconds": dur,
        "videoType": vt,
        "resultType": "song" if vt == ATV else "video",
    }


class FakeSearch:
    delay = 0.0

    def search(self, q, filter=None, limit=10):
        time.sleep(self.delay)
        ql = q.lower()
        for i, (title, artist, album, dur, kind) in enumerate(SONGS):
            if artist.lower() in ql and title.split(" (")[0].split(" - ")[0].lower() in ql:
                base = title.split(" - ")[0].split(" (")[0]
                if kind == "ok":
                    return [
                        result(f"v{i}", base, artist, dur, ATV, album),
                        result(f"c{i}", f"{base} (Cover)", "Cover Nation", dur + 9, ATV),
                        result(f"k{i}", f"{base} (Karaoke Version)", "Sing King", dur, ATV),
                    ]
                if kind == "review":
                    return [
                        result(f"u{i}", f"{artist} - {base} (Lyrics)", "lyrics vibes", dur + 1, UGC),
                        result(f"l{i}", f"{base} (Live)", artist, dur + 25, ATV),
                    ]
                return [result(f"x{i}", f"{base} (Karaoke)", "Party Tyme Karaoke", dur, ATV)]
        return []


SEARCH = FakeSearch()
wizard.SpotifyClient = lambda *a, **k: FakeSpotify()
wizard.make_backend = lambda *a, **k: FakeYT()
transfer.public_searcher = lambda: SEARCH
wizard.public_searcher = lambda: SEARCH

_load = config.Settings.load


def demo_settings():
    s = _load()
    s.spotify_client_id = "demo"
    s.request_delay_s = 0.05
    s.extra = dict(s.extra, language=LANG)
    return s


config.Settings.load = staticmethod(demo_settings)
wizard.Settings.load = staticmethod(demo_settings)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    w = wizard.Wizard()
    w.geometry("1080x720+30+30")
    w.attributes("-topmost", True)

    def pump(sec):
        end = time.time() + sec
        while time.time() < end:
            w.update()
            time.sleep(0.03)

    def shot(n, name):
        pump(0.6)
        x, y = w.winfo_rootx(), w.winfo_rooty()
        img = ImageGrab.grab(bbox=(x, y, x + w.winfo_width(), y + w.winfo_height()), all_screens=True)
        img.save(OUT / f"{LANG}-{n}-{name}.png", optimize=True)
        print("saved", f"{LANG}-{n}-{name}.png")

    pump(2.5)
    shot(1, "connect")

    # liked songs downloaded earlier (only fetched, so the transfer below really matches them)
    transfer.TransferEngine(w.settings, w.db, FakeSpotify(), None).run([{"kind": "liked"}], mode="fetch")

    w.show(1)
    pump(2.5)
    w.sel_playlists = {"p0", "p1", "p2", "p4", "p5"}
    w.sel_special.update(liked=True, albums=True, artists=False)
    w.show(1)
    pump(1.5)
    shot(2, "choose")

    SEARCH.delay = 0.08
    w.start("transfer")
    while w.worker.is_alive() and w.live.get("stats", {}).get("added", 0) < 18:
        pump(0.1)
    shot(3, "transfer")
    while w.worker and w.worker.is_alive():
        pump(0.5)
    pump(1.5)
    shot(4, "done")

    w.show(3)
    pump(1.5)
    shot(5, "review")
    w.destroy()


if __name__ == "__main__":
    threading.excepthook = lambda a: print("thread error:", a.exc_value)
    main()
