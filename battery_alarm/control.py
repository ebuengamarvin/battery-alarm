"""Controls for a running monitor: snooze, cancel the snooze, stop.

Two ways to control a running monitor:

1. Keyboard (foreground terminal):  s = snooze,  s N = snooze N minutes,
   c = cancel the snooze   (then press Enter).
2. A request file (works from another terminal, and later from a background
   service):  `python -m battery_alarm.snooze`  writes it, the monitor reads
   and deletes it. The write is atomic and the read "claims" the file by
   renaming it, so a request is never half-read or handled twice.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TextIO

from . import config

logger = logging.getLogger("battery_alarm.control")

ACTIONS = ("snooze", "cancel", "stop")


@dataclass(frozen=True)
class Command:
    """A request for the monitor. `seconds` None means "the default length"."""
    action: str
    seconds: float | None = None

    def __post_init__(self) -> None:
        if self.action not in ACTIONS:
            raise ValueError(f"unknown action {self.action!r}")
        if self.seconds is None:
            return
        if self.action != "snooze":
            raise ValueError("only a snooze command takes a duration")
        if (isinstance(self.seconds, bool)
                or not isinstance(self.seconds, (int, float))
                or not math.isfinite(self.seconds)
                or not 0 < self.seconds <= config.MAX_SNOOZE_SECONDS):
            raise ValueError("snooze length must be more than 0 and at most "
                             f"{config.MAX_SNOOZE_SECONDS / 60:g} minutes")


# ----------------------------------------------------------- request file
def write_command(path: str | Path, command: Command) -> None:
    """Atomically write a request for the monitor."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps({"action": command.action,
                                "seconds": command.seconds}), encoding="utf-8")
    os.replace(temp, path)


def read_command(path: str | Path) -> Command | None:
    """Claim, read and delete a pending request. None if there is none (or it
    is unreadable; that is logged and the file is discarded)."""
    path = Path(path)
    claimed = path.with_name(path.name + ".claimed")
    try:
        os.replace(path, claimed)
    except OSError:          # no file (the normal case) or cannot claim it
        return None
    try:
        text = claimed.read_text(encoding="utf-8")
        data = json.loads(text)
        return Command(action=data["action"], seconds=data.get("seconds"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("ignoring invalid control request: %s", exc)
        return None
    finally:
        try:
            claimed.unlink()
        except OSError:
            pass


def clear_command(path: str | Path) -> None:
    """Discard a stale request left over from before the monitor started."""
    for candidate in (Path(path), Path(path).with_name(Path(path).name + ".claimed")):
        try:
            candidate.unlink()
        except OSError:
            pass


# --------------------------------------------------------------- keyboard
KEY_HELP = "s = snooze, s N = snooze N minutes, c = cancel snooze"


def parse_key_command(line: str) -> Command | None:
    """Parse one typed line. Empty -> None. Invalid -> ValueError."""
    parts = line.strip().lower().split()
    if not parts:
        return None
    key = parts[0]
    if key in ("s", "snooze"):
        if len(parts) == 1:
            return Command("snooze")
        if len(parts) == 2:
            try:
                minutes = float(parts[1])
            except ValueError:
                raise ValueError(f"'{parts[1]}' is not a number of minutes") from None
            return Command("snooze", minutes * 60.0)
    elif key in ("c", "cancel") and len(parts) == 1:
        return Command("cancel")
    raise ValueError(f"unknown input '{line.strip()}'. Use: {KEY_HELP}")


def start_keyboard_thread(submit: Callable[[Command], None],
                          stream: TextIO | None = None) -> threading.Thread:
    """Read commands typed in the terminal in a daemon thread."""
    source = stream if stream is not None else sys.stdin

    def loop() -> None:
        while True:
            try:
                line = source.readline()
            except (OSError, ValueError):
                return
            if not line:                      # end of input
                return
            try:
                command = parse_key_command(line)
                if command is not None:
                    submit(command)
            except ValueError as exc:
                print(f"  {exc}", file=sys.stderr, flush=True)

    thread = threading.Thread(target=loop, name="battery-alarm-keys", daemon=True)
    thread.start()
    return thread
