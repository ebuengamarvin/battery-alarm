"""Phase 6 (optional): build standalone executables with PyInstaller.

    pip install pyinstaller            # build-time tool only, NOT in requirements.txt
    python -m battery_alarm.build_executable                 # builds both
    python -m battery_alarm.build_executable --only settings
    python -m battery_alarm.build_executable --no-console    # Windows: no console for the CLI one

Result in dist/:
    battery-alarm            all commands (monitor, snooze, settings, ...)
    battery-alarm-settings   opens the settings window directly (double-click it);
                             on Windows it has no console window

They need no Python on the target machine. An executable only runs on the OS
(and CPU type) it was built on, so build on each OS you want to use it on.
The settings window needs Tkinter at build time (Ubuntu: sudo apt install python3-tk).
"""
from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

NAME = "battery-alarm"
ROOT = Path(__file__).resolve().parent.parent

# which -> (executable name, entry script)
APPS = {
    "cli": (NAME, "run_battery_alarm.py"),
    "settings": (f"{NAME}-settings", "run_settings.py"),
}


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
        description="Build standalone executables (needs PyInstaller).")
    parser.add_argument("--only", choices=("all", "cli", "settings"), default="all",
                        help="which executable to build (default: both)")
    parser.add_argument("--no-console", action="store_true",
                        help="Windows: no console window for the command-line executable")
    args = parser.parse_args(argv)

    if importlib.util.find_spec("PyInstaller") is None:
        print("PyInstaller is not installed. It is a build-time tool only; "
              "install it with:\n    pip install pyinstaller", file=sys.stderr)
        return 2
    wanted = list(APPS) if args.only == "all" else [args.only]
    if "settings" in wanted and importlib.util.find_spec("tkinter") is None:
        print("Tkinter is not installed, so the settings window cannot be "
              "packaged.\nOn Ubuntu/Debian: sudo apt install python3-tk\n"
              "(or build only the command-line one with --only cli)",
              file=sys.stderr)
        return 2

    suffix = ".exe" if sys.platform == "win32" else ""
    for which in wanted:
        name, script = APPS[which]
        # Only Windows needs --noconsole for the window; on macOS it would turn
        # the build into an .app bundle, and Linux has no console to hide.
        console = (not args.no_console) if which == "cli" else sys.platform != "win32"
        command = build_command(sys.executable, ROOT / script, name=name,
                                console=console, dist=ROOT / "dist",
                                work=ROOT / "build" / name, spec=ROOT / "build" / name)
        print("Running:", " ".join(command))
        result = subprocess.run(command, cwd=ROOT)
        if result.returncode != 0:
            return result.returncode
        print(f"\nBuilt: {ROOT / 'dist' / (name + suffix)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
