"""Live reload: the running monitor picks up a saved settings file."""
import logging
import threading
import time
from unittest import mock

import pytest

from battery_alarm import config
from battery_alarm import monitor as monitor_mod
from battery_alarm.alarm import AlarmKind, RepeatingAlarm
from battery_alarm.battery import BatteryStatus
from battery_alarm.monitor import (
    Monitor, build_alarm, configure_alarm, describe_changes, main,
)
from battery_alarm.settings import ConfigError, Settings, load_settings, save_settings

START_LOW = mock.call.start(AlarmKind.LOW)
STOP = mock.call.stop()
LOW_90 = Settings(low_threshold=90, rearm_above=92, rearm_below=95, high_threshold=98)


def st(percent, charging=False):
    return BatteryStatus(float(percent), charging)


def mock_alarm():
    return mock.Mock(spec=["start", "stop", "is_running", "kind"])


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class Rig:
    """Monitor + settings file + a battery we control."""

    def __init__(self, tmp_path, initial=None, **kwargs):
        self.path = tmp_path / "config.ini"
        if initial is not None:
            save_settings(self.path, initial)
        self.alarm = mock_alarm()
        self.reading = st(70)
        self.applied = []
        self.monitor = Monitor(
            self.alarm, read_fn=lambda: self.reading,
            settings=load_settings(self.path) if self.path.exists() else Settings(),
            settings_loader=lambda: load_settings(self.path),
            watch_file=self.path, on_settings_changed=self.applied.append,
            interval_seconds=kwargs.pop("interval_seconds", None), **kwargs)

    def save(self, settings):
        save_settings(self.path, settings)
        # file stamps can tie on coarse filesystems; make the change visible
        stamp = self.path.stat()
        import os
        os.utime(self.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000))


# ------------------------------------------------------------ the basics
def test_saved_change_is_applied_and_checked_immediately(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(tmp_path, Settings())
    rig.monitor.check_once()
    assert rig.alarm.mock_calls == []                 # 70% is fine with low = 30
    rig.save(LOW_90)
    rig.monitor.tick()
    assert rig.alarm.mock_calls == [START_LOW]        # rings right away, not at the next interval
    assert rig.applied == [LOW_90]
    assert any("settings reloaded" in r.getMessage()
               and "low_threshold 30 -> 90" in r.getMessage() for r in caplog.records)


def test_nothing_happens_when_the_file_is_unchanged(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(tmp_path, Settings())
    for _ in range(5):
        rig.monitor.tick()
    assert rig.applied == [] and not any("reloaded" in r.getMessage() for r in caplog.records)


def test_rewriting_identical_settings_is_not_a_change(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(tmp_path, Settings())
    rig.save(Settings())
    rig.monitor.tick()
    assert rig.applied == []
    assert not any("reloaded" in r.getMessage() for r in caplog.records)


def test_a_file_that_appears_later_is_picked_up(tmp_path):
    rig = Rig(tmp_path)                                # no file yet
    rig.save(LOW_90)
    rig.monitor.check_once()
    rig.monitor.tick()
    assert rig.applied == [LOW_90]


def test_lowering_the_level_stops_a_ringing_alarm(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(tmp_path, Settings())
    rig.reading = st(25)
    rig.monitor.check_once()
    assert rig.alarm.mock_calls == [START_LOW]
    rig.save(Settings(low_threshold=20, rearm_above=22))
    rig.monitor.tick()
    assert rig.alarm.mock_calls == [START_LOW, STOP]


def test_changed_levels_are_used_in_the_log_reasons(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(tmp_path, Settings())
    rig.save(LOW_90)
    rig.monitor.tick()
    assert any("alarm STARTED: low (battery at 70%, at or below 90%" in r.getMessage()
               for r in caplog.records)


# ---------------------------------------------------- invalid settings
def test_an_invalid_file_is_logged_and_the_old_settings_are_kept(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(tmp_path, LOW_90)
    rig.path.write_text("[battery_alarm]\nvolume = 150\n")
    rig.monitor.tick()
    assert rig.applied == []
    assert rig.monitor._settings == LOW_90
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert errors and "keeping the current ones" in errors[0] and "'volume'" in errors[0]


def test_a_half_edited_file_recovers_once_fixed(tmp_path):
    rig = Rig(tmp_path, Settings())
    rig.path.write_text("[battery_alarm]\nlow_threshold = ")
    rig.monitor.tick()
    assert rig.applied == []
    rig.save(LOW_90)
    rig.monitor.tick()
    assert rig.applied == [LOW_90]


def test_the_same_bad_file_is_not_reported_over_and_over(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(tmp_path, Settings())
    rig.path.write_text("[battery_alarm]\nvolume = loud\n")
    for _ in range(5):
        rig.monitor.tick()
    assert sum(r.levelno == logging.ERROR for r in caplog.records) == 1


def test_a_deleted_explicit_file_keeps_the_current_settings(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(tmp_path, LOW_90)
    rig.path.unlink()
    rig.monitor.tick()
    assert rig.monitor._settings == LOW_90
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_a_loader_that_crashes_does_not_stop_the_monitor(tmp_path, caplog):
    alarm = mock_alarm()
    monitor = Monitor(alarm, read_fn=lambda: st(70), settings_loader=lambda: 1 / 0,
                      watch_file=tmp_path / "c.ini")
    (tmp_path / "c.ini").write_text("x")
    assert monitor.reload_settings() is False
    monitor.tick()


def test_an_error_while_applying_to_the_alarm_is_logged_not_raised(tmp_path, caplog):
    rig = Rig(tmp_path, Settings())
    rig.monitor._on_settings_changed = lambda s: 1 / 0
    rig.save(LOW_90)
    rig.monitor.tick()
    assert rig.monitor._settings == LOW_90
    assert any("could not apply" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------------ interval
def test_a_new_check_interval_takes_effect(tmp_path):
    rig = Rig(tmp_path, Settings())
    rig.save(Settings(check_interval=10))
    rig.monitor.tick()
    assert rig.monitor._interval == 10


def test_an_explicit_interval_argument_is_not_overridden(tmp_path):
    rig = Rig(tmp_path, Settings(), interval_seconds=7)
    rig.save(Settings(check_interval=10))
    rig.monitor.tick()
    assert rig.monitor._interval == 7


def test_log_file_changes_are_noted_as_needing_a_restart(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    rig = Rig(tmp_path, Settings())
    rig.save(Settings(log_file="/tmp/other.log"))
    rig.monitor.tick()
    assert any("log_file changes need a restart" in r.getMessage() for r in caplog.records)


def test_monitor_without_a_watched_file_ignores_ticks():
    monitor = Monitor(mock_alarm(), read_fn=lambda: st(70))
    monitor.tick()
    assert monitor.reload_settings() is False


# ------------------------------------------------- describing changes
def test_describe_changes():
    assert describe_changes(Settings(), Settings()) == ""
    assert describe_changes(Settings(), Settings(volume=60, low_threshold=25,
                                                 rearm_above=27)) == (
        "low_threshold 30 -> 25, rearm_above 32 -> 27, volume 100 -> 60")
    assert "log_file None -> /x" in describe_changes(Settings(), Settings(log_file="/x"))


# ------------------------------------------------ the alarm follows along
def test_reconfigure_changes_a_ringing_alarm_without_restarting_it():
    first, second = [], []
    alarm = RepeatingAlarm(lambda k: first.append(k), lambda k: None, 0.005, 60)
    try:
        alarm.start(AlarmKind.LOW)
        assert wait_for(lambda: len(first) >= 2)
        thread = alarm._thread
        alarm.reconfigure(sound_fn=lambda k: second.append(k))
        assert wait_for(lambda: len(second) >= 2)
        assert alarm._thread is thread                  # same thread, no restart
        count = len(first)
        time.sleep(0.05)
        assert len(first) == count                      # old sound function no longer used
    finally:
        alarm.stop()


def test_reconfigure_keeps_values_left_as_none_and_rejects_bad_intervals():
    alarm = RepeatingAlarm(lambda k: None, lambda k: None, 2, 30)
    alarm.reconfigure(repeat_seconds=4)
    assert alarm._repeat == 4 and alarm._notify_repeat == 30
    for bad in ({"repeat_seconds": 0}, {"notify_repeat_seconds": -1}):
        with pytest.raises(ValueError):
            alarm.reconfigure(**bad)
    assert alarm._repeat == 4


def test_configure_alarm_applies_volume_thresholds_and_timing(monkeypatch):
    plays, notes = [], []
    monkeypatch.setattr(monitor_mod, "play_sound",
                        lambda kind, system=None, volume=100.0: plays.append(volume))
    monkeypatch.setattr(monitor_mod, "send_notification",
                        lambda kind, system=None, low=None, high=None: notes.append((low, high)))
    alarm = build_alarm(Settings())
    configure_alarm(alarm, Settings(volume=40, low_threshold=20, rearm_above=25,
                                    high_threshold=90, rearm_below=85, repeat_seconds=2))
    alarm._sound_fn(AlarmKind.LOW)
    alarm._notify_fn(AlarmKind.HIGH)
    assert plays == [40] and notes == [(20, 90)] and alarm._repeat == 2


def test_configure_alarm_ignores_other_alarm_types():
    configure_alarm(mock_alarm(), Settings(volume=1))     # must not raise


# ------------------------------------------- the whole chain, with threads
def test_running_monitor_applies_a_saved_change_within_a_moment(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SHUTDOWN_POLL_SECONDS", 0.01)
    rig = Rig(tmp_path, Settings(), interval_seconds=60)   # 60 s between checks!
    thread = threading.Thread(target=rig.monitor.run)
    thread.start()
    try:
        assert wait_for(lambda: rig.monitor.state is not None and rig.alarm.mock_calls == [])
        time.sleep(0.1)
        rig.save(LOW_90)                                   # what the Save button does
        assert wait_for(lambda: rig.alarm.mock_calls == [START_LOW], timeout=3)
    finally:
        rig.monitor.request_stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_main_picks_up_a_change_saved_while_it_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SHUTDOWN_POLL_SECONDS", 0.01)
    path = tmp_path / "config.ini"
    save_settings(path, Settings())
    alarm, calls = mock_alarm(), []

    def read_fn():
        calls.append(1)
        if len(calls) == 3:
            save_settings(path, LOW_90)                    # the window saves, mid-run
        if len(calls) >= 8:
            raise KeyboardInterrupt
        return st(70)

    code = main(["--config", str(path), "--interval", "0.05",
                 "--log-file", str(tmp_path / "m.log")], alarm=alarm, read_fn=read_fn)
    assert code == 0
    assert START_LOW in alarm.mock_calls
    log = (tmp_path / "m.log").read_text(encoding="utf-8")
    assert "settings reloaded: low_threshold 30 -> 90" in log
    assert "alarm STARTED: low (battery at 70%, at or below 90%" in log


def test_command_line_values_still_win_after_a_reload(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SHUTDOWN_POLL_SECONDS", 0.01)
    path = tmp_path / "config.ini"
    save_settings(path, Settings())
    alarm, calls = mock_alarm(), []

    def read_fn():
        calls.append(1)
        if len(calls) == 3:
            save_settings(path, Settings(volume=10))       # file says 10 ...
        if len(calls) >= 8:
            raise KeyboardInterrupt
        return st(70)

    main(["--config", str(path), "--volume", "55", "--interval", "0.05",   # ... command line says 55
          "--log-file", str(tmp_path / "m.log")], alarm=alarm, read_fn=read_fn)
    log = (tmp_path / "m.log").read_text(encoding="utf-8")
    assert "settings reloaded" not in log                  # the command line wins: no change
