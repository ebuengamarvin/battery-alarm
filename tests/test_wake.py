"""Sleep / idle / wake-up behaviour.

A real laptop cannot be suspended inside a test, so the suspend is simulated
the way the operating systems really behave:
  Linux/macOS  monotonic clock stops during sleep, wall clock jumps forward
  Windows      both clocks jump forward
"""
import logging
import threading
import time
from unittest import mock

import pytest

from battery_alarm import config
from battery_alarm.alarm import AlarmKind
from battery_alarm.battery import BatteryStatus
from battery_alarm.decision import AlarmState
from battery_alarm.monitor import Monitor, _duration_text

START_LOW = mock.call.start(AlarmKind.LOW)
STOP = mock.call.stop()


def st(percent, charging=False):
    return BatteryStatus(float(percent), charging)


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def mock_alarm():
    return mock.Mock(spec=["start", "stop", "is_running", "kind"])


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Sleeper:
    """Wall clock that can jump forward, like a laptop that slept."""

    def __init__(self):
        self.offset = 0.0

    def wall(self):
        return time.time() + self.offset

    def suspend(self, seconds):
        self.offset += seconds


# ------------------------------------------------------ detection logic
@pytest.fixture
def monitor():
    return Monitor(mock_alarm(), read_fn=lambda: st(50), interval_seconds=30)


@pytest.mark.parametrize("mono,wall,expected", [
    (0.5, 0.5, False),            # normal 0.5 s step
    (0.6, 0.55, False),           # jitter
    (5.0, 5.0, False),            # a 5 s stall is not a sleep
    (0.5, 10.5, False),           # exactly at the limit: not a wake
    (0.5, 10.6, True),            # just past it
    (0.5, 3600.5, True),          # Linux/macOS: slept an hour (wall jumped only)
    (3600.5, 3600.5, True),       # Windows: both clocks jumped
    (3600.5, 0.5, True),          # monotonic jumped only
])
def test_wake_detection_table(monitor, mono, wall, expected):
    assert monitor._woke_from_sleep(mono, wall) is expected


def test_wake_is_logged_with_duration(monitor, caplog):
    caplog.set_level(logging.INFO)
    monitor._woke_from_sleep(0.5, 3600.5)
    assert any("computer was asleep for about 60 min" in r.getMessage()
               for r in caplog.records)


@pytest.mark.parametrize("seconds,text", [
    (30, "30s"), (119, "119s"), (120, "2 min"), (3600, "60 min"),
    (7199, "120 min"), (7200, "2.0 h"), (36000, "10.0 h")])
def test_duration_text(seconds, text):
    assert _duration_text(seconds) == text


# ----------------------------------------------- snooze across a sleep
def snoozed_monitor():
    alarm, clock = mock_alarm(), FakeClock()
    monitor = Monitor(alarm, read_fn=lambda: st(20), interval_seconds=30, clock=clock)
    monitor.check_once()
    monitor.snooze(300)
    monitor.process_commands()
    assert monitor.is_snoozed and alarm.mock_calls == [START_LOW, STOP]
    return monitor, alarm, clock


def test_sleep_counts_towards_a_snooze_when_the_monotonic_clock_stood_still():
    """Linux/macOS: 400 s asleep must use up a 300 s snooze."""
    monitor, alarm, clock = snoozed_monitor()
    assert monitor._woke_from_sleep(0.5, 400.5)       # clock did NOT advance
    monitor.check_once()                              # what run() does next
    assert alarm.mock_calls == [START_LOW, STOP, START_LOW]
    assert not monitor.is_snoozed


def test_snooze_not_shortened_twice_when_the_clock_counted_the_sleep():
    """Windows: the clock already advanced, so nothing is subtracted again."""
    monitor, alarm, clock = snoozed_monitor()
    clock.advance(100)                                # asleep 100 s (< 300 s snooze)
    assert monitor._woke_from_sleep(100.5, 100.5) is True
    monitor.check_once()
    assert alarm.mock_calls == [START_LOW, STOP]      # still snoozed: 200 s left
    assert monitor.is_snoozed


def test_short_sleep_inside_a_snooze_does_not_end_it():
    monitor, alarm, clock = snoozed_monitor()
    monitor._woke_from_sleep(0.5, 60.5)               # slept 60 s of the 300 s
    monitor.check_once()
    assert alarm.mock_calls == [START_LOW, STOP] and monitor.is_snoozed


# --------------------------------------- running loop with a "suspend"
@pytest.fixture
def fast_steps(monkeypatch):
    monkeypatch.setattr(config, "SHUTDOWN_POLL_SECONDS", 0.01)


class Rig:
    """A real run() loop, 60 s interval, battery we control, clock we can jump."""

    def __init__(self, reading=None, **kwargs):
        self.alarm = mock_alarm()
        self.sleeper = Sleeper()
        self.reading = reading or st(50)
        self.reads = 0
        self.monitor = Monitor(self.alarm, read_fn=self._read, interval_seconds=60,
                               wall_clock=self.sleeper.wall, **kwargs)
        self.thread = threading.Thread(target=self.monitor.run)

    def _read(self):
        self.reads += 1
        return self.reading

    def __enter__(self):
        self.thread.start()
        assert wait_for(lambda: self.reads >= 1)
        return self

    def __exit__(self, *exc):
        self.monitor.request_stop()
        self.thread.join(timeout=5)
        assert not self.thread.is_alive()


def test_battery_drained_while_asleep_rings_straight_after_wake(fast_steps, caplog):
    caplog.set_level(logging.INFO)
    with Rig() as rig:
        rig.reading = st(18)                  # drained during the sleep
        time.sleep(0.2)
        assert rig.alarm.mock_calls == []     # a 60 s interval: nothing yet
        rig.sleeper.suspend(3600)             # the laptop wakes up
        assert wait_for(lambda: rig.alarm.mock_calls == [START_LOW], timeout=3)
    assert any("computer was asleep" in r.getMessage() for r in caplog.records)


def test_alarm_stops_after_wake_if_charger_was_plugged_in_while_asleep(fast_steps):
    with Rig(reading=st(20)) as rig:
        assert wait_for(lambda: rig.alarm.mock_calls == [START_LOW])
        rig.reading = st(20, charging=True)   # plugged in during the sleep
        rig.sleeper.suspend(1800)
        assert wait_for(lambda: len(rig.alarm.mock_calls) >= 2, timeout=3)
        assert rig.alarm.mock_calls == [START_LOW, STOP]
        assert rig.thread.is_alive()          # stopped by the wake check, not shutdown
        assert rig.monitor.state is AlarmState.IDLE


def test_snooze_that_ended_during_sleep_resumes_right_after_wake(fast_steps):
    with Rig(reading=st(20)) as rig:
        assert wait_for(lambda: rig.alarm.mock_calls == [START_LOW])
        rig.monitor.snooze(300)
        assert wait_for(lambda: rig.monitor.is_snoozed)
        assert rig.alarm.mock_calls == [START_LOW, STOP]
        rig.sleeper.suspend(400)              # slept longer than the snooze
        assert wait_for(lambda: rig.alarm.mock_calls == [START_LOW, STOP, START_LOW],
                        timeout=3)
        assert not rig.monitor.is_snoozed


def test_snooze_that_is_still_running_after_a_short_sleep_stays_snoozed(fast_steps):
    with Rig(reading=st(20)) as rig:
        assert wait_for(lambda: rig.alarm.mock_calls == [START_LOW])
        rig.monitor.snooze(300)
        assert wait_for(lambda: rig.monitor.is_snoozed)
        reads = rig.reads
        rig.sleeper.suspend(100)              # slept 100 s of a 300 s snooze
        assert wait_for(lambda: rig.reads > reads, timeout=3)   # it did check
        time.sleep(0.1)
        assert rig.monitor.is_snoozed
        assert rig.alarm.mock_calls == [START_LOW, STOP]


# ------------------------------------------------------------ idle
def test_idle_time_is_not_mistaken_for_a_wake_up(fast_steps, caplog):
    caplog.set_level(logging.INFO)
    with Rig() as rig:
        time.sleep(0.4)                       # many 10 ms steps, no sleep
        assert rig.reads == 1                 # no extra checks
    assert not any("asleep" in r.getMessage() for r in caplog.records)


def test_short_stall_is_not_a_wake_up(fast_steps):
    with Rig() as rig:
        rig.sleeper.suspend(5)                # 5 s hiccup, below the 10 s limit
        time.sleep(0.3)
        assert rig.reads == 1


def test_repeated_sleeps_each_trigger_a_check(fast_steps):
    with Rig() as rig:
        for expected in (2, 3, 4):
            rig.sleeper.suspend(3600)
            assert wait_for(lambda: rig.reads >= expected, timeout=3)
