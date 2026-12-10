import logging
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from battery_alarm.alarm import AlarmKind, RepeatingAlarm
from battery_alarm.battery import BatteryStatus, NoBatteryError
from battery_alarm.control import Command, write_command
from battery_alarm.decision import AlarmState
from battery_alarm.monitor import Monitor
from battery_alarm.settings import Settings

START_LOW = mock.call.start(AlarmKind.LOW)
START_HIGH = mock.call.start(AlarmKind.HIGH)
STOP = mock.call.stop()


class Clock:
    """Fake clock so snooze timing is exact and tests never sleep."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def st(percent, charging=False):
    return BatteryStatus(float(percent), charging)


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class Rig:
    """A monitor with a mock alarm, a fake clock and a controllable battery."""

    def __init__(self, settings=None, alarm=None, control_file=None):
        self.alarm = alarm or mock.Mock(spec=["start", "stop", "is_running", "kind"])
        self.clock = Clock()
        self.reading = st(20)
        self.monitor = Monitor(self.alarm, read_fn=self._read, interval_seconds=1,
                               settings=settings, clock=self.clock,
                               control_file=control_file)

    def _read(self):
        if isinstance(self.reading, Exception):
            raise self.reading
        return self.reading

    def check(self, percent=None, charging=False):
        if percent is not None:
            self.reading = st(percent, charging)
        return self.monitor.check_once()

    def snooze(self, seconds=None):
        self.monitor.snooze(seconds)
        self.monitor.process_commands()

    def cancel(self):
        self.monitor.cancel_snooze()
        self.monitor.process_commands()

    @property
    def calls(self):
        return self.alarm.mock_calls


@pytest.fixture
def rig():
    return Rig()


def messages(caplog):
    return [r.getMessage() for r in caplog.records]


# ------------------------------------------------------------ silencing
def test_snooze_silences_a_ringing_alarm(rig):
    rig.check(20)
    assert rig.calls == [START_LOW]
    rig.snooze()
    assert rig.monitor.is_snoozed
    assert rig.calls == [START_LOW, STOP]
    rig.clock.advance(100)
    rig.check()                                   # still low, still snoozed
    assert rig.calls == [START_LOW, STOP]         # no new start


def test_snooze_ignored_when_nothing_is_ringing(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(50)
    rig.snooze()
    assert not rig.monitor.is_snoozed
    assert rig.calls == []
    assert any("snooze ignored" in m for m in messages(caplog))


# ------------------------------------------------- expiry and resuming
def test_snooze_expires_and_alarm_resumes_if_problem_persists(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(20)
    rig.snooze()                                   # default 300 s
    rig.clock.advance(299)
    rig.check()
    assert rig.calls == [START_LOW, STOP] and rig.monitor.is_snoozed
    rig.clock.advance(2)                           # 301 s
    rig.check(19)
    assert rig.calls == [START_LOW, STOP, START_LOW]
    assert not rig.monitor.is_snoozed
    assert any("alarm RESUMED: low" in m and "19%" in m for m in messages(caplog))
    rig.check()                                    # keeps ringing, no duplicate start
    assert rig.calls == [START_LOW, STOP, START_LOW]


def test_tick_resumes_at_expiry_using_a_fresh_reading(rig):
    rig.check(20)
    rig.snooze(60)
    rig.clock.advance(61)
    rig.monitor.tick()                             # what the wait loop calls
    assert rig.calls == [START_LOW, STOP, START_LOW]


def test_tick_before_expiry_does_nothing(rig):
    rig.check(20)
    rig.snooze(60)
    rig.clock.advance(30)
    rig.monitor.tick()
    assert rig.calls == [START_LOW, STOP] and rig.monitor.is_snoozed


def test_expiry_with_charger_plugged_in_does_not_resume(rig):
    rig.check(20)
    rig.snooze()
    rig.clock.advance(301)
    rig.check(20, charging=True)
    assert rig.calls == [START_LOW, STOP]
    assert not rig.monitor.is_snoozed


def test_unreadable_battery_after_expiry_resumes_alarm(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(20)
    rig.snooze()
    rig.reading = NoBatteryError("gone")
    rig.clock.advance(100)
    rig.check()
    assert rig.calls == [START_LOW, STOP]          # still snoozed, not expired
    rig.clock.advance(250)
    rig.check()
    assert rig.calls == [START_LOW, STOP, START_LOW]   # fail-safe: ring again


# --------------------------------------------------------- cancellation
def test_snooze_cancelled_when_charger_plugged_in(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(20)
    rig.snooze()
    rig.check(20, charging=True)
    assert not rig.monitor.is_snoozed
    assert rig.calls == [START_LOW, STOP]          # no second stop
    assert any("snooze cancelled: charger plugged in" in m for m in messages(caplog))


def test_alarm_after_cancelled_snooze_rings_immediately(rig):
    rig.check(20)
    rig.snooze()
    rig.check(20, charging=True)                   # plugged in: episode over
    rig.clock.advance(10)                          # well inside the old 300 s
    rig.check(20, charging=False)                  # unplugged again
    assert rig.calls == [START_LOW, STOP, START_LOW]
    assert not rig.monitor.is_snoozed


def test_snooze_cancelled_when_battery_rises_by_itself(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(30)
    rig.snooze()
    rig.check(31)
    assert not rig.monitor.is_snoozed
    assert rig.calls == [START_LOW, STOP]
    assert any("battery rose above 30%" in m for m in messages(caplog))


def test_high_alarm_snooze_cancelled_when_charger_unplugged(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(85, charging=True)
    assert rig.calls == [START_HIGH]
    rig.snooze()
    rig.check(85, charging=False)
    assert not rig.monitor.is_snoozed
    assert rig.calls == [START_HIGH, STOP]
    assert any("snooze cancelled: charger unplugged" in m for m in messages(caplog))


def test_high_alarm_snooze_expires_and_resumes(rig):
    rig.check(85, charging=True)
    rig.snooze(120)
    rig.clock.advance(121)
    rig.check(86, charging=True)
    assert rig.calls == [START_HIGH, STOP, START_HIGH]


def test_switching_alarm_kind_cancels_snooze_and_rings_new_alarm(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(20)
    rig.snooze()
    rig.check(85, charging=True)                   # plugged in and past 80%
    assert rig.calls == [START_LOW, STOP, START_HIGH]
    assert not rig.monitor.is_snoozed
    assert any("the alarm condition changed" in m for m in messages(caplog))


def test_user_cancel_resumes_immediately(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(20)
    rig.snooze()
    rig.cancel()
    assert rig.calls == [START_LOW, STOP, START_LOW]
    assert not rig.monitor.is_snoozed
    assert any("snooze cancelled by user" in m for m in messages(caplog))


def test_cancel_without_snooze_is_harmless(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(20)
    rig.cancel()
    assert rig.calls == [START_LOW]
    assert any("no snooze to cancel" in m for m in messages(caplog))


# ------------------------------------------------------------ durations
def test_snoozing_again_resets_the_timer(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(20)
    rig.snooze(300)                                # until t+300
    rig.clock.advance(200)
    rig.snooze(300)                                # now until t+500
    assert any("timer reset" in m for m in messages(caplog))
    rig.clock.advance(150)                         # t+350: old timer would be over
    rig.check()
    assert rig.calls == [START_LOW, STOP]
    rig.clock.advance(160)                         # t+510
    rig.check()
    assert rig.calls == [START_LOW, STOP, START_LOW]


def test_custom_duration_overrides_default(rig):
    rig.check(20)
    rig.snooze(60)
    rig.clock.advance(61)
    rig.check()
    assert rig.calls[-1] == START_LOW


def test_default_duration_comes_from_settings():
    rig = Rig(settings=Settings(snooze_seconds=120))
    rig.check(20)
    rig.snooze()
    rig.clock.advance(119)
    rig.check()
    assert rig.calls == [START_LOW, STOP]
    rig.clock.advance(2)
    rig.check()
    assert rig.calls == [START_LOW, STOP, START_LOW]


@pytest.mark.parametrize("bad", [0, -5, 86401, float("nan"), float("inf"), True, "5"])
def test_invalid_snooze_length_rejected(rig, bad):
    with pytest.raises(ValueError):
        rig.monitor.snooze(bad)


def test_snooze_uses_configured_thresholds():
    rig = Rig(settings=Settings(low_threshold=20, rearm_above=25))
    rig.check(25)
    assert rig.calls == []                         # 25% is fine with low = 20
    rig.check(20)
    assert rig.calls == [START_LOW]


# ------------------------------------------------------------- shutdown
def test_shutdown_during_snooze_stops_cleanly(rig, caplog):
    caplog.set_level(logging.INFO)
    rig.check(20)
    rig.snooze()
    rig.monitor.run(max_checks=1)
    assert rig.calls[-1] == STOP
    assert not any("shutting down" in m for m in messages(caplog))   # was silent
    assert any("monitor stopped" in m for m in messages(caplog))


# ----------------------------------------------- real alarm, fake outputs
def test_real_alarm_goes_quiet_during_snooze_and_resumes_after():
    sounds = []
    alarm = RepeatingAlarm(lambda k: sounds.append(k), lambda k: None, 0.005, 60)
    rig = Rig(alarm=alarm)
    try:
        rig.check(20)
        assert wait_for(lambda: len(sounds) >= 3)
        rig.snooze()
        assert not alarm.is_running
        count = len(sounds)
        time.sleep(0.05)
        assert len(sounds) == count                 # silent while snoozed
        rig.clock.advance(301)
        rig.monitor.tick()
        assert alarm.is_running
        assert wait_for(lambda: len(sounds) > count)   # sounding again
    finally:
        alarm.stop()


# -------------------------------------------------------- control file
def test_tick_reads_snooze_request_file(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    control = tmp_path / "control.json"
    rig = Rig(control_file=control)
    rig.check(20)
    write_command(control, Command("snooze", 60))
    rig.monitor.tick()
    assert rig.monitor.is_snoozed and rig.calls == [START_LOW, STOP]
    assert not control.exists()                     # consumed
    assert any("for 1 min" in m for m in messages(caplog))


def test_tick_reads_cancel_request_file(tmp_path):
    control = tmp_path / "control.json"
    rig = Rig(control_file=control)
    rig.check(20)
    rig.snooze()
    write_command(control, Command("cancel"))
    rig.monitor.tick()
    assert not rig.monitor.is_snoozed
    assert rig.calls == [START_LOW, STOP, START_LOW]


def test_garbage_request_file_is_ignored(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    control = tmp_path / "control.json"
    rig = Rig(control_file=control)
    rig.check(20)
    control.write_text("{not json", encoding="utf-8")
    rig.monitor.tick()
    assert not rig.monitor.is_snoozed and rig.calls == [START_LOW]
    assert not control.exists()
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_running_monitor_picks_up_snooze_and_cancel_files(tmp_path):
    """End to end through run(): the wait loop must notice request files."""
    control = tmp_path / "control.json"
    sounds = []
    alarm = RepeatingAlarm(lambda k: sounds.append(k), lambda k: None, 0.005, 60)
    monitor = Monitor(alarm, read_fn=lambda: st(20), interval_seconds=60,
                      control_file=control)
    thread = threading.Thread(target=monitor.run)
    thread.start()
    try:
        assert wait_for(lambda: alarm.is_running)
        write_command(control, Command("snooze", 300))
        assert wait_for(lambda: not alarm.is_running, timeout=4)    # silenced
        write_command(control, Command("cancel"))
        assert wait_for(lambda: alarm.is_running, timeout=4)        # resumed
    finally:
        monitor.request_stop()
        thread.join(timeout=5)
    assert not thread.is_alive() and not alarm.is_running


# ------------------------------------- real processes: monitor + snooze CLI
@pytest.mark.skipif(sys.platform == "win32", reason="uses POSIX signals")
def test_snooze_command_against_a_real_monitor_process(tmp_path):
    root = Path(__file__).resolve().parent.parent
    log, control = tmp_path / "m.log", tmp_path / "control.json"
    ini = tmp_path / "c.ini"
    ini.write_text("[battery_alarm]\n", encoding="utf-8")
    env = {"PATH": "/nonexistent"}        # no notify-send/paplay: test stays silent
    monitor = subprocess.Popen(
        [sys.executable, "-m", "battery_alarm.monitor", "--simulate",
         *["20"] * 8, "--interval", "5", "--log-file", str(log),
         "--config", str(ini), "--control-file", str(control)],
        cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert wait_for(lambda: log.exists() and "alarm STARTED" in log.read_text())
        done = subprocess.run(
            [sys.executable, "-m", "battery_alarm.snooze", "--minutes", "2",
             "--control-file", str(control)],
            cwd=root, env=env, capture_output=True, text=True, timeout=15)
        assert done.returncode == 0, done.stderr
        assert wait_for(lambda: "alarm SNOOZED: low for 2 min" in log.read_text())
        done = subprocess.run(
            [sys.executable, "-m", "battery_alarm.snooze", "--cancel",
             "--control-file", str(control)],
            cwd=root, env=env, capture_output=True, text=True, timeout=15)
        assert done.returncode == 0, done.stderr
        assert wait_for(lambda: "snooze cancelled by user" in log.read_text())
    finally:
        monitor.terminate()
        monitor.wait(timeout=10)
    assert "monitor stopped" in log.read_text()
