"""Phase 3 manual-test helper: ring the REAL alarm for a fake battery value.

    python -m battery_alarm.trigger --percent 20                 # low alarm
    python -m battery_alarm.trigger --percent 85 --charging      # high alarm
    python -m battery_alarm.trigger --percent 50                 # no alarm
    python -m battery_alarm.trigger --percent 20 --volume 30     # quieter

Prints a heartbeat every second to show the program is not frozen while the
alarm rings. Ctrl+C stops the alarm and exits cleanly.
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import Callable

from .alarm import Alarm
from .controller import sync_alarm
from .decision import AlarmState, decide
from .monitor import build_alarm
from .settings import Settings


def _percent(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a number")
    if not 0 <= number <= 100:
        raise argparse.ArgumentTypeError("percent must be between 0 and 100")
    return number


def _seconds(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a whole number")
    if number < 1:
        raise argparse.ArgumentTypeError("duration must be at least 1 second")
    return number


def main(argv: list[str] | None = None, alarm: Alarm | None = None,
         sleep: Callable[[float], None] = time.sleep) -> int:
    parser = argparse.ArgumentParser(
        description="Ring the real alarm for a fake battery reading.")
    parser.add_argument("--percent", type=_percent, required=True)
    parser.add_argument("--charging", action="store_true",
                        help="pretend the charger is plugged in")
    parser.add_argument("--duration", type=_seconds, default=15,
                        help="seconds to keep the alarm ringing (default: 15)")
    parser.add_argument("--volume", type=_percent, default=Settings().volume,
                        help="volume 0-100; 0 = silent (default: %(default)s)")
    args = parser.parse_args(argv)

    state = decide(args.percent, args.charging, AlarmState.IDLE)
    if not state.is_ringing:
        print(f"No alarm for {args.percent:g}% "
              f"({'charging' if args.charging else 'not charging'}).")
        return 0

    alarm = alarm if alarm is not None else build_alarm(Settings(volume=args.volume))
    print(f"{state.value}: ringing for {args.duration}s. Ctrl+C to stop.")
    sync_alarm(alarm, AlarmState.IDLE, state)
    try:
        for second in range(1, args.duration + 1):
            sleep(1)
            print(f"  ... main loop alive, {second}s", flush=True)
    except KeyboardInterrupt:
        print("\nInterrupted.")
    finally:
        sync_alarm(alarm, state, AlarmState.IDLE)
        print("Alarm stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
