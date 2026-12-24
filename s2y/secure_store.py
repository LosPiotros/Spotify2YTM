"""Encrypted storage for tokens / session headers.

On Windows we use DPAPI (CryptProtectData) - the same mechanism Windows uses for
browser passwords. Data is bound to the current Windows user account, so the
files are useless if copied to another machine or another user.
No passwords are ever stored: only OAuth tokens and (optionally) YouTube Music
browser-session headers.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

from .config import SECRETS_DIR, atomic_write_bytes

log = logging.getLogger(__name__)
_ENTROPY = b"Spotify2YTM-v1"


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32

    def _to_blob(data: bytes) -> _BLOB:
        buf = ctypes.create_string_buffer(data, len(data))
        return _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    def _protect(data: bytes) -> bytes:
        src, ent, out = _to_blob(data), _to_blob(_ENTROPY), _BLOB()
        if not _crypt32.CryptProtectData(
            ctypes.byref(src), "Spotify2YTM", ctypes.byref(ent), None, None, 0x01, ctypes.byref(out)
        ):  # UI_FORBIDDEN
            raise OSError("CryptProtectData failed")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(out.pbData)

    def _unprotect(data: bytes) -> bytes:
        src, ent, out = _to_blob(data), _to_blob(_ENTROPY), _BLOB()
        if not _crypt32.CryptUnprotectData(
            ctypes.byref(src), None, ctypes.byref(ent), None, None, 0x01, ctypes.byref(out)
        ):
            raise OSError("CryptUnprotectData failed (secret created by another Windows user?)")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(out.pbData)

    ENCRYPTED = True
else:  # pragma: no cover - non-Windows fallback

    def _protect(data: bytes) -> bytes:
        return data

    def _unprotect(data: bytes) -> bytes:
        return data

    ENCRYPTED = False


def _path(name: str) -> Path:
    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    return SECRETS_DIR / f"{name}.bin"


def save_secret(name: str, value: dict) -> None:
    if not ENCRYPTED:
        log.warning("DPAPI not available on this OS - secret '%s' stored unencrypted", name)
    p = _path(name)
    atomic_write_bytes(p, _protect(json.dumps(value).encode("utf-8")))
    try:
        p.chmod(0o600)
    except OSError:
        pass


def load_secret(name: str) -> dict | None:
    p = _path(name)
    if not p.exists():
        return None
    try:
        return json.loads(_unprotect(p.read_bytes()).decode("utf-8"))
    except Exception as exc:
        log.error("Cannot decrypt secret '%s': %s", name, exc)
        return None


def delete_secret(name: str) -> None:
    p = _path(name)
    if p.exists():
        p.unlink()
