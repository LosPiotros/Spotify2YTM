"""Backup export (JSON/CSV), library comparison and statistics."""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path

from .config import EXPORT_DIR
from .db import ACCEPTED, DB, LIKED_TARGET


def _rows(db: DB):
    """Yield (collection, position, track, match_row) for every cached playlist + liked songs."""
    for p in db._q("SELECT * FROM playlists ORDER BY name"):
        for i, t in enumerate(db.cached_playlist_tracks(p["spotify_id"])):
            yield p["name"], i, t, db.get_match(t.spotify_id)
    for i, sid in enumerate(db.kv_get("liked_ids", [])):
        t = db.track(sid)
        if t:
            yield "❤ Liked Songs", i, t, db.get_match(sid)


def export(db: DB, fmt: str = "both") -> list[Path]:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out: list[Path] = []
    rows = list(_rows(db))
    if fmt in ("json", "both"):
        data: dict = {}
        for coll, pos, t, m in rows:
            data.setdefault(coll, []).append(
                {
                    "position": pos,
                    "title": t.name,
                    "artists": t.artists,
                    "album": t.album,
                    "duration_ms": t.duration_ms,
                    "isrc": t.isrc,
                    "spotify_id": t.spotify_id,
                    "spotify_url": None if t.is_local else f"https://open.spotify.com/track/{t.spotify_id}",
                    "youtube_video_id": m["video_id"] if m else None,
                    "match_status": m["status"] if m else None,
                    "match_score": m["score"] if m else None,
                }
            )
        p = EXPORT_DIR / f"spotify-backup-{stamp}.json"
        p.write_text(
            json.dumps({"exported_at": stamp, "collections": data}, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        out.append(p)
    if fmt in ("csv", "both"):
        p = EXPORT_DIR / f"spotify-backup-{stamp}.csv"
        with p.open("w", newline="", encoding="utf-8-sig") as f:  # BOM -> Excel opens UTF-8 properly
            w = csv.writer(f, delimiter=";")
            w.writerow(
                [
                    "playlist",
                    "pozycja",
                    "wykonawcy",
                    "tytuł",
                    "album",
                    "czas_s",
                    "isrc",
                    "spotify_id",
                    "youtube_url",
                    "status",
                    "score",
                ]
            )
            for coll, pos, t, m in rows:
                vid = m["video_id"] if m else None
                w.writerow(
                    [
                        coll,
                        pos + 1,
                        ", ".join(t.artists),
                        t.name,
                        t.album,
                        round(t.duration_ms / 1000),
                        t.isrc,
                        t.spotify_id,
                        f"https://music.youtube.com/watch?v={vid}" if vid else "",
                        m["status"] if m else "",
                        round(m["score"] or 0) if m else "",
                    ]
                )
        out.append(p)
    return out


def compare(db: DB, backend) -> str:
    """Compare Spotify (cached) with the current YouTube Music state."""
    lines = ["PORÓWNANIE BIBLIOTEK  Spotify → YouTube Music", "=" * 60]
    total_missing = []
    for p in db._q("SELECT * FROM playlists ORDER BY name"):
        tracks = db.cached_playlist_tracks(p["spotify_id"])
        if not tracks:
            continue
        matched = [(t, db.get_match(t.spotify_id)) for t in tracks]
        ok = [(t, m) for t, m in matched if m and m["status"] in ACCEPTED]
        present = set()
        if p["yt_playlist_id"] and backend and backend.connected:
            try:
                present = {i["video_id"] for i in backend.playlist_items(p["yt_playlist_id"])}
            except Exception as exc:
                lines.append(f"  (nie można odczytać playlisty YT: {exc})")
        on_yt = sum(1 for _, m in ok if m["video_id"] in present)
        lines.append(
            f"{p['name'][:40]:40}  Spotify {len(tracks):4}  dopasowane {len(ok):4}  "
            f"na YT {on_yt:4}{'' if p['yt_playlist_id'] else '  (nie przeniesiona)'}"
        )
        for t, m in matched:
            if not m or m["status"] not in ACCEPTED:
                total_missing.append((p["name"], t, m["status"] if m else "niedopasowany"))
    liked = db.kv_get("liked_ids", [])
    if liked:
        done = db.written_ids(LIKED_TARGET)
        ok = 0
        for sid in liked:
            m = db.get_match(sid)
            if m and m["status"] in ACCEPTED:
                ok += 1
            elif t := db.track(sid):
                total_missing.append(("Liked Songs", t, m["status"] if m else "niedopasowany"))
        lines.append(f"{'❤ Liked Songs':40}  Spotify {len(liked):4}  dopasowane {ok:4}  przeniesione {len(done):4}")
    lines += ["", f"Brakujące / do weryfikacji: {len(total_missing)}", "-" * 60]
    for coll, t, st in total_missing[:500]:
        lines.append(f"[{st:10}] {coll[:25]:25} {t.label}")
    if len(total_missing) > 500:
        lines.append(f"… oraz {len(total_missing) - 500} więcej (pełna lista w eksporcie CSV)")
    return "\n".join(lines)


def stats_text(db: DB) -> str:
    ms = db.match_stats()
    total = sum(ms.values()) or 1
    n_pl = db._q("SELECT COUNT(*) n FROM playlists")[0]["n"]
    n_tr = db._q("SELECT COUNT(*) n FROM tracks")[0]["n"]
    n_wr = db._q("SELECT COUNT(*) n FROM written")[0]["n"]
    avg = db._q("SELECT AVG(score) a FROM matches WHERE status IN ('auto','manual')")[0]["a"] or 0
    types = db._q("SELECT candidates, video_id FROM matches WHERE status IN ('auto','manual')")
    kinds: dict[str, int] = {}
    for r in types:
        for c in json.loads(r["candidates"] or "[]"):
            if c.get("video_id") == r["video_id"]:
                k = c.get("video_type") or "?"
                kinds[k] = kinds.get(k, 0) + 1
                break
    names = {
        "MUSIC_VIDEO_TYPE_ATV": "oficjalne audio",
        "MUSIC_VIDEO_TYPE_OMV": "oficjalny teledysk",
        "MUSIC_VIDEO_TYPE_UGC": "film użytkownika",
    }
    lines = [
        "STATYSTYKI",
        "=" * 40,
        f"Playlisty w bazie:        {n_pl}",
        f"Unikalne utwory:          {n_tr}",
        f"Zapisane operacje na YT:  {n_wr}",
        "",
        "Dopasowania:",
    ]
    labels = {
        "auto": "automatyczne",
        "manual": "ręcznie zatwierdzone",
        "review": "do weryfikacji",
        "notfound": "nie znaleziono",
        "rejected": "odrzucone",
    }
    for k, v in sorted(ms.items(), key=lambda x: -x[1]):
        lines.append(f"  {labels.get(k, k):24} {v:6}  ({100 * v / total:.1f}%)")
    lines.append(f"  średni score zaakceptowanych: {avg:.1f}")
    if kinds:
        lines.append("")
        lines.append("Źródło dopasowań:")
        for k, v in sorted(kinds.items(), key=lambda x: -x[1]):
            lines.append(f"  {names.get(k, k):24} {v:6}")
    runs = db.runs(10)
    if runs:
        lines += ["", "Ostatnie uruchomienia:"]
        for r in runs:
            s = json.loads(r["summary"])
            lines.append(
                f"  {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['started']))}  "
                f"{s.get('mode', ''):8} {s.get('result', ''):8} dodano {s.get('added', 0):5}  "
                f"weryf. {s.get('review', 0):4}  brak {s.get('notfound', 0):4}  {s.get('seconds', 0)}s"
            )
    return "\n".join(lines)
