"""Drives the real settings window. Skipped automatically when Tkinter or a
display is not available (for example over SSH)."""
import sys
from types import SimpleNamespace
from unittest import mock

import pytest

from battery_alarm import config, gui
from battery_alarm.alarm import AlarmKind
from battery_alarm.battery import BatteryStatus, NoBatteryError
from battery_alarm.settings import Settings, load_settings, save_settings
from battery_alarm.startup import StartupResult, StartupStatus

tk = pytest.importorskip("tkinter")


@pytest.fixture
def root():
    try:
        window = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no display available: {exc}")
    window.withdraw()                      # never flash a window during tests
    yield window
    try:
        window.destroy()
    except tk.TclError:
        pass


ORIGINAL = {"low": "30", "high": "80", "volume": "100", "repeat": "5", "snooze": "5"}


def battery(percent=72.0, charging=False):
    return lambda: BatteryStatus(percent, charging)


class FakeStartup:
    """Stands in for StartupManager so the window never touches real login settings."""

    def __init__(self, registered=False, supported=True, stale=False, notes=(),
                 fail=False, running=None):
        self.registered, self.supported, self.stale = registered, supported, stale
        self.notes, self.fail, self.running = tuple(notes), fail, running
        self.calls = []

    def status(self):
        if not self.supported:
            return StartupStatus(False)
        return StartupStatus(True, self.registered, "Linux autostart entry",
                             "/home/you/.config/autostart/battery-alarm.desktop",
                             self.stale, self.running, self.notes)

    def enable(self, extra_args=(), start_now=True):
        self.calls.append(("enable", list(extra_args)))
        if self.fail:
            return StartupResult(False, "enable failed")
        self.registered = True
        return StartupResult(True, "Registered: it will start at login. It is running now.")

    def disable(self):
        self.calls.append(("disable",))
        if self.fail:
            return StartupResult(False, "disable failed")
        self.registered = False
        return StartupResult(True, "Removed: it will no longer start at login.")

    def start_now(self, extra_args=()):
        self.calls.append(("start", list(extra_args)))
        return StartupResult(not self.fail, "started" if not self.fail else "start failed")

    def stop_monitor(self):
        self.calls.append(("stop",))
        return StartupResult(not self.fail, "stopped" if not self.fail else "stop failed")


def make(root, tmp_path, *, saved=None, pid=None, alarm=None, confirm=None,
         read_fn=None, startup=None, **kwargs):
    path = tmp_path / "config.ini"
    if saved is not None:
        save_settings(path, saved)
    factory = (lambda settings: alarm) if alarm is not None else (lambda s: mock.Mock())
    window = gui.SettingsWindow(
        root, path, read_battery_fn=read_fn or battery(), monitor_pid_fn=lambda: pid,
        alarm_factory=factory, confirm_fn=confirm or (lambda t, m: False),
        poll=False, startup_manager=startup or FakeStartup(), **kwargs)
    root.update()
    return window


def alive(root):
    try:
        return bool(root.winfo_exists())
    except tk.TclError:
        return False


# ------------------------------------------------------------- loading
def test_opens_with_the_defaults_when_there_is_no_file(root, tmp_path):
    w = make(root, tmp_path)
    assert w.values() == {"low": "30", "low_buffer": "2", "high": "80",
                          "high_buffer": "2", "volume": "100", "repeat": "5",
                          "interval": "30", "snooze": "5"}
    assert w.current == Settings() and w.error_var.get() == ""
    assert "disabled" not in w.save_button.state()


def test_opens_with_the_values_from_the_file(root, tmp_path):
    saved = Settings(low_threshold=20, rearm_above=25, high_threshold=90,
                     rearm_below=85, volume=40, snooze_seconds=600)
    w = make(root, tmp_path, saved=saved)
    assert w.values()["low"] == "20" and w.values()["low_buffer"] == "5"
    assert w.values()["high"] == "90" and w.values()["volume"] == "40"
    assert w.values()["snooze"] == "10"
    assert w.current == saved == w.saved


def test_a_broken_file_is_explained_and_does_not_crash(root, tmp_path):
    (tmp_path / "config.ini").write_text("[battery_alarm]\nvolume = loud\n")
    w = make(root, tmp_path)
    assert w.current == Settings()                       # shows the defaults
    assert "problem" in w.error_var.get() and "volume" in w.error_var.get()
    assert w.is_dirty()                                  # saving would replace the file
    assert w.save() is True
    assert load_settings(tmp_path / "config.ini") == Settings()


# --------------------------------------------------------------- status
def test_status_line_shows_battery_and_monitor(root, tmp_path):
    w = make(root, tmp_path, pid=4242, read_fn=battery(72, False))
    w.update_status()
    assert w.status_var.get() == "Battery now: 72% (on battery)     |     Monitor: running (PID 4242)"


def test_status_line_when_charging_and_monitor_stopped(root, tmp_path):
    w = make(root, tmp_path, read_fn=battery(55, True))
    w.update_status()
    assert "55% (plugged in)" in w.status_var.get() and "not running" in w.status_var.get()


def test_status_line_without_a_battery(root, tmp_path):
    def none():
        raise NoBatteryError("none")
    w = make(root, tmp_path, read_fn=none)
    w.update_status()
    assert "No battery detected" in w.status_var.get()


def test_status_line_survives_an_unexpected_battery_error(root, tmp_path):
    def broken():
        raise RuntimeError("boom")
    w = make(root, tmp_path, read_fn=broken)
    w.update_status()
    assert "Cannot read the battery" in w.status_var.get()


# -------------------------------------------------------------- editing
def test_editing_updates_the_settings_and_the_summary(root, tmp_path):
    w = make(root, tmp_path)
    w.vars["low"].set("20")
    w.vars["high"].set("90")
    assert w.current.low_threshold == 20 and w.current.rearm_above == 22
    assert w.current.high_threshold == 90 and w.current.rearm_below == 88
    assert "20%" in w.summary_var.get() and "90%" in w.summary_var.get()
    assert w.is_dirty()


def test_buffers_are_editable(root, tmp_path):
    w = make(root, tmp_path)
    w.vars["low_buffer"].set("5")
    w.vars["high_buffer"].set("0.5")
    assert (w.current.rearm_above, w.current.rearm_below) == (35, 79.5)


@pytest.mark.parametrize("field,value,message", [
    ("low", "abc", "Low alarm level must be a number"),
    ("low", "", "Low alarm level is empty"),
    ("high", "150", "Full alarm level must be between 0 and 100%"),
    ("volume", "-5", "Volume must be between 0 and 100%"),
    ("repeat", "0", "Repeat sound every must be more than 0 seconds"),
    ("snooze", "9999", "Snooze length must be more than 0 and at most 1440"),
])
def test_a_bad_value_shows_an_error_and_blocks_saving(root, tmp_path, field, value, message):
    w = make(root, tmp_path)
    w.vars[field].set(value)
    assert w.current is None
    assert message in w.error_var.get() and message in w.info_var.get()
    assert "disabled" in w.save_button.state()
    assert "disabled" in w.test_low.state() and "disabled" in w.test_high.state()
    assert w.save() is False
    w.vars[field].set(ORIGINAL[field])                     # put it back: everything recovers
    assert w.current is not None and w.error_var.get() == ""
    assert "disabled" not in w.save_button.state()


def test_overlapping_levels_are_explained(root, tmp_path):
    w = make(root, tmp_path)
    w.vars["low"].set("90")
    assert w.current is None
    assert "overlaps the full alarm" in w.error_var.get()
    assert str(w.info_label.cget("foreground")) == "#b00020"


def test_sliders_follow_typing_and_typing_follows_sliders(root, tmp_path):
    w = make(root, tmp_path)
    w.vars["low"].set("55")
    assert round(float(w._widgets["low"][0].get())) == 55
    w._slider_moved("low", "41.7")
    assert w.vars["low"].get() == "42" and w.current.low_threshold == 42
    w._slider_moved("volume", "0.2")
    assert w.vars["volume"].get() == "0"


def test_typing_a_non_number_does_not_break_the_slider_sync(root, tmp_path):
    w = make(root, tmp_path)
    w.vars["low"].set("abc")
    w.vars["low"].set("")
    w.vars["low"].set("25")
    assert w.current.low_threshold == 25


# ---------------------------------------------------------------- saving
def test_save_writes_the_file_a_monitor_can_load(root, tmp_path):
    w = make(root, tmp_path, pid=77)
    w.vars["low"].set("20"); w.vars["low_buffer"].set("5")
    w.vars["high"].set("90"); w.vars["volume"].set("60"); w.vars["snooze"].set("10")
    assert w.save() is True
    loaded = load_settings(tmp_path / "config.ini")
    assert (loaded.low_threshold, loaded.rearm_above) == (20, 25)
    assert (loaded.high_threshold, loaded.rearm_below) == (90, 88)
    assert loaded.volume == 60 and loaded.snooze_seconds == 600
    assert not w.is_dirty() and w.saved == loaded
    assert "applies it within a second" in w.message_var.get()
    assert str(w.info_label.cget("foreground")) == "#2e7d32"


def test_save_message_when_the_monitor_is_not_running(root, tmp_path):
    w = make(root, tmp_path, pid=None)
    w.vars["low"].set("25")
    w.save()
    assert "monitor is not running" in w.message_var.get()


def test_save_keeps_the_log_file_setting(root, tmp_path):
    w = make(root, tmp_path, saved=Settings(log_file="/tmp/mine.log"))
    w.vars["low"].set("25")
    w.save()
    assert load_settings(tmp_path / "config.ini").log_file == "/tmp/mine.log"


def test_save_failure_is_reported_not_raised(root, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file")
    window = gui.SettingsWindow(root, blocker / "sub" / "config.ini",
                                read_battery_fn=battery(), monitor_pid_fn=lambda: None,
                                alarm_factory=lambda s: mock.Mock(), poll=False,
                                startup_manager=FakeStartup())
    assert window.save() is False
    assert "Could not save" in window.error_var.get()


def test_revert_and_defaults(root, tmp_path):
    saved = Settings(low_threshold=20, rearm_above=25)
    w = make(root, tmp_path, saved=saved)
    w.vars["low"].set("45")
    w.revert()
    assert w.current == saved and "Reverted" in w.message_var.get()
    w.defaults()
    assert w.current == Settings() and "Press Save" in w.message_var.get()
    assert w.is_dirty()


def test_defaults_keep_the_log_file(root, tmp_path):
    w = make(root, tmp_path, saved=Settings(log_file="/tmp/mine.log", volume=10))
    w.defaults()
    assert w.current == Settings(log_file="/tmp/mine.log")


# ----------------------------------------------------------- test alarms
def test_test_buttons_ring_the_real_alarm_with_the_values_on_screen(root, tmp_path):
    alarm = mock.Mock()
    factory = mock.Mock(return_value=alarm)
    w = gui.SettingsWindow(root, tmp_path / "c.ini", read_battery_fn=battery(),
                           monitor_pid_fn=lambda: None, alarm_factory=factory,
                           poll=False, test_seconds=60, startup_manager=FakeStartup())
    w.vars["volume"].set("35")
    w.test_alarm(AlarmKind.LOW)
    assert factory.call_args[0][0].volume == 35         # the unsaved value is used
    alarm.start.assert_called_once_with(AlarmKind.LOW)
    assert "disabled" in w.test_low.state() and "disabled" in w.test_high.state()
    w.test_alarm(AlarmKind.HIGH)                         # ignored while one is playing
    assert alarm.start.call_count == 1
    w.end_test()
    alarm.stop.assert_called_once()
    assert "disabled" not in w.test_low.state() and "disabled" not in w.test_high.state()
    w.end_test()                                         # harmless a second time
    assert alarm.stop.call_count == 1


def test_the_test_alarm_stops_by_itself(root, tmp_path):
    alarm = mock.Mock()
    w = make(root, tmp_path, alarm=alarm, test_seconds=0.05)
    w.test_alarm(AlarmKind.HIGH)
    alarm.start.assert_called_once_with(AlarmKind.HIGH)
    for _ in range(40):
        root.update()
        if alarm.stop.called:
            break
        root.after(20)
    assert alarm.stop.called


def test_test_alarm_needs_valid_values(root, tmp_path):
    alarm = mock.Mock()
    w = make(root, tmp_path, alarm=alarm)
    w.vars["volume"].set("loud")
    w.test_alarm(AlarmKind.LOW)
    alarm.start.assert_not_called()


def test_a_failing_test_alarm_is_reported_not_raised(root, tmp_path):
    alarm = mock.Mock()
    alarm.start.side_effect = RuntimeError("no sound card")
    w = make(root, tmp_path, alarm=alarm)
    w.test_alarm(AlarmKind.LOW)
    assert "Could not play the test alarm: no sound card" in w.error_var.get()
    assert "disabled" not in w.test_low.state()


# --------------------------------------------------------------- drawing
def canvas_texts(w):
    return [w.canvas.itemcget(i, "text") for i in w.canvas.find_all()
            if w.canvas.type(i) == "text"]


def test_the_zone_bar_shows_levels_and_the_current_battery(root, tmp_path):
    w = make(root, tmp_path, read_fn=battery(72, True))
    w.update_status()
    texts = canvas_texts(w)
    assert "now 72% (charging)" in texts
    assert "30%" in texts and "80%" in texts and "0%" in texts and "100%" in texts
    rectangles = [i for i in w.canvas.find_all() if w.canvas.type(i) == "rectangle"]
    assert len(rectangles) == 5                          # five zones


def test_the_zone_bar_follows_the_values(root, tmp_path):
    w = make(root, tmp_path)
    w.vars["low"].set("20")
    w.vars["high"].set("90")
    texts = canvas_texts(w)
    assert "20%" in texts and "90%" in texts and "30%" not in texts


def test_the_zone_bar_explains_invalid_values_instead_of_drawing(root, tmp_path):
    w = make(root, tmp_path)
    w.vars["low"].set("abc")
    assert canvas_texts(w) == ["Fix the values below to see the zones"]
    assert not [i for i in w.canvas.find_all() if w.canvas.type(i) == "rectangle"]


# --------------------------------------------------------------- closing
def test_close_without_changes_just_closes(root, tmp_path):
    asked = []
    w = make(root, tmp_path, saved=Settings(), confirm=lambda t, m: asked.append(m))
    w.close()
    assert not alive(root) and asked == []


def test_close_with_unsaved_changes_asks(root, tmp_path):
    w = make(root, tmp_path, saved=Settings(), confirm=lambda t, m: None)   # Cancel
    w.vars["low"].set("25")
    w.close()
    assert alive(root)


def test_close_and_discard(root, tmp_path):
    w = make(root, tmp_path, saved=Settings(), confirm=lambda t, m: False)  # No
    w.vars["low"].set("25")
    w.close()
    assert not alive(root)
    assert load_settings(tmp_path / "config.ini") == Settings()             # not saved


def test_close_and_save(root, tmp_path):
    w = make(root, tmp_path, saved=Settings(), confirm=lambda t, m: True)   # Yes
    w.vars["low"].set("25")
    w.close()
    assert not alive(root)
    assert load_settings(tmp_path / "config.ini").low_threshold == 25


def test_close_and_save_with_invalid_values_stays_open(root, tmp_path):
    w = make(root, tmp_path, saved=Settings(), confirm=lambda t, m: True)
    w.vars["low"].set("abc")
    w.close()
    assert alive(root)


def test_closing_stops_a_running_test_alarm(root, tmp_path):
    alarm = mock.Mock()
    w = make(root, tmp_path, saved=Settings(), alarm=alarm, test_seconds=60)
    w.test_alarm(AlarmKind.LOW)
    w.close()
    alarm.stop.assert_called_once()


def test_polling_updates_the_status_and_close_cancels_it(root, tmp_path):
    w = gui.SettingsWindow(root, tmp_path / "c.ini", read_battery_fn=battery(61),
                           monitor_pid_fn=lambda: 9, alarm_factory=lambda s: mock.Mock(),
                           confirm_fn=lambda t, m: False, poll=True,
                           startup_manager=FakeStartup())
    root.update()
    assert "61%" in w.status_var.get() and w._poll_after is not None
    w.close()
    assert w._poll_after is None


# ------------------------------------------------------------ entry point
def test_main_explains_a_missing_tkinter(monkeypatch, capsys):
    monkeypatch.setattr(gui, "tk", None)
    assert gui.main([]) == 1
    assert "sudo apt install python3-tk" in capsys.readouterr().err


def test_main_explains_a_missing_display(monkeypatch, capsys):
    def no_display():
        raise tk.TclError("no display name and no $DISPLAY environment variable")
    monkeypatch.setattr(gui.tk, "Tk", no_display)
    assert gui.main([]) == 1
    assert "Cannot open a window" in capsys.readouterr().err


def test_main_names_the_real_cause_when_tcl_tk_is_missing(monkeypatch, capsys):
    """A real report from Windows: Laragon's Python has no Tcl/Tk files."""
    def no_tcl():
        raise tk.TclError("Can't find a usable init.tcl in the following directories: "
                          "C:/laragon/bin/python/python-3.13/lib/tcl8.6 C:/laragon/bin/lib/tcl8.6")
    monkeypatch.setattr(gui.tk, "Tk", no_tcl)
    assert gui.main([]) == 1
    err = capsys.readouterr().err
    assert "no Tcl/Tk files" in err
    assert sys.executable in err and sys.base_prefix in err      # which Python is the problem
    assert "python.org" in err and "tcl/tk and IDLE" in err
    assert "Is a desktop session running" not in err             # that would be misleading here
    assert "Can't find a usable init.tcl" in err                 # Tk's own words are kept


def test_main_still_blames_the_display_for_display_errors(monkeypatch, capsys):
    def no_display():
        raise tk.TclError("couldn't connect to display \":0\"")
    monkeypatch.setattr(gui.tk, "Tk", no_display)
    assert gui.main([]) == 1
    err = capsys.readouterr().err
    assert "Cannot open a window" in err and "desktop session" in err and "no Tcl/Tk" not in err


def test_main_opens_the_window_with_the_chosen_file(monkeypatch, tmp_path):
    seen = {}
    fake_root = mock.Mock()
    monkeypatch.setattr(gui.tk, "Tk", lambda: fake_root)
    monkeypatch.setattr(gui, "SettingsWindow",
                        lambda root, path: seen.update(root=root, path=path))
    assert gui.main(["--config", str(tmp_path / "x.ini")]) == 0
    assert seen == {"root": fake_root, "path": str(tmp_path / "x.ini")}
    fake_root.mainloop.assert_called_once()


def test_the_settings_command_is_wired_into_the_cli():
    from battery_alarm import cli
    assert "settings" in cli.COMMANDS and cli._load("settings") is gui.main


# =============================================================== Startup tab
def tab_names(w):
    return [w.notebook.tab(i, "text") for i in range(w.notebook.index("end"))]


def test_the_window_has_three_tabs_with_the_levels_first(root, tmp_path):
    w = make(root, tmp_path)
    assert tab_names(w) == ["Alarm levels", "Sound and timing", "Startup"]
    assert w.notebook.index(w.notebook.select()) == 0


def test_the_window_is_short_enough_for_a_small_laptop_screen(root, tmp_path):
    w = make(root, tmp_path)
    w.notebook.select(2)
    root.update_idletasks()
    assert root.winfo_reqheight() <= 640            # a 768 px screen minus taskbar and title bar
    assert root.winfo_reqwidth() <= 760


def test_checkbox_shows_that_startup_is_off(root, tmp_path):
    w = make(root, tmp_path, startup=FakeStartup(registered=False))
    assert w.startup_flag.get() is False
    assert "Not registered" in w.startup_detail_var.get()
    assert "Linux autostart entry" in w.startup_detail_var.get()


def test_checkbox_shows_that_startup_is_on(root, tmp_path):
    w = make(root, tmp_path, startup=FakeStartup(registered=True))
    assert w.startup_flag.get() is True
    assert "Registered: Linux autostart entry" in w.startup_detail_var.get()
    assert "battery-alarm.desktop" in w.startup_detail_var.get()


def test_stale_registration_and_notes_are_shown(root, tmp_path):
    w = make(root, tmp_path, startup=FakeStartup(registered=True, stale=True,
                                                 notes=("Loaded in launchd.",)))
    text = w.startup_detail_var.get()
    assert "program it points at is gone" in text and "Loaded in launchd." in text


def test_unsupported_system_disables_the_checkbox(root, tmp_path):
    w = make(root, tmp_path, startup=FakeStartup(supported=False))
    assert "disabled" in w.startup_check.state()
    assert "not supported" in w.startup_detail_var.get()


def test_one_click_registers_and_another_unregisters(root, tmp_path):
    fake = FakeStartup()
    w = make(root, tmp_path, startup=fake)
    w.startup_check.invoke()                                  # click
    assert fake.calls == [("enable", ["--config", str(tmp_path / "config.ini")])]
    assert w.startup_flag.get() is True
    assert "It is running now" in w.startup_message_var.get()
    assert str(w.startup_message_label.cget("foreground")) == "#2e7d32"
    assert "Registered: Linux autostart entry" in w.startup_detail_var.get()
    w.startup_check.invoke()                                  # click again
    assert fake.calls[-1] == ("disable",) and w.startup_flag.get() is False
    assert "no longer start" in w.startup_message_var.get()


def test_a_failed_registration_is_shown_and_the_checkbox_goes_back(root, tmp_path):
    w = make(root, tmp_path, startup=FakeStartup(fail=True))
    w.startup_check.invoke()
    assert w.startup_message_var.get() == "enable failed"
    assert str(w.startup_message_label.cget("foreground")) == "#b00020"
    assert w.startup_flag.get() is False                      # shows the truth, not the click


def test_a_crash_inside_the_manager_does_not_crash_the_window(root, tmp_path):
    fake = FakeStartup()
    fake.enable = mock.Mock(side_effect=RuntimeError("boom"))
    w = make(root, tmp_path, startup=fake)
    w.startup_check.invoke()
    assert "Something went wrong: boom" in w.startup_message_var.get()
    assert alive(root)


def test_a_window_opened_with_a_custom_file_registers_a_monitor_that_uses_it(root, tmp_path):
    fake = FakeStartup()
    w = make(root, tmp_path, startup=fake)                    # tmp_path/config.ini, not the default
    w.startup_check.invoke()
    assert fake.calls == [("enable", ["--config", str(tmp_path / "config.ini")])]


def test_a_window_using_the_default_file_adds_no_options(root, tmp_path):
    fake = FakeStartup()
    window = gui.SettingsWindow(
        root, None, read_battery_fn=battery(), monitor_pid_fn=lambda: None,
        alarm_factory=lambda s: mock.Mock(), poll=False, startup_manager=fake)
    window.startup_check.invoke()
    assert fake.calls == [("enable", [])]


def test_start_and_stop_buttons_follow_the_monitor_state(root, tmp_path):
    w = make(root, tmp_path, pid=4242)
    w.update_status()
    assert "disabled" in w.start_button.state() and "disabled" not in w.stop_button.state()
    stopped = make(root, tmp_path, pid=None)
    stopped.update_status()
    assert "disabled" not in stopped.start_button.state() and "disabled" in stopped.stop_button.state()


def running_and_stopped(root, tmp_path, fake):
    """Two windows over one manager: one where a monitor runs, one where none does."""
    running = make(root, tmp_path, pid=4242, startup=fake)
    running.update_status()
    stopped = make(root, tmp_path, pid=None, startup=fake)
    stopped.update_status()
    return running, stopped


def test_start_and_stop_buttons_call_the_manager(root, tmp_path):
    fake = FakeStartup()
    running, stopped = running_and_stopped(root, tmp_path, fake)
    stopped.start_button.invoke()
    assert fake.calls[-1] == ("start", ["--config", str(tmp_path / "config.ini")])
    assert stopped.startup_message_var.get() == "started"
    running.stop_button.invoke()
    assert fake.calls[-1] == ("stop",) and running.startup_message_var.get() == "stopped"


def test_a_disabled_button_does_nothing(root, tmp_path):
    fake = FakeStartup()
    running, stopped = running_and_stopped(root, tmp_path, fake)
    running.start_button.invoke()          # greyed out: a monitor is already running
    stopped.stop_button.invoke()           # greyed out: there is nothing to stop
    assert fake.calls == []


def test_start_and_stop_failures_are_shown(root, tmp_path):
    running, stopped = running_and_stopped(root, tmp_path, FakeStartup(fail=True))
    stopped.start_button.invoke()
    assert stopped.startup_message_var.get() == "start failed"
    assert str(stopped.startup_message_label.cget("foreground")) == "#b00020"
    running.stop_button.invoke()
    assert running.startup_message_var.get() == "stop failed"


def test_start_stop_crash_is_shown_not_raised(root, tmp_path):
    fake = FakeStartup()
    fake.start_now = mock.Mock(side_effect=RuntimeError("nope"))
    fake.stop_monitor = mock.Mock(side_effect=RuntimeError("nada"))
    running, stopped = running_and_stopped(root, tmp_path, fake)
    stopped.start_button.invoke()
    assert "Something went wrong: nope" in stopped.startup_message_var.get()
    running.stop_button.invoke()
    assert "Something went wrong: nada" in running.startup_message_var.get()


def test_startup_changes_never_count_as_unsaved_settings(root, tmp_path):
    w = make(root, tmp_path, saved=Settings())
    w.startup_check.invoke()
    assert not w.is_dirty()


def test_returning_to_the_window_refreshes_the_checkbox(root, tmp_path):
    fake = FakeStartup(registered=False)
    w = make(root, tmp_path, startup=fake)
    fake.registered = True                                    # changed from the command line
    w._on_focus(SimpleNamespace(widget=w.startup_check))      # a child widget: ignored
    assert w.startup_flag.get() is False
    w._on_focus(SimpleNamespace(widget=root))                 # the window itself
    assert w.startup_flag.get() is True


def test_the_real_manager_is_used_by_default(root, tmp_path, monkeypatch):
    from battery_alarm.startup import StartupManager
    window = gui.SettingsWindow(root, tmp_path / "c.ini", read_battery_fn=battery(),
                                monitor_pid_fn=lambda: None,
                                alarm_factory=lambda s: mock.Mock(), poll=False)
    assert isinstance(window._startup, StartupManager)
