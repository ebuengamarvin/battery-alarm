import math

import pytest

from battery_alarm import config
from battery_alarm.decision import AlarmState, decide, validate_thresholds

IDLE = AlarmState.IDLE
LOW = AlarmState.LOW_ALARM
HIGH = AlarmState.HIGH_ALARM
LOW_LOCK = AlarmState.LOW_LOCKOUT
HIGH_LOCK = AlarmState.HIGH_LOCKOUT

# (id, percent, is_charging, state_in, expected_state_out)
SINGLE_STEP_CASES = [
    # --- Low alarm: trigger edges (unplugged, from IDLE) ---
    ("exactly_30_unplugged_triggers", 30, False, IDLE, LOW),
    ("29_unplugged_triggers", 29, False, IDLE, LOW),
    ("0_unplugged_triggers", 0, False, IDLE, LOW),
    ("30_point_1_unplugged_no_trigger", 30.1, False, IDLE, IDLE),
    ("31_unplugged_no_trigger", 31, False, IDLE, IDLE),
    ("32_unplugged_no_trigger", 32, False, IDLE, IDLE),
    ("33_unplugged_no_trigger", 33, False, IDLE, IDLE),
    # --- Charging at low % never triggers the low alarm ---
    ("charging_at_10_no_alarm", 10, True, IDLE, IDLE),
    ("charging_at_30_no_alarm", 30, True, IDLE, IDLE),
    # --- Unplugged at high % never triggers anything ---
    ("unplugged_at_100_no_alarm", 100, False, IDLE, IDLE),
    # --- Low alarm keeps running while condition holds ---
    ("low_keeps_ringing_at_30", 30, False, LOW, LOW),
    ("low_keeps_ringing_at_5", 5, False, LOW, LOW),
    # --- Low alarm stops: charger plugged in OR battery above 30 ---
    ("low_stops_when_plugged_in_rearms_at_once", 28, True, LOW, IDLE),
    ("low_stops_when_plugged_in_above_30", 31, True, LOW, IDLE),
    ("low_stops_when_plugged_in_at_85_then_high_triggers", 85, True, LOW, HIGH),
    ("low_stops_when_above_30", 31, False, LOW, LOW_LOCK),
    # --- Low lockout: re-arm only ABOVE 32 ---
    ("lockout_holds_at_30", 30, False, LOW_LOCK, LOW_LOCK),
    ("lockout_holds_at_31", 31, False, LOW_LOCK, LOW_LOCK),
    ("lockout_holds_at_exactly_32", 32, False, LOW_LOCK, LOW_LOCK),
    ("lockout_clears_at_33", 33, False, LOW_LOCK, IDLE),
    ("lockout_clears_when_charger_plugged_in_at_30", 30, True, LOW_LOCK, IDLE),
    ("lockout_clears_when_charger_plugged_in_at_31", 31, True, LOW_LOCK, IDLE),
    ("lockout_clears_at_33_charging", 33, True, LOW_LOCK, IDLE),
    # --- High alarm: trigger edges (charging, from IDLE) ---
    ("charging_at_79_no_trigger", 79, True, IDLE, IDLE),
    ("charging_at_79_9_no_trigger", 79.9, True, IDLE, IDLE),
    ("charging_at_exactly_80_triggers", 80, True, IDLE, HIGH),
    ("charging_at_81_triggers", 81, True, IDLE, HIGH),
    ("charging_at_100_triggers", 100, True, IDLE, HIGH),
    ("unplugged_at_80_no_trigger", 80, False, IDLE, IDLE),
    # --- High alarm keeps running while charging at/above 80 ---
    ("high_keeps_ringing_at_80", 80, True, HIGH, HIGH),
    ("high_keeps_ringing_at_100", 100, True, HIGH, HIGH),
    # --- High alarm stops: unplugged, or drops below 80 ---
    ("high_stops_when_unplugged", 85, False, HIGH, HIGH_LOCK),
    ("high_stops_when_below_80", 79, True, HIGH, HIGH_LOCK),
    # --- High lockout: re-arm only BELOW 78 ---
    ("high_lockout_holds_at_80_charging", 80, True, HIGH_LOCK, HIGH_LOCK),
    ("high_lockout_holds_at_85_replugged", 85, True, HIGH_LOCK, HIGH_LOCK),
    ("high_lockout_holds_at_79", 79, True, HIGH_LOCK, HIGH_LOCK),
    ("high_lockout_holds_at_exactly_78", 78, True, HIGH_LOCK, HIGH_LOCK),
    ("high_lockout_clears_at_77", 77, True, HIGH_LOCK, IDLE),
    ("high_lockout_clears_at_77_unplugged", 77, False, HIGH_LOCK, IDLE),
    # --- Lockout clearing and a new trigger in the same reading ---
    ("low_lockout_cleared_then_high_triggers", 85, True, LOW_LOCK, HIGH),
    ("high_lockout_cleared_then_low_triggers", 25, False, HIGH_LOCK, LOW),
]


@pytest.mark.parametrize(
    "percent,is_charging,state_in,expected",
    [case[1:] for case in SINGLE_STEP_CASES],
    ids=[case[0] for case in SINGLE_STEP_CASES],
)
def test_single_step(percent, is_charging, state_in, expected):
    assert decide(percent, is_charging, state_in) is expected


def _run(steps, start=IDLE):
    states, state = [], start
    for percent, charging in steps:
        state = decide(percent, charging, state)
        states.append(state)
    return states


# (id, steps as (percent, charging), expected states after each step)
SEQUENCE_CASES = [
    ("flapping_30_31_unplugged",
     [(30, False), (31, False), (30, False), (31, False), (30, False)],
     [LOW, LOW_LOCK, LOW_LOCK, LOW_LOCK, LOW_LOCK]),
    ("flapping_30_32_unplugged_stays_quiet",
     [(30, False), (32, False), (30, False), (32, False)],
     [LOW, LOW_LOCK, LOW_LOCK, LOW_LOCK]),
    ("spec_sequence_35_30_28_plugged_31_33",
     [(35, False), (30, False), (28, False), (28, True), (31, True), (33, True)],
     [IDLE, LOW, LOW, IDLE, IDLE, IDLE]),
    ("rearm_then_low_triggers_again",
     [(30, False), (28, True), (33, True), (31, False), (30, False)],
     [LOW, IDLE, IDLE, IDLE, LOW]),
    ("drain_from_100_to_alarm",
     [(100, False), (60, False), (31, False), (30, False), (29, False)],
     [IDLE, IDLE, IDLE, LOW, LOW]),
    ("charge_to_80_then_unplug",
     [(75, True), (79, True), (80, True), (81, True), (81, False)],
     [IDLE, IDLE, HIGH, HIGH, HIGH_LOCK]),
    ("flapping_79_80_charging",
     [(79, True), (80, True), (79, True), (80, True), (79, True)],
     [IDLE, HIGH, HIGH_LOCK, HIGH_LOCK, HIGH_LOCK]),
    ("replug_at_85_stays_quiet_until_below_78",
     [(85, True), (85, False), (85, True), (79, False), (77, False), (80, True)],
     [HIGH, HIGH_LOCK, HIGH_LOCK, HIGH_LOCK, IDLE, HIGH]),
    ("full_cycle_drain_charge_high_drain",
     [(31, False), (30, False), (20, False), (20, True), (33, True),
      (79, True), (80, True), (80, False), (70, False)],
     [IDLE, LOW, LOW, IDLE, IDLE, IDLE, HIGH, HIGH_LOCK, IDLE]),
    ("brief_charger_blip_at_low_percent_alarms_again",
     [(15, False), (15, True), (15, False), (15, True), (15, False)],
     [LOW, IDLE, LOW, IDLE, LOW]),
    ("plug_in_clears_lockout_so_unplug_at_30_alarms",
     [(30, False), (31, False), (30, False), (30, True), (30, False)],
     [LOW, LOW_LOCK, LOW_LOCK, IDLE, LOW]),
    ("charge_above_30_then_unplug_waits_for_30",
     [(25, False), (25, True), (35, True), (35, False), (31, False), (30, False)],
     [LOW, IDLE, IDLE, IDLE, IDLE, LOW]),
    ("buffer_still_applies_when_battery_rises_by_itself",
     [(30, False), (31, False), (32, False), (30, False), (33, False), (30, False)],
     [LOW, LOW_LOCK, LOW_LOCK, LOW_LOCK, IDLE, LOW]),
]


@pytest.mark.parametrize(
    "steps,expected",
    [case[1:] for case in SEQUENCE_CASES],
    ids=[case[0] for case in SEQUENCE_CASES],
)
def test_sequences(steps, expected):
    assert _run(steps) == expected


def test_replug_at_low_percent_alarms_again_immediately():
    """Review decision (Q5): after the charger stops the low alarm, unplugging
    again at <= 30% alarms at once; the 32% buffer is not applied."""
    assert _run([(20, False), (20, True), (21, False), (21, False)]) == \
        [LOW, IDLE, LOW, LOW]


def test_is_ringing_only_for_alarm_states():
    assert {s for s in AlarmState if s.is_ringing} == {LOW, HIGH}


def test_decide_is_pure_same_input_same_output():
    results = {decide(30, False, IDLE) for _ in range(5)}
    assert results == {LOW}


def test_custom_thresholds_override_config():
    kwargs = dict(low_threshold=20, rearm_above=25, high_threshold=90,
                  rearm_below=85)
    assert decide(25, False, IDLE, **kwargs) is IDLE
    assert decide(20, False, IDLE, **kwargs) is LOW
    assert decide(89, True, IDLE, **kwargs) is IDLE
    assert decide(90, True, IDLE, **kwargs) is HIGH


def test_config_defaults_match_requirements():
    assert config.LOW_THRESHOLD_PERCENT == 30
    assert config.REARM_ABOVE_PERCENT == 32
    assert config.HIGH_THRESHOLD_PERCENT == 80
    assert config.HIGH_REARM_BELOW_PERCENT == 78


@pytest.mark.parametrize("bad_percent", [-1, -0.1, 100.1, 101, math.nan])
def test_invalid_percent_rejected(bad_percent):
    with pytest.raises(ValueError, match="percent"):
        decide(bad_percent, False, IDLE)


@pytest.mark.parametrize("kwargs", [
    dict(low_threshold=32, rearm_above=32),    # low must be below re-arm
    dict(low_threshold=40, rearm_above=32),
    dict(low_threshold=-5),
    dict(rearm_above=79, rearm_below=78),      # buffers overlap
    dict(high_threshold=78, rearm_below=78),   # re-arm must be below high
    dict(high_threshold=101),
])
def test_invalid_thresholds_rejected(kwargs):
    with pytest.raises(ValueError):
        decide(50, False, IDLE, **kwargs)


def test_validate_thresholds_accepts_defaults():
    validate_thresholds(30, 32, 80, 78)  # must not raise
