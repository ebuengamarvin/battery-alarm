"""The Battery Alarm settings window.

Open it with any of:
    python -m battery_alarm.gui
    python run_battery_alarm.py settings
    battery-alarm-settings            (the packaged executable)

Set when the low and the full-battery alarms ring, the volume, and the timing.
"Save" writes the settings file; a running monitor applies it within about a
second. The Startup tab registers Battery Alarm to start when you log in (one
click, nothing to save) and can start or stop the monitor. All the rules live in
settings_form.py / settings.py / startup.py; this file is only the window.

Needs Tkinter (part of Python). On Ubuntu/Debian: sudo apt install python3-tk
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable

try:                                  # Tkinter is optional: only this window needs it
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError:                   # pragma: no cover - depends on the machine
    tk = None                         # type: ignore[assignment]
    ttk = None                        # type: ignore[assignment]
    messagebox = None                 # type: ignore[assignment]

from . import config
from .alarm import Alarm, AlarmKind
from .battery import BatteryStatus, NoBatteryError, read_battery
from .instance import running_monitor_pid
from .monitor import build_alarm
from .settings import ConfigError, Settings, load_settings, save_settings
from .startup import StartupManager, StartupResult
from .settings_form import (
    FIELDS, LABELS, form_from_settings, settings_from_form, summary_lines, zones,
)

TITLE = "Battery Alarm Settings"
POLL_MS = 2000

ZONE_COLORS = {"low": "#e57373", "low_buffer": "#ffcc80", "normal": "#a5d6a7",
               "high_buffer": "#fff59d", "high": "#90caf9"}
ZONE_NAMES = {"low": "Low alarm", "normal": "Normal", "high": "Full alarm"}

TK_MISSING = ("The settings window needs Tkinter, which is not installed.\n"
              "On Ubuntu/Debian: sudo apt install python3-tk\n"
              "(Windows and macOS Python installers include it.)")


class SettingsWindow:
    """Builds the window inside `root` and keeps it in sync with the settings."""

    def __init__(self, root: "tk.Misc", config_path: str | Path | None = None,
                 read_battery_fn: Callable[[], BatteryStatus] = read_battery,
                 monitor_pid_fn: Callable[[], int | None] | None = None,
                 alarm_factory: Callable[[Settings], Alarm] = build_alarm,
                 confirm_fn: Callable[[str, str], bool | None] | None = None,
                 test_seconds: float = 4.0, poll: bool = True,
                 startup_manager: StartupManager | None = None) -> None:
        self.root = root
        self.path = Path(config_path or config.CONFIG_FILE).expanduser()
        self._read_battery = read_battery_fn
        self._monitor_pid = monitor_pid_fn or (
            lambda: running_monitor_pid(Path(config.LOCK_FILE).expanduser()))
        self._alarm_factory = alarm_factory
        self._confirm = confirm_fn or (
            lambda title, text: messagebox.askyesnocancel(title, text))
        self._test_ms = int(test_seconds * 1000)
        self._startup = startup_manager or StartupManager()

        self.vars: dict[str, tk.StringVar] = {}
        self._widgets: dict[str, tuple] = {}
        self._syncing = False
        self._loading = False
        self._test_alarm: Alarm | None = None
        self._test_after: str | None = None
        self._poll_after: str | None = None
        self._battery: BatteryStatus | None = None
        self._battery_error: str | None = None
        self.current: Settings | None = None       # what the fields say now (None = invalid)
        self.saved: Settings | None = None         # what is in the file
        self._base = Settings()                    # settings the window does not edit

        self._build()
        self._load_from_file()
        self.refresh_startup()
        if poll:
            self._poll()

    # ------------------------------------------------------------ building
    def _build(self) -> None:
        root = self.root
        root.title(TITLE)
        try:
            style = ttk.Style(root)
            if "clam" in style.theme_names() and root.tk.call(
                    "tk", "windowingsystem") == "x11":
                style.theme_use("clam")
        except tk.TclError:
            pass
        outer = ttk.Frame(root, padding=(12, 10))
        outer.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        wrap = 560

        self.status_var = tk.StringVar()
        ttk.Label(outer, textvariable=self.status_var, wraplength=wrap).grid(
            row=0, column=0, sticky="w")

        self.canvas = tk.Canvas(outer, height=78, highlightthickness=0,
                                bg=ttk.Style(root).lookup("TFrame", "background") or "#f0f0f0")
        self.canvas.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.canvas.bind("<Configure>", lambda event: self._draw())
        ttk.Label(outer, foreground="#666666", wraplength=wrap,
                  text="Orange/yellow = buffer: after an alarm stops it stays quiet "
                       "until the battery leaves the buffer.").grid(
            row=2, column=0, sticky="w", pady=(0, 4))

        for key in FIELDS:
            self.vars[key] = tk.StringVar()

        self.notebook = ttk.Notebook(outer)
        self.notebook.grid(row=3, column=0, sticky="ew", pady=(2, 4))

        alarms = ttk.Frame(self.notebook, padding=(2, 4))
        self.notebook.add(alarms, text="Alarm levels")
        alarms.columnconfigure(0, weight=1)
        low = ttk.LabelFrame(alarms, text="Low battery alarm", padding=(10, 4))
        low.grid(row=0, column=0, sticky="ew", pady=3)
        self._slider_row(low, 0, "Ring when the battery is at or below", "low", "%")
        self.test_low = self._spin_row(low, 1, "Buffer", "low_buffer", "%", 0.5, 50,
                                       ("Test low alarm", AlarmKind.LOW))
        full = ttk.LabelFrame(alarms, text="Full battery alarm (only while charging)",
                              padding=(10, 4))
        full.grid(row=1, column=0, sticky="ew", pady=3)
        self._slider_row(full, 0, "Ring when the battery reaches", "high", "%")
        self.test_high = self._spin_row(full, 1, "Buffer", "high_buffer", "%", 0.5, 50,
                                        ("Test full alarm", AlarmKind.HIGH))

        sound = ttk.Frame(self.notebook, padding=(12, 10))
        self.notebook.add(sound, text="Sound and timing")
        self._slider_row(sound, 0, "Volume", "volume", "%")
        self._spin_row(sound, 1, "Repeat sound every", "repeat", "seconds", 1, 3600)
        self._spin_row(sound, 2, "Check battery every", "interval", "seconds", 1, 3600)
        self._spin_row(sound, 3, "Snooze length", "snooze", "minutes", 1, 1440)

        startup = ttk.Frame(self.notebook, padding=(12, 10))
        self.notebook.add(startup, text="Startup")
        self._build_startup(startup)

        self.summary_var = tk.StringVar()
        ttk.Label(outer, textvariable=self.summary_var, wraplength=wrap,
                  justify="left", foreground="#333333").grid(
            row=6, column=0, sticky="w", pady=(6, 0))

        self.error_var = tk.StringVar()
        self.message_var = tk.StringVar()
        self.info_var = tk.StringVar()
        self.info_label = ttk.Label(outer, textvariable=self.info_var,
                                    wraplength=wrap, justify="left")
        self.info_label.grid(row=7, column=0, sticky="w", pady=(4, 0))
        self.error_var.trace_add("write", lambda *a: self._sync_info())
        self.message_var.trace_add("write", lambda *a: self._sync_info())

        buttons = ttk.Frame(outer)
        buttons.grid(row=8, column=0, sticky="w", pady=(8, 0))
        self.save_button = ttk.Button(buttons, text="Save", command=self.save)
        self.save_button.grid(row=0, column=0, padx=(0, 8))
        ttk.Button(buttons, text="Revert", command=self.revert).grid(row=0, column=1, padx=(0, 8))
        ttk.Button(buttons, text="Defaults", command=self.defaults).grid(row=0, column=2, padx=(0, 8))
        ttk.Button(buttons, text="Close", command=self.close).grid(row=0, column=3)

        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Control-s>", lambda event: self.save())
        root.bind("<Escape>", lambda event: self.close())
        for var in self.vars.values():
            var.trace_add("write", lambda *args: self._on_change())

    def _build_startup(self, parent) -> None:
        self.startup_flag = tk.BooleanVar(value=False)
        self.startup_check = ttk.Checkbutton(
            parent, text="Start Battery Alarm automatically when I log in",
            variable=self.startup_flag, command=self._toggle_startup)
        self.startup_check.grid(row=0, column=0, columnspan=2, sticky="w")
        self.startup_detail_var = tk.StringVar()
        ttk.Label(parent, textvariable=self.startup_detail_var, wraplength=520,
                  foreground="#666666", justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(2, 8))
        buttons = ttk.Frame(parent)
        buttons.grid(row=2, column=0, columnspan=2, sticky="w")
        self.start_button = ttk.Button(buttons, text="Start monitor now",
                                       command=self.start_monitor)
        self.start_button.grid(row=0, column=0, padx=(0, 8))
        self.stop_button = ttk.Button(buttons, text="Stop monitor",
                                      command=self.stop_monitor)
        self.stop_button.grid(row=0, column=1)
        self.startup_message_var = tk.StringVar()
        self.startup_message_label = ttk.Label(
            parent, textvariable=self.startup_message_var, wraplength=520, justify="left")
        self.startup_message_label.grid(row=3, column=0, columnspan=2, sticky="w",
                                        pady=(8, 0))
        ttk.Label(parent, foreground="#666666", wraplength=520, justify="left",
                  text="Changes on this tab take effect immediately; there is no "
                       "need to press Save. Switching startup off does not quit a "
                       "monitor that is already running; use Stop monitor for that."
                  ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(10, 0))
        self.root.bind("<FocusIn>", self._on_focus, add="+")

    def _on_focus(self, event) -> None:
        if event.widget is self.root:        # the window itself, not one of its widgets
            self.refresh_startup()

    def _startup_args(self) -> list[str]:
        """Make a registered monitor use the same settings file as this window."""
        if self.path == Path(config.CONFIG_FILE).expanduser():
            return []
        return ["--config", str(self.path)]

    def refresh_startup(self) -> None:
        """Show whether Battery Alarm is registered to start at login."""
        status = self._startup.status()
        self.startup_status = status
        if not status.supported:
            self.startup_check.state(["disabled"])
            self.startup_flag.set(False)
            self.startup_detail_var.set("Starting at login is not supported on this "
                                        "system.")
            return
        self.startup_check.state(["!disabled"])
        self.startup_flag.set(status.registered)
        lines = ([f"Registered: {status.mechanism} ({status.location})"]
                 if status.registered else
                 [f"Not registered. Uses a {status.mechanism}."])
        if status.stale:
            lines.append("Warning: the program it points at is gone. Switch it off "
                         "and on again to repair it.")
        lines += list(status.notes)
        self.startup_detail_var.set("\n".join(lines))

    def _show_startup(self, result: StartupResult) -> None:
        self.startup_message_var.set(result.message)
        self.startup_message_label.configure(
            foreground="#2e7d32" if result.ok else "#b00020")

    def _toggle_startup(self) -> None:
        """The checkbox: register or unregister, right now."""
        try:
            if self.startup_flag.get():
                result = self._startup.enable(self._startup_args())
            else:
                result = self._startup.disable()
        except Exception as exc:  # noqa: BLE001 - show it, do not crash the window
            result = StartupResult(False, f"Something went wrong: {exc}")
        self._show_startup(result)
        self.refresh_startup()               # the checkbox always shows the truth
        self.update_status()

    def start_monitor(self) -> None:
        try:
            result = self._startup.start_now(self._startup_args())
        except Exception as exc:  # noqa: BLE001
            result = StartupResult(False, f"Something went wrong: {exc}")
        self._show_startup(result)
        self.update_status()

    def stop_monitor(self) -> None:
        self.startup_message_var.set("Stopping the monitor...")
        self.root.update_idletasks()
        try:
            result = self._startup.stop_monitor()
        except Exception as exc:  # noqa: BLE001
            result = StartupResult(False, f"Something went wrong: {exc}")
        self._show_startup(result)
        self.update_status()

    def _sync_info(self) -> None:
        """One line for problems (red) or else for messages (green)."""
        error, message = self.error_var.get(), self.message_var.get()
        self.info_var.set(error or message)
        self.info_label.configure(foreground="#b00020" if error else "#2e7d32")

    @staticmethod
    def _grid_columns(parent) -> None:
        parent.columnconfigure(0, minsize=250)      # same label width in every box
        parent.columnconfigure(1, weight=1)

    def _slider_row(self, parent, row: int, text: str, key: str, unit: str) -> None:
        self._grid_columns(parent)
        ttk.Label(parent, text=text).grid(row=row, column=0, sticky="w", pady=2)
        scale = ttk.Scale(parent, from_=0, to=100, orient="horizontal", length=240,
                          command=lambda value, k=key: self._slider_moved(k, value))
        scale.grid(row=row, column=1, sticky="ew", padx=(0, 6), pady=2)
        spin = ttk.Spinbox(parent, from_=0, to=100, increment=1, width=6,
                           textvariable=self.vars[key])
        spin.grid(row=row, column=2, pady=2)
        ttk.Label(parent, text=unit, width=7).grid(row=row, column=3, sticky="w", padx=(4, 0))
        self._widgets[key] = (scale, spin)

    def _spin_row(self, parent, row: int, text: str, key: str, unit: str,
                  step: float, maximum: float,
                  button: tuple[str, AlarmKind] | None = None):
        self._grid_columns(parent)
        ttk.Label(parent, text=text).grid(row=row, column=0, sticky="w", pady=2)
        spin = ttk.Spinbox(parent, from_=step, to=maximum, increment=step, width=6,
                           textvariable=self.vars[key])
        spin.grid(row=row, column=2, pady=2)
        ttk.Label(parent, text=unit, width=7).grid(row=row, column=3, sticky="w", padx=(4, 0))
        self._widgets[key] = (None, spin)
        if button is None:
            return None
        label, kind = button
        widget = ttk.Button(parent, text=label, command=lambda k=kind: self.test_alarm(k))
        widget.grid(row=row, column=1, sticky="e", padx=(0, 6), pady=2)
        return widget

    # ------------------------------------------------------------ values
    def _slider_moved(self, key: str, value: str) -> None:
        if self._syncing:
            return
        self._syncing = True
        try:
            self.vars[key].set(str(round(float(value))))
        finally:
            self._syncing = False

    def _set_form(self, values: dict[str, str]) -> None:
        self._loading = True
        try:
            for key, text in values.items():
                self.vars[key].set(text)
        finally:
            self._loading = False
        self._on_change()

    def values(self) -> dict[str, str]:
        return {key: var.get() for key, var in self.vars.items()}

    def _on_change(self) -> None:
        if self._loading:
            return
        if not self._syncing:                  # keep the sliders in step with typing
            self._syncing = True
            try:
                for key in ("low", "high", "volume"):
                    scale = self._widgets[key][0]
                    try:
                        scale.set(float(self.vars[key].get()))
                    except (ValueError, tk.TclError):
                        pass
            finally:
                self._syncing = False
        self.message_var.set("")
        self._refresh()

    def _refresh(self) -> None:
        try:
            self.current = settings_from_form(self.values(), self._base)
            self.error_var.set("")
            self.summary_var.set("\n".join(summary_lines(self.current)))
        except ConfigError as exc:
            self.current = None
            self.error_var.set(str(exc))
            self.summary_var.set("")
        valid = self.current is not None
        self.save_button.state(["!disabled"] if valid else ["disabled"])
        self.test_low.state(["!disabled"] if valid and self._test_alarm is None else ["disabled"])
        self.test_high.state(["!disabled"] if valid and self._test_alarm is None else ["disabled"])
        self._draw()

    def is_dirty(self) -> bool:
        return self.current is None or self.current != self.saved

    # ------------------------------------------------------------ drawing
    def _draw(self) -> None:
        canvas = self.canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 300)
        pad, top, bottom = 14, 24, 48

        def x(percent: float) -> float:
            return pad + (width - 2 * pad) * percent / 100.0

        if self.current is None:
            canvas.create_text(width / 2, 40, fill="#b00020",
                               text="Fix the values below to see the zones")
            return
        for start, end, kind in zones(self.current):
            if end <= start:
                continue
            canvas.create_rectangle(x(start), top, x(end), bottom,
                                    fill=ZONE_COLORS[kind], outline="#555555")
            if kind in ZONE_NAMES and x(end) - x(start) > 70:
                canvas.create_text((x(start) + x(end)) / 2, (top + bottom) / 2,
                                   text=ZONE_NAMES[kind], fill="#222222")
        s = self.current
        labels = [(0, "0%"), (s.low_threshold, f"{s.low_threshold:g}%"),
                  (s.high_threshold, f"{s.high_threshold:g}%"), (100, "100%")]
        last_x = -100.0
        for percent, text in sorted(labels):
            if x(percent) - last_x < 34:
                continue
            anchor = "w" if percent <= 0 else "e" if percent >= 100 else "center"
            canvas.create_text(x(percent), bottom + 12, text=text, fill="#333333",
                               anchor=anchor)
            last_x = x(percent)
        if self._battery is not None:
            level = max(0.0, min(100.0, self._battery.percent))
            canvas.create_line(x(level), top - 6, x(level), bottom + 2, width=3, fill="#222222")
            canvas.create_text(x(level), top - 14, fill="#222222",
                               text=f"now {self._battery.percent:.0f}%"
                                    + (" (charging)" if self._battery.is_charging else ""))

    # ------------------------------------------------------------ file
    def _load_from_file(self) -> None:
        note = ""
        try:
            settings = load_settings(self.path) if self.path.exists() else Settings()
        except ConfigError as exc:
            settings = Settings()
            note = (f"The settings file has a problem and was not used: {exc} "
                    f"Showing the defaults; Save replaces the file.")
        self._base = settings
        self.saved = settings if not note else None
        self._set_form(form_from_settings(settings))
        self.message_var.set("")
        if note:
            self.error_var.set(note)

    def save(self) -> bool:
        if self.current is None:
            return False
        try:
            save_settings(self.path, self.current)
        except OSError as exc:
            self.error_var.set(f"Could not save {self.path}: {exc}")
            return False
        self.saved = self.current
        self._base = self.current
        pid = self._monitor_pid()
        self.message_var.set(
            f"Saved to {self.path}. The running monitor applies it within a second."
            if pid else
            f"Saved to {self.path}. The monitor is not running; it will use "
            f"these settings when it starts.")
        return True

    def revert(self) -> None:
        self._load_from_file()
        self.message_var.set("Reverted to the saved settings.")

    def defaults(self) -> None:
        self._base = Settings(log_file=self._base.log_file)
        self._set_form(form_from_settings(Settings()))
        self.message_var.set("Defaults loaded. Press Save to keep them.")

    # ------------------------------------------------------------ test alarm
    def test_alarm(self, kind: AlarmKind) -> None:
        """Ring the real alarm for a few seconds with the values on screen."""
        if self.current is None or self._test_alarm is not None:
            return
        try:
            alarm = self._alarm_factory(self.current)
            alarm.start(kind)
        except Exception as exc:  # noqa: BLE001 - show it, do not crash the window
            self.error_var.set(f"Could not play the test alarm: {exc}")
            return
        self._test_alarm = alarm
        self.message_var.set("Playing the test alarm...")
        self._refresh()
        self._test_after = self.root.after(self._test_ms, self.end_test)

    def end_test(self) -> None:
        if self._test_after is not None:
            try:
                self.root.after_cancel(self._test_after)
            except tk.TclError:
                pass
            self._test_after = None
        if self._test_alarm is not None:
            try:
                self._test_alarm.stop()
            except Exception:  # noqa: BLE001
                pass
            self._test_alarm = None
            self.message_var.set("")
            self._refresh()

    # ------------------------------------------------------------ status line
    def _poll(self) -> None:
        self.update_status()
        self._poll_after = self.root.after(POLL_MS, self._poll)

    def update_status(self) -> None:
        try:
            self._battery = self._read_battery()
            self._battery_error = None
            battery = (f"Battery now: {self._battery.percent:.0f}% "
                       f"({'plugged in' if self._battery.is_charging else 'on battery'})")
        except NoBatteryError:
            self._battery = None
            battery = "No battery detected on this computer"
        except Exception as exc:  # noqa: BLE001
            self._battery = None
            battery = f"Cannot read the battery ({exc})"
        pid = self._monitor_pid()
        monitor = (f"Monitor: running (PID {pid})" if pid
                   else "Monitor: not running (start it to get alarms)")
        self.start_button.state(["disabled"] if pid else ["!disabled"])
        self.stop_button.state(["!disabled"] if pid else ["disabled"])
        self.status_var.set(f"{battery}     |     {monitor}")
        self._draw()

    # ------------------------------------------------------------ closing
    def close(self) -> None:
        if self.is_dirty() and self.current != self.saved:
            answer = self._confirm(TITLE, "You have unsaved changes. Save them "
                                          "before closing?")
            if answer is None:
                return
            if answer and not self.save():
                return
        self.end_test()
        if self._poll_after is not None:
            try:
                self.root.after_cancel(self._poll_after)
            except tk.TclError:
                pass
            self._poll_after = None
        self.root.destroy()


def _window_error(exc: Exception) -> str:
    """Explain why no window could be opened (the real cause, not a guess)."""
    text = str(exc)
    if "init.tcl" in text or "Tcl wasn't installed" in text or "tk.tcl" in text:
        return ("Cannot open the settings window: this Python installation has no "
                "Tcl/Tk files.\n"
                f"  Python in use: {sys.executable}\n"
                f"  Installed in:  {sys.base_prefix}\n"
                "Some Python builds (for example the one bundled with Laragon, or a "
                "stripped-down or embedded Python) leave Tcl/Tk out. Install Python "
                "from python.org with \"tcl/tk and IDLE\" ticked, create the "
                "virtual environment with that Python, and try again. On "
                "Ubuntu/Debian: sudo apt install python3-tk\n"
                f"(Tk said: {text.splitlines()[0]})")
    return f"Cannot open a window: {text}\nIs a desktop session running?"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Battery Alarm settings window.")
    parser.add_argument("--config", metavar="FILE",
                        help=f"settings file (default: {config.CONFIG_FILE})")
    args = parser.parse_args(argv)
    if tk is None:
        print(TK_MISSING, file=sys.stderr)
        return 1
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(_window_error(exc), file=sys.stderr)
        return 1
    SettingsWindow(root, args.config)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
