"""Phase 6 (optional): build a standalone executable with PyInstaller.

    pip install pyinstaller            # build-time tool only, NOT in requirements.txt
    python -m battery_alarm.build_executable
    python -m battery_alarm.build_executable --no-console    # Windows: no console window

Result: dist/battery-alarm (dist/battery-alarm.exe on Windows). It needs no
Python on the target machine, and takes the same commands as the module:

    dist/battery-alarm monitor --interval 20
    dist/battery-alarm snooze --minutes 10

An executable only runs on the OS (and CPU type) it was built on, so build it
on each OS you want to use it on.
"""
from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

NAME = "battery-alarm"
ROOT = Path(__file__).resolve().parent.parent


def build_command(python: str, entry: str | Path, name: str = NAME,
                  console: bool = True, dist: str | Path = "dist",
                  work: str | Path = "build", spec: str | Path = "build") -> list[str]:
    command = [python, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
               "--name", name, "--distpath", str(dist), "--workpath", str(work),
               "--specpath", str(spec)]
    if not console:
        command.append("--noconsole")
    command.append(str(entry))
    return command


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a standalone executable (needs PyInstaller).")
    parser.add_argument("--no-console", action="store_true",
                        help="Windows: do not open a console window")
    args = parser.parse_args(argv)

    if importlib.util.find_spec("PyInstaller") is None:
        print("PyInstaller is not installed. It is a build-time tool only; "
              "install it with:\n    pip install pyinstaller", file=sys.stderr)
        return 2
    command = build_command(sys.executable, ROOT / "run_battery_alarm.py",
                            console=not args.no_console,
                            dist=ROOT / "dist", work=ROOT / "build",
                            spec=ROOT / "build")
    print("Running:", " ".join(command))
    result = subprocess.run(command, cwd=ROOT)
    if result.returncode == 0:
        suffix = ".exe" if sys.platform == "win32" else ""
        print(f"\nBuilt: {ROOT / 'dist' / (NAME + suffix)}")
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
