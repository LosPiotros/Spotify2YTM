"""Application paths and user settings (no secrets here - secrets go to secure_store)."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_NAME = "Spotify2YTM"


def app_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


DATA_DIR = app_dir()
DB_PATH = DATA_DIR / "library.sqlite3"
SETTINGS_PATH = DATA_DIR / "settings.json"
SECRETS_DIR = DATA_DIR / "secrets"
LOG_PATH = DATA_DIR / "app.log"
EXPORT_DIR = DATA_DIR / "exports"


@dataclass
class Settings:
    # Spotify app "Client ID" (public identifier, not a secret when using PKCE).
    spotify_client_id: str = ""
    spotify_redirect_port: int = 8888
    # "ytmusic" (ytmusicapi, browser session) or "dataapi" (official YouTube Data API v3)
    youtube_backend: str = "ytmusic"
    # Matching thresholds (0-100)
    auto_accept_score: float = 80.0
    review_score: float = 55.0
    # Behaviour
    playlist_privacy: str = "PRIVATE"  # PRIVATE / UNLISTED / PUBLIC
    playlist_prefix: str = ""
    skip_duplicates_in_playlist: bool = True
    liked_songs_mode: str = "like"  # "like" = rate songs as liked, "playlist" = make a playlist
    liked_songs_playlist_name: str = "Liked Songs (Spotify)"
    write_batch_size: int = 25
    request_delay_s: float = 0.4
    search_retries: int = 3
    extra: dict = field(default_factory=dict)

    @classmethod
    def load(cls) -> "Settings":
        if SETTINGS_PATH.exists():
            try:
                raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
                known = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
                return cls(**known)
            except Exception as exc:  # corrupted settings must not kill the app
                logging.getLogger(__name__).warning("settings.json unreadable (%s) - defaults used", exc)
        return cls()

    def save(self) -> None:
        atomic_write_bytes(SETTINGS_PATH, json.dumps(asdict(self), indent=2, ensure_ascii=False).encode("utf-8"))


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write via temp file + rename, so a crash mid-write never leaves a truncated file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3


class _SharedRotatingHandler(logging.handlers.RotatingFileHandler):
    """Windows cannot rename a file another process has open (e.g. the GUI and a scheduled sync both logging).
    Then rotation is simply postponed and logging goes on in the same file, instead of an error per line."""

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except PermissionError:
            if self.stream is None:
                self.stream = self._open()
            self.maxBytes *= 2  # try again later, not on every record


def setup_logging(verbose: bool = False, path: Path | None = None) -> None:
    """File log (rotated: app.log + 3 old files of 1 MB) and optional console; secrets are always masked."""

    from .redact import RedactingFormatter

    handlers: list[logging.Handler] = [
        _SharedRotatingHandler(path or LOG_PATH, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
    ]
    if verbose:
        handlers.append(logging.StreamHandler())
    fmt = RedactingFormatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    for h in handlers:
        h.setFormatter(fmt)
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers, force=True)


def launch_command(*args: str, windowed: bool = False) -> list[str]:
    """Command that starts this program again: the .exe when packaged (PyInstaller), else Python + main.py.
    windowed=True prefers pythonw.exe (no console window), e.g. for the daily scheduled sync."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    main = Path(__file__).resolve().parent.parent / "main.py"
    return [str(pyw if windowed and pyw.exists() else py), str(main), *args]


def resource_path(relative: str) -> Path:
    """A file shipped with the program (e.g. assets/icon.ico), also inside the packaged .exe."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / relative
