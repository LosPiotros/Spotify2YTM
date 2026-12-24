"""YouTube Music backend based on ytmusicapi (unofficial, uses YOUR logged-in browser session).

Authentication: you paste request headers copied from your own browser (DevTools) while
logged in at music.youtube.com. Nothing is bypassed: the program acts exactly like your
browser session. Headers are encrypted with Windows DPAPI. You can revoke the session at
any time by logging out of YouTube Music in that browser.
"""

from __future__ import annotations

import json
import logging
import time

import requests
from ytmusicapi import YTMusic as _YTMusic
from ytmusicapi import setup
from ytmusicapi.models.content.enums import LikeStatus

from .. import secure_store
from ..matcher import artist_score, norm, ratio
from .base import YouTubeBackend, YouTubeError
from ..i18n import _, tr

log = logging.getLogger(__name__)
SECRET = "ytmusic_browser"
REQUEST_TIMEOUT_S = 30


class _TimeoutSession(requests.Session):
    """ytmusicapi sends requests without a timeout, so one stalled connection could hang a transfer for hours.
    Every request through this session gets a timeout (it then fails and is retried like any network error)."""

    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", REQUEST_TIMEOUT_S)
        return super().request(method, url, **kwargs)


def YTMusic(auth=None) -> _YTMusic:  # noqa: N802 - drop-in for ytmusicapi.YTMusic, always with a timeout
    return _YTMusic(auth=auth, requests_session=_TimeoutSession())


_NOT_DONE = object()


def _retry(fn, *a, tries: int = 4, already_done=None, **kw):
    """Call fn, retrying on errors with backoff.

    For WRITES pass already_done: a function called before each retry that checks on YouTube whether the
    failed attempt actually went through (e.g. a timeout after the server already added the songs). It
    returns the result to use, or _NOT_DONE. Without it a blind retry could add songs twice.
    """
    delay = 2.0
    for i in range(tries):
        if i and already_done is not None:
            try:
                done = already_done()
            except Exception as exc:  # cannot verify -> keep retrying (next check comes before next try)
                log.warning("YTM verify before retry failed: %s", exc)
                done = _NOT_DONE
            if done is not _NOT_DONE:
                log.info("YTM call %s had succeeded despite the error - not repeated", getattr(fn, "__name__", fn))
                return done
        try:
            return fn(*a, **kw)
        except Exception as exc:
            msg = str(exc)
            if "401" in msg or ("403" in msg and "auth" in msg.lower()):
                raise YouTubeError(_("Sesja YouTube Music wygasła. Połącz YouTube ponownie.")) from exc
            if i == tries - 1:
                raise YouTubeError(f"YouTube Music: {exc}") from exc
            log.warning("YTM call %s failed (%s), retry in %.0fs", getattr(fn, "__name__", fn), exc, delay)
            time.sleep(delay)
            delay *= 2


class YTMusicBackend(YouTubeBackend):
    name = "ytmusic"
    supports_albums = True
    supports_artists = True

    def __init__(self):
        self.yt: YTMusic | None = None
        auth = secure_store.load_secret(SECRET)
        if auth:
            try:
                self.yt = YTMusic(auth=auth)
            except Exception as exc:
                log.error("Stored YTM auth invalid: %s", exc)

    @property
    def connected(self) -> bool:
        return self.yt is not None

    def connect_with_headers(self, headers_raw: str) -> str:
        headers_raw = headers_raw.strip()
        if not headers_raw:
            raise YouTubeError(_("Wklej nagłówki żądania (Request Headers)."))
        try:
            auth = json.loads(setup(filepath=None, headers_raw=headers_raw))
        except Exception as exc:
            raise YouTubeError(
                tr(
                    "Nieprawidłowe nagłówki ({msg}). Skopiuj nagłówki żądania POST „browse” "
                    "z music.youtube.com, będąc zalogowanym.",
                    msg=exc,
                )
            ) from exc
        yt = YTMusic(auth=auth)
        try:
            yt.get_library_playlists(limit=1)
        except Exception as exc:
            raise YouTubeError(tr("Logowanie nieudane, nagłówki nie działają: {msg}", msg=exc)) from exc
        secure_store.save_secret(SECRET, auth)
        self.yt = yt
        return self.account_label()

    def connect_from_firefox(self) -> str:
        """One click: reuse the YouTube session of Firefox (or LibreWolf/Waterfox/Zen/Floorp)."""
        from .browser_session import find_firefox_sessions, headers_from_cookies

        sessions = find_firefox_sessions()
        if not sessions:
            raise YouTubeError(
                _(
                    "Nie znalazłem zalogowanego YouTube w Firefoksie. Otwórz music.youtube.com "
                    "w Firefoksie, zaloguj się i spróbuj ponownie."
                )
            )
        last_exc: Exception | None = None
        for s in sessions:
            auth = headers_from_cookies(s.cookies)
            try:
                yt = YTMusic(auth=auth)
                yt.get_library_playlists(limit=1)
            except Exception as exc:
                last_exc = exc
                continue
            secure_store.save_secret(SECRET, auth)
            self.yt = yt
            return f"{self.account_label()} ({s.browser})"
        raise YouTubeError(
            tr(
                "Sesja z Firefoksa nie działa ({msg}). Odśwież music.youtube.com w Firefoksie "
                "i spróbuj ponownie albo użyj metody ręcznej.",
                msg=last_exc,
            )
        )

    def _y(self) -> YTMusic:
        if not self.yt:
            raise YouTubeError(_("Najpierw połącz YouTube Music."))
        return self.yt

    def account_label(self) -> str:
        try:
            info = self._y().get_account_info()
            return info.get("accountName") or "YouTube Music"
        except Exception:
            return "YouTube Music"

    def disconnect(self) -> None:
        secure_store.delete_secret(SECRET)
        self.yt = None

    # ------------------------------------------------------------- playlists
    def list_playlists(self) -> list[dict]:
        res = _retry(self._y().get_library_playlists, limit=None)
        out = []
        for p in res or []:
            pid = p.get("playlistId")
            if pid and pid not in ("LM", "SE"):
                out.append({"id": pid, "title": p.get("title", ""), "count": p.get("count")})
        return out

    def create_playlist(self, title: str, description: str, privacy: str) -> str:
        title = title[:150]
        before = {p["id"] for p in self.list_playlists()}

        def created_meanwhile():
            new = [
                p["id"]
                for p in self.list_playlists()
                if p["id"] not in before and p["title"].strip().lower() == title.strip().lower()
            ]
            return new[0] if new else _NOT_DONE

        res = _retry(
            self._y().create_playlist, title, description[:4900], privacy_status=privacy, already_done=created_meanwhile
        )
        if not isinstance(res, str):
            raise YouTubeError(f"Nie udało się utworzyć playlisty: {res}")
        return res

    def playlist_items(self, playlist_id: str) -> list[dict]:
        pl = _retry(self._y().get_playlist, playlist_id, limit=None) or {}
        return [
            {"video_id": t["videoId"], "item_id": t.get("setVideoId")}
            for t in (pl.get("tracks") or [])
            if t.get("videoId")
        ]

    def add_to_playlist(self, playlist_id: str, video_ids: list[str]) -> None:
        if not video_ids:
            return

        def added_meanwhile():
            # YouTube appends at the end: if the tail is exactly this batch, the failed call went through
            tail = [i["video_id"] for i in self.playlist_items(playlist_id)][-len(video_ids) :]
            return {"status": "STATUS_SUCCEEDED"} if tail == list(video_ids) else _NOT_DONE

        res = _retry(
            self._y().add_playlist_items, playlist_id, video_ids, duplicates=True, already_done=added_meanwhile
        )
        if not (isinstance(res, dict) and "SUCCEEDED" in str(res.get("status", ""))):
            # fall back to one-by-one so one bad video doesn't block the batch
            if len(video_ids) > 1:
                for v in video_ids:
                    self.add_to_playlist(playlist_id, [v])
                return
            raise YouTubeError(f"Nie dodano {video_ids[0]}: {str(res)[:200]}")

    def move_item(self, playlist_id: str, item: dict, new_index: int, current: list[dict]) -> None:
        # ytmusicapi moves item BEFORE the given successor
        successor = current[new_index] if new_index < len(current) else None
        if not item.get("item_id") or not successor or not successor.get("item_id"):
            return
        _retry(self._y().edit_playlist, playlist_id, moveItem=(item["item_id"], successor["item_id"]))

    # ----------------------------------------------------------------- likes
    def liked_video_ids(self) -> set[str]:
        res = _retry(self._y().get_liked_songs, limit=100000) or {}
        return {t["videoId"] for t in (res.get("tracks") or []) if t.get("videoId")}

    def like(self, video_id: str) -> None:
        _retry(self._y().rate_song, video_id, LikeStatus.LIKE)

    # ------------------------------------------------------- albums / artists
    def save_album(self, title: str, artists: list[str], searcher, year: str = "") -> str | None:
        q = f"{artists[0] if artists else ''} {title}".strip()
        results = _retry(searcher.search, q, filter="albums", limit=10) or []
        best, best_s = None, 0.0
        for r in results:
            s = 0.6 * ratio(norm(title), norm(r.get("title", ""))) + 0.4 * artist_score(
                artists, [a.get("name", "") for a in r.get("artists") or []], ""
            )
            if year and str(r.get("year") or "") == year:
                s += 0.05
            if s > best_s:
                best, best_s = r, s
        if not best or best_s < 0.8:
            return None
        album = _retry(self._y().get_album, best["browseId"]) or {}
        pid = album.get("audioPlaylistId")
        if not pid:
            return None
        _retry(self._y().rate_playlist, pid, LikeStatus.LIKE)
        return f"{best.get('title')} ({best_s:.2f})"

    def follow_artist(self, name: str, searcher) -> str | None:
        results = _retry(searcher.search, name, filter="artists", limit=5) or []
        for r in results:
            if r.get("browseId") and ratio(norm(name), norm(r.get("artist", ""))) >= 0.9:
                _retry(self._y().subscribe_artists, [r["browseId"]])
                return r.get("artist")
        return None
