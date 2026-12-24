"""Spotify Web API client (read-only) using Authorization Code + PKCE.

Endpoints used (valid after Spotify's 2026 Web API changes, Personal/Dev tier):
  GET /me                         - profile
  GET /me/playlists               - user's playlists (limit 50)
  GET /playlists/{id}/items       - playlist contents (limit 100, field "item"; "track" is the deprecated alias)
  GET /me/tracks                  - Liked Songs (limit 50)
  GET /me/albums                  - saved albums (limit 50)
  GET /me/following?type=artist   - followed artists (cursor paging)
"""

from __future__ import annotations

import logging
import time
import urllib.parse
from typing import Callable, Iterator

import requests

from . import secure_store
from .models import Album, Artist, Playlist, Track
from .oauth import OAuthError, make_pkce, run_loopback_flow, token_request
from .i18n import _, tr

log = logging.getLogger(__name__)

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = "playlist-read-private playlist-read-collaborative user-library-read user-follow-read"
SECRET_NAME = "spotify_token"


class SpotifyError(RuntimeError):
    pass


class PlaylistUnavailable(SpotifyError):
    """Playlist contents not readable via API (e.g. Spotify-owned editorial/algorithmic playlist)."""


class SpotifyClient:
    def __init__(self, client_id: str, port: int = 8888):
        self.client_id = client_id.strip()
        self.redirect_uri = f"http://127.0.0.1:{port}/callback"
        self.port = port
        self.session = requests.Session()
        self.token: dict | None = secure_store.load_secret(SECRET_NAME)
        self._me: dict | None = None
        # items of the last playlist_tracks()/liked_tracks() call that are gone from Spotify
        # (null item, podcast episode, or a "dead" track without any metadata) - nothing to search for
        self.last_skipped = 0

    # ------------------------------------------------------------------ auth
    @property
    def connected(self) -> bool:
        return bool(self.token and self.token.get("refresh_token"))

    def authorize(self) -> dict:
        if not self.client_id:
            raise SpotifyError(_("Brak Spotify Client ID. Wpisz go w Ustawieniach."))
        verifier, challenge = make_pkce()
        code = run_loopback_flow(
            AUTH_URL,
            {
                "client_id": self.client_id,
                "response_type": "code",
                "redirect_uri": self.redirect_uri,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
                "scope": SCOPES,
            },
            port=self.port,
        )
        self.token = token_request(
            TOKEN_URL,
            {
                "client_id": self.client_id,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": verifier,
            },
        )
        secure_store.save_secret(SECRET_NAME, self.token)
        self._me = None
        return self.me()

    def disconnect(self) -> None:
        secure_store.delete_secret(SECRET_NAME)
        self.token = None
        self._me = None

    def _refresh(self) -> None:
        if not self.token or "refresh_token" not in self.token:
            raise SpotifyError("Nie połączono ze Spotify")
        try:
            new = token_request(
                TOKEN_URL,
                {
                    "client_id": self.client_id,
                    "grant_type": "refresh_token",
                    "refresh_token": self.token["refresh_token"],
                },
            )
        except OAuthError as exc:
            raise SpotifyError(tr("Sesja Spotify wygasła, połącz ponownie ({msg})", msg=exc)) from exc
        new.setdefault("refresh_token", self.token["refresh_token"])  # rotation is optional
        self.token = new
        secure_store.save_secret(SECRET_NAME, self.token)

    # --------------------------------------------------------------- request
    def _get(self, url: str, params: dict | None = None) -> dict:
        if not url.startswith("http"):
            url = API + url
        backoff = 1.0
        for attempt in range(8):
            if not self.token:
                raise SpotifyError("Nie połączono ze Spotify")
            try:  # a network hiccup during token refresh is retried like any other request
                if time.time() >= self.token.get("expires_at", 0):
                    self._refresh()
                r = self.session.get(
                    url, params=params, timeout=30, headers={"Authorization": f"Bearer {self.token['access_token']}"}
                )
            except requests.RequestException as exc:
                log.warning("Spotify network error %s (attempt %d)", exc, attempt + 1)
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code == 401:
                self.token["expires_at"] = 0  # refreshed at the top of the next attempt
                continue
            if r.status_code == 429:  # rate limit: honour Retry-After
                wait = retry_after_seconds(r.headers.get("Retry-After")) + 1
                log.info("Spotify rate limit – czekam %.0fs", wait)
                time.sleep(min(wait, 120))
                continue
            if r.status_code >= 500:
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            if r.status_code in (403, 404):
                raise PlaylistUnavailable(f"{r.status_code} {url}: {r.text[:200]}")
            raise SpotifyError(f"Spotify API {r.status_code}: {r.text[:300]}")
        raise SpotifyError(f"Spotify API: zbyt wiele nieudanych prób ({url})")

    def _paged(self, path: str, params: dict) -> Iterator[dict]:
        data = self._get(path, params)
        while True:
            container = data.get("artists", data)  # /me/following wraps in "artists"
            yield from container.get("items") or []
            nxt = container.get("next")
            if not nxt:
                break
            data = self._get(nxt)

    # ------------------------------------------------------------------ data
    def me(self) -> dict:
        if self._me is None:
            self._me = self._get("/me")
        return self._me

    def playlists(self) -> list[Playlist]:
        me_id = self.me().get("id")
        out = []
        for p in self._paged("/me/playlists", {"limit": 50}):
            if not p:
                continue
            owner = p.get("owner") or {}
            total = (p.get("items") or p.get("tracks") or {}).get("total", 0)
            out.append(
                Playlist(
                    spotify_id=p["id"],
                    name=p.get("name") or "(bez nazwy)",
                    owner=owner.get("display_name") or owner.get("id") or "",
                    total=total or 0,
                    snapshot_id=p.get("snapshot_id") or "",
                    description=p.get("description") or "",
                    owned_by_me=owner.get("id") == me_id,
                )
            )
        return out

    @staticmethod
    def _parse_track(t: dict | None) -> Track | None:
        if not t or t.get("type", "track") != "track":
            return None  # episodes / removed tracks
        artists = [a.get("name", "") for a in (t.get("artists") or []) if a.get("name")]
        name = t.get("name") or ""
        if not name:
            return None
        is_local = bool(t.get("is_local"))
        tid = t.get("id") or Track.local_id(name, artists)
        return Track(
            spotify_id=tid,
            name=name,
            artists=artists,
            album=(t.get("album") or {}).get("name", "") or "",
            duration_ms=int(t.get("duration_ms") or 0),
            isrc=((t.get("external_ids") or {}).get("isrc") or ""),
            explicit=bool(t.get("explicit")),
            is_local=is_local,
        )

    def playlist_tracks(self, playlist_id: str, progress: Callable[[int], None] | None = None) -> list[Track]:
        params = {"limit": 100, "additional_types": "track"}
        try:
            items = list(self._paged(f"/playlists/{playlist_id}/items", params))
        except PlaylistUnavailable:
            try:  # legacy endpoint, for accounts not yet migrated
                items = list(self._paged(f"/playlists/{playlist_id}/tracks", params))
            except PlaylistUnavailable as exc:
                raise PlaylistUnavailable(
                    _(
                        "Spotify nie udostępnia tej playlisty (to playlista tworzona przez Spotify). Skopiuj ją "
                        "w aplikacji Spotify do własnej playlisty i przenieś kopię."
                    )
                ) from exc
        out = []
        for i, it in enumerate(items):
            track = self._parse_track(it.get("item") or it.get("track"))
            if track:
                out.append(track)
            if progress and i % 100 == 0:
                progress(i)
        self.last_skipped = len(items) - len(out)
        return out

    def liked_tracks(self, progress: Callable[[int], None] | None = None) -> list[Track]:
        out = []
        seen = 0
        for i, it in enumerate(self._paged("/me/tracks", {"limit": 50})):
            seen += 1
            track = self._parse_track(it.get("track") or it.get("item"))
            if track:
                out.append(track)
            if progress and i % 50 == 0:
                progress(i)
        self.last_skipped = seen - len(out)
        return out  # newest first, like in the Spotify app

    def saved_albums(self) -> list[Album]:
        out = []
        for it in self._paged("/me/albums", {"limit": 50}):
            a = it.get("album") or {}
            if not a.get("id"):
                continue
            out.append(
                Album(
                    spotify_id=a["id"],
                    name=a.get("name", ""),
                    artists=[x.get("name", "") for x in a.get("artists") or []],
                    total_tracks=int(a.get("total_tracks") or 0),
                    year=(a.get("release_date") or "")[:4],
                )
            )
        return out

    def followed_artists(self) -> list[Artist]:
        out = []
        for a in self._paged("/me/following", {"type": "artist", "limit": 50}):
            if a.get("id"):
                out.append(Artist(spotify_id=a["id"], name=a.get("name", "")))
        return out

    @staticmethod
    def dashboard_hint(port: int) -> str:
        return (
            f"Redirect URI do wpisania w Spotify Dashboard: http://127.0.0.1:{port}/callback\n"
            "https://developer.spotify.com/dashboard"
        )


def retry_after_seconds(value: str | None, default: float = 5.0) -> float:
    """Retry-After is normally whole seconds; tolerate fractions, dates and garbage instead of crashing."""
    try:
        return max(0.0, float(value)) if value is not None else default
    except ValueError:
        return default


def quote(s: str) -> str:
    return urllib.parse.quote(s)
