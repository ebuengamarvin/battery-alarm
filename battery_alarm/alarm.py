"""Phase 3: alarm output (desktop notification + repeating sound).

This module knows how to make noise. It does NOT know about battery
percentages or thresholds; it is told to start(kind) or stop().

Only OS built-ins are used (no extra Python packages):

    Linux    notify-send (notification), paplay / canberra-gtk-play (sound)
    macOS    osascript (notification), afplay (sound)
    Windows  PowerShell balloon tip (notification), winsound (sound)

If an OS tool is missing or fails, we fall back to a console message and the
terminal bell, so the alarm is never completely silent. A failure never
raises into the caller.

The repeating alarm runs in a daemon thread, so the main loop never blocks.
"""
from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from enum import Enum
from typing import Callable, Protocol

from . import config

logger = logging.getLogger(__name__)


class AlarmKind(Enum):
    LOW = "low"    # battery low, not charging  -> plug the charger in
    HIGH = "high"  # battery high, charging     -> unplug the charger


class Alarm(Protocol):
    """What the rest of the program needs from an alarm (easy to mock)."""

    @property
    def is_running(self) -> bool: ...

    @property
    def kind(self) -> AlarmKind | None: ...

    def start(self, kind: AlarmKind) -> None: ...

    def stop(self) -> None: ...


# --------------------------------------------------------------------------
# Text
# --------------------------------------------------------------------------
def alarm_text(kind: AlarmKind, low: float | None = None,
               high: float | None = None) -> tuple[str, str]:
    """Return (title, message) for a notification.

    `low` / `high` are the configured thresholds (default: config.py).
    """
    low = config.LOW_THRESHOLD_PERCENT if low is None else low
    high = config.HIGH_THRESHOLD_PERCENT if high is None else high
    if kind is AlarmKind.LOW:
        return ("Battery low",
                f"Battery is at or below {low:g}% and not charging. "
                f"Plug in the charger.")
    return ("Battery high",
            f"Battery has reached {high:g}% while charging. "
            f"Unplug the charger.")


# --------------------------------------------------------------------------
# Command builders (pure: easy to test for every OS from any OS)
# --------------------------------------------------------------------------
_LINUX_SOUNDS = {
    AlarmKind.LOW: ("alarm-clock-elapsed",
                    "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"),
    AlarmKind.HIGH: ("complete",
                     "/usr/share/sounds/freedesktop/stereo/complete.oga"),
}
_MAC_SOUNDS = {
    AlarmKind.LOW: "/System/Library/Sounds/Sosumi.aiff",
    AlarmKind.HIGH: "/System/Library/Sounds/Glass.aiff",
}


def _applescript_quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _powershell_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def build_notify_command(system: str, kind: AlarmKind, title: str, message: str,
                         which: Callable[[str], str | None] = shutil.which
                         ) -> list[str] | None:
    """Command that shows a desktop notification, or None if unavailable."""
    if system == "Linux":
        exe = which("notify-send")
        if not exe:
            return None
        urgency = "critical" if kind is AlarmKind.LOW else "normal"
        return [exe, "-a", "Battery Alarm", "-u", urgency, "-t", "10000",
                title, message]
    if system == "Darwin":
        exe = which("osascript")
        if not exe:
            return None
        script = (f"display notification {_applescript_quote(message)} "
                  f"with title {_applescript_quote(title)}")
        return [exe, "-e", script]
    if system == "Windows":
        exe = which("powershell")
        if not exe:
            return None
        script = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "Add-Type -AssemblyName System.Drawing;"
            "$n = New-Object System.Windows.Forms.NotifyIcon;"
            "$n.Icon = [System.Drawing.SystemIcons]::Warning;"
            "$n.Visible = $true;"
            f"$n.ShowBalloonTip(10000, {_powershell_quote(title)}, "
            f"{_powershell_quote(message)}, "
            "[System.Windows.Forms.ToolTipIcon]::Warning);"
            "Start-Sleep -Seconds 10;"
            "$n.Dispose()"
        )
        return [exe, "-NoProfile", "-NonInteractive", "-Command", script]
    return None


def build_sound_command(system: str, kind: AlarmKind,
                        which: Callable[[str], str | None] = shutil.which,
                        exists: Callable[[str], bool] = os.path.exists,
                        volume: float = 100.0) -> list[str] | None:
    """Command that plays one alert sound, or None if unavailable.

    `volume` is 0-100 (percent). It is applied for paplay (Linux) and afplay
    (macOS). canberra-gtk-play and Windows beeps have no volume option here.
    Windows returns None because it plays in-process with winsound.
    """
    fraction = max(0.0, min(100.0, volume)) / 100.0
    if system == "Linux":
        event_id, path = _LINUX_SOUNDS[kind]
        paplay = which("paplay")
        if paplay and exists(path):
            # paplay takes a linear volume: 0 = silent, 65536 = 100%
            return [paplay, f"--volume={round(fraction * 65536)}", path]
        canberra = which("canberra-gtk-play")
        if canberra:
            return [canberra, "-i", event_id]
        return None
    if system == "Darwin":
        path = _MAC_SOUNDS[kind]
        afplay = which("afplay")
        if afplay and exists(path):
            return [afplay, "-v", f"{fraction:g}", path]
        return None
    return None


# --------------------------------------------------------------------------
# Default backends (do the real work; never raise)
# --------------------------------------------------------------------------
_warned: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    """Log a failure once, so a 5-second repeat does not flood the log."""
    if key not in _warned:
        _warned.add(key)
        logger.warning(message)


def _run(cmd: list[str], timeout: float | None = None) -> bool:
    """Run an OS command quietly. Returns True on success, never raises."""
    timeout = config.COMMAND_TIMEOUT_SECONDS if timeout is None else timeout
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        result = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=timeout,
                                check=False, **kwargs)
    except (OSError, subprocess.SubprocessError) as exc:
        _warn_once(f"run:{cmd[0]}", f"'{cmd[0]}' failed: {exc}")
        return False
    if result.returncode != 0:
        _warn_once(f"rc:{cmd[0]}", f"'{cmd[0]}' exited with code {result.returncode}")
        return False
    return True


def _play_windows(kind: AlarmKind) -> bool:
    try:
        import winsound  # standard library, Windows only
    except ImportError:
        return False
    try:
        if kind is AlarmKind.LOW:
            winsound.Beep(1000, 300)
            winsound.Beep(1000, 300)
        else:
            winsound.Beep(600, 250)
        return True
    except (RuntimeError, OSError) as exc:
        _warn_once("winsound", f"winsound failed: {exc}")
        return False


def _terminal_bell() -> None:
    # Under pythonw.exe (Windows background) there is no stdout at all.
    if sys.stdout is None:
        return
    try:
        sys.stdout.write("\a")
        sys.stdout.flush()
    except (OSError, ValueError):
        pass


def play_sound(kind: AlarmKind, system: str | None = None,
               volume: float = 100.0) -> None:
    """Play one alert sound (blocks until it finishes). Falls back to a bell.

    volume 0 mutes the sound completely (the notification is still shown).
    """
    if volume <= 0:
        return
    system = system or platform.system()
    if system == "Windows":
        if _play_windows(kind):
            return
    else:
        cmd = build_sound_command(system, kind, volume=volume)
        if cmd and _run(cmd):
            return
    _terminal_bell()


def _console_notice(title: str, message: str) -> None:
    if sys.stderr is None:      # no console (background process)
        return
    try:
        print(f"[BATTERY ALARM] {title}: {message}", file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


def _notify_worker(cmd: list[str] | None, title: str, message: str) -> None:
    if cmd is None or not _run(cmd):
        _console_notice(title, message)


def send_notification(kind: AlarmKind, system: str | None = None,
                      low: float | None = None,
                      high: float | None = None) -> None:
    """Show a desktop notification without blocking.

    The OS command runs in its own short-lived thread (the Windows balloon
    helper stays alive for ~10 s and must not delay the sound loop).
    """
    system = system or platform.system()
    title, message = alarm_text(kind, low, high)
    cmd = build_notify_command(system, kind, title, message)
    threading.Thread(target=_notify_worker, args=(cmd, title, message),
                     daemon=True).start()


# --------------------------------------------------------------------------
# The repeating alarm
# --------------------------------------------------------------------------
class RepeatingAlarm:
    """Notifies on start, repeats the sound every `repeat_seconds` until stop().

    - start() and stop() return quickly; the sound loop runs in a daemon thread.
    - start(same kind) while running is a no-op; start(other kind) switches.
    - stop() when nothing is running is a no-op.
    - Errors inside the sound/notify functions are logged and never stop the loop.
    """

    def __init__(self,
                 sound_fn: Callable[[AlarmKind], None] = play_sound,
                 notify_fn: Callable[[AlarmKind], None] = send_notification,
                 repeat_seconds: float | None = None,
                 notify_repeat_seconds: float | None = None) -> None:
        self._sound_fn = sound_fn
        self._notify_fn = notify_fn
        self._repeat = (config.ALARM_REPEAT_SECONDS
                        if repeat_seconds is None else repeat_seconds)
        self._notify_repeat = (config.NOTIFICATION_REPEAT_SECONDS
                               if notify_repeat_seconds is None
                               else notify_repeat_seconds)
        if self._repeat <= 0 or self._notify_repeat <= 0:
            raise ValueError("repeat intervals must be greater than 0")
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self._kind: AlarmKind | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def kind(self) -> AlarmKind | None:
        return self._kind if self.is_running else None

    def reconfigure(self,
                    sound_fn: Callable[[AlarmKind], None] | None = None,
                    notify_fn: Callable[[AlarmKind], None] | None = None,
                    repeat_seconds: float | None = None,
                    notify_repeat_seconds: float | None = None) -> None:
        """Change sound, notification or timing, even while ringing.

        Takes effect at the next sound/notification. Arguments left as None
        keep their current value. ValueError if an interval is not positive.
        """
        if ((repeat_seconds is not None and repeat_seconds <= 0)
                or (notify_repeat_seconds is not None and notify_repeat_seconds <= 0)):
            raise ValueError("repeat intervals must be greater than 0")
        if sound_fn is not None:
            self._sound_fn = sound_fn
        if notify_fn is not None:
            self._notify_fn = notify_fn
        if repeat_seconds is not None:
            self._repeat = repeat_seconds
        if notify_repeat_seconds is not None:
            self._notify_repeat = notify_repeat_seconds

    def start(self, kind: AlarmKind) -> None:
        with self._lock:
            if self.is_running and self._kind is kind:
                return
            self._stop_locked()
            self._stop_event = threading.Event()
            self._kind = kind
            self._thread = threading.Thread(
                target=self._loop, args=(kind, self._stop_event),
                name="battery-alarm", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        thread = self._thread
        # is_alive() is False for a thread that was created but never started
        # (Ctrl+C can arrive between creating and starting it); join() would
        # raise "cannot join thread before it is started".
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._thread = None
        self._stop_event = None
        self._kind = None

    def _loop(self, kind: AlarmKind, stop_event: threading.Event) -> None:
        next_notify = 0.0
        while not stop_event.is_set():
            now = time.monotonic()
            if now >= next_notify:
                self._safe(self._notify_fn, kind)
                next_notify = now + self._notify_repeat
            if stop_event.is_set():
                break
            self._safe(self._sound_fn, kind)
            # wait() returns True the moment stop() is called: instant shutdown
            if stop_event.wait(self._repeat):
                break

    @staticmethod
    def _safe(fn: Callable[[AlarmKind], None], kind: AlarmKind) -> None:
        try:
            fn(kind)
        except Exception:  # noqa: BLE001 - an alarm must never crash the app
            logger.exception("alarm output function failed")
