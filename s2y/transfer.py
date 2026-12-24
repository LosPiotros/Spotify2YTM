"""Transfer engine: Spotify -> match -> YouTube, resumable and pausable.

Phases per target:
  1. fetch   - read tracks from Spotify (cached by playlist snapshot_id)
  2. match   - each unique track is matched once and cached in SQLite
  3. write   - create/reuse the YT playlist, add only missing videos (in Spotify order),
               then repair order if items were added later (e.g. after manual review)
Everything that was written is recorded, so a crash/stop/quota stop resumes cleanly.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections import Counter
from typing import Callable

from .config import Settings
from .db import ACCEPTED, DB, LIKED_TARGET
from .matcher import MATCHER_VERSION, Matcher
from .models import Track
from .spotify_client import PlaylistUnavailable, SpotifyClient, SpotifyError
from .youtube import QuotaExceeded, YouTubeBackend, YouTubeError
from .i18n import _, songs, tr

log = logging.getLogger(__name__)
ALBUMS_TARGET = "__ALBUMS__"
ARTISTS_TARGET = "__ARTISTS__"


class Stopped(Exception):
    pass


_searcher = None
_searcher_lock = threading.Lock()


def public_searcher():
    """Unauthenticated YouTube Music client used only for searching (no account, no quota)."""
    global _searcher
    with _searcher_lock:
        if _searcher is None:
            from .youtube.ytm_backend import YTMusic  # with a request timeout

            _searcher = YTMusic()
        return _searcher


def in_order(items: list[str], wanted: list[str]) -> bool:
    """True if the first occurrences of the wanted songs in items follow the wanted (Spotify) order."""
    want = list(dict.fromkeys(wanted))
    keep = set(want)
    return [v for v in dict.fromkeys(items) if v in keep] == want


class TransferEngine:
    def __init__(
        self,
        settings: Settings,
        db: DB,
        spotify: SpotifyClient,
        backend: YouTubeBackend | None,
        emit: Callable[[dict], None] | None = None,
    ):
        self.s = settings
        self.db = db
        self.sp = spotify
        self.yt = backend
        self._emit = emit or (lambda e: None)
        self._run_flag = threading.Event()
        self._run_flag.set()
        self._stop = False
        self.stats: Counter = Counter()
        self.matcher = Matcher(
            public_searcher(),
            settings.auto_accept_score,
            settings.review_score,
            settings.search_retries,
            settings.request_delay_s,
        )

    # ----------------------------------------------------------- control
    def pause(self):
        self._run_flag.clear()
        self.emit("state", state="paused")

    def resume(self):
        self._run_flag.set()
        self.emit("state", state="running")

    def stop(self):
        self._stop = True
        self._run_flag.set()

    @property
    def paused(self) -> bool:
        return not self._run_flag.is_set()

    def checkpoint(self):
        if self._stop:
            raise Stopped()
        while not self._run_flag.wait(0.3):
            if self._stop:
                raise Stopped()
        if self._stop:
            raise Stopped()

    def emit(self, type_: str, **kw):
        kw["type"] = type_
        try:
            self._emit(kw)
        except Exception:  # GUI gone - keep working
            pass

    def log(self, msg: str, level: str = "info"):
        getattr(log, "warning" if level == "warn" else level, log.info)(msg)
        self.emit("log", msg=msg, level=level)

    def bump(self, key: str, n: int = 1):
        self.stats[key] += n
        self.emit("stats", stats=dict(self.stats))

    # ----------------------------------------------------------- fetch
    def load_playlist(self, pid: str) -> list[Track]:
        row = self.db.playlist_row(pid)
        if row and row["snapshot_id"] and row["fetched_snapshot"] == row["snapshot_id"]:
            cached = self.db.cached_playlist_tracks(pid)
            if cached or (row["total"] == 0):
                return cached
        tracks = self.sp.playlist_tracks(pid)
        self._report_skipped()
        self.db.upsert_tracks(tracks)
        self.db.set_playlist_tracks(pid, tracks, row["snapshot_id"] if row else "")
        return tracks

    def load_liked(self) -> list[Track]:
        self.emit("progress", phase=_("Pobieram polubione utwory ze Spotify…"), current=0, total=0)
        tracks = self.sp.liked_tracks(
            progress=lambda i: self.emit(
                "progress", phase=tr("Pobieram polubione utwory ze Spotify… {n}", n=i), current=0, total=0
            )
        )
        self._report_skipped()
        self.db.upsert_tracks(tracks)
        self.db.kv_set("liked_ids", [t.spotify_id for t in tracks])
        return tracks

    def _report_skipped(self) -> None:
        n = getattr(self.sp, "last_skipped", 0)
        if n:
            self.log(tr("Pominięto {n} pozycji, których już nie ma w Spotify (usunięte utwory lub podcasty).", n=n))

    # ----------------------------------------------------------- match
    def rescore_if_matcher_changed(self) -> None:
        """After a matcher update, re-score cached automatic decisions so a match that the new rules
        reject is not transferred. Manual approvals/rejections (the user's own choices) stay untouched."""
        if self.db.kv_get("matcher_version") == MATCHER_VERSION:
            return
        changed = 0
        for m in self.db.matches_with_status(("auto", "review", "notfound")):
            track = self.db.track(m["spotify_id"])
            cands = self.db.candidates(m["spotify_id"])
            if track is None or not cands:
                continue
            status, ranked = self.matcher.rescore(track, cands)
            vid = ranked[0].video_id if status == "auto" else None
            if status != m["status"] or vid != m["video_id"]:
                changed += 1
            self.db.set_match(m["spotify_id"], status, vid, ranked[0].score, ranked)
        self.db.kv_set("matcher_version", MATCHER_VERSION)
        if changed:
            self.log(tr("Ulepszone dopasowywanie – ponownie ocenione: {n}.", n=songs(changed)))

    def match_tracks(self, tracks: list[Track], label: str, rematch: bool = False) -> None:
        unique = list({t.spotify_id: t for t in tracks}.values())
        todo = []
        for t in unique:
            m = self.db.get_match(t.spotify_id)
            if m is None:
                todo.append(t)
            elif rematch and m["status"] in ("review", "notfound"):
                todo.append(t)
            elif m["status"] == "notfound" and m["attempts"] < self.s.search_retries:
                todo.append(t)  # automatic retry of earlier failures
        cached = len(unique) - len(todo)
        if cached:
            self.log(tr("{label}: dopasowane wcześniej: {n}", label=label, n=cached))
        for i, t in enumerate(todo, 1):
            self.checkpoint()
            self.emit("progress", phase=tr("Dopasowuję: {name}", name=label), current=i, total=len(todo), label=t.label)
            try:
                status, cands = self.matcher.match(t)
            except Exception as exc:
                self.log(tr("Błąd wyszukiwania {track}: {msg}", track=t.label, msg=exc), "warn")
                self.db.set_match(t.spotify_id, "notfound", None, 0, [], bump_attempt=True)
                self.bump("errors")
                continue
            best = cands[0] if cands else None
            vid = best.video_id if (best and status == "auto") else None
            self.db.set_match(t.spotify_id, status, vid, best.score if best else 0, cands, bump_attempt=True)
            self.bump({"auto": "matched", "review": "review", "notfound": "notfound"}[status])
            self.emit(
                "match",
                track=t.label,
                status=status,
                best=f"{best.title} [{best.kind}] {best.score:.0f}" if best else "",
            )

    def resolved(self, tracks: list[Track], dedupe: bool) -> list[tuple[str, str]]:
        """[(video_id, spotify_id)] in Spotify order, only accepted matches."""
        out, seen = [], set()
        for t in tracks:
            m = self.db.get_match(t.spotify_id)
            if not m or m["status"] not in ACCEPTED or not m["video_id"]:
                continue
            if dedupe and m["video_id"] in seen:
                self.bump("duplicates")
                continue
            seen.add(m["video_id"])
            out.append((m["video_id"], t.spotify_id))
        return out

    # ----------------------------------------------------------- write
    def _yt_playlist_lookup(self) -> dict[str, str]:
        if not hasattr(self, "_yt_titles"):
            assert self.yt
            self._yt_titles = {p["title"].strip().lower(): p["id"] for p in self.yt.list_playlists()}
        return self._yt_titles

    def ensure_playlist(self, yt_id: str | None, title: str, description: str) -> tuple[str, list[dict]]:
        assert self.yt
        if yt_id:
            try:
                return yt_id, self.yt.playlist_items(yt_id)
            except YouTubeError as exc:
                self.log(tr("Playlista na YouTube jest niedostępna ({msg}), tworzę nową", msg=exc), "warn")
        existing = self._yt_playlist_lookup().get(title.strip().lower())
        if existing:
            self.log(tr("Używam istniejącej playlisty „{name}”", name=title))
            return existing, self.yt.playlist_items(existing)
        new_id = self.yt.create_playlist(title, description, self.s.playlist_privacy)
        self._yt_playlist_lookup()[title.strip().lower()] = new_id
        self.log(tr("Utworzono playlistę „{name}”", name=title))
        self.bump("playlists_created")
        time.sleep(1.0)
        return new_id, []

    def write_playlist(
        self,
        target_key: str,
        yt_id: str | None,
        title: str,
        tracks: list[Track],
        description: str,
        remember: Callable[[str], None] | None = None,
    ) -> str:
        """remember(yt_id) is called as soon as the YouTube playlist exists, before anything is added: if the
        app is closed or crashes mid-way, the next run continues in the same playlist instead of creating
        a second one (YouTube's library list can lag behind a freshly created playlist)."""
        assert self.yt
        desired = self.resolved(tracks, self.s.skip_duplicates_in_playlist)
        yt_id, current = self.ensure_playlist(yt_id, title, description)
        if remember:
            remember(yt_id)
        have = Counter(it["video_id"] for it in current)
        need = Counter()
        to_add: list[tuple[str, str]] = []
        for vid, sid in desired:
            need[vid] += 1
            if need[vid] > have[vid]:
                to_add.append((vid, sid))
        skipped = len(desired) - len(to_add)
        if skipped:
            self.bump("already_present", skipped)
        bs = max(1, self.s.write_batch_size)
        for i in range(0, len(to_add), bs):
            self.checkpoint()
            batch = to_add[i : i + bs]
            self.emit("progress", phase=tr("Dodaję do „{name}”", name=title), current=i + len(batch), total=len(to_add))
            self.yt.add_to_playlist(yt_id, [v for v, _ in batch])
            self.db.mark_written(target_key, batch)
            self.bump("added", len(batch))
            time.sleep(self.s.request_delay_s)
        # Fix the order whenever the Spotify songs are not in Spotify order on YouTube: after adding to an
        # existing playlist, after Spotify's order changed, or after a crash between adding and reordering.
        wanted = [v for v, _ in desired]
        after = [it["video_id"] for it in current] + [v for v, _ in to_add]
        if current and self.yt.supports_reorder and not in_order(after, wanted):
            self.fix_order(yt_id, wanted)
        return yt_id

    def fix_order(self, yt_id: str, desired: list[str]) -> None:
        """Make the playlist follow Spotify order (items unknown to Spotify drift to the end)."""
        assert self.yt
        cur = self.yt.playlist_items(yt_id)
        want = list(dict.fromkeys(desired))
        moves = 0
        for i, vid in enumerate(want):
            self.checkpoint()
            if i < len(cur) and cur[i]["video_id"] == vid:
                continue
            j = next((k for k in range(i + 1, len(cur)) if cur[k]["video_id"] == vid), None)
            if j is None:
                continue
            self.yt.move_item(yt_id, cur[j], i, cur)
            cur.insert(i, cur.pop(j))
            moves += 1
            time.sleep(self.s.request_delay_s)
        if moves:
            self.log(tr("Przywrócono kolejność utworów (przesunięcia: {n})", n=moves))

    def write_liked(self, tracks: list[Track]) -> None:
        assert self.yt
        if self.s.liked_songs_mode == "playlist":
            self.write_playlist(
                LIKED_TARGET,
                self.db.kv_get("liked_yt_playlist"),
                self.s.liked_songs_playlist_name,
                tracks,
                _("Polubione utwory przeniesione ze Spotify"),
                remember=lambda yt_id: self.db.kv_set("liked_yt_playlist", yt_id),
            )
            return
        desired = self.resolved(tracks, dedupe=True)
        done = self.db.written_ids(LIKED_TARGET)
        self.emit("progress", phase=_("Sprawdzam polubione na YouTube Music…"), current=0, total=0)
        already = self.yt.liked_video_ids()
        # Spotify returns newest first; like the oldest first so YTM's "recently liked" order matches
        todo = [(v, s) for v, s in reversed(desired) if v not in already and v not in done]
        self.bump("already_present", len(desired) - len(todo))
        for i, (vid, sid) in enumerate(todo, 1):
            self.checkpoint()
            self.emit("progress", phase=_("Dodaję polubione utwory"), current=i, total=len(todo))
            self.yt.like(vid)
            self.db.mark_written(LIKED_TARGET, [(vid, sid)])
            self.bump("added")
            time.sleep(self.s.request_delay_s)

    def write_albums(self) -> None:
        assert self.yt
        if not self.yt.supports_albums:
            self.log(_("Oficjalne API YouTube nie pozwala zapisywać albumów. Pomijam albumy."), "warn")
            return
        albums = self.sp.saved_albums()
        done = self.db.written_ids(ALBUMS_TARGET)
        for i, a in enumerate(albums, 1):
            self.checkpoint()
            if a.spotify_id in done:
                continue
            self.emit("progress", phase=_("Zapisuję albumy"), current=i, total=len(albums), label=a.name)
            try:
                res = self.yt.save_album(a.name, a.artists, public_searcher(), a.year)
            except YouTubeError as exc:
                self.log(tr("Album {name}: {msg}", name=a.name, msg=exc), "warn")
                self.bump("errors")
                continue
            if res:
                self.db.mark_written(ALBUMS_TARGET, [(a.spotify_id, a.spotify_id)])
                self.bump("albums_saved")
            else:
                self.log(tr("Nie znaleziono albumu: {name}", name=f"{', '.join(a.artists)} – {a.name}"), "warn")
                self.bump("albums_notfound")
            time.sleep(self.s.request_delay_s)

    def write_artists(self) -> None:
        assert self.yt
        artists = self.sp.followed_artists()
        done = self.db.written_ids(ARTISTS_TARGET)
        for i, a in enumerate(artists, 1):
            self.checkpoint()
            if a.spotify_id in done:
                continue
            self.emit("progress", phase=_("Obserwuję wykonawców"), current=i, total=len(artists), label=a.name)
            try:
                res = self.yt.follow_artist(a.name, public_searcher())
            except YouTubeError as exc:
                if isinstance(exc, QuotaExceeded):
                    raise
                self.log(tr("Wykonawca {name}: {msg}", name=a.name, msg=exc), "warn")
                continue
            if res:
                self.db.mark_written(ARTISTS_TARGET, [(a.spotify_id, a.spotify_id)])
                self.bump("artists_followed")
            else:
                self.log(tr("Nie znaleziono wykonawcy: {name}", name=a.name), "warn")
            time.sleep(self.s.request_delay_s)

    # ----------------------------------------------------------- main
    def run(self, targets: list[dict], mode: str = "transfer", rematch: bool = False) -> dict:
        """mode: 'fetch' (backup only), 'match' (no writes), 'transfer' (match + write)."""
        started = time.time()
        self.stats.clear()
        self._stop = False
        self.emit("state", state="running")
        result = "ok"
        try:
            if mode == "transfer" and not (self.yt and self.yt.connected):
                raise YouTubeError(_("Najpierw połącz YouTube Music."))
            if mode != "fetch":
                self.rescore_if_matcher_changed()
            for n, tgt in enumerate(targets, 1):
                self.checkpoint()
                kind = tgt["kind"]
                try:
                    if kind == "playlist":
                        self._run_playlist(tgt["id"], mode, rematch, n, len(targets))
                    elif kind == "liked":
                        tracks = self.load_liked()
                        self.log(tr("Polubione utwory: {n}", n=len(tracks)))
                        self.bump("tracks", len(tracks))
                        if mode != "fetch":
                            self.match_tracks(tracks, _("Polubione utwory"), rematch)
                        if mode == "transfer":
                            self.write_liked(tracks)
                    elif kind == "albums" and mode == "transfer":
                        self.write_albums()
                    elif kind == "artists" and mode == "transfer":
                        self.write_artists()
                except (PlaylistUnavailable, YouTubeError, SpotifyError) as exc:
                    if isinstance(exc, QuotaExceeded):
                        raise
                    self.log(f"✗ {tgt.get('name', kind)}: {exc}", "error")
                    self.bump("errors")
                    if kind == "playlist":
                        self.db.set_playlist_result(tgt["id"], str(exc))
        except Stopped:
            result = "stopped"
            self.log(_("Zatrzymano. Postęp jest zapisany, możesz dokończyć później."), "warn")
        except QuotaExceeded as exc:
            result = "quota"
            self.log(str(exc), "error")
        except Exception as exc:
            result = "error"
            log.exception("Transfer failed")
            self.log(tr("Błąd: {msg}", msg=exc), "error")
        summary = dict(self.stats, result=result, mode=mode, seconds=int(time.time() - started))
        try:
            self.db.add_run(started, summary)
        except sqlite3.Error:  # e.g. disk full: the GUI must still get "done", the run history is optional
            log.exception("Could not save the run summary")
        self.emit("done", summary=summary)
        return summary

    def _run_playlist(self, pid: str, mode: str, rematch: bool, n: int, total: int) -> None:
        row = self.db.playlist_row(pid)
        name = row["name"] if row else pid
        self.emit(
            "progress",
            phase=tr("[{n}/{total}] Pobieram „{name}” ze Spotify", n=n, total=total, name=name),
            current=0,
            total=0,
        )
        tracks = self.load_playlist(pid)
        self.log(tr("[{n}/{total}] „{name}”: {count}", n=n, total=total, name=name, count=len(tracks)))
        self.bump("tracks", len(tracks))
        if mode == "fetch":
            return
        self.match_tracks(tracks, name, rematch)
        if mode != "transfer":
            return
        title = f"{self.s.playlist_prefix}{name}"
        self.write_playlist(
            pid,
            row["yt_playlist_id"] if row else None,
            title,
            tracks,
            _("Przeniesione ze Spotify"),
            remember=lambda yt_id: self.db.set_yt_playlist(pid, yt_id),
        )
        self.db.set_playlist_result(pid, None)
