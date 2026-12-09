from unittest import mock

import pytest

from battery_alarm.alarm import AlarmKind
from battery_alarm.trigger import main


def fake_alarm():
    return mock.Mock(spec=["start", "stop", "is_running", "kind"])


def test_low_percent_starts_low_alarm_and_stops_after_duration(capsys):
    alarm, sleeps = fake_alarm(), []
    assert main(["--percent", "20", "--duration", "3"], alarm=alarm,
                sleep=sleeps.append) == 0
    assert alarm.mock_calls == [mock.call.start(AlarmKind.LOW), mock.call.stop()]
    assert sleeps == [1, 1, 1]
    out = capsys.readouterr().out
    assert "main loop alive" in out and "Alarm stopped" in out


def test_high_percent_charging_starts_high_alarm():
    alarm = fake_alarm()
    main(["--percent", "85", "--charging", "--duration", "1"], alarm=alarm,
         sleep=lambda s: None)
    assert alarm.mock_calls == [mock.call.start(AlarmKind.HIGH), mock.call.stop()]


def test_normal_value_rings_nothing(capsys):
    alarm = fake_alarm()
    assert main(["--percent", "50"], alarm=alarm, sleep=lambda s: None) == 0
    assert alarm.mock_calls == []
    assert "No alarm" in capsys.readouterr().out


def test_ctrl_c_stops_alarm_cleanly(capsys):
    alarm = fake_alarm()

    def interrupt(seconds):
        raise KeyboardInterrupt

    assert main(["--percent", "10", "--duration", "5"], alarm=alarm,
                sleep=interrupt) == 0
    assert alarm.mock_calls == [mock.call.start(AlarmKind.LOW), mock.call.stop()]
    assert "Interrupted" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [
    ["--percent", "abc"], ["--percent", "101"], ["--percent", "-1"],
    ["--percent", "20", "--duration", "0"], ["--percent", "20", "--duration", "x"], [],
])
def test_bad_arguments_exit_2(argv):
    with pytest.raises(SystemExit) as exc:
        main(argv, alarm=fake_alarm(), sleep=lambda s: None)
    assert exc.value.code == 2
