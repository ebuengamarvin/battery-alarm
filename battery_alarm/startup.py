"""One click to start Battery Alarm every time you log in (Linux, macOS, Windows).

    python -m battery_alarm.startup status
    python -m battery_alarm.startup enable      # register, and start it now
    python -m battery_alarm.startup disable     # unregister
    python -m battery_alarm.startup start       # start the monitor now
    python -m battery_alarm.startup stop        # ask the running monitor to quit

The settings window has the same thing as a checkbox on its Startup tab.

What "enable" does on each system (everything is per-user: no administrator
rights are needed, and it never touches anything outside your own account):

    Linux    writes ~/.config/autostart/battery-alarm.desktop
             (works on GNOME, KDE, XFCE...; it runs inside your desktop session,
             which is what notifications and sound need)
    macOS    writes ~/Library/LaunchAgents/com.batteryalarm.monitor.plist and
             loads it with `launchctl bootstrap`, which also starts it now
    Windows  adds a "BatteryAlarm" value under
             HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Run

`disable` removes exactly that, and nothing else. The more elaborate
`python -m battery_alarm.service` files (systemd, Task Scheduler) still exist
for people who want them; they are separate.
"""
from __future__ import annotations

import argparse
import os
import plistlib
import platform
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Callable, Sequence

from . import config
from .control import Command, write_command
from .instance import running_monitor_pid
from .service import (
    LABEL, default_path, launch_command, render_autostart_desktop,
    render_launchd_plist,
)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = "BatteryAlarm"
RUN_VALUE_LIMIT = 255          # Windows documents ~260 characters for a Run command
START_CHECK_SECONDS = 1.5      # how long to watch a freshly started monitor
EXIT_REASONS = {
    1: "no battery was found on this computer, so there is nothing to watch",
    2: "its settings are not valid (open the settings window to see what is wrong)",
    3: "another monitor is already running",
}
SUPPORTED = ("Linux", "Darwin", "Windows")
_TARGETS = {"Linux": "autostart", "Darwin": "launchd", "Windows": "windows"}
_NAMES = {"Linux": "Linux autostart entry", "Darwin": "macOS LaunchAgent",
          "Windows": "Windows startup registry entry"}


@dataclass(frozen=True)
class StartupStatus:
    supported: bool
    registered: bool = False
    mechanism: str = ""             # human name of what is used on this system
    location: str = ""              # file or registry key
    stale: bool = False             # registered, but the program is no longer there
    monitor_pid: int | None = None  # a monitor running right now
    notes: tuple[str, ...] = ()

    def lines(self) -> list[str]:
        """The status as plain-language lines (used by the command line)."""
        if not self.supported:
            return ["Starting at login is not supported on this system."]
        out = [f"Start at login: {'ON' if self.registered else 'OFF'}"
               f"  ({self.mechanism}: {self.location})"]
        if self.stale:
            out.append("  Warning: the program it points at is gone. Run "
                       "`startup enable` again to repair it.")
        out.append(f"Monitor: running (PID {self.monitor_pid})" if self.monitor_pid
                   else "Monitor: not running")
        out += [f"  {note}" for note in self.notes]
        return out


@dataclass(frozen=True)
class StartupResult:
    ok: bool
    message: str


def _spawn(command: Sequence[str]) -> subprocess.Popen:
    """Start `command` detached from this program (it must outlive the window)."""
    kwargs: dict = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, close_fds=True)
    if sys.platform == "win32":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        kwargs["creationflags"] = 0x00000008 | 0x00000200
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(list(command), **kwargs)


def _run(command: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(command), capture_output=True, text=True, timeout=20)


def _first_word(command_line: str) -> str:
    """First program in a Windows command line ("C:\\a b\\x.exe" arg -> C:\\a b\\x.exe)."""
    text = command_line.strip()
    if text.startswith('"'):
        end = text.find('"', 1)
        return text[1:end] if end > 0 else text[1:]
    return text.split(" ", 1)[0]


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def stop_monitor(control_file: str | Path | None = None,
                 lock_file: str | Path | None = None, timeout: float = 5.0,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> StartupResult:
    """Ask the running monitor to quit and wait until it has."""
    lock = Path(lock_file or config.LOCK_FILE).expanduser()
    pid = running_monitor_pid(lock)
    if pid is None:
        return StartupResult(True, "No monitor is running.")
    try:
        write_command(Path(control_file or config.CONTROL_FILE).expanduser(),
                      Command("stop"))
    except OSError as exc:
        return StartupResult(False, f"Could not send the stop request: {exc}")
    deadline = clock() + timeout
    while clock() < deadline:
        if running_monitor_pid(lock) is None:
            return StartupResult(True, f"The monitor (PID {pid}) was stopped.")
        sleep(0.1)
    return StartupResult(False, f"The monitor (PID {pid}) did not stop within "
                                f"{timeout:g} seconds.")


class StartupManager:
    """Register / unregister / inspect the start-at-login entry.

    Everything outside the user's files (running programs, `launchctl`, the
    Windows registry) goes through arguments, so each system's logic can be
    tested on any system.
    """

    def __init__(self, *, system: str | None = None, home: Path | None = None,
                 executable: str | None = None, script: str | None = None,
                 frozen: bool | None = None, uid: int | None = None,
                 runner: Callable[[Sequence[str]], subprocess.CompletedProcess] = _run,
                 spawn: Callable[[Sequence[str]], object] = _spawn,
                 running_pid: Callable[[], int | None] | None = None,
                 stop_fn: Callable[[], StartupResult] | None = None,
                 winreg=None, exists: Callable[[str], bool] = os.path.exists,
                 settle: Callable[[float], None] = time.sleep) -> None:
        self.system = system or platform.system()
        self.home = Path(home) if home else Path.home()
        self.executable = executable or sys.executable
        self.script = script
        self.frozen = getattr(sys, "frozen", False) if frozen is None else frozen
        self._uid = uid
        self._runner = runner
        self._spawn = spawn
        self._running_pid = running_pid or (
            lambda: running_monitor_pid(Path(config.LOCK_FILE).expanduser()))
        self._stop = stop_fn or stop_monitor
        self._winreg = winreg
        self._exists = exists
        self._settle = settle

    # ------------------------------------------------------------ helpers
    @property
    def supported(self) -> bool:
        return self.system in SUPPORTED

    @property
    def mechanism(self) -> str:
        return _NAMES.get(self.system, "")

    def command(self, extra_args: Sequence[str] = ()) -> list[str]:
        """The command that will run at login."""
        extra = list(extra_args)
        if self.system == "Windows" and self.frozen:
            name = PureWindowsPath(self.executable).name.lower()
            if name.startswith("battery-alarm-settings"):
                return [self.executable, "monitor", *extra]
            # The console build would open a black window at every login. The
            # settings program has no console and can run the monitor too.
            sibling = str(PureWindowsPath(self.executable).with_name(
                "battery-alarm-settings.exe"))
            if self._exists(sibling):
                return [sibling, "monitor", *extra]
        return launch_command(_TARGETS[self.system], self.executable, self.script,
                              self.frozen, extra)

    def _uid_value(self) -> int:
        return self._uid if self._uid is not None else os.getuid()

    def _registry(self):
        if self._winreg is not None:
            return self._winreg
        import winreg                      # only exists on Windows
        return winreg

    def _start_now(self, command: Sequence[str]) -> tuple[bool, str]:
        """Start the monitor. Returns (worked, plain-language message)."""
        pid = self._running_pid()
        if pid:
            return True, f"The monitor was already running (PID {pid})."
        try:
            process = self._spawn(command)
        except OSError as exc:
            return False, (f"Could not start it now ({exc}); it will start at "
                           f"your next login.")
        # Watch it briefly: a monitor that quits at once (no battery, bad
        # settings...) must not be reported as "running".
        poll = getattr(process, "poll", None)
        if poll is not None:
            waited = 0.0
            while waited < START_CHECK_SECONDS:
                self._settle(0.1)
                waited += 0.1
                code = poll()
                if code is None:
                    continue
                if code == 0:
                    return True, "It started and finished straight away."
                if code == 3:
                    return True, "Another monitor is already running."
                reason = EXIT_REASONS.get(
                    code, f"it exited with code {code}; run `battery-alarm "
                          f"monitor` in a terminal to see why")
                return False, f"It was started but stopped straight away: {reason}."
        return True, "It is running now."

    # ------------------------------------------------------------ status
    def status(self) -> StartupStatus:
        if not self.supported:
            return StartupStatus(supported=False)
        pid = self._running_pid()
        try:
            if self.system == "Linux":
                return self._status_linux(pid)
            if self.system == "Darwin":
                return self._status_macos(pid)
            return self._status_windows(pid)
        except OSError as exc:
            return StartupStatus(True, mechanism=self.mechanism, monitor_pid=pid,
                                 notes=(f"Could not check: {exc}",))

    def _status_linux(self, pid) -> StartupStatus:
        path = default_path("autostart", self.home)
        notes = []
        if default_path("systemd", self.home).exists():
            notes.append("A systemd service file (battery-alarm.service) also exists; "
                         "if it is enabled the monitor is started twice and the "
                         "second copy quietly exits.")
        if not path.exists():
            return StartupStatus(True, False, self.mechanism, str(path),
                                 monitor_pid=pid, notes=tuple(notes))
        stale = False
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Exec="):
                try:
                    program = shlex.split(line[5:])[0]
                except (ValueError, IndexError):
                    break
                stale = not self._exists(program)
                break
        return StartupStatus(True, True, self.mechanism, str(path), stale, pid,
                             tuple(notes))

    def _status_macos(self, pid) -> StartupStatus:
        path = default_path("launchd", self.home)
        if not path.exists():
            return StartupStatus(True, False, self.mechanism, str(path), monitor_pid=pid)
        stale = False
        try:
            program = plistlib.loads(path.read_bytes())["ProgramArguments"][0]
            stale = not self._exists(program)
        except (ValueError, KeyError, IndexError, plistlib.InvalidFileException):
            stale = True
        notes = []
        try:
            loaded = self._runner(["launchctl", "print",
                                   f"gui/{self._uid_value()}/{LABEL}"]).returncode == 0
            notes.append("Loaded in launchd." if loaded else
                         "Not loaded in launchd yet: it starts at your next login.")
        except (OSError, subprocess.SubprocessError):
            pass
        return StartupStatus(True, True, self.mechanism, str(path), stale, pid,
                             tuple(notes))

    def _status_windows(self, pid) -> StartupStatus:
        winreg = self._registry()
        location = f"HKEY_CURRENT_USER\\{RUN_KEY}\\{VALUE_NAME}"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_READ) as key:
                value, _ = winreg.QueryValueEx(key, VALUE_NAME)
        except FileNotFoundError:
            return StartupStatus(True, False, self.mechanism, location, monitor_pid=pid)
        notes = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0,
                                winreg.KEY_READ) as key:
                data, _ = winreg.QueryValueEx(key, VALUE_NAME)
            if data and data[0] & 1:          # odd first byte = turned off
                notes.append("Windows has this turned off in Task Manager > Startup "
                             "apps. Turn it on there, or run enable again.")
        except FileNotFoundError:
            pass
        stale = not self._exists(_first_word(value))
        return StartupStatus(True, True, self.mechanism, location, stale, pid,
                             tuple(notes))

    # ------------------------------------------------------------ enable
    def enable(self, extra_args: Sequence[str] = (),
               start_now: bool = True) -> StartupResult:
        """Register Battery Alarm to start at login (and start it now)."""
        if not self.supported:
            return StartupResult(False, f"Starting at login is not supported on "
                                        f"{self.system}.")
        command = self.command(extra_args)
        try:
            if self.system == "Linux":
                return self._enable_linux(command, start_now)
            if self.system == "Darwin":
                return self._enable_macos(command, start_now)
            return self._enable_windows(command, start_now)
        except OSError as exc:
            return StartupResult(False, f"Could not register it: {exc}")

    def _enable_linux(self, command, start_now) -> StartupResult:
        path = default_path("autostart", self.home)
        _write_atomic(path, render_autostart_desktop(command))
        message = "Registered: Battery Alarm will start every time you log in."
        if start_now:
            message += " " + self._start_now(command)[1]
        return StartupResult(True, message)

    def _enable_macos(self, command, start_now) -> StartupResult:
        path = default_path("launchd", self.home)
        log = self.home / ".battery_alarm" / "launchd.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(path, render_launchd_plist(command, str(log)))
        message = "Registered: Battery Alarm will start every time you log in."
        if not start_now:
            return StartupResult(True, message)
        domain = f"gui/{self._uid_value()}"
        if self._running_pid():
            self._stop()                       # launchd should own the running copy
        try:
            self._runner(["launchctl", "bootout", f"{domain}/{LABEL}"])   # may not be loaded
            result = self._runner(["launchctl", "bootstrap", domain, str(path)])
        except (OSError, subprocess.SubprocessError) as exc:
            return StartupResult(True, f"{message} Could not start it now ({exc}).")
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip() or f"code {result.returncode}"
            return StartupResult(True, f"{message} Could not start it now "
                                       f"(launchctl: {detail}).")
        return StartupResult(True, message + " It is running now.")

    def _enable_windows(self, command, start_now) -> StartupResult:
        winreg = self._registry()
        command_line = subprocess.list2cmdline(command)
        if len(command_line) > RUN_VALUE_LIMIT:
            return StartupResult(
                False, f"The start-up command is {len(command_line)} characters long "
                       f"but Windows allows at most {RUN_VALUE_LIMIT} there. Move the "
                       f"program to a shorter folder (for example C:\\BatteryAlarm) "
                       f"and try again.")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command_line)
        try:                                   # undo "turned off in Task Manager"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass
        message = "Registered: Battery Alarm will start every time you log in."
        if start_now:
            message += " " + self._start_now(command)[1]
        if (self.frozen and PureWindowsPath(command[0]).name.lower()
                == "battery-alarm.exe"):
            message += (" Note: this is the console build, so a console window "
                        "will open at each login. Put battery-alarm-settings.exe "
                        "next to it and enable again to avoid that.")
        return StartupResult(True, message)

    # ------------------------------------------------------------ disable
    def disable(self) -> StartupResult:
        """Remove the start-at-login entry (a running monitor keeps running)."""
        if not self.supported:
            return StartupResult(False, f"Starting at login is not supported on "
                                        f"{self.system}.")
        note = (" A monitor that is already running keeps running; use Stop "
                "monitor to quit it.")
        try:
            if self.system == "Linux":
                path = default_path("autostart", self.home)
                existed = path.exists()
                path.unlink(missing_ok=True)
            elif self.system == "Darwin":
                path = default_path("launchd", self.home)
                existed = path.exists()
                try:
                    self._runner(["launchctl", "bootout",
                                  f"gui/{self._uid_value()}/{LABEL}"])
                    note = ""                  # bootout also stops the agent
                except (OSError, subprocess.SubprocessError):
                    pass
                path.unlink(missing_ok=True)
            else:
                winreg = self._registry()
                existed = True
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                        winreg.KEY_SET_VALUE) as key:
                        winreg.DeleteValue(key, VALUE_NAME)
                except FileNotFoundError:
                    existed = False
        except OSError as exc:
            return StartupResult(False, f"Could not remove it: {exc}")
        if not existed:
            return StartupResult(True, "It was not registered, so nothing changed.")
        return StartupResult(True, "Removed: Battery Alarm will no longer start "
                                   "when you log in." + note)

    # ------------------------------------------------------------ run / stop
    def start_now(self, extra_args: Sequence[str] = ()) -> StartupResult:
        """Start the monitor now (without registering anything)."""
        if not self.supported:
            return StartupResult(False, f"Not supported on {self.system}.")
        worked, message = self._start_now(self.command(extra_args))
        return StartupResult(worked, message)

    def stop_monitor(self) -> StartupResult:
        return self._stop()


# ------------------------------------------------------------------ CLI
def main(argv: list[str] | None = None, manager: StartupManager | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="battery_alarm.startup",
        description="Start Battery Alarm automatically when you log in.",
        epilog="Options for the monitor go after `--`, e.g. "
               "`startup enable -- --interval 20`.")
    parser.add_argument("action", choices=("status", "enable", "disable", "start", "stop"))
    parser.add_argument("--no-start", action="store_true",
                        help="with enable: register only, do not start it now")
    own = list(sys.argv[1:] if argv is None else argv)
    extra: list[str] = []
    if "--" in own:
        split = own.index("--")
        own, extra = own[:split], own[split + 1:]
    args = parser.parse_args(own)
    manager = manager or StartupManager()

    if args.action == "status":
        print("\n".join(manager.status().lines()))
        return 0
    if args.action == "enable":
        result = manager.enable(extra, start_now=not args.no_start)
    elif args.action == "disable":
        result = manager.disable()
    elif args.action == "start":
        result = manager.start_now(extra)
    else:
        result = manager.stop_monitor()
    print(result.message, file=sys.stdout if result.ok else sys.stderr)
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
