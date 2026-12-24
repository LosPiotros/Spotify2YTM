"""Backup and restore of the local database (library cache, matches, what was already written to YouTube).

Uses the SQLite Online Backup API (sqlite3.Connection.backup):
  * the copy is a consistent snapshot, including changes that still sit in the WAL file,
  * it is taken under the DB lock, so no transfer thread writes in the middle of it.

Safety rules:
  * a backup is written to "*.part", validated, and only then renamed - a crash leaves no broken backup;
  * before a restore the backup is validated (integrity check + all tables present);
  * before a restore the CURRENT database is backed up automatically ("before-restore"), so a restore can
    always be undone;
  * the restore copies pages into the open connection in one step: if it fails, the current data stays.
Backups contain no secrets (tokens live in secure_store, not in the database) but they do contain the user's
library, so they stay in %APPDATA%\\Spotify2YTM\\backups, outside the repository.
"""

from __future__ import annotations

import os
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import DATA_DIR
from .db import DB, SCHEMA
from .i18n import _, tr

BACKUP_DIR = DATA_DIR / "backups"
REQUIRED_TABLES = {"tracks", "matches", "playlists", "playlist_tracks", "written", "kv", "runs"}
COUNTED = ("tracks", "matches", "playlists", "written")


class BackupError(RuntimeError):
    pass


@dataclass
class BackupInfo:
    path: Path
    ok: bool
    error: str = ""
    size: int = 0
    created: float = 0.0
    counts: dict[str, int] = field(default_factory=dict)


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def inspect_backup(path: Path) -> BackupInfo:
    """Validate a backup file without changing it."""
    path = Path(path)
    if not path.is_file():
        return BackupInfo(path, False, _("Plik kopii nie istnieje."))
    info = BackupInfo(path, False, size=path.stat().st_size, created=path.stat().st_mtime)
    try:
        con = _ro(path)
        try:
            check = con.execute("PRAGMA integrity_check").fetchone()[0]
            if check != "ok":
                info.error = tr("Kopia jest uszkodzona ({msg}).", msg=check)
                return info
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing = REQUIRED_TABLES - tables
            if missing:
                info.error = tr(
                    "To nie jest kopia tego programu (brak tabel: {names}).", names=", ".join(sorted(missing))
                )
                return info
            for t in COUNTED:  # names come from the fixed COUNTED tuple, never from input
                info.counts[t] = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]  # nosec B608
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        info.error = tr("Kopia jest uszkodzona ({msg}).", msg=exc)
        return info
    info.ok = True
    return info


def create_backup(db: DB, dest_dir: Path | None = None, label: str = "") -> Path:
    dest_dir = dest_dir or BACKUP_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"library-{stamp}{'-' + label if label else ''}"
    path = dest_dir / f"{base}.sqlite3"
    n = 1
    while path.exists():
        n += 1
        path = dest_dir / f"{base}-{n}.sqlite3"
    part = path.with_name(path.name + ".part")
    dst = sqlite3.connect(str(part))
    try:
        with db._lock:
            db.conn.commit()
            db.conn.backup(dst)
    finally:
        dst.close()
    info = inspect_backup(part)
    if not info.ok:
        part.unlink(missing_ok=True)
        raise BackupError(info.error)
    os.replace(part, path)
    return path


def list_backups(dest_dir: Path | None = None) -> list[Path]:
    dest_dir = dest_dir or BACKUP_DIR
    if not dest_dir.is_dir():
        return []
    return sorted(dest_dir.glob("library-*.sqlite3"), key=lambda p: p.stat().st_mtime, reverse=True)


def restore_backup(db: DB, backup_path: Path, dest_dir: Path | None = None) -> Path:
    """Replace the current database content with the backup. Returns the safety backup of the old data."""
    backup_path = Path(backup_path)
    if backup_path.resolve() == Path(db.path).resolve():
        raise BackupError(_("Nie można przywrócić bazy z niej samej."))
    info = inspect_backup(backup_path)
    if not info.ok:
        raise BackupError(info.error)
    safety = create_backup(db, dest_dir, label="before-restore")
    src = _ro(backup_path)
    try:
        with db._lock:
            db.conn.commit()
            src.backup(db.conn)
            db.conn.executescript(SCHEMA)  # backups from older versions get any newer tables/indexes
            db.conn.commit()
    except sqlite3.DatabaseError as exc:
        raise BackupError(tr("Przywracanie nie powiodło się, obecne dane są nienaruszone ({msg}).", msg=exc)) from exc
    finally:
        src.close()
    return safety
