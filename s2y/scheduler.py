"""Windows Task Scheduler integration (daily sync of new Liked Songs)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .config import launch_command

TASK_NAME = "Spotify2YTM sync liked"
SCHTASKS_TIMEOUT_S = 30
# full path, so a stray schtasks.exe earlier on PATH can never be run instead
SCHTASKS = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "schtasks.exe")


def command() -> str:
    return subprocess.list2cmdline(launch_command("sync-liked", windowed=True))


def create_daily(time_hhmm: str = "09:00") -> str:
    cmd = [SCHTASKS, "/Create", "/F", "/SC", "DAILY", "/ST", time_hhmm, "/TN", TASK_NAME, "/TR", command()]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=SCHTASKS_TIMEOUT_S)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or out.stdout.strip() or "schtasks failed")
    return out.stdout.strip()


def remove() -> None:
    subprocess.run(
        [SCHTASKS, "/Delete", "/F", "/TN", TASK_NAME], capture_output=True, text=True, timeout=SCHTASKS_TIMEOUT_S
    )


def exists() -> bool:
    out = subprocess.run(
        [SCHTASKS, "/Query", "/TN", TASK_NAME], capture_output=True, text=True, timeout=SCHTASKS_TIMEOUT_S
    )
    return out.returncode == 0
