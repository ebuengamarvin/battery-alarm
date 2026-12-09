"""Phase 4: the main monitoring loop.

Combines Phases 1-3:  read battery -> decide -> start/stop the alarm,
every N seconds, with a timestamped log file and graceful shutdown.

Run with:
    python -m battery_alarm.monitor [--interval SECONDS] [--log-file PATH] [--verbose]

Try it without draining the battery (uses the REAL alarm):
    python -m battery_alarm.monitor --simulate 35 30 28 28c 31c 33c --interval 3
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from . import config
from .alarm import Alarm, RepeatingAlarm
from .battery import BatteryStatus, NoBatteryError, read_battery
from .controller import sync_alarm
from .decision import AlarmState, decide
from .simulate import parse_step

PACKAGE_LOGGER = "battery_alarm"
# Explicit name, not __name__: under `python -m battery_alarm.monitor` the
# module is called "__main__", which would bypass the package log handlers.
logger = logging.getLogger(f"{PACKAGE_LOGGER}.monitor")


# --------------------------------------------------------------------------
# Log wording (pure helpers, easy to test)
# --------------------------------------------------------------------------
def _name(state: AlarmState) -> str:
    return "low" if state is AlarmState.LOW_ALARM else "high"


def start_reason(state: AlarmState, status: BatteryStatus) -> str:
    if state is AlarmState.LOW_ALARM:
        return (f"battery at {status.percent:g}%, at or below "
                f"{config.LOW_THRESHOLD_PERCENT:g}% and not charging")
    return (f"battery at {status.percent:g}%, at or above "
            f"{config.HIGH_THRESHOLD_PERCENT:g}% and charging")


def stop_reason(previous: AlarmState, status: BatteryStatus) -> str:
    """Why a ringing alarm stopped (cause only)."""
    if previous is AlarmState.LOW_ALARM:
        if status.is_charging:
            return "charger plugged in"
        return f"battery rose above {config.LOW_THRESHOLD_PERCENT:g}%"
    if not status.is_charging:
        return "charger unplugged"
    return f"battery dropped below {config.HIGH_THRESHOLD_PERCENT:g}%"


# --------------------------------------------------------------------------
# Logging setup
# --------------------------------------------------------------------------
def setup_logging(log_file: str | Path | None, verbose: bool = False,
                  console: bool = True) -> Path | None:
    """Log to the console and (if possible) a rotating timestamped file.

    Returns the log file path, or None if file logging is unavailable. A log
    file problem never stops the monitor: it continues with console logging.
    """
    shutdown_logging()
    package = logging.getLogger(PACKAGE_LOGGER)
    package.setLevel(logging.DEBUG if verbose else logging.INFO)
    package.propagate = False
    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s",
                                  "%Y-%m-%d %H:%M:%S")
    if console:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(formatter)
        package.addHandler(handler)

    path: Path | None = None
    if log_file:
        candidate = Path(log_file).expanduser()
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.RotatingFileHandler(
                candidate, maxBytes=config.LOG_MAX_BYTES,
                backupCount=config.LOG_BACKUP_COUNT, encoding="utf-8")
        except OSError as exc:
            print(f"Cannot write log file {candidate}: {exc}. "
                  f"Continuing without a log file.", file=sys.stderr)
        else:
            file_handler.setFormatter(formatter)
            package.addHandler(file_handler)
            path = candidate
    return path


def shutdown_logging() -> None:
    """Close and remove the handlers added by setup_logging."""
    package = logging.getLogger(PACKAGE_LOGGER)
    for handler in list(package.handlers):
        package.removeHandler(handler)
        handler.close()
    package.setLevel(logging.NOTSET)
    package.propagate = True


# --------------------------------------------------------------------------
# Simulated battery (for manual testing and tests)
# --------------------------------------------------------------------------
class SimulatedBattery:
    """Callable that returns fake readings in order (repeats the last one)."""

    def __init__(self, steps: list[tuple[float, bool]]) -> None:
        if not steps:
            raise ValueError("need at least one step")
        self._steps = list(steps)
        self._index = 0

    def __call__(self) -> BatteryStatus:
        percent, charging = self._steps[min(self._index, len(self._steps) - 1)]
        self._index += 1
        return BatteryStatus(percent, charging)


# --------------------------------------------------------------------------
# The monitor
# --------------------------------------------------------------------------
class Monitor:
    """Checks the battery, applies the decision logic, drives the alarm."""

    def __init__(self, alarm: Alarm,
                 read_fn: Callable[[], BatteryStatus] = read_battery,
                 interval_seconds: float | None = None,
                 stop_event: threading.Event | None = None) -> None:
        self._alarm = alarm
        self._read = read_fn
        self._interval = (config.CHECK_INTERVAL_SECONDS
                          if interval_seconds is None else interval_seconds)
        if self._interval <= 0:
            raise ValueError("interval must be greater than 0")
        self._stop = stop_event or threading.Event()
        self._read_failing = False
        self.state = AlarmState.IDLE

    def request_stop(self) -> None:
        """Ask run() to finish. Safe to call from a signal handler or thread."""
        self._stop.set()

    # -- one check -------------------------------------------------------
    def check_once(self) -> AlarmState:
        """Read, decide, update the alarm, log. Returns the new state.

        A failed or invalid reading is logged and ignored: the previous state
        (and a ringing alarm) is kept.
        """
        try:
            status = self._read()
        except Exception as exc:  # noqa: BLE001 - keep monitoring
            if not self._read_failing:
                self._read_failing = True
                logger.warning("cannot read battery (%s: %s); keeping current "
                               "state and retrying", type(exc).__name__, exc)
            return self.state
        if self._read_failing:
            self._read_failing = False
            logger.info("battery readings recovered")

        previous = self.state
        try:
            new_state = decide(status.percent, status.is_charging, previous)
        except ValueError as exc:
            logger.error("ignoring invalid reading %r: %s", status, exc)
            return previous

        logger.debug("battery %g%%, charging=%s: %s -> %s", status.percent,
                     status.is_charging, previous.value, new_state.value)
        self._log_transition(previous, new_state, status)
        try:
            sync_alarm(self._alarm, previous, new_state)
        except Exception:  # noqa: BLE001
            logger.exception("alarm start/stop failed")
        self.state = new_state
        return new_state

    @staticmethod
    def _log_transition(previous: AlarmState, new: AlarmState,
                        status: BatteryStatus) -> None:
        if new is previous:
            return
        if previous.is_ringing:
            logger.info("alarm STOPPED: %s (%s; battery at %g%%)",
                        _name(previous), stop_reason(previous, status),
                        status.percent)
        if new.is_ringing:
            logger.info("alarm STARTED: %s (%s)", _name(new),
                        start_reason(new, status))

    # -- the loop --------------------------------------------------------
    def run(self, max_checks: int | None = None) -> None:
        """Check every interval until stopped (Ctrl+C, SIGTERM, request_stop).

        The alarm is always stopped on the way out. `max_checks` ends the loop
        after that many checks (used for simulations and tests).
        """
        logger.info("monitor started: checking every %gs (low alarm at or "
                    "below %g%%, high alarm at or above %g%% while charging)",
                    self._interval, config.LOW_THRESHOLD_PERCENT,
                    config.HIGH_THRESHOLD_PERCENT)
        checks = 0
        try:
            while not self._stop.is_set():
                self.check_once()
                checks += 1
                if max_checks is not None and checks >= max_checks:
                    break
                if self._wait_interval():
                    break
            if self._stop.is_set():
                logger.info("stop requested")
        except KeyboardInterrupt:
            logger.info("Ctrl+C received")
        finally:
            self._shutdown()

    def _wait_interval(self) -> bool:
        """Sleep one interval in short slices. True if stop was requested."""
        deadline = time.monotonic() + self._interval
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return self._stop.is_set()
            if self._stop.wait(min(config.SHUTDOWN_POLL_SECONDS, remaining)):
                return True

    def _shutdown(self) -> None:
        if self.state.is_ringing:
            logger.info("alarm STOPPED: %s (monitor shutting down)",
                        _name(self.state))
        try:
            self._alarm.stop()  # idempotent; also covers an interrupted check
        except Exception:  # noqa: BLE001
            logger.exception("alarm stop failed during shutdown")
        logger.info("monitor stopped")


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------
def _positive_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a number")
    if number <= 0:
        raise argparse.ArgumentTypeError("interval must be greater than 0")
    return number


def _install_signal_handlers(monitor: Monitor) -> list:
    """Make SIGTERM (and Ctrl+Break on Windows) stop the monitor gracefully."""
    def handler(signum, frame):  # noqa: ARG001
        monitor.request_stop()

    previous = []
    for name in ("SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            previous.append((sig, signal.signal(sig, handler)))
        except (ValueError, OSError):  # not the main thread / unsupported
            pass
    return previous


def main(argv: list[str] | None = None, alarm: Alarm | None = None,
         read_fn: Callable[[], BatteryStatus] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Monitor the battery and sound an alarm.")
    parser.add_argument("--interval", type=_positive_float,
                        default=config.CHECK_INTERVAL_SECONDS,
                        help="seconds between checks (default: %(default)s)")
    parser.add_argument("--log-file", default=config.LOG_FILE,
                        help="log file path (default: %(default)s)")
    parser.add_argument("--verbose", action="store_true",
                        help="also log every reading")
    parser.add_argument("--simulate", nargs="+", metavar="STEP",
                        help="use fake readings instead of the real battery: "
                             "percent, with trailing 'c' if charging "
                             "(e.g. 35 30 28 28c 31c 33c)")
    args = parser.parse_args(argv)

    max_checks = None
    if args.simulate:
        try:
            steps = [parse_step(token) for token in args.simulate]
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        read_fn = SimulatedBattery(steps)
        max_checks = len(steps)
    else:
        read_fn = read_fn or read_battery
        try:
            read_fn()  # fail fast, with a clear message, on a desktop
        except NoBatteryError as exc:
            print(f"{exc} This tool needs a laptop with a battery.",
                  file=sys.stderr)
            return 1

    log_path = setup_logging(args.log_file, args.verbose)
    previous_handlers: list = []
    try:
        if log_path:
            logger.info("logging to %s", log_path)
        monitor = Monitor(alarm if alarm is not None else RepeatingAlarm(),
                          read_fn=read_fn, interval_seconds=args.interval)
        previous_handlers = _install_signal_handlers(monitor)
        monitor.run(max_checks=max_checks)
    finally:
        for sig, old in previous_handlers:
            signal.signal(sig, old)
        shutdown_logging()
    return 0


if __name__ == "__main__":
    sys.exit(main())
