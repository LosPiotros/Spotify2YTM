"""Offline tests of the Spotify client: paging, rate limits, token refresh, parsing.

No network and no real secrets: secure_store, token_request, the HTTP session and time.sleep are faked,
so the user's stored Spotify token in %APPDATA% is never read or overwritten.
"""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import requests
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s2y import spotify_client  # noqa: E402
from s2y.spotify_client import API, PlaylistUnavailable, SpotifyClient, SpotifyError, retry_after_seconds  # noqa: E402


class Resp:
    def __init__(self, status=200, data=None, headers=None, text=""):
        self.status_code = status
        self._data = data or {}
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._data


def track(i, **kw):
    t = {
        "type": "track",
        "id": f"id{i}",
        "name": f"Song {i}",
        "artists": [{"name": "Artist"}],
        "album": {"name": "Album"},
        "duration_ms": 180_000 + i,
        "external_ids": {"isrc": f"ISRC{i}"},
    }
    t.update(kw)
    return t


class FakeSession:
    """Answers GET requests from a list of (predicate or None, Resp | Exception) consumed in order."""

    def __init__(self, script):
        self.script = list(script)
        self.calls: list[tuple[str, dict | None, str]] = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((url, params, headers["Authorization"]))
        if not self.script:
            raise AssertionError(f"unexpected request {url}")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class SpotifyClientTest(unittest.TestCase):
    def setUp(self):
        self.saved: list[dict] = []
        store = mock.MagicMock()
        store.load_secret.return_value = {
            "access_token": "old",
            "refresh_token": "r1",
            "expires_at": time.time() + 3600,
        }
        store.save_secret.side_effect = lambda name, value: self.saved.append(dict(value))
        patches = [
            mock.patch.object(spotify_client, "secure_store", store),
            mock.patch.object(spotify_client.time, "sleep", lambda s: self.sleeps.append(s)),
            mock.patch.object(spotify_client, "token_request", self._token_request),
        ]
        self.sleeps: list[float] = []
        self.token_requests: list[dict] = []
        self.token_failures: list[Exception] = []
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.sp = SpotifyClient("client-id")

    def _token_request(self, url, data):
        self.token_requests.append(data)
        if self.token_failures:
            raise self.token_failures.pop(0)
        return {"access_token": f"new{len(self.token_requests)}", "expires_in": 3600, "expires_at": time.time() + 3540}

    def use(self, *script):
        self.sp.session = FakeSession(script)
        return self.sp.session

    # ---------------------------------------------------------------- paging
    def test_liked_tracks_follow_next_pages_in_order(self):
        page1 = {"items": [{"track": track(i)} for i in range(50)], "next": API + "/me/tracks?offset=50"}
        page2 = {"items": [{"track": track(i)} for i in range(50, 73)], "next": None}
        s = self.use(Resp(data=page1), Resp(data=page2))
        tracks = self.sp.liked_tracks()
        self.assertEqual([t.spotify_id for t in tracks], [f"id{i}" for i in range(73)])
        self.assertEqual(s.calls[1][0], API + "/me/tracks?offset=50")
        self.assertEqual(tracks[5].isrc, "ISRC5")
        self.assertEqual(tracks[5].duration_ms, 180_005)

    @settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
    @given(
        sizes=st.lists(st.integers(0, 100), min_size=1, max_size=6),
        gaps=st.sets(st.integers(0, 599), max_size=20),
    )
    def test_paging_property_every_item_once_in_order(self, sizes, gaps):
        """Any number of pages of any size (also empty ones), with removed songs anywhere: every available
        song exactly once, in Spotify order, and the removed ones counted."""
        pages, n = [], 0
        for k, size in enumerate(sizes):
            items = [{"item": None if (n + j) in gaps else track(n + j)} for j in range(size)]
            n += size
            nxt = API + f"/playlists/pl/items?offset={n}" if k < len(sizes) - 1 else None
            pages.append(Resp(data={"items": items, "next": nxt}))
        s = self.use(*pages)
        got = [t.spotify_id for t in self.sp.playlist_tracks("pl")]
        expect = [f"id{i}" for i in range(n) if i not in gaps]
        self.assertEqual(got, expect)
        self.assertEqual(self.sp.last_skipped, sum(1 for g in gaps if g < n))
        self.assertEqual(len(s.calls), len(sizes))

    def test_playlist_items_new_and_old_field_names_and_skips(self):
        items = [
            {"item": track(1)},  # 2026 field name
            {"track": track(2)},  # deprecated field name
            {"item": None},  # removed from Spotify
            {"item": {"type": "episode", "id": "ep", "name": "Podcast"}},
            {"item": track(3, id=None, is_local=True)},  # local file: stable synthetic id
        ]
        self.use(Resp(data={"items": items, "next": None}))
        tracks = self.sp.playlist_tracks("pl")
        self.assertEqual([t.name for t in tracks], ["Song 1", "Song 2", "Song 3"])
        self.assertTrue(tracks[2].is_local)
        self.assertTrue(tracks[2].spotify_id.startswith("local:"))
        self.assertEqual(self.sp.last_skipped, 2)

    def test_dead_track_without_metadata_is_skipped_and_counted(self):
        dead = {"type": "track", "id": "x", "name": "", "artists": [{"name": ""}], "album": {}, "duration_ms": 0}
        self.use(Resp(data={"items": [{"track": dead}, {"track": track(1)}], "next": None}))
        self.assertEqual([t.spotify_id for t in self.sp.liked_tracks()], ["id1"])
        self.assertEqual(self.sp.last_skipped, 1)

    def test_playlist_falls_back_to_legacy_tracks_endpoint(self):
        s = self.use(Resp(404, text="gone"), Resp(data={"items": [{"track": track(1)}], "next": None}))
        self.assertEqual(len(self.sp.playlist_tracks("pl")), 1)
        self.assertTrue(s.calls[0][0].endswith("/playlists/pl/items"))
        self.assertTrue(s.calls[1][0].endswith("/playlists/pl/tracks"))

    def test_spotify_made_playlist_gives_friendly_error(self):
        self.use(Resp(404), Resp(404))
        with self.assertRaises(PlaylistUnavailable):
            self.sp.playlist_tracks("37i9dQZF1DXcBWIGoYBM5M")

    def test_followed_artists_unwrap_artists_container(self):
        self.use(Resp(data={"artists": {"items": [{"id": "a1", "name": "X"}], "next": None}}))
        self.assertEqual([a.name for a in self.sp.followed_artists()], ["X"])

    # ------------------------------------------------------- errors & limits
    def test_429_waits_retry_after_then_succeeds(self):
        self.use(Resp(429, headers={"Retry-After": "7"}), Resp(data={"id": "me"}))
        self.assertEqual(self.sp.me()["id"], "me")
        self.assertEqual(self.sleeps, [8])

    def test_429_with_unparseable_retry_after_does_not_crash(self):
        self.use(Resp(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}), Resp(data={"id": "me"}))
        self.assertEqual(self.sp.me()["id"], "me")
        self.assertEqual(self.sleeps, [6])

    def test_retry_after_parsing(self):
        self.assertEqual(retry_after_seconds("3"), 3)
        self.assertEqual(retry_after_seconds("1.5"), 1.5)
        self.assertEqual(retry_after_seconds(None), 5)
        self.assertEqual(retry_after_seconds("-4"), 0)
        self.assertEqual(retry_after_seconds("soon"), 5)

    def test_401_refreshes_token_and_keeps_refresh_token(self):
        s = self.use(Resp(401), Resp(data={"id": "me"}))
        self.assertEqual(self.sp.me()["id"], "me")
        self.assertEqual(self.token_requests[0]["grant_type"], "refresh_token")
        self.assertEqual(s.calls[0][2], "Bearer old")
        self.assertEqual(s.calls[1][2], "Bearer new1")
        self.assertEqual(self.saved[-1]["refresh_token"], "r1")  # Spotify may omit it on refresh

    def test_expired_token_is_refreshed_before_request(self):
        self.sp.token["expires_at"] = 0
        s = self.use(Resp(data={"id": "me"}))
        self.sp.me()
        self.assertEqual(s.calls[0][2], "Bearer new1")

    def test_network_error_during_refresh_is_retried(self):
        self.sp.token["expires_at"] = 0
        self.token_failures.append(requests.ConnectionError("wifi dropped"))
        self.use(Resp(data={"id": "me"}))
        self.assertEqual(self.sp.me()["id"], "me")
        self.assertEqual(len(self.token_requests), 2)

    def test_revoked_refresh_token_gives_reconnect_message(self):
        self.sp.token["expires_at"] = 0
        self.token_failures.append(spotify_client.OAuthError("invalid_grant"))
        self.use()
        with self.assertRaises(SpotifyError):
            self.sp.me()

    def test_server_errors_back_off_then_succeed(self):
        self.use(Resp(502), Resp(503), Resp(data={"id": "me"}))
        self.assertEqual(self.sp.me()["id"], "me")
        self.assertEqual(self.sleeps, [1.0, 2.0])

    def test_gives_up_after_repeated_failures(self):
        self.use(*[Resp(500)] * 8)
        with self.assertRaises(SpotifyError):
            self.sp.me()

    def test_error_message_never_contains_access_token(self):
        self.use(Resp(400, text="bad request"))
        with self.assertRaises(SpotifyError) as ctx:
            self.sp.me()
        self.assertNotIn("old", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
