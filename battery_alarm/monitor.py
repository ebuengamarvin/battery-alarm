"""The main monitoring loop (Phase 4) with snooze and settings (Phase 5).

Combines Phases 1-3:  read battery -> decide -> start/stop the alarm,
every N seconds, with a timestamped log file and graceful shutdown.

Run with:
    python -m battery_alarm.monitor [--interval SECONDS] [--low N] [--high N]
                                    [--volume N] [--config FILE] [--verbose]

Try it without draining the battery (uses the REAL alarm):
    python -m battery_alarm.monitor --simulate 35 30 28 28c 31c 33c --interval 3

While an alarm rings you can snooze it: type `s` + Enter in this terminal, or
run `python -m battery_alarm.snooze` from another one.

Phase 6: only one monitor runs at a time (lock file), and after the computer
wakes from sleep the battery is checked at once.

Settings window: a running monitor watches the settings file and applies a
valid change within about a second (an invalid one is logged and ignored).
"""
from __future__ import annotations

import argparse
import dataclasses
import functools
import logging
import logging.handlers
import math
import queue
import signal
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from . import config
from .alarm import Alarm, RepeatingAlarm, play_sound, send_notification
from .battery import BatteryStatus, NoBatteryError, read_battery
from .control import (
    KEY_HELP, Command, clear_command, read_command, start_keyboard_thread,
)
from .controller import sync_alarm
from .decision import AlarmState, decide
from .instance import AlreadyRunning, InstanceLock
from .settings import ConfigError, Settings, load_settings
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


def _minutes_text(seconds: float) -> str:
    if seconds % 60 == 0:
        return f"{int(seconds // 60)} min"
    return f"{seconds:g}s"


def _duration_text(seconds: float) -> str:
    if seconds < 120:
        return f"{seconds:.0f}s"
    if seconds < 7200:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def start_reason(state: AlarmState, status: BatteryStatus,
                 settings: Settings | None = None) -> str:
    settings = settings or Settings()
    if state is AlarmState.LOW_ALARM:
        return (f"battery at {status.percent:g}%, at or below "
                f"{settings.low_threshold:g}% and not charging")
    return (f"battery at {status.percent:g}%, at or above "
            f"{settings.high_threshold:g}% and charging")


def stop_reason(previous: AlarmState, status: BatteryStatus,
                settings: Settings | None = None) -> str:
    """Why a ringing alarm stopped (cause only)."""
    settings = settings or Settings()
    if previous is AlarmState.LOW_ALARM:
        if status.is_charging:
            return "charger plugged in"
        return f"battery rose above {settings.low_threshold:g}%"
    if not status.is_charging:
        return "charger unplugged"
    return f"battery dropped below {settings.high_threshold:g}%"


def _alarm_outputs(settings: Settings) -> dict:
    return dict(
        sound_fn=functools.partial(play_sound, volume=settings.volume),
        notify_fn=functools.partial(send_notification,
                                    low=settings.low_threshold,
                                    high=settings.high_threshold),
        repeat_seconds=settings.repeat_seconds,
        notify_repeat_seconds=config.NOTIFICATION_REPEAT_SECONDS)


def build_alarm(settings: Settings) -> RepeatingAlarm:
    """The real alarm, configured with the user's volume, interval, thresholds."""
    return RepeatingAlarm(**_alarm_outputs(settings))


def configure_alarm(alarm: Alarm, settings: Settings) -> None:
    """Apply new settings to a running real alarm (other alarm types: no-op)."""
    if isinstance(alarm, RepeatingAlarm):
        alarm.reconfigure(**_alarm_outputs(settings))


def describe_changes(old: Settings, new: Settings) -> str:
    """e.g. "low_threshold 30 -> 25, volume 100 -> 60" (empty if no change)."""
    parts = []
    for field in dataclasses.fields(Settings):
        before, after = getattr(old, field.name), getattr(new, field.name)
        if before != after:
            def show(value):
                numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
                return f"{value:g}" if numeric else str(value)
            parts.append(f"{field.name} {show(before)} -> {show(after)}")
    return ", ".join(parts)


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
    if console and sys.stderr is not None:   # pythonw/services may have none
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
    """Checks the battery, applies the decision logic, drives the alarm.

    Two pieces of state are kept apart:
      state     what the decision logic says (e.g. LOW_ALARM)
      _audible  what the alarm layer is currently doing. It equals `state`
                unless the alarm is snoozed, when it is IDLE (silent).
    `sync_alarm` is always told about _audible, so snooze needs no special
    start/stop code: silencing is just "audible -> IDLE".

    Snooze belongs to one alarm episode. It ends when the alarm condition
    ends (e.g. charger plugged in) or changes kind, and a later alarm rings
    at once. When it expires while the problem persists, the alarm resumes.
    """

    def __init__(self, alarm: Alarm,
                 read_fn: Callable[[], BatteryStatus] = read_battery,
                 interval_seconds: float | None = None,
                 stop_event: threading.Event | None = None,
                 settings: Settings | None = None,
                 control_file: str | Path | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 wall_clock: Callable[[], float] = time.time,
                 settings_loader: Callable[[], Settings] | None = None,
                 watch_file: str | Path | None = None,
                 on_settings_changed: Callable[[Settings], None] | None = None
                 ) -> None:
        self._settings = settings or Settings()
        self._alarm = alarm
        self._read = read_fn
        self._interval_fixed = interval_seconds is not None
        self._interval = (self._settings.check_interval
                          if interval_seconds is None else interval_seconds)
        if self._interval <= 0:
            raise ValueError("interval must be greater than 0")
        self._stop = stop_event or threading.Event()
        self._control_file = Path(control_file) if control_file else None
        self._clock = clock
        self._wall = wall_clock
        self._settings_loader = settings_loader
        self._watch_file = Path(watch_file) if watch_file else None
        self._on_settings_changed = on_settings_changed
        self._watch_stamp = self._file_stamp()
        self._commands: queue.SimpleQueue[Command] = queue.SimpleQueue()
        self._read_failing = False
        self._snooze_until: float | None = None
        self._snoozed_state: AlarmState | None = None
        self._audible = AlarmState.IDLE
        self.state = AlarmState.IDLE

    # -- public controls (safe to call from any thread) --------------------
    def request_stop(self) -> None:
        """Ask run() to finish. Safe to call from a signal handler or thread."""
        self._stop.set()

    def submit(self, command: Command) -> None:
        """Queue a snooze/cancel request; the monitor loop applies it."""
        self._commands.put(command)

    def snooze(self, seconds: float | None = None) -> None:
        """Queue a snooze. None = the configured length. ValueError if invalid."""
        self.submit(Command("snooze", seconds))

    def cancel_snooze(self) -> None:
        self.submit(Command("cancel"))

    @property
    def is_snoozed(self) -> bool:
        return self._snooze_until is not None

    # -- commands ------------------------------------------------------------
    def process_commands(self) -> None:
        """Apply queued requests (called from the loop and from tests)."""
        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                return
            if command.action == "snooze":
                self._apply_snooze(command.seconds
                                   if command.seconds is not None
                                   else self._settings.snooze_seconds)
            elif command.action == "stop":
                logger.info("stop requested (from the settings window or "
                            "`battery-alarm startup stop`)")
                self.request_stop()
            else:
                self._apply_cancel()

    def _apply_snooze(self, seconds: float) -> None:
        if not self.state.is_ringing:
            logger.info("snooze ignored: no alarm is ringing")
            return
        reset = self._snooze_until is not None
        self._snooze_until = self._clock() + seconds
        self._snoozed_state = self.state
        until = datetime.now() + timedelta(seconds=seconds)
        logger.info("alarm SNOOZED: %s for %s%s (until %s)", _name(self.state),
                    _minutes_text(seconds), ", timer reset" if reset else "",
                    until.strftime("%H:%M:%S"))
        self._refresh_safely(self.state, None)

    def _apply_cancel(self) -> None:
        if self._snooze_until is None:
            logger.info("no snooze to cancel")
            return
        logger.info("alarm RESUMED: %s (snooze cancelled by user)",
                    _name(self._snoozed_state or self.state))
        self._clear_snooze()
        self._refresh_safely(self.state, None)

    def _clear_snooze(self) -> None:
        self._snooze_until = None
        self._snoozed_state = None

    # -- live settings -------------------------------------------------------
    def _file_stamp(self) -> tuple[int, int] | None:
        if self._watch_file is None:
            return None
        try:
            info = self._watch_file.stat()
        except OSError:
            return None
        return (info.st_mtime_ns, info.st_size)

    def reload_settings(self) -> bool:
        """Re-read the settings. True if they changed and were applied.

        An invalid file is logged and ignored: the monitor keeps running with
        the settings it already has.
        """
        if self._settings_loader is None:
            return False
        try:
            new = self._settings_loader()
        except ConfigError as exc:
            logger.error("settings not reloaded, keeping the current ones: %s", exc)
            return False
        except Exception:  # noqa: BLE001 - never stop monitoring over this
            logger.exception("settings not reloaded")
            return False
        old = self._settings
        if new == old:
            return False
        self._settings = new
        if not self._interval_fixed:
            self._interval = new.check_interval
        if self._on_settings_changed is not None:
            try:
                self._on_settings_changed(new)
            except Exception:  # noqa: BLE001
                logger.exception("could not apply the new alarm settings")
        note = " (log_file changes need a restart)" if old.log_file != new.log_file else ""
        logger.info("settings reloaded: %s%s", describe_changes(old, new), note)
        return True

    def _check_settings_file(self) -> None:
        if self._watch_file is None or self._settings_loader is None:
            return
        stamp = self._file_stamp()
        if stamp == self._watch_stamp:
            return
        self._watch_stamp = stamp
        if self.reload_settings():
            self.check_once()        # show the effect straight away

    def tick(self) -> None:
        """Run between checks: handle requests and an expired snooze."""
        self._check_settings_file()
        if self._control_file is not None:
            command = read_command(self._control_file)
            if command is not None:
                self.submit(command)
        self.process_commands()
        if self._snooze_until is not None and self._clock() >= self._snooze_until:
            self.check_once()   # a fresh reading decides: resume or cancel

    # -- alarm output --------------------------------------------------------
    def _refresh_alarm(self, state: AlarmState,
                       status: BatteryStatus | None) -> None:
        """Make the alarm layer match `state`, honouring an active snooze."""
        if self._snooze_until is not None:
            if state is not self._snoozed_state:
                logger.info("snooze cancelled: %s",
                            self._snooze_end_reason(state, status))
                self._clear_snooze()
            elif self._clock() >= self._snooze_until:
                detail = (f"; battery at {status.percent:g}%" if status else "")
                logger.info("alarm RESUMED: %s (snooze ended and the problem "
                            "persists%s)", _name(state), detail)
                self._clear_snooze()
        target = (state if state.is_ringing and self._snooze_until is None
                  else AlarmState.IDLE)
        sync_alarm(self._alarm, self._audible, target)
        self._audible = target     # only after success, so a failed start retries

    def _refresh_safely(self, state: AlarmState,
                        status: BatteryStatus | None) -> None:
        try:
            self._refresh_alarm(state, status)
        except Exception:  # noqa: BLE001 - keep monitoring
            logger.exception("alarm start/stop failed")

    def _snooze_end_reason(self, state: AlarmState,
                           status: BatteryStatus | None) -> str:
        if state.is_ringing:
            return "the alarm condition changed"
        if status is None or self._snoozed_state is None:
            return "the alarm condition ended"
        return stop_reason(self._snoozed_state, status, self._settings)

    # -- one check -------------------------------------------------------
    def check_once(self) -> AlarmState:
        """Read, decide, update the alarm, log. Returns the new state.

        A failed or invalid reading is logged and ignored: the previous state
        (and a ringing alarm) is kept. If a snooze has run out and the battery
        cannot be read, the alarm resumes (better a possible false alarm than
        a silent one).
        """
        try:
            status = self._read()
        except Exception as exc:  # noqa: BLE001 - keep monitoring
            if not self._read_failing:
                self._read_failing = True
                logger.warning("cannot read battery (%s: %s); keeping current "
                               "state and retrying", type(exc).__name__, exc)
            self._refresh_safely(self.state, None)
            return self.state
        if self._read_failing:
            self._read_failing = False
            logger.info("battery readings recovered")

        previous = self.state
        s = self._settings
        try:
            new_state = decide(status.percent, status.is_charging, previous,
                               low_threshold=s.low_threshold,
                               rearm_above=s.rearm_above,
                               high_threshold=s.high_threshold,
                               rearm_below=s.rearm_below)
        except ValueError as exc:
            logger.error("ignoring invalid reading %r: %s", status, exc)
            return previous

        logger.debug("battery %g%%, charging=%s: %s -> %s", status.percent,
                     status.is_charging, previous.value, new_state.value)
        # Act first, then log: a "STARTED" line means the alarm really started
        # (anything watching the log, like a test, can then rely on that).
        self._refresh_safely(new_state, status)
        self._log_transition(previous, new_state, status)
        self.state = new_state
        return new_state

    def _log_transition(self, previous: AlarmState, new: AlarmState,
                        status: BatteryStatus) -> None:
        if new is previous:
            return
        if previous.is_ringing:
            logger.info("alarm STOPPED: %s (%s; battery at %g%%)",
                        _name(previous),
                        stop_reason(previous, status, self._settings),
                        status.percent)
        if new.is_ringing:
            logger.info("alarm STARTED: %s (%s)", _name(new),
                        start_reason(new, status, self._settings))

    # -- the loop --------------------------------------------------------
    def run(self, max_checks: int | None = None) -> None:
        """Check every interval until stopped (Ctrl+C, SIGTERM, request_stop).

        The alarm is always stopped on the way out. `max_checks` ends the loop
        after that many checks (used for simulations and tests).
        """
        s = self._settings
        logger.info("monitor started: checking every %gs (low alarm at or "
                    "below %g%%, high alarm at or above %g%% while charging; "
                    "snooze %s; volume %g%%)", self._interval, s.low_threshold,
                    s.high_threshold, _minutes_text(s.snooze_seconds), s.volume)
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
        """Sleep one interval in short slices, handling snooze requests and
        expiry between slices. True if stop was requested."""
        deadline = time.monotonic() + self._interval
        last_mono, last_wall = time.monotonic(), self._wall()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return self._stop.is_set()
            if self._stop.wait(min(config.SHUTDOWN_POLL_SECONDS, remaining)):
                return True
            now_mono, now_wall = time.monotonic(), self._wall()
            if self._woke_from_sleep(now_mono - last_mono, now_wall - last_wall):
                return False        # run() checks the battery straight away
            last_mono, last_wall = now_mono, now_wall
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - never let a tick end the loop
                logger.exception("error while handling controls")

    def _woke_from_sleep(self, mono_elapsed: float, wall_elapsed: float) -> bool:
        """Detect that the computer was suspended since the last step.

        We wait in 0.5 s steps. If a step took far longer than that, the
        process was frozen (sleep, hibernate). On Linux/macOS the monotonic
        clock does not count sleep but the wall clock does; on Windows both do.
        Either way, the gap tells us. Sleep time the monotonic clock missed is
        taken off a running snooze, so a snooze really lasts its length.
        """
        gap = max(mono_elapsed, wall_elapsed) - config.SHUTDOWN_POLL_SECONDS
        if gap <= config.WAKE_GAP_SECONDS:
            return False
        missed = max(0.0, wall_elapsed - mono_elapsed)
        if self._snooze_until is not None and missed > 0:
            self._snooze_until -= missed
        logger.info("computer was asleep for about %s; checking the battery now",
                    _duration_text(max(mono_elapsed, wall_elapsed)))
        return True

    def _shutdown(self) -> None:
        if self._audible.is_ringing:
            logger.info("alarm STOPPED: %s (monitor shutting down)",
                        _name(self._audible))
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


def _number(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{value}' is not a number")
    if not math.isfinite(number):
        raise argparse.ArgumentTypeError(f"'{value}' is not a finite number")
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


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Monitor the battery and sound an alarm.",
        epilog="Settings come from, in order of priority: these options, "
               "the config file (--config, or ~/.battery_alarm/config.ini), "
               "then the built-in defaults. See config.example.ini.")
    parser.add_argument("--config", metavar="FILE",
                        help="settings file (INI format)")
    parser.add_argument("--low", type=_number, metavar="PERCENT",
                        help="low alarm at or below this (default: 30)")
    parser.add_argument("--rearm-above", type=_number, metavar="PERCENT",
                        help="after the battery rises above the low level by "
                             "itself, re-arm only above this (default: 32)")
    parser.add_argument("--high", type=_number, metavar="PERCENT",
                        help="while charging, high alarm at or above this "
                             "(default: 80)")
    parser.add_argument("--rearm-below", type=_number, metavar="PERCENT",
                        help="after the high alarm stops, re-arm only below "
                             "this (default: 78)")
    parser.add_argument("--interval", type=_positive_float, metavar="SECONDS",
                        help="seconds between checks (default: 30)")
    parser.add_argument("--repeat", type=_number, metavar="SECONDS",
                        help="seconds between repeated alarm sounds (default: 5)")
    parser.add_argument("--snooze-minutes", type=_number, metavar="MINUTES",
                        help="default snooze length (default: 5)")
    parser.add_argument("--volume", type=_number, metavar="PERCENT",
                        help="alarm volume 0-100; 0 = silent (default: 100)")
    parser.add_argument("--log-file", metavar="PATH",
                        help=f"log file (default: {config.LOG_FILE})")
    parser.add_argument("--control-file", metavar="PATH",
                        help=argparse.SUPPRESS)
    parser.add_argument("--verbose", action="store_true",
                        help="also log every reading")
    parser.add_argument("--quiet", action="store_true",
                        help="no console output; log file only")
    parser.add_argument("--simulate", nargs="+", metavar="STEP",
                        help="use fake readings instead of the real battery: "
                             "percent, with trailing 'c' if charging "
                             "(e.g. 35 30 28 28c 31c 33c)")
    return parser


def main(argv: list[str] | None = None, alarm: Alarm | None = None,
         read_fn: Callable[[], BatteryStatus] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    max_checks = None
    if args.simulate:
        try:
            steps = [parse_step(token) for token in args.simulate]
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    overrides = {
        "low_threshold": args.low, "rearm_above": args.rearm_above,
        "high_threshold": args.high, "rearm_below": args.rearm_below,
        "check_interval": args.interval, "repeat_seconds": args.repeat,
        "snooze_minutes": args.snooze_minutes, "volume": args.volume,
        "log_file": args.log_file,
    }
    try:
        settings = load_settings(args.config, overrides)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if args.simulate:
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

    lock = None
    if not args.simulate:     # simulations may run next to a real monitor
        lock = InstanceLock(Path(config.LOCK_FILE).expanduser())
        try:
            lock.acquire()
        except AlreadyRunning as exc:
            print(f"Battery Alarm is already running ({exc}). Stop it first, or "
                  f"control it with `python -m battery_alarm.snooze`.",
                  file=sys.stderr)
            return 3
        except OSError as exc:        # e.g. read-only home: run without a lock
            print(f"Warning: cannot write the lock file ({exc}); continuing "
                  f"without single-instance protection.", file=sys.stderr)
            lock = None

    control_file = Path(args.control_file or config.CONTROL_FILE).expanduser()
    log_path = setup_logging(settings.log_file or config.LOG_FILE, args.verbose,
                             console=not args.quiet)
    previous_handlers: list = []
    try:
        if log_path:
            logger.info("logging to %s", log_path)
        clear_command(control_file)   # drop a request left from an earlier run
        the_alarm = alarm if alarm is not None else build_alarm(settings)
        monitor = Monitor(
            the_alarm, read_fn=read_fn, settings=settings,
            control_file=control_file,
            settings_loader=lambda: load_settings(args.config, overrides),
            watch_file=Path(args.config or config.CONFIG_FILE).expanduser(),
            on_settings_changed=lambda new: configure_alarm(the_alarm, new))
        previous_handlers = _install_signal_handlers(monitor)
        if sys.stdin is not None and sys.stdin.isatty():
            start_keyboard_thread(monitor.submit)
            logger.info("keys (then press Enter): %s", KEY_HELP)
        monitor.run(max_checks=max_checks)
    finally:
        for sig, old in previous_handlers:
            signal.signal(sig, old)
        shutdown_logging()
        if lock is not None:
            lock.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
