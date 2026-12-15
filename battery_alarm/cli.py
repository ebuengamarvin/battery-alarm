"""Single entry point: `battery-alarm [command] [options]`.

    monitor    the real program (default when no command is given)
    settings   open the settings window (alarm levels, volume, timing)
    startup    start at login: status / enable / disable / start / stop
    snooze     snooze / un-snooze a running monitor
    read       print the battery status (Phase 1 reader)
    simulate   run fake readings through the decision logic
    trigger    ring the real alarm for a fake battery value
    service    show / install the background-startup file for this OS
    build      build a standalone executable (needs PyInstaller)

Used by the background services and by the packaged executable.
"""
from __future__ import annotations

import sys
from typing import Callable

COMMANDS = ("monitor", "settings", "startup", "snooze", "read", "simulate",
            "trigger", "service", "build")

HELP = __doc__


def _load(name: str) -> Callable[..., int]:
    # Plain imports (not importlib) so PyInstaller can see every module.
    if name == "monitor":
        from . import monitor
        return monitor.main
    if name == "settings":
        from . import gui
        return gui.main
    if name == "startup":
        from . import startup
        return startup.main
    if name == "snooze":
        from . import snooze
        return snooze.main
    if name == "read":
        from . import reader
        return reader.main
    if name == "simulate":
        from . import simulate
        return simulate.main
    if name == "trigger":
        from . import trigger
        return trigger.main
    if name == "service":
        from . import service
        return service.main
    from . import build_executable
    return build_executable.main


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help"):
        print(HELP)
        print("Run `battery-alarm monitor --help` for the monitor's options.")
        return 0
    command = "monitor"
    if args and args[0] in COMMANDS:
        command = args.pop(0)
    return _load(command)(args)


if __name__ == "__main__":
    sys.exit(main())
