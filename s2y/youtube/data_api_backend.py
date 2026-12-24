"""Official YouTube Data API v3 backend (Google OAuth, fully within Google's terms).

Playlists created here appear in YouTube Music too. Limits: default quota is
10 000 units/day per Google Cloud project; adding one video costs 50 units
(~195 tracks/day). The transfer pauses automatically when the quota is used up
and continues where it stopped on the next run (quota resets at midnight Pacific time).

Searching is NOT done through this API (search.list costs 100 units) - matching uses
the public YouTube Music search instead, so the quota goes only to writes.
"""

from __future__ import annotations

import datetime as dt
import logging
import time

import requests

from .. import secure_store
from ..matcher import norm, ratio
from ..oauth import OAuthError, make_pkce, run_loopback_flow, token_request
from .base import QuotaExceeded, YouTubeBackend, YouTubeError
from ..i18n import _

log = logging.getLogger(__name__)
API = "https://www.googleapis.com/youtube/v3"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/youtube"
CLIENT_SECRET = "google_client"
TOKEN_SECRET = "google_token"
DAILY_QUOTA = 10_000
COST = {"list": 1, "insert": 50, "update": 50, "rate": 50, "subscribe": 50}


class DataApiBackend(YouTubeBackend):
    name = "dataapi"
    supports_albums = False
    supports_artists = True

    def __init__(self, db, port: int = 8889):
        self.db = db
        self.port = port
        self.client = secure_store.load_secret(CLIENT_SECRET) or {}
        self.token = secure_store.load_secret(TOKEN_SECRET)
        self.s = requests.Session()

    # ------------------------------------------------------------------ auth
    @property
    def connected(self) -> bool:
        return bool(self.token and self.token.get("refresh_token") and self.client.get("client_id"))

    def set_client(self, client_id: str, client_secret: str) -> None:
        self.client = {"client_id": client_id.strip(), "client_secret": client_secret.strip()}
        secure_store.save_secret(CLIENT_SECRET, self.client)

    def authorize(self) -> str:
        if not self.client.get("client_id"):
            raise YouTubeError(_("Wpisz Google Client ID i Secret w Ustawieniach."))
        verifier, challenge = make_pkce()
        redirect = f"http://127.0.0.1:{self.port}/callback"
        code = run_loopback_flow(
            AUTH_URL,
            {
                "client_id": self.client["client_id"],
                "redirect_uri": redirect,
                "response_type": "code",
                "scope": SCOPE,
                "access_type": "offline",
                "prompt": "consent",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            port=self.port,
        )
        self.token = token_request(
            TOKEN_URL,
            {
                "client_id": self.client["client_id"],
                "client_secret": self.client.get("client_secret", ""),
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect,
                "code_verifier": verifier,
            },
        )
        secure_store.save_secret(TOKEN_SECRET, self.token)
        return self.account_label()

    def _refresh(self) -> None:
        if not self.token:
            raise YouTubeError("Nie połączono z YouTube (Data API)")
        try:
            new = token_request(
                TOKEN_URL,
                {
                    "client_id": self.client["client_id"],
                    "client_secret": self.client.get("client_secret", ""),
                    "refresh_token": self.token["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
        except OAuthError as exc:
            raise YouTubeError(f"Token Google wygasł – połącz ponownie ({exc})") from exc
        new.setdefault("refresh_token", self.token["refresh_token"])
        self.token = new
        secure_store.save_secret(TOKEN_SECRET, new)

    def disconnect(self) -> None:
        secure_store.delete_secret(TOKEN_SECRET)
        self.token = None

    # ----------------------------------------------------------------- quota
    @staticmethod
    def _quota_day() -> str:
        # quota resets at midnight Pacific; UTC-8 is close enough (1h off during DST)
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=8)).strftime("%Y-%m-%d")

    def _used(self) -> int:
        q = self.db.kv_get("yt_quota", {})
        return q.get("used", 0) if q.get("day") == self._quota_day() else 0

    def _spend(self, units: int) -> None:
        self.db.kv_set("yt_quota", {"day": self._quota_day(), "used": self._used() + units})

    def quota_info(self) -> str:
        used = self._used()
        return f"Quota dziś: {used}/{DAILY_QUOTA} (≈{max(0, DAILY_QUOTA - used) // 50} dodań)"

    # --------------------------------------------------------------- request
    def _call(self, method: str, path: str, cost: int, params: dict | None = None, body: dict | None = None):
        if self._used() + cost > DAILY_QUOTA:
            raise QuotaExceeded(_("Dzienny limit oficjalnego API YouTube się skończył. Wznów jutro."))
        backoff = 2.0
        for _attempt in range(6):
            if not self.token:
                raise YouTubeError("Nie połączono z YouTube (Data API)")
            if time.time() >= self.token.get("expires_at", 0):
                self._refresh()
            r = self.s.request(
                method,
                API + path,
                params=params,
                json=body,
                timeout=30,
                headers={"Authorization": f"Bearer {self.token['access_token']}"},
            )
            if r.status_code in (200, 204):
                self._spend(cost)
                return r.json() if r.content else {}
            if r.status_code == 401:
                self._refresh()
                continue
            text = r.text
            if r.status_code == 403 and ("quotaExceeded" in text or "dailyLimitExceeded" in text):
                self.db.kv_set("yt_quota", {"day": self._quota_day(), "used": DAILY_QUOTA})
                raise QuotaExceeded(_("Dzienny limit oficjalnego API YouTube się skończył. Wznów jutro."))
            if r.status_code in (409, 429, 500, 503) or "rateLimitExceeded" in text:
                time.sleep(backoff)
                backoff *= 2
                continue
            self._spend(cost)
            raise YouTubeError(f"YouTube API {r.status_code}: {text[:300]}")
        raise YouTubeError("YouTube API: zbyt wiele prób")

    def _pages(self, path: str, params: dict):
        token = None
        while True:
            p = dict(params, maxResults=50)
            if token:
                p["pageToken"] = token
            data = self._call("GET", path, COST["list"], params=p)
            yield from data.get("items", [])
            token = data.get("nextPageToken")
            if not token:
                break

    def account_label(self) -> str:
        try:
            data = self._call("GET", "/channels", 1, params={"part": "snippet", "mine": "true"})
            items = data.get("items") or []
            return items[0]["snippet"]["title"] if items else "YouTube (Data API)"
        except Exception:
            return "YouTube (Data API)"

    # ------------------------------------------------------------- playlists
    def list_playlists(self) -> list[dict]:
        return [
            {"id": p["id"], "title": p["snippet"]["title"], "count": p["contentDetails"]["itemCount"]}
            for p in self._pages("/playlists", {"part": "snippet,contentDetails", "mine": "true"})
        ]

    def create_playlist(self, title: str, description: str, privacy: str) -> str:
        data = self._call(
            "POST",
            "/playlists",
            COST["insert"],
            params={"part": "snippet,status"},
            body={
                "snippet": {"title": title[:150], "description": description[:4900]},
                "status": {"privacyStatus": privacy.lower()},
            },
        )
        return data["id"]

    def playlist_items(self, playlist_id: str) -> list[dict]:
        return [
            {"video_id": it["contentDetails"]["videoId"], "item_id": it["id"]}
            for it in self._pages("/playlistItems", {"part": "contentDetails", "playlistId": playlist_id})
        ]

    def add_to_playlist(self, playlist_id: str, video_ids: list[str]) -> None:
        for vid in video_ids:
            try:
                self._call(
                    "POST",
                    "/playlistItems",
                    COST["insert"],
                    params={"part": "snippet"},
                    body={
                        "snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": vid}}
                    },
                )
            except YouTubeError as exc:
                if isinstance(exc, QuotaExceeded):
                    raise
                log.warning("Skip %s: %s", vid, exc)

    def move_item(self, playlist_id: str, item: dict, new_index: int, current: list[dict]) -> None:
        self._call(
            "PUT",
            "/playlistItems",
            COST["update"],
            params={"part": "snippet"},
            body={
                "id": item["item_id"],
                "snippet": {
                    "playlistId": playlist_id,
                    "position": new_index,
                    "resourceId": {"kind": "youtube#video", "videoId": item["video_id"]},
                },
            },
        )

    # ----------------------------------------------------------------- likes
    def liked_video_ids(self) -> set[str]:
        return {v["id"] for v in self._pages("/videos", {"part": "id", "myRating": "like"})}

    def like(self, video_id: str) -> None:
        self._call("POST", "/videos/rate", COST["rate"], params={"id": video_id, "rating": "like"})

    # --------------------------------------------------------------- artists
    def follow_artist(self, name: str, searcher) -> str | None:
        for r in searcher.search(name, filter="artists", limit=5) or []:
            cid = r.get("browseId") or ""
            if cid.startswith("UC") and ratio(norm(name), norm(r.get("artist", ""))) >= 0.9:
                try:
                    self._call(
                        "POST",
                        "/subscriptions",
                        COST["subscribe"],
                        params={"part": "snippet"},
                        body={"snippet": {"resourceId": {"kind": "youtube#channel", "channelId": cid}}},
                    )
                except YouTubeError as exc:
                    if "subscriptionDuplicate" in str(exc):
                        return r.get("artist")
                    raise
                return r.get("artist")
        return None
