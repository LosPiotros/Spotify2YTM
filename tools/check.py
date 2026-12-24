"""Full quality check in one command:  .venv\\Scripts\\python tools\\check.py  (or check.bat)

Runs: Ruff (lint) -> unit tests with coverage -> Bandit (security) -> pip-audit (known CVEs in the pinned
runtime dependencies, needs internet) -> Gitleaks (secrets) -> Desloppify (code health).
Tools that are not installed are reported, not faked. Gitleaks and Desloppify are optional extras.
Use --fast to skip the slow/online steps (pip-audit, Gitleaks, Desloppify).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
SCRIPTS = Path(PY).parent


def _tool(name: str) -> str | None:
    local = SCRIPTS / f"{name}.exe"
    if local.exists():
        return str(local)
    found = shutil.which(name)
    if found:
        return found
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
    return str(winget) if winget.exists() else None


def _run(title: str, cmd: list[str]) -> bool:
    print(f"\n=== {title} ===", flush=True)
    # .venv\Scripts first on PATH, so tools started by other tools (Desloppify -> bandit) are found
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PATH=str(SCRIPTS) + os.pathsep + os.environ.get("PATH", ""))
    ok = subprocess.run(cmd, cwd=ROOT, env=env).returncode == 0
    print(f"--- {title}: {'OK' if ok else 'FAILED'}", flush=True)
    return ok


def main() -> int:
    fast = "--fast" in sys.argv
    results: dict[str, str] = {}

    def step(title: str, cmd: list[str] | None, required: bool = True):
        if cmd is None:
            results[title] = "MISSING" if required else "skipped (not installed)"
            print(f"\n=== {title}: not installed ===")
            return
        results[title] = "OK" if _run(title, cmd) else "FAILED"

    ruff = _tool("ruff")
    step("Ruff", [ruff, "check", "s2y", "tests", "tools", "main.py"] if ruff else None)
    step("Ruff format", [ruff, "format", "--check", "s2y", "tests", "tools", "main.py"] if ruff else None)

    if _tool("coverage"):
        ok = _run(
            "Tests + coverage",
            [PY, "-m", "coverage", "run", "--branch", "--source=s2y", "-m", "unittest", "discover", "-s", "tests"],
        )
        results["Tests + coverage"] = "OK" if ok else "FAILED"
        subprocess.run([PY, "-m", "coverage", "report", "--sort=cover", "--skip-covered"], cwd=ROOT)
    else:
        step("Tests", [PY, "-m", "unittest", "discover", "-s", "tests"])

    bandit = _tool("bandit")
    step("Bandit", [bandit, "-c", "pyproject.toml", "-r", "s2y", "main.py", "-q"] if bandit else None)

    if not fast:
        audit = _tool("pip-audit")
        step("pip-audit", [audit, "-r", "requirements.txt", "--progress-spinner", "off"] if audit else None)
        gl = _tool("gitleaks")
        step(
            "Gitleaks",
            [gl, "dir", ".", "--config", ".gitleaks.toml", "--no-banner", "--redact"] if gl else None,
            required=False,
        )
        ds = _tool("desloppify")
        step(
            "Desloppify", [ds, "--lang", "python", "scan", "--path", ".", "--no-badge"] if ds else None, required=False
        )

    print("\n=== Summary ===")
    for k, v in results.items():
        print(f"  {k:<18} {v}")
    failed = [k for k, v in results.items() if v in ("FAILED", "MISSING")]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
