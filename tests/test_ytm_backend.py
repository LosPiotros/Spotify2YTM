"""Offline tests of the ytmusicapi backend: safe retries of writes, session expiry, parsing.

A fake YTMusic object replaces the network; secure_store is faked so the real stored YouTube
session in %APPDATA% is never read, written or deleted.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s2y.youtube import ytm_backend  # noqa: E402
from s2y.youtube.base import YouTubeError  # noqa: E402


class Timeout(Exception):
    pass


class FakeYTMusic:
    def __init__(self):
        self.playlists: dict[str, dict] = {}
        self.fail_after_apply: list[str] = []  # method names: do the work, then raise (lost response)
        self.fail_before_apply: list[str] = []  # method names: raise without doing anything
        self.calls: list[str] = []
        self.n = 0

    def _maybe_fail(self, name, phase):
        lst = self.fail_after_apply if phase == "after" else self.fail_before_apply
        if name in lst:
            lst.remove(name)
            raise Timeout("Read timed out")

    def get_library_playlists(self, limit=None):
        return [{"playlistId": "LM", "title": "Liked Music"}] + [
            {"playlistId": pid, "title": p["title"], "count": len(p["tracks"])} for pid, p in self.playlists.items()
        ]

    def create_playlist(self, title, description, privacy_status="PRIVATE"):
        self.calls.append("create_playlist")
        self._maybe_fail("create_playlist", "before")
        self.n += 1
        pid = f"PL{self.n}"
        self.playlists[pid] = {"title": title, "privacy": privacy_status, "tracks": []}
        self._maybe_fail("create_playlist", "after")
        return pid

    def get_playlist(self, pid, limit=None):
        return {"tracks": [dict(t) for t in self.playlists[pid]["tracks"]]}

    def add_playlist_items(self, pid, video_ids, duplicates=False):
        self.calls.append("add_playlist_items")
        self._maybe_fail("add_playlist_items", "before")
        for v in video_ids:
            self.n += 1
            self.playlists[pid]["tracks"].append({"videoId": v, "setVideoId": f"s{self.n}"})
        self._maybe_fail("add_playlist_items", "after")
        return {"status": "STATUS_SUCCEEDED"}


class YTMBackendTest(unittest.TestCase):
    def setUp(self):
        store = mock.MagicMock()
        store.load_secret.return_value = None
        for p in (
            mock.patch.object(ytm_backend, "secure_store", store),
            mock.patch.object(ytm_backend.time, "sleep", lambda s: None),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.store = store
        self.b = ytm_backend.YTMusicBackend()
        self.fake = FakeYTMusic()
        self.b.yt = self.fake

    def videos(self, pid):
        return [i["video_id"] for i in self.b.playlist_items(pid)]

    def test_lost_response_on_add_does_not_duplicate(self):
        pid = self.b.create_playlist("Mix", "", "PRIVATE")
        self.fake.fail_after_apply.append("add_playlist_items")
        self.b.add_to_playlist(pid, ["a", "b", "c"])
        self.assertEqual(self.videos(pid), ["a", "b", "c"])
        self.assertEqual(self.fake.calls.count("add_playlist_items"), 1)

    def test_failed_add_is_retried(self):
        pid = self.b.create_playlist("Mix", "", "PRIVATE")
        self.fake.fail_before_apply.append("add_playlist_items")
        self.b.add_to_playlist(pid, ["a", "b"])
        self.assertEqual(self.videos(pid), ["a", "b"])
        self.assertEqual(self.fake.calls.count("add_playlist_items"), 2)

    def test_lost_response_on_create_does_not_make_second_playlist(self):
        self.fake.playlists["OLD"] = {"title": "Mix", "privacy": "PRIVATE", "tracks": []}  # same name, older
        self.fake.fail_after_apply.append("create_playlist")
        pid = self.b.create_playlist("Mix", "", "PRIVATE")
        self.assertNotEqual(pid, "OLD")
        self.assertEqual(sum(p["title"] == "Mix" for p in self.fake.playlists.values()), 2)  # OLD + one new
        self.assertEqual(self.fake.calls.count("create_playlist"), 1)

    def test_failed_create_is_retried(self):
        self.fake.fail_before_apply.append("create_playlist")
        pid = self.b.create_playlist("Mix", "", "PRIVATE")
        self.assertEqual(self.fake.playlists[pid]["privacy"], "PRIVATE")
        self.assertEqual(len(self.fake.playlists), 1)

    def test_expired_session_is_reported_not_retried(self):
        def boom(*a, **kw):
            raise Exception("Server returned HTTP 401: Unauthorized")

        self.fake.get_library_playlists = boom
        with self.assertRaises(YouTubeError) as ctx:
            self.b.list_playlists()
        self.assertIn("wygas", str(ctx.exception))

    def test_list_playlists_hides_system_lists(self):
        self.b.create_playlist("Mix", "", "PRIVATE")
        self.assertEqual([p["title"] for p in self.b.list_playlists()], ["Mix"])

    def test_disconnect_deletes_stored_session(self):
        self.b.disconnect()
        self.store.delete_secret.assert_called_once_with(ytm_backend.SECRET)
        self.assertFalse(self.b.connected)


class RequestTimeout(unittest.TestCase):
    """ytmusicapi has no timeout of its own: a stalled connection once hung a transfer for 3 hours."""

    def test_every_request_gets_a_timeout(self):
        from unittest import mock

        from s2y.youtube import ytm_backend

        yt = ytm_backend.YTMusic()
        session = yt._session
        self.assertIsInstance(session, ytm_backend._TimeoutSession)
        with mock.patch("requests.Session.request", return_value="ok") as req:
            session.post("https://music.youtube.com/x")
            session.get("https://music.youtube.com/y", timeout=5)
        self.assertEqual(req.call_args_list[0].kwargs["timeout"], ytm_backend.REQUEST_TIMEOUT_S)
        self.assertEqual(req.call_args_list[1].kwargs["timeout"], 5)

    def test_public_searcher_uses_timeout(self):
        from s2y import transfer
        from s2y.youtube import ytm_backend

        transfer._searcher = None
        try:
            self.assertIsInstance(transfer.public_searcher()._session, ytm_backend._TimeoutSession)
        finally:
            transfer._searcher = None


if __name__ == "__main__":
    unittest.main()
