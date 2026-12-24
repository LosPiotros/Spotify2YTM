"""SQLite state: library cache, match cache, what was written to YouTube (resume + dedupe)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .models import Candidate, Playlist, Track

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    spotify_id TEXT PRIMARY KEY, name TEXT, artists TEXT, album TEXT,
    duration_ms INTEGER, isrc TEXT, explicit INTEGER, is_local INTEGER
);
CREATE TABLE IF NOT EXISTS matches (
    spotify_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,            -- auto | manual | review | notfound | rejected
    video_id TEXT, score REAL, candidates TEXT,
    attempts INTEGER DEFAULT 0, updated_at REAL
);
CREATE TABLE IF NOT EXISTS playlists (
    spotify_id TEXT PRIMARY KEY, name TEXT, owner TEXT, total INTEGER,
    snapshot_id TEXT, fetched_snapshot TEXT, yt_playlist_id TEXT, last_sync REAL, last_error TEXT
);
CREATE TABLE IF NOT EXISTS playlist_tracks (
    playlist_id TEXT, position INTEGER, spotify_id TEXT,
    PRIMARY KEY (playlist_id, position)
);
CREATE TABLE IF NOT EXISTS written (
    target TEXT, video_id TEXT, spotify_id TEXT, written_at REAL,
    PRIMARY KEY (target, video_id)
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL, finished REAL, summary TEXT
);
CREATE INDEX IF NOT EXISTS ix_matches_status ON matches(status);
"""

ACCEPTED = ("auto", "manual")
LIKED_TARGET = "__LIKED__"


class DB:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def _x(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, args).fetchall()

    # ---------------------------------------------------------------- tracks
    def upsert_tracks(self, tracks: list[Track]) -> None:
        with self._lock:
            self.conn.executemany(
                "INSERT OR REPLACE INTO tracks VALUES (?,?,?,?,?,?,?,?)",
                [
                    (
                        t.spotify_id,
                        t.name,
                        json.dumps(t.artists, ensure_ascii=False),
                        t.album,
                        t.duration_ms,
                        t.isrc,
                        int(t.explicit),
                        int(t.is_local),
                    )
                    for t in tracks
                ],
            )
            self.conn.commit()

    def track(self, spotify_id: str) -> Track | None:
        r = self._q("SELECT * FROM tracks WHERE spotify_id=?", (spotify_id,))
        return self._row_track(r[0]) if r else None

    @staticmethod
    def _row_track(r: sqlite3.Row) -> Track:
        return Track(
            r["spotify_id"],
            r["name"],
            json.loads(r["artists"] or "[]"),
            r["album"] or "",
            r["duration_ms"] or 0,
            r["isrc"] or "",
            bool(r["explicit"]),
            bool(r["is_local"]),
        )

    # --------------------------------------------------------------- matches
    def get_match(self, spotify_id: str) -> sqlite3.Row | None:
        r = self._q("SELECT * FROM matches WHERE spotify_id=?", (spotify_id,))
        return r[0] if r else None

    def set_match(
        self,
        spotify_id: str,
        status: str,
        video_id: str | None,
        score: float | None,
        candidates: list[Candidate] | None = None,
        bump_attempt: bool = False,
    ) -> None:
        old = self.get_match(spotify_id)
        attempts = (old["attempts"] if old else 0) + (1 if bump_attempt else 0)
        cands = (
            json.dumps([c.to_dict() for c in candidates], ensure_ascii=False)
            if candidates is not None
            else (old["candidates"] if old else "[]")
        )
        self._x(
            "INSERT OR REPLACE INTO matches VALUES (?,?,?,?,?,?,?)",
            (spotify_id, status, video_id, score, cands, attempts, time.time()),
        )

    def matches_with_status(self, statuses: tuple[str, ...]) -> list[sqlite3.Row]:
        marks = ",".join("?" * len(statuses))
        return self._q(f"SELECT * FROM matches WHERE status IN ({marks})", tuple(statuses))  # nosec B608

    def candidates(self, spotify_id: str) -> list[Candidate]:
        m = self.get_match(spotify_id)
        if not m or not m["candidates"]:
            return []
        return [Candidate.from_dict(d) for d in json.loads(m["candidates"])]

    def review_items(self, statuses=("review", "notfound")) -> list[sqlite3.Row]:
        marks = ",".join("?" * len(statuses))
        # only "?" placeholders are interpolated; the values are bound parameters
        sql = (
            "SELECT m.*, t.name, t.artists, t.album, t.duration_ms FROM matches m "
            "JOIN tracks t ON t.spotify_id=m.spotify_id "
            # likely matches ("review") first, best candidates on top; hopeless "notfound" ones last
            f"WHERE m.status IN ({marks}) "  # nosec B608
            "ORDER BY CASE m.status WHEN 'review' THEN 0 ELSE 1 END, m.score DESC, t.artists, t.name"
        )
        return self._q(sql, tuple(statuses))

    def match_stats(self) -> dict[str, int]:
        return {r["status"]: r["n"] for r in self._q("SELECT status, COUNT(*) n FROM matches GROUP BY status")}

    # ------------------------------------------------------------- playlists
    def upsert_playlists(self, pls: list[Playlist]) -> None:
        with self._lock:
            for p in pls:
                self.conn.execute(
                    """INSERT INTO playlists(spotify_id,name,owner,total,snapshot_id) VALUES(?,?,?,?,?)
                    ON CONFLICT(spotify_id) DO UPDATE SET name=excluded.name, owner=excluded.owner,
                    total=excluded.total, snapshot_id=excluded.snapshot_id""",
                    (p.spotify_id, p.name, p.owner, p.total, p.snapshot_id),
                )
            self.conn.commit()

    def playlist_row(self, pid: str) -> sqlite3.Row | None:
        r = self._q("SELECT * FROM playlists WHERE spotify_id=?", (pid,))
        return r[0] if r else None

    def set_playlist_tracks(self, pid: str, tracks: list[Track], snapshot: str) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM playlist_tracks WHERE playlist_id=?", (pid,))
            self.conn.executemany(
                "INSERT INTO playlist_tracks VALUES (?,?,?)", [(pid, i, t.spotify_id) for i, t in enumerate(tracks)]
            )
            self.conn.execute("UPDATE playlists SET fetched_snapshot=? WHERE spotify_id=?", (snapshot, pid))
            self.conn.commit()

    def cached_playlist_tracks(self, pid: str) -> list[Track]:
        rows = self._q(
            """SELECT t.* FROM playlist_tracks p JOIN tracks t ON t.spotify_id=p.spotify_id
                          WHERE p.playlist_id=? ORDER BY p.position""",
            (pid,),
        )
        return [self._row_track(r) for r in rows]

    def set_yt_playlist(self, pid: str, yt_id: str | None) -> None:
        self._x("UPDATE playlists SET yt_playlist_id=? WHERE spotify_id=?", (yt_id, pid))

    def set_playlist_result(self, pid: str, error: str | None) -> None:
        self._x("UPDATE playlists SET last_sync=?, last_error=? WHERE spotify_id=?", (time.time(), error, pid))

    # --------------------------------------------------------------- written
    def mark_written(self, target: str, items: list[tuple[str, str]]) -> None:
        with self._lock:
            self.conn.executemany(
                "INSERT OR REPLACE INTO written VALUES (?,?,?,?)",
                [(target, vid, sid, time.time()) for vid, sid in items],
            )
            self.conn.commit()

    def written_ids(self, target: str) -> set[str]:
        return {r["video_id"] for r in self._q("SELECT video_id FROM written WHERE target=?", (target,))}

    def forget_target(self, target: str) -> None:
        self._x("DELETE FROM written WHERE target=?", (target,))

    # -------------------------------------------------------------------- kv
    def kv_get(self, k: str, default=None):
        r = self._q("SELECT v FROM kv WHERE k=?", (k,))
        return json.loads(r[0]["v"]) if r else default

    def kv_set(self, k: str, v) -> None:
        self._x("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, json.dumps(v, ensure_ascii=False)))

    # ------------------------------------------------------------------ runs
    def add_run(self, started: float, summary: dict) -> None:
        self._x(
            "INSERT INTO runs(started, finished, summary) VALUES (?,?,?)",
            (started, time.time(), json.dumps(summary, ensure_ascii=False)),
        )

    def runs(self, limit: int = 20) -> list[sqlite3.Row]:
        return self._q("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))
