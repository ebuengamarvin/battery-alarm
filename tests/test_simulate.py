import pytest

from battery_alarm.decision import AlarmState
from battery_alarm.simulate import main, parse_step, run


@pytest.mark.parametrize("token,expected", [
    ("28", (28.0, False)),
    ("28c", (28.0, True)),
    ("28C", (28.0, True)),
    ("99.5c", (99.5, True)),
])
def test_parse_step(token, expected):
    assert parse_step(token) == expected


@pytest.mark.parametrize("token", ["abc", "c", "", "150", "-5", "12x"])
def test_parse_step_rejects_bad_input(token):
    with pytest.raises(ValueError):
        parse_step(token)


def test_run_matches_spec_sequence():
    steps = [parse_step(t) for t in "35 30 28 28c 31c 33c".split()]
    assert run(steps) == [
        AlarmState.IDLE, AlarmState.LOW_ALARM, AlarmState.LOW_ALARM,
        AlarmState.LOW_LOCKOUT, AlarmState.LOW_LOCKOUT, AlarmState.IDLE]


def test_cli_prints_table(capsys):
    assert main(["35", "30"]) == 0
    out = capsys.readouterr().out
    assert "low_alarm" in out and "YES" in out


def test_cli_bad_step_exits_2(capsys):
    assert main(["abc"]) == 2
    assert "not a valid step" in capsys.readouterr().err
