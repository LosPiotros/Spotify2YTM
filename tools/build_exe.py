"""Build the Windows release: dist/Spotify2YTM.exe (one file, no console window).

  .venv\\Scripts\\python -m pip install pyinstaller
  .venv\\Scripts\\python tools\\build_exe.py

The .exe contains Python and all dependencies; users only download and run it. It is not code-signed, so
Windows SmartScreen may show "Windows protected your PC" on first start (More info -> Run anyway).
"""

from __future__ import annotations

import subprocess  # nosec B404 - fixed argument list, no shell
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from s2y import __version__  # noqa: E402

BUILD = ROOT / "build"


def version_file() -> Path:
    nums = tuple(int(x) for x in __version__.split(".")) + (0,)
    BUILD.mkdir(exist_ok=True)
    path = BUILD / "version_info.txt"
    path.write_text(
        f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('ProductName', 'Spotify2YTM'),
      StringStruct('FileDescription', 'Spotify to YouTube Music transfer'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('ProductVersion', '{__version__}'),
      StringStruct('OriginalFilename', 'Spotify2YTM.exe'),
      StringStruct('LegalCopyright', 'MIT License'),
    ])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""",
        encoding="utf-8",
    )
    return path


def main() -> int:
    cmd = [
        sys.executable, "-m", "PyInstaller", str(ROOT / "main.py"),
        "--name", "Spotify2YTM",
        "--onefile", "--windowed", "--noconfirm", "--clean",
        "--icon", str(ROOT / "assets" / "icon.ico"),
        "--add-data", f"{ROOT / 'assets' / 'icon.ico'};assets",
        "--collect-data", "customtkinter",
        "--collect-data", "ytmusicapi",
        "--version-file", str(version_file()),
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(BUILD),
        "--specpath", str(BUILD),
    ]  # fmt: skip
    return subprocess.call(cmd, cwd=ROOT)  # nosec B603


if __name__ == "__main__":
    raise SystemExit(main())
