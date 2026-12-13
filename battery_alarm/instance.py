"""Phase 6: make sure only one monitor runs at a time.

Two monitors (say one started by hand and one at login) would both ring and
fight over snooze requests. The first one writes its process id to a lock
file; a second one sees it and exits with a clear message.

A leftover file from a crash, a power cut or `kill -9` is detected: the lock is
only honoured if that process id belongs to a live Battery Alarm process.
"""
from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath

import psutil


class AlreadyRunning(RuntimeError):
    """Another monitor holds the lock. `pid` is its process id (if known)."""

    def __init__(self, pid: int | None) -> None:
        super().__init__(f"PID {pid}" if pid else "another instance")
        self.pid = pid


def looks_like_battery_alarm(name: str, cmdline: list[str]) -> bool:
    """Is this process name + command line a Battery Alarm process?

    Matches (exactly, not by substring, because the project folder itself is
    usually called "battery-alarm" and ends up inside every venv path):
      - the packaged executable           name starts with "battery-alarm"
      - `python -m battery_alarm[.x]`     an arg "-m" followed by battery_alarm...
      - `python run_battery_alarm.py ...` a script with exactly that file name
    """
    if name.lower().startswith("battery-alarm"):
        return True
    for index, arg in enumerate(cmdline):
        # PureWindowsPath understands both "/" and "\\" separators
        if PureWindowsPath(arg).name.lower() == "run_battery_alarm.py":
            return True
        if arg == "-m" and index + 1 < len(cmdline):
            module = cmdline[index + 1]
            if module == "battery_alarm" or module.startswith("battery_alarm."):
                return True
    return False


def _is_battery_alarm_process(pid: int) -> bool:
    """True if `pid` is a live Battery Alarm process (guards against a reused
    process id). If we cannot tell, assume it is running (the safe choice)."""
    try:
        if not psutil.pid_exists(pid):
            return False
        process = psutil.Process(pid)
        if process.status() == psutil.STATUS_ZOMBIE:
            return False
        name, cmdline = process.name(), process.cmdline()
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError):
        return True
    return looks_like_battery_alarm(name, cmdline)


class InstanceLock:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._held = False

    def _read_pid(self) -> int | None:
        try:
            return int(self.path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None

    def acquire(self) -> None:
        """Take the lock or raise AlreadyRunning. OSError if the file cannot
        be written at all."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(3):
            try:
                # O_EXCL makes "create the file" atomic: only one process wins.
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                pid = self._read_pid()
                if (pid is not None and pid != os.getpid()
                        and _is_battery_alarm_process(pid)):
                    raise AlreadyRunning(pid) from None
                try:                      # stale: crashed run, or not ours
                    self.path.unlink()
                except FileNotFoundError:
                    pass
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))
            self._held = True
            return
        raise AlreadyRunning(None)

    def release(self) -> None:
        if not self._held:
            return
        self._held = False
        if self._read_pid() == os.getpid():
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass

    def __enter__(self) -> "InstanceLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def running_monitor_pid(path: str | Path) -> int | None:
    """Process id of the monitor holding the lock file, or None (used by the
    settings window to show whether a monitor is running)."""
    pid = InstanceLock(path)._read_pid()
    if pid is not None and _is_battery_alarm_process(pid):
        return pid
    return None
