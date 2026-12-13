"""Drives the real settings window. Skipped automatically when Tkinter or a
display is not available (for example over SSH)."""
import sys
from unittest import mock

import pytest

from battery_alarm import config, gui
from battery_alarm.alarm import AlarmKind
from battery_alarm.battery import BatteryStatus, NoBatteryError
from battery_alarm.settings import Settings, load_settings, save_settings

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


def make(root, tmp_path, *, saved=None, pid=None, alarm=None, confirm=None,
         read_fn=None, **kwargs):
    path = tmp_path / "config.ini"
    if saved is not None:
        save_settings(path, saved)
    factory = (lambda settings: alarm) if alarm is not None else (lambda s: mock.Mock())
    window = gui.SettingsWindow(
        root, path, read_battery_fn=read_fn or battery(), monitor_pid_fn=lambda: pid,
        alarm_factory=factory, confirm_fn=confirm or (lambda t, m: False),
        poll=False, **kwargs)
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
                                alarm_factory=lambda s: mock.Mock(), poll=False)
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
                           poll=False, test_seconds=60)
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
                           confirm_fn=lambda t, m: False, poll=True)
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
