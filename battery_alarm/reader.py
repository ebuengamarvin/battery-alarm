"""Phase 1 CLI: print battery percent and charging state periodically.

Run with:  python -m battery_alarm [--interval SECONDS] [--once]
      or:  battery-alarm read [--interval SECONDS] [--once]

(The code lives here, not in __main__.py, so the packaged executable can
import it. `python -m battery_alarm` still works: see __main__.py.)
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime

from . import config
from .battery import NoBatteryError, read_battery


def _positive_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a number")
    if number <= 0:
        raise argparse.ArgumentTypeError("interval must be greater than 0")
    return number


def format_status(percent: float, is_charging: bool, now: datetime) -> str:
    """Pure formatting helper (easy to test)."""
    state = "yes" if is_charging else "no"
    return f"[{now:%H:%M:%S}] Battery: {percent:5.1f}% | Charging: {state}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print battery status.")
    parser.add_argument(
        "--interval", type=_positive_float,
        default=config.READ_INTERVAL_SECONDS,
        help="seconds between readings (default: %(default)s)",
    )
    parser.add_argument("--once", action="store_true",
                        help="print one reading and exit")
    args = parser.parse_args(argv)

    try:
        while True:
            status = read_battery()
            print(format_status(status.percent, status.is_charging,
                                datetime.now()), flush=True)
            if args.once:
                return 0
            time.sleep(args.interval)
    except NoBatteryError as exc:
        print(f"{exc} This tool needs a laptop with a battery.",
              file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
