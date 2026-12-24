"""Offline tests: matcher scoring + full transfer flow with fake Spotify / YouTube.

Run:  .venv\\Scripts\\python -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s2y.config import Settings  # noqa: E402
from s2y.db import DB  # noqa: E402
from s2y.matcher import Matcher, base_title, score_candidate  # noqa: E402
from s2y.models import Candidate, Track  # noqa: E402
from s2y.youtube.base import YouTubeBackend  # noqa: E402


def T(i, name, artists, album="", dur=200_000):
    return Track(str(i), name, artists, album, dur)


def C(vid, title, artists, dur=200, vt="MUSIC_VIDEO_TYPE_ATV", album=""):
    return Candidate(vid, title, artists, album, dur, vt, "song")


class MatcherScoring(unittest.TestCase):
    def test_base_title(self):
        self.assertEqual(base_title("Bohemian Rhapsody - Remastered 2011"), "bohemian rhapsody")
        self.assertEqual(base_title("Get Lucky (feat. Pharrell Williams)"), "get lucky")
        self.assertEqual(base_title("Daft Punk - Get Lucky (Official Video)", ["Daft Punk"]), "get lucky")

    def test_official_beats_cover_karaoke_sped_up(self):
        t = T(1, "Blinding Lights", ["The Weeknd"], "After Hours", 200_000)
        good = score_candidate(t, C("a", "Blinding Lights", ["The Weeknd"]))
        for bad in [
            C("b", "Blinding Lights (Made Popular By The Weeknd)", ["Party Tyme Karaoke"]),
            C("c", "Blinding Lights (sped up)", ["The Weeknd"], 160),
            C("d", "Blinding Lights (slowed + reverb)", ["slowed vibes"], 260, "MUSIC_VIDEO_TYPE_UGC"),
            C("e", "Blinding Lights - Piano Cover", ["Some Pianist"]),
        ]:
            s = score_candidate(t, bad).score
            self.assertLess(s, 55, bad.title)
            self.assertGreater(good.score, s + 30)
        self.assertGreaterEqual(good.score, 90)

    def test_preference_atv_over_omv_over_ugc(self):
        t = T(1, "Song", ["Artist"])
        atv = score_candidate(t, C("a", "Song", ["Artist"])).score
        omv = score_candidate(t, C("b", "Song (Official Video)", ["Artist"], vt="MUSIC_VIDEO_TYPE_OMV")).score
        ugc = score_candidate(t, C("c", "Artist - Song", ["randomuser"], vt="MUSIC_VIDEO_TYPE_UGC")).score
        lyr = score_candidate(t, C("d", "Artist - Song (Lyrics)", ["lyricchannel"], vt="MUSIC_VIDEO_TYPE_UGC")).score
        self.assertGreater(atv, omv)
        self.assertGreater(omv, ugc)
        self.assertGreater(ugc, lyr)

    def test_ugc_from_foreign_channel_goes_to_review(self):
        # regression from live data (2026-12-24): random channel upload was auto-accepted with 82.5
        t = T(1, "Hanging Tree - Original Mix", ["Michael Bibi"], album="Hanging Tree", dur=371_000)
        ugc = score_candidate(
            t, C("a", "Michael bibi - hanging tree ( original mix)", ["Track Monstra"], 372, "MUSIC_VIDEO_TYPE_UGC")
        )
        self.assertGreaterEqual(ugc.score, 55)  # still offered for review...
        self.assertLess(ugc.score, 80)  # ...but never automatic
        # the artist's own channel uploading as UGC is not penalised
        own = score_candidate(t, C("b", "Hanging Tree (Original Mix)", ["Michael Bibi"], 372, "MUSIC_VIDEO_TYPE_UGC"))
        self.assertGreaterEqual(own.score, 80)
        official = score_candidate(t, C("c", "Hanging Tree (Original Mix)", ["Michael Bibi"], 371))
        self.assertGreater(official.score, own.score)

    def test_live_data_title_with_extra_words_is_other_song(self):
        # regressions from the user's liked songs (2026-12-24), matcher v3
        bandyta = T(1, "BANDYTA", ["KOKABANA"], album="BANDYTA", dur=175_000)
        wrong = score_candidate(bandyta, C("w", "BRAT BANDYTA", ["KOKABANA"], 168, album="BRAT BANDYTA"))
        right = score_candidate(
            bandyta,
            C("r", "KOKABANA - BANDYTA (PROD.KOKABANA RECORDS 2025)", ["KOKABANA"], 177, "MUSIC_VIDEO_TYPE_UGC"),
        )
        self.assertGreater(right.score, wrong.score)
        self.assertLess(wrong.score, 80)
        crime = T(2, "Crime Story", ["Pastor"], dur=160_000)
        self.assertLess(score_candidate(crime, C("s", "Story", ["Street Pastor"], 179)).score, 70)

    def test_live_data_same_song_written_differently_is_not_penalised(self):
        lurar = T(1, "5 lurar - helt sommrade", ["JB", "E4an"], dur=138_000)
        self.assertGreaterEqual(
            score_candidate(lurar, C("a", "5 lurar (helt sommrade)", ["JB", "E4an"], 139)).score, 80
        )
        sobel = T(2, "Impreza", ["Sobel"], album="Impreza", dur=165_000)
        omv = C(
            "b", "Sobel ''Impreza'' (Rick & Morty Music Video) prod. Lezter", ["Sobel"], 167, "MUSIC_VIDEO_TYPE_OMV"
        )
        self.assertGreaterEqual(score_candidate(sobel, omv).score, 80)

    def test_live_data_any_credited_artist_counts(self):
        t = T(1, "W kółko", ["QueQuality", "ZetHa", "BL Beatz", "Zachim"], album="Untitled01", dur=182_000)
        atv = score_candidate(t, C("a", "W Kółko", ["Zetha"], 182, album="Untitled01"))
        self.assertGreaterEqual(atv.score, 80)
        ugc = score_candidate(
            t, C("b", "ZetHa - W kółko  [QQ Untitled01]", ["QueQualityPL"], 182, "MUSIC_VIDEO_TYPE_UGC")
        )
        self.assertGreater(atv.score, ugc.score)

    def test_live_data_credits_suffixes_and_special_versions(self):
        # same length + extra credit words = same recording
        ero = T(1, "Sens Jest Prosty", ["Ero JWP"], dur=165_000)
        omv = C("a", "Ero - Sens jest prosty (prod. KPSN) Dj Urlich", ["Ero JWP"], 166, "MUSIC_VIDEO_TYPE_OMV")
        self.assertGreaterEqual(score_candidate(ero, omv).score, 80)
        # "| Oficjalny odsłuch" suffix is not part of the title
        slon = T(2, "Prosty Przekaz", ["Mikser", "Słoń"], dur=216_000)
        omv2 = C(
            "b",
            "CD2:13. SŁOŃ/MIKSER - PROSTY PRZEKAZ | OFICJALNY ODSŁUCH",
            ["demonologiavideo"],
            219,
            "MUSIC_VIDEO_TYPE_OMV",
        )
        self.assertNotIn("✗ tytuł: inne słowa", score_candidate(slon, omv2).reasons)
        # a Spotify Studio recording is a different recording than the album version
        studio = T(3, "Internet - Spotify Studio 100 Recording", ["VC Barre", "23"], dur=151_000)
        self.assertLess(score_candidate(studio, C("c", "Internet", ["VC Barre", "23"], 152)).score, 80)
        # a fan channel is not the artist's channel, hashtags are not title words
        s1 = T(4, "Paco Rabanne", ["S1sco"], dur=129_000)
        fan = C("d", "S1sco - Paco Rabanne   #s1sco #fyp #rap", ["s1sco_fan"], 130, "MUSIC_VIDEO_TYPE_UGC")
        sc = score_candidate(s1, fan)
        self.assertLess(sc.score, 80)
        self.assertNotIn("✗ tytuł: inne słowa", sc.reasons)

    def test_live_data_shared_guest_is_not_same_artist(self):
        t = T(1, "Powiedz na osiedlu", ["Avi", "Louis Villain", "Płomień 81"], dur=173_000)
        other = C("a", "Powiedz Na Osiedlu", ["Young Igi", "LOAA", "Płomień 81"], 175)
        self.assertLess(score_candidate(t, other).score, 70)

    def test_version_must_agree(self):
        live = T(1, "Layla - Live", ["Eric Clapton"])
        studio = T(2, "Layla", ["Eric Clapton"])
        c_live = C("a", "Layla (Live)", ["Eric Clapton"])
        c_studio = C("b", "Layla", ["Eric Clapton"])
        self.assertGreater(score_candidate(live, c_live).score, score_candidate(live, c_studio).score + 15)
        self.assertGreater(score_candidate(studio, c_studio).score, score_candidate(studio, c_live).score + 15)
        remix = T(3, "Levels - Skrillex Remix", ["Avicii", "Skrillex"])
        self.assertLess(score_candidate(remix, C("c", "Levels", ["Avicii"])).score, 80)

    def test_duration_and_artist(self):
        t = T(1, "Hello", ["Adele"], dur=295_000)
        self.assertLess(score_candidate(t, C("a", "Hello", ["Lionel Richie"], 250)).score, 60)
        self.assertLess(
            score_candidate(t, C("b", "Hello", ["Adele"], 400)).score,
            score_candidate(t, C("c", "Hello", ["Adele"], 296)).score - 25,
        )

    def test_unicode_titles(self):
        t = T(1, "Kocham Cię jak Irlandię", ["Kobranocka"], dur=230_000)
        self.assertGreaterEqual(score_candidate(t, C("a", "Kocham cię jak Irlandię", ["Kobranocka"], 231)).score, 85)

    def test_match_statuses(self):
        class S:
            def search(self, q, filter=None, limit=10):
                return [
                    {
                        "videoId": "x1",
                        "title": "Song",
                        "artists": [{"name": "Artist"}],
                        "duration_seconds": 200,
                        "videoType": "MUSIC_VIDEO_TYPE_ATV",
                        "resultType": "song",
                    }
                ]

        m = Matcher(S(), delay_s=0)
        self.assertEqual(m.match(T(1, "Song", ["Artist"]))[0], "auto")
        self.assertEqual(m.match(T(2, "Totally Different", ["Nobody"]))[0], "notfound")


class FakeSpotify:
    connected = True

    def __init__(self, playlists):
        self.pls = playlists  # {pid: [Track]}

    def playlist_tracks(self, pid):
        return list(self.pls[pid])

    def liked_tracks(self, progress=None):
        return [T(100, "Liked B", ["X"]), T(101, "Liked A", ["X"])]  # newest first


class FakeYT(YouTubeBackend):
    name = "fake"

    def __init__(self):
        self.pl: dict[str, list[dict]] = {}
        self.likes: list[str] = []
        self.n = 0
        self.fail_after: int | None = None

    connected = True

    def account_label(self):
        return "fake"

    def disconnect(self):
        pass

    def list_playlists(self):
        return [{"id": k, "title": f"T{k}", "count": len(v)} for k, v in self.pl.items()]

    def create_playlist(self, title, description, privacy):
        pid = f"YT{len(self.pl)}"
        self.pl[pid] = []
        return pid

    def playlist_items(self, pid):
        return [dict(x) for x in self.pl[pid]]

    def add_to_playlist(self, pid, vids):
        for v in vids:
            if self.fail_after is not None and self.n >= self.fail_after:
                raise RuntimeError("boom")
            self.n += 1
            self.pl[pid].append({"video_id": v, "item_id": f"s{self.n}"})

    def move_item(self, pid, item, new_index, current):
        lst = self.pl[pid]
        idx = next(i for i, x in enumerate(lst) if x["item_id"] == item["item_id"])
        lst.insert(new_index, lst.pop(idx))

    def liked_video_ids(self):
        return set(self.likes)

    def like(self, vid):
        self.likes.append(vid)


class EngineFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DB(Path(self.tmp.name) / "t.sqlite3")
        self.s = Settings(request_delay_s=0, write_batch_size=2)
        tracks = [T(i, f"Song {i}", ["Artist"]) for i in range(1, 6)] + [T(3, "Song 3", ["Artist"])]  # dup
        self.sp = FakeSpotify({"P1": tracks})
        self.db._x("INSERT INTO playlists(spotify_id,name,owner,total,snapshot_id) VALUES('P1','My PL','me',6,'s1')")
        self.yt = FakeYT()

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def engine(self):
        from s2y import transfer

        with mock.patch.object(transfer, "public_searcher", return_value=None):
            eng = transfer.TransferEngine(self.s, self.db, self.sp, self.yt)

        def fake_match(track, custom_query=None):
            if track.name == "Song 4":
                return "review", [C("v4", "Song 4 (cover)", ["Other"])]
            return "auto", [C(f"v{track.spotify_id}", track.name, track.artists)]

        eng.matcher.match = fake_match
        return eng

    def test_transfer_dedupe_resume_and_order(self):
        res = self.engine().run([{"kind": "playlist", "id": "P1"}])
        self.assertEqual(res["result"], "ok")
        yt_id = self.db.playlist_row("P1")["yt_playlist_id"]
        self.assertEqual([x["video_id"] for x in self.yt.pl[yt_id]], ["v1", "v2", "v3", "v5"])
        self.assertEqual(res["duplicates"], 1)
        self.assertEqual(res["review"], 1)
        # user approves the reviewed track -> rerun inserts it at the right position, nothing doubled
        self.db.set_match("4", "manual", "v4", 70)
        res2 = self.engine().run([{"kind": "playlist", "id": "P1"}])
        self.assertEqual([x["video_id"] for x in self.yt.pl[yt_id]], ["v1", "v2", "v3", "v4", "v5"])
        self.assertEqual(res2["added"], 1)
        self.assertEqual(res2["already_present"], 4)

    def test_matcher_update_rescores_cached_auto_but_keeps_manual(self):
        t1, t2 = T(1, "Song 1", ["Artist"]), T(2, "Song 2", ["Artist"])
        self.db.upsert_tracks([t1, t2])
        ugc = C("bad", "Artist - Song 1", ["Random Uploads"], vt="MUSIC_VIDEO_TYPE_UGC")
        self.db.set_match("1", "auto", "bad", 82.5, [ugc])  # decided by an older matcher
        self.db.set_match(
            "2", "manual", "mine", 60, [C("mine", "Artist - Song 2", ["Random Uploads"], vt="MUSIC_VIDEO_TYPE_UGC")]
        )  # the user's choice
        eng = self.engine()
        eng.run([], mode="match")
        self.assertEqual(self.db.get_match("1")["status"], "review")
        self.assertIsNone(self.db.get_match("1")["video_id"])
        self.assertEqual(self.db.get_match("2")["status"], "manual")
        self.assertEqual(self.db.get_match("2")["video_id"], "mine")
        # done once per matcher version: a later run does not touch decisions again
        self.db.set_match("1", "manual", "bad", 70)
        eng.run([], mode="match")
        self.assertEqual(self.db.get_match("1")["status"], "manual")

    def test_resume_after_crash(self):
        self.yt.fail_after = 2
        r = self.engine().run([{"kind": "playlist", "id": "P1"}])
        self.assertEqual(r["result"], "error")
        self.yt.fail_after = None
        self.engine().run([{"kind": "playlist", "id": "P1"}])
        yt_id = self.db.playlist_row("P1")["yt_playlist_id"]
        self.assertEqual([x["video_id"] for x in self.yt.pl[yt_id]], ["v1", "v2", "v3", "v5"])

    def test_liked_oldest_first_and_idempotent(self):
        self.engine().run([{"kind": "liked"}])
        self.assertEqual(self.yt.likes, ["v101", "v100"])
        r = self.engine().run([{"kind": "liked"}])
        self.assertEqual(self.yt.likes, ["v101", "v100"])
        self.assertEqual(r.get("added", 0), 0)

    def test_stop_is_graceful(self):
        eng = self.engine()
        eng.stop()
        eng._stop = True
        eng.checkpoint = mock.Mock(side_effect=__import__("s2y.transfer", fromlist=["Stopped"]).Stopped())
        r = eng.run([{"kind": "playlist", "id": "P1"}])
        self.assertEqual(r["result"], "stopped")


class Misc(unittest.TestCase):
    def test_parse_video_id(self):
        from s2y.gui import parse_video_id

        self.assertEqual(parse_video_id("https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=x"), "dQw4w9WgXcQ")
        self.assertEqual(parse_video_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(parse_video_id("dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertIsNone(parse_video_id("nonsense"))

    def test_launch_command_from_source_and_from_exe(self):
        import sys as _sys

        from s2y import scheduler
        from s2y.config import launch_command

        src = launch_command("--classic")
        self.assertTrue(src[1].endswith("main.py"))
        self.assertEqual(src[-1], "--classic")
        with (
            mock.patch.object(_sys, "frozen", True, create=True),
            mock.patch.object(_sys, "executable", r"C:\Apps\Spotify2YTM.exe"),
        ):
            self.assertEqual(launch_command("sync-liked", windowed=True), [r"C:\Apps\Spotify2YTM.exe", "sync-liked"])
            self.assertEqual(scheduler.command(), r"C:\Apps\Spotify2YTM.exe sync-liked")

    def test_secure_store_roundtrip(self):
        from s2y import secure_store

        with tempfile.TemporaryDirectory() as d, mock.patch.object(secure_store, "SECRETS_DIR", Path(d)):
            secure_store.save_secret("x", {"a": "zażółć"})
            raw = (Path(d) / "x.bin").read_bytes()
            if secure_store.ENCRYPTED:
                self.assertNotIn("zażółć".encode(), raw)
            self.assertEqual(secure_store.load_secret("x"), {"a": "zażółć"})


if __name__ == "__main__":
    unittest.main()
