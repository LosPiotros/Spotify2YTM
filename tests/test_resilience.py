"""Transfer resilience: failures at every point of a transfer, then a resume.

Every test checks the two promises of the engine:
  * a resume never creates duplicates (no song twice, no second playlist),
  * a resume never loses what was already written (nothing is removed, everything ends up there).
All offline: fake Spotify and a fake YouTube that can fail before or after applying a write.
"""

import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402

# set HYPOTHESIS_PROFILE=deep for a long run (1500 random cases per property instead of 60)
settings.register_profile("default", max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.register_profile("deep", max_examples=1500, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))

from s2y import transfer  # noqa: E402
from s2y.config import Settings  # noqa: E402
from s2y.db import DB, LIKED_TARGET  # noqa: E402
from s2y.models import Candidate, Track  # noqa: E402
from s2y.youtube.base import YouTubeBackend, YouTubeError  # noqa: E402


class Crash(Exception):
    """Simulates the process dying (anything that is not a known, handled error)."""


class FlakyYT(YouTubeBackend):
    """In-memory YouTube. fail_at=(call_no, when, exc): the call_no-th write raises exc, either before the
    write is applied ("before": e.g. connection refused) or after it ("after": the response was lost)."""

    name = "flaky"
    connected = True

    def __init__(self, list_lags: bool = False):
        self.pl: dict[str, list[dict]] = {}
        self.titles: dict[str, str] = {}
        self.likes: list[str] = []
        self.writes = 0
        self.fail_at: tuple[int, str, Exception] | None = None
        self.list_lags = list_lags  # a fresh playlist is not in the library list yet (real YouTube does that)
        self.n = 0

    def _write(self, apply):
        self.writes += 1
        f = self.fail_at
        if f and f[0] == self.writes and f[1] == "before":
            raise f[2]
        apply()
        if f and f[0] == self.writes and f[1] == "after":
            raise f[2]

    def account_label(self):
        return "fake"

    def disconnect(self):
        pass

    def list_playlists(self):
        if self.list_lags:
            return []
        return [{"id": k, "title": self.titles[k], "count": len(v)} for k, v in self.pl.items()]

    def create_playlist(self, title, description, privacy):
        pid = f"YT{len(self.pl) + 1}"

        def apply():
            self.pl[pid] = []
            self.titles[pid] = title

        self._write(apply)
        return pid

    def playlist_items(self, pid):
        if pid not in self.pl:
            raise YouTubeError("playlist gone")
        return [dict(x) for x in self.pl[pid]]

    def add_to_playlist(self, pid, vids):
        def apply():
            for v in vids:
                self.n += 1
                self.pl[pid].append({"video_id": v, "item_id": f"s{self.n}"})

        self._write(apply)

    def move_item(self, pid, item, new_index, current):
        def apply():
            lst = self.pl[pid]
            idx = next(i for i, x in enumerate(lst) if x["item_id"] == item["item_id"])
            lst.insert(new_index, lst.pop(idx))

        self._write(apply)

    def liked_video_ids(self):
        return set(self.likes)

    def like(self, vid):
        self._write(lambda: self.likes.append(vid))


def T(i):
    return Track(str(i), f"Song {i}", ["Artist"], "Album", 200_000)


class FakeSpotify:
    connected = True

    def __init__(self, playlist, liked=()):
        self.playlist = playlist
        self.liked = list(liked)

    def playlist_tracks(self, pid):
        return list(self.playlist)

    def liked_tracks(self, progress=None):
        return list(self.liked)


class Base(unittest.TestCase):
    batch = 2

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.sqlite3"
        self.db = DB(self.path)
        self.s = Settings(request_delay_s=0, write_batch_size=self.batch)
        self.yt = FlakyYT()
        self.set_playlist([T(i) for i in range(1, 8)])
        sleep = mock.patch.object(transfer.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def set_playlist(self, tracks, liked=()):
        self.sp = FakeSpotify(tracks, liked)
        self.db._x(
            "INSERT OR REPLACE INTO playlists(spotify_id,name,owner,total,snapshot_id) VALUES('P','Mix','me',?,?)",
            (len(tracks), f"s{time.time()}"),
        )

    def engine(self, db=None):
        with mock.patch.object(transfer, "public_searcher", return_value=None):
            eng = transfer.TransferEngine(self.s, db or self.db, self.sp, self.yt)
        eng.matcher.match = lambda t, custom_query=None: ("auto", [Candidate(f"v{t.spotify_id}", t.name, t.artists)])
        return eng

    def run_pl(self, db=None):
        return self.engine(db).run([{"kind": "playlist", "id": "P", "name": "Mix"}])

    def videos(self):
        self.assertEqual(len(self.yt.pl), 1, "exactly one playlist on YouTube")
        return [x["video_id"] for x in next(iter(self.yt.pl.values()))]

    def expected(self):
        return list(dict.fromkeys(f"v{t.spotify_id}" for t in self.sp.playlist))


class CrashAtEveryPoint(Base):
    """For every write of a clean transfer: fail there (before / after it is applied), then resume."""

    def clean_write_count(self):
        probe = FlakyYT()
        yt, self.yt = self.yt, probe
        with tempfile.TemporaryDirectory() as d:
            db = DB(Path(d) / "probe.sqlite3")
            db._x("INSERT INTO playlists(spotify_id,name,owner,total,snapshot_id) VALUES('P','Mix','me',7,'s')")
            self.run_pl(db)
            db.conn.close()
        self.yt = yt
        return probe.writes

    def check_every_point(self, exc, also_reopen_db=False):
        n = self.clean_write_count()
        self.assertGreater(n, 2)
        for k in range(1, n + 1):
            for when in ("before", "after"):
                with self.subTest(write=k, when=when):
                    self.setUp()
                    self.yt.fail_at = (k, when, exc)
                    first = self.run_pl()
                    self.assertIn(first["result"], ("error", "ok"))
                    self.yt.fail_at = None
                    db = self.db
                    if also_reopen_db:  # the app was closed: a fresh DB connection on the same file
                        self.db.conn.close()
                        db = self.db = DB(self.path)
                    again = self.run_pl(db)
                    self.assertEqual(again["result"], "ok")
                    self.assertEqual(self.videos(), self.expected())
                    third = self.run_pl(db)  # and a further run changes nothing
                    self.assertEqual(third.get("added", 0), 0)
                    self.assertEqual(self.videos(), self.expected())
                    self.tearDown()
        self.setUp()

    def test_process_crash(self):
        self.check_every_point(Crash("killed"), also_reopen_db=True)

    def test_connection_lost(self):
        self.check_every_point(ConnectionError("Read timed out"))

    def test_session_expired(self):
        self.check_every_point(YouTubeError("Sesja YouTube Music wygasła"))


class Scenarios(Base):
    def test_crash_right_after_creating_playlist_reuses_it_even_if_library_list_lags(self):
        self.yt.list_lags = True
        self.yt.fail_at = (2, "before", Crash("killed"))  # playlist created, first add never happens
        self.assertEqual(self.run_pl()["result"], "error")
        self.yt.fail_at = None
        self.assertEqual(self.run_pl()["result"], "ok")
        self.assertEqual(self.videos(), self.expected())  # one playlist, not two

    def test_sqlite_error_after_write_loses_nothing_and_resume_does_not_duplicate(self):
        real = self.db.mark_written
        calls = {"n": 0}

        def flaky_mark(target, items):
            calls["n"] += 1
            if calls["n"] == 2:
                raise sqlite3.OperationalError("database or disk is full")
            real(target, items)

        with mock.patch.object(self.db, "mark_written", side_effect=flaky_mark):
            self.assertEqual(self.run_pl()["result"], "error")
        partial = self.videos()
        self.assertEqual(len(partial), 4)  # the batch whose bookkeeping failed IS on YouTube
        self.run_pl()
        self.assertEqual(self.videos(), self.expected())

    def test_database_broken_for_good_still_ends_the_run(self):
        eng = self.engine()
        with mock.patch.object(self.db, "add_run", side_effect=sqlite3.OperationalError("disk I/O error")):
            with mock.patch.object(self.db, "mark_written", side_effect=sqlite3.OperationalError("disk I/O error")):
                events = []
                eng.on_event = events.append if hasattr(eng, "on_event") else None
                res = eng.run([{"kind": "playlist", "id": "P", "name": "Mix"}])
        self.assertEqual(res["result"], "error")

    def test_resume_after_stop_with_new_db_connection(self):
        eng = self.engine()
        real = self.yt.add_to_playlist

        def add_then_stop(pid, vids):
            real(pid, vids)
            eng.stop()

        self.yt.add_to_playlist = add_then_stop
        self.assertEqual(eng.run([{"kind": "playlist", "id": "P", "name": "Mix"}])["result"], "stopped")
        self.assertEqual(len(self.videos()), self.batch)
        del self.yt.add_to_playlist
        self.db.conn.close()
        self.db = DB(self.path)
        self.assertEqual(self.run_pl()["result"], "ok")
        self.assertEqual(self.videos(), self.expected())

    def test_pause_blocks_writes_and_resume_finishes(self):
        eng = self.engine()
        started = threading.Event()
        real = self.yt.add_to_playlist

        def add(pid, vids):
            real(pid, vids)
            if not started.is_set():
                eng.pause()
                started.set()

        self.yt.add_to_playlist = add
        out = {}
        th = threading.Thread(target=lambda: out.update(eng.run([{"kind": "playlist", "id": "P", "name": "Mix"}])))
        th.start()
        self.assertTrue(started.wait(5))
        time.sleep(0.8)
        self.assertEqual(len(self.videos()), self.batch, "nothing written while paused")
        self.assertTrue(eng.paused)
        eng.resume()
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertEqual(out["result"], "ok")
        self.assertEqual(self.videos(), self.expected())

    def test_stop_while_paused(self):
        eng = self.engine()
        eng.pause()
        out = {}
        th = threading.Thread(target=lambda: out.update(eng.run([{"kind": "playlist", "id": "P", "name": "Mix"}])))
        th.start()
        time.sleep(0.5)
        eng.stop()
        th.join(5)
        self.assertEqual(out["result"], "stopped")

    def test_duplicates_kept_when_setting_off_and_never_multiplied(self):
        self.s.skip_duplicates_in_playlist = False
        self.set_playlist([T(1), T(2), T(1), T(3), T(1)])
        self.run_pl()
        self.assertEqual(Counter(self.videos()), Counter({"v1": 3, "v2": 1, "v3": 1}))
        self.run_pl()
        self.assertEqual(Counter(self.videos()), Counter({"v1": 3, "v2": 1, "v3": 1}))

    def test_duplicates_skipped_by_default(self):
        self.set_playlist([T(1), T(2), T(1), T(3)])
        res = self.run_pl()
        self.assertEqual(self.videos(), ["v1", "v2", "v3"])
        self.assertEqual(res["duplicates"], 1)

    def test_order_restored_when_spotify_order_changes(self):
        self.run_pl()
        # on Spotify a new song was inserted at the top and two songs swapped places
        self.set_playlist([T(9), T(1), T(3), T(2), T(4), T(5), T(6), T(7)])
        self.run_pl()
        self.assertEqual(self.videos(), self.expected())

    def test_songs_added_on_youtube_by_hand_are_kept_at_the_end(self):
        self.run_pl()
        pid = next(iter(self.yt.pl))
        self.yt.pl[pid].insert(0, {"video_id": "mine", "item_id": "x1"})
        self.set_playlist([T(i) for i in range(1, 9)])
        self.run_pl()
        vids = self.videos()
        self.assertEqual([v for v in vids if v != "mine"], self.expected())
        self.assertIn("mine", vids)  # never removed

    def test_playlist_deleted_on_youtube_is_recreated_once(self):
        self.run_pl()
        self.yt.pl.clear()
        self.yt.titles.clear()
        self.run_pl()
        self.assertEqual(self.videos(), self.expected())


class LikedResilience(Base):
    def setUp(self):
        super().setUp()
        self.set_playlist([], liked=[T(i) for i in range(10, 0, -1)])  # Spotify: newest first

    def run_liked(self):
        return self.engine().run([{"kind": "liked"}])

    def test_crash_at_every_like_then_resume(self):
        for k in range(1, 11):
            for when in ("before", "after"):
                with self.subTest(like=k, when=when):
                    self.tearDown()
                    self.setUp()
                    self.yt.fail_at = (k, when, Crash("killed"))
                    self.run_liked()
                    self.yt.fail_at = None
                    self.run_liked()
                    self.assertEqual(self.yt.likes, [f"v{i}" for i in range(1, 11)])  # oldest first, once each

    def test_liked_as_playlist_crash_after_create_reuses_playlist(self):
        self.s.liked_songs_mode = "playlist"
        self.yt.list_lags = True
        self.yt.fail_at = (2, "before", Crash("killed"))
        self.run_liked()
        self.yt.fail_at = None
        self.run_liked()
        self.assertEqual(len(self.yt.pl), 1)
        self.assertEqual(len(self.db.written_ids(LIKED_TARGET)), 10)


class PropertyBased(unittest.TestCase):
    """Random playlists, random content already on YouTube, a crash at a random write."""

    @given(
        ids=st.lists(st.integers(1, 12), min_size=1, max_size=15),
        existing=st.lists(st.integers(1, 20), max_size=6),
        crash_at=st.integers(1, 30),
        when=st.sampled_from(["before", "after"]),
        batch=st.integers(1, 4),
    )
    def test_resume_converges(self, ids, existing, crash_at, when, batch):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(transfer.time, "sleep"):
            db = DB(Path(d) / "p.sqlite3")
            db._x("INSERT INTO playlists(spotify_id,name,owner,total,snapshot_id) VALUES('P','Mix','me',1,'s')")
            yt = FlakyYT()
            if existing:  # a playlist with that name already exists on YouTube with some songs
                yt.pl["YT0"] = [{"video_id": f"v{e}", "item_id": f"e{n}"} for n, e in enumerate(existing)]
                yt.titles["YT0"] = "Mix"
            before = Counter(x["video_id"] for x in yt.pl.get("YT0", []))
            sp = FakeSpotify([T(i) for i in ids])
            s = Settings(request_delay_s=0, write_batch_size=batch)

            def eng():
                with mock.patch.object(transfer, "public_searcher", return_value=None):
                    e = transfer.TransferEngine(s, db, sp, yt)
                e.matcher.match = lambda t, custom_query=None: (
                    "auto",
                    [Candidate(f"v{t.spotify_id}", t.name, t.artists)],
                )
                return e

            yt.fail_at = (crash_at, when, Crash("killed"))
            eng().run([{"kind": "playlist", "id": "P", "name": "Mix"}])
            yt.fail_at = None
            self.assertEqual(eng().run([{"kind": "playlist", "id": "P", "name": "Mix"}])["result"], "ok")
            db.conn.close()

            self.assertEqual(len(yt.pl), 1)
            vids = [x["video_id"] for x in next(iter(yt.pl.values()))]
            got = Counter(vids)
            want = list(dict.fromkeys(f"v{i}" for i in ids))
            for v in want:  # every song there, never more copies than needed
                self.assertEqual(got[v], max(1, before[v]))
            for v, c in before.items():  # nothing that was there before disappeared
                self.assertGreaterEqual(got[v], c)
            # Spotify order kept for the transferred songs
            firsts = [v for v in dict.fromkeys(vids) if v in want]
            self.assertEqual(firsts, want)


if __name__ == "__main__":
    unittest.main()
