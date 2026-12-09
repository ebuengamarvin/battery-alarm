"""Phase 2 manual-test helper: feed fake readings through `decide`.

Each argument is a percentage; add a trailing 'c' if the charger is plugged in.

    python -m battery_alarm.simulate 35 30 28 28c 31c 33c
    python -m battery_alarm.simulate 75c 79c 80c 81c 81 77
"""
from __future__ import annotations

import argparse
import sys

from .decision import AlarmState, decide


def parse_step(token: str) -> tuple[float, bool]:
    """'28' -> (28.0, False);  '28c' -> (28.0, True)."""
    text = token.strip().lower()
    charging = text.endswith("c")
    number = text[:-1] if charging else text
    try:
        percent = float(number)
    except ValueError:
        raise ValueError(f"'{token}' is not a valid step (use e.g. 28 or 28c)")
    if not 0 <= percent <= 100:
        raise ValueError(f"'{token}': percent must be between 0 and 100")
    return percent, charging


def run(steps: list[tuple[float, bool]],
        start: AlarmState = AlarmState.IDLE) -> list[AlarmState]:
    """Return the state after each step."""
    states: list[AlarmState] = []
    state = start
    for percent, charging in steps:
        state = decide(percent, charging, state)
        states.append(state)
    return states


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run fake battery readings through the decision logic.")
    parser.add_argument("steps", nargs="+",
                        help="percent, with trailing 'c' when charging")
    args = parser.parse_args(argv)

    try:
        steps = [parse_step(token) for token in args.steps]
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"{'step':>4}  {'percent':>7}  {'charging':<8}  {'state':<13}  ringing")
    for index, ((percent, charging), state) in enumerate(
            zip(steps, run(steps)), start=1):
        print(f"{index:>4}  {percent:>6.1f}%  {'yes' if charging else 'no':<8}  "
              f"{state.value:<13}  {'YES' if state.is_ringing else '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
