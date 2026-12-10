"""Phase 5: snooze (or un-snooze) a running monitor from another terminal.

    python -m battery_alarm.snooze                 # snooze for the default length
    python -m battery_alarm.snooze --minutes 10
    python -m battery_alarm.snooze --cancel        # resume a snoozed alarm now

It writes a small request file that the running monitor picks up within about
a second. Exit code 0 = a monitor picked it up, 1 = nobody did.
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

from . import config
from .control import Command, write_command


def _minutes(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a number")
    limit = config.MAX_SNOOZE_SECONDS / 60
    if not math.isfinite(number) or not 0 < number <= limit:
        raise argparse.ArgumentTypeError(
            f"minutes must be more than 0 and at most {limit:g}")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Snooze a running battery alarm.")
    parser.add_argument("--minutes", type=_minutes, metavar="N",
                        help="snooze length (default: the monitor's setting, 5)")
    parser.add_argument("--cancel", action="store_true",
                        help="cancel the snooze and resume the alarm now")
    parser.add_argument("--control-file", help=argparse.SUPPRESS)
    parser.add_argument("--wait", type=float, default=3.0, metavar="SECONDS",
                        help="how long to wait for the monitor to pick up the "
                             "request (default: %(default)s)")
    args = parser.parse_args(argv)
    if args.cancel and args.minutes is not None:
        parser.error("--cancel and --minutes cannot be used together")

    path = Path(args.control_file or config.CONTROL_FILE).expanduser()
    if args.cancel:
        command = Command("cancel")
    else:
        command = Command("snooze", args.minutes * 60 if args.minutes else None)
    try:
        write_command(path, command)
    except OSError as exc:
        print(f"Cannot write the request file {path}: {exc}", file=sys.stderr)
        return 1

    deadline = time.monotonic() + max(0.0, args.wait)
    while path.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    if path.exists():
        print("No running monitor picked up the request. Is "
              "`python -m battery_alarm.monitor` running? The request is "
              "discarded the next time a monitor starts.", file=sys.stderr)
        return 1
    print("The monitor received the request (its log shows the result).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
