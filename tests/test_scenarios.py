"""End-to-end scenarios: a whole drain-and-charge day, and long idle periods.

These drive the real Monitor, decision logic and (in one test) the real
RepeatingAlarm with fake sound functions. The matching manual tests on a real
laptop are in the README ("Final tests").
"""
import logging
import time
from unittest import mock

from battery_alarm.alarm import AlarmKind, RepeatingAlarm
from battery_alarm.battery import BatteryStatus
from battery_alarm.monitor import Monitor

START_LOW = mock.call.start(AlarmKind.LOW)
START_HIGH = mock.call.start(AlarmKind.HIGH)
STOP = mock.call.stop()


def st(percent, charging=False):
    return BatteryStatus(float(percent), charging)


def mock_alarm():
    return mock.Mock(spec=["start", "stop", "is_running", "kind"])


def full_day():
    """Drain 100% -> 20%, charge 20% -> 100%, unplug, drain 100% -> 20% again."""
    readings = [(p, False) for p in range(100, 19, -1)]          # drain
    readings += [(p, True) for p in range(20, 101)]               # charge to full
    readings += [(100, True)] * 3                                 # sits on the charger
    readings += [(p, False) for p in range(100, 19, -1)]          # drain again
    return readings


def run_and_collect_events(readings):
    """Return [(percent, charging, call), ...] for every start/stop that happened."""
    alarm = mock_alarm()
    current = [None]
    monitor = Monitor(alarm, read_fn=lambda: current[0], interval_seconds=30)
    events, seen = [], 0
    for percent, charging in readings:
        current[0] = st(percent, charging)
        monitor.check_once()
        for call in alarm.mock_calls[seen:]:
            events.append((percent, charging, call))
        seen = len(alarm.mock_calls)
    return events


def test_full_drain_and_charge_cycle_exact_events():
    events = run_and_collect_events(full_day())
    assert events == [
        (30, False, START_LOW),     # first reading at or below 30%, unplugged
        (20, True, STOP),           # charger plugged in (at 20%)
        (80, True, START_HIGH),     # charging reaches 80%
        (100, False, STOP),         # charger unplugged at 100% (after 3 on the charger)
        (30, False, START_LOW),     # second drain: low alarm again at 30%
    ]


def test_cycle_never_rings_in_the_comfortable_range():
    alarm = mock_alarm()
    current = [None]
    monitor = Monitor(alarm, read_fn=lambda: current[0], interval_seconds=30)
    for percent in list(range(100, 30, -1)) + list(range(31, 80)):
        current[0] = st(percent, percent < 80 and percent % 2 == 0)   # charger on/off below 80%
        monitor.check_once()
    assert alarm.mock_calls == []


def test_cycle_log_tells_the_story(caplog):
    caplog.set_level(logging.INFO)
    run_and_collect_events(full_day())
    lines = [r.getMessage() for r in caplog.records if "alarm " in r.getMessage()]
    assert [l.split(" (")[0] for l in lines] == [
        "alarm STARTED: low", "alarm STOPPED: low",
        "alarm STARTED: high", "alarm STOPPED: high",
        "alarm STARTED: low"]
    assert "charger plugged in" in lines[1]
    assert "charger unplugged" in lines[3]


def test_cycle_with_slow_realistic_steps_of_five_percent():
    readings = ([(p, False) for p in range(100, 14, -5)]
                + [(p, True) for p in range(15, 101, 5)]
                + [(p, False) for p in range(100, 14, -5)])
    events = run_and_collect_events(readings)
    assert [e[2] for e in events] == [START_LOW, STOP, START_HIGH, STOP, START_LOW]
    assert events[0][0] == 30 and events[2][0] == 80


def test_real_alarm_layer_follows_the_cycle():
    sounds = []
    alarm = RepeatingAlarm(lambda k: sounds.append(k), lambda k: None, 0.005, 60)
    current = [None]
    monitor = Monitor(alarm, read_fn=lambda: current[0], interval_seconds=30)

    def at(percent, charging):
        current[0] = st(percent, charging)
        monitor.check_once()

    def wait_for_sounds(kind, count=3):
        deadline = time.monotonic() + 3
        while sounds.count(kind) < count and time.monotonic() < deadline:
            time.sleep(0.005)
        return sounds.count(kind) >= count

    try:
        for p in range(100, 30, -1):
            at(p, False)
        assert not alarm.is_running                       # nothing above 30%
        at(30, False)
        assert alarm.is_running and alarm.kind is AlarmKind.LOW
        assert wait_for_sounds(AlarmKind.LOW)
        at(25, True)                                      # charger in
        assert not alarm.is_running
        for p in range(26, 80):
            at(p, True)
        assert not alarm.is_running
        at(80, True)
        assert alarm.is_running and alarm.kind is AlarmKind.HIGH
        assert wait_for_sounds(AlarmKind.HIGH)
        at(81, False)                                     # charger out
        assert not alarm.is_running
        count = len(sounds)
        time.sleep(0.05)
        assert len(sounds) == count                       # fully silent
    finally:
        alarm.stop()


# ------------------------------------------------------------- long idle
def test_ten_thousand_idle_checks_make_no_noise():
    alarm = mock_alarm()
    monitor = Monitor(alarm, read_fn=lambda: st(55), interval_seconds=30)
    for _ in range(10_000):
        monitor.check_once()
    assert alarm.mock_calls == []


def test_ten_thousand_checks_while_ringing_start_the_alarm_only_once():
    alarm = mock_alarm()
    monitor = Monitor(alarm, read_fn=lambda: st(12), interval_seconds=30)
    for _ in range(10_000):
        monitor.check_once()
    assert alarm.mock_calls == [START_LOW]


def test_battery_unreadable_for_a_long_time_then_back(caplog):
    caplog.set_level(logging.INFO)
    from battery_alarm.battery import NoBatteryError
    alarm = mock_alarm()
    items = [st(50)] + [NoBatteryError("not ready")] * 500 + [st(15)]
    index = [0]

    def read():
        item = items[min(index[0], len(items) - 1)]
        index[0] += 1
        if isinstance(item, Exception):
            raise item
        return item

    monitor = Monitor(alarm, read_fn=read, interval_seconds=30)
    for _ in range(len(items)):
        monitor.check_once()
    assert alarm.mock_calls == [START_LOW]
    assert sum(r.levelno == logging.WARNING for r in caplog.records) == 1  # no log flood
