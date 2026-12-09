import time
from unittest import mock

import pytest

from battery_alarm.alarm import AlarmKind, RepeatingAlarm
from battery_alarm.controller import sync_alarm
from battery_alarm.decision import AlarmState, decide

S = AlarmState


def mock_alarm():
    return mock.Mock(spec=["start", "stop", "is_running", "kind"])


# (id, previous, current, expected calls on the mock)
TRANSITIONS = [
    ("idle_to_low_starts_low", S.IDLE, S.LOW_ALARM, [mock.call.start(AlarmKind.LOW)]),
    ("idle_to_high_starts_high", S.IDLE, S.HIGH_ALARM, [mock.call.start(AlarmKind.HIGH)]),
    ("low_continues_no_calls", S.LOW_ALARM, S.LOW_ALARM, []),
    ("high_continues_no_calls", S.HIGH_ALARM, S.HIGH_ALARM, []),
    ("low_to_idle_stops", S.LOW_ALARM, S.IDLE, [mock.call.stop()]),
    ("low_to_lockout_stops", S.LOW_ALARM, S.LOW_LOCKOUT, [mock.call.stop()]),
    ("high_to_lockout_stops", S.HIGH_ALARM, S.HIGH_LOCKOUT, [mock.call.stop()]),
    ("low_to_high_switches", S.LOW_ALARM, S.HIGH_ALARM, [mock.call.start(AlarmKind.HIGH)]),
    ("idle_stays_idle_no_calls", S.IDLE, S.IDLE, []),
    ("lockout_stays_no_calls", S.LOW_LOCKOUT, S.LOW_LOCKOUT, []),
    ("lockout_to_idle_no_calls", S.LOW_LOCKOUT, S.IDLE, []),
]


@pytest.mark.parametrize("previous,current,expected",
                         [t[1:] for t in TRANSITIONS], ids=[t[0] for t in TRANSITIONS])
def test_sync_alarm_transitions(previous, current, expected):
    alarm = mock_alarm()
    sync_alarm(alarm, previous, current)
    assert alarm.mock_calls == expected


def drive(readings):
    """Feed (percent, charging) readings through decide + sync on a mock alarm."""
    alarm, state = mock_alarm(), S.IDLE
    for percent, charging in readings:
        new_state = decide(percent, charging, state)
        sync_alarm(alarm, state, new_state)
        state = new_state
    return alarm.mock_calls


LOW_START, HIGH_START, STOP = (mock.call.start(AlarmKind.LOW),
                               mock.call.start(AlarmKind.HIGH), mock.call.stop())

# (id, readings, expected alarm calls over the whole sequence)
SEQUENCES = [
    ("spec_sequence_35_30_28_plugged_31_33",
     [(35, False), (30, False), (28, False), (28, True), (31, True), (33, True)],
     [LOW_START, STOP]),
    ("flapping_30_31_rings_once_then_quiet",
     [(30, False), (31, False), (30, False), (31, False), (30, False)],
     [LOW_START, STOP]),
    ("charge_to_80_then_unplug",
     [(75, True), (80, True), (81, True), (81, False)],
     [HIGH_START, STOP]),
    ("flapping_79_80_charging",
     [(79, True), (80, True), (79, True), (80, True)],
     [HIGH_START, STOP]),
    ("charger_blip_at_low_percent_rings_again",
     [(20, False), (20, True), (21, False)],
     [LOW_START, STOP, LOW_START]),
    ("never_triggers_in_normal_range",
     [(100, False), (60, False), (50, True), (31, False)],
     []),
]


@pytest.mark.parametrize("readings,expected",
                         [s[1:] for s in SEQUENCES], ids=[s[0] for s in SEQUENCES])
def test_decide_plus_sync_calls_mock_alarm_correctly(readings, expected):
    assert drive(readings) == expected


def test_end_to_end_with_real_repeating_alarm_and_fake_outputs():
    sounds = []
    alarm = RepeatingAlarm(lambda k: sounds.append(k), lambda k: None, 0.01, 60)
    state = S.IDLE
    try:
        for percent, charging in [(35, False), (29, False)]:
            new = decide(percent, charging, state)
            sync_alarm(alarm, state, new)
            state = new
        deadline = time.monotonic() + 3
        while len(sounds) < 3 and time.monotonic() < deadline:
            time.sleep(0.005)
        assert len(sounds) >= 3 and alarm.kind is AlarmKind.LOW

        new = decide(29, True, state)          # charger plugged in
        sync_alarm(alarm, state, new)
        assert not alarm.is_running
        count = len(sounds)
        time.sleep(0.1)
        assert len(sounds) == count
    finally:
        alarm.stop()
