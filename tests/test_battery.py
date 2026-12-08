from collections import namedtuple
from datetime import datetime
from unittest import mock

import psutil
import pytest

from battery_alarm.__main__ import format_status, main
from battery_alarm.battery import BatteryStatus, NoBatteryError, read_battery

# Mirrors psutil's real return type.
SBattery = namedtuple("sbattery", "percent secsleft power_plugged")
PATCH_TARGET = "battery_alarm.battery.psutil.sensors_battery"


def test_normal_value_not_charging():
    with mock.patch(PATCH_TARGET, return_value=SBattery(57.0, 7200, False)):
        assert read_battery() == BatteryStatus(57.0, False)


def test_charging():
    with mock.patch(PATCH_TARGET, return_value=SBattery(42.5, -2, True)):
        assert read_battery() == BatteryStatus(42.5, True)


@pytest.mark.parametrize("percent", [0, 100])
def test_boundary_percentages(percent):
    with mock.patch(PATCH_TARGET, return_value=SBattery(percent, 0, False)):
        assert read_battery().percent == float(percent)


def test_unknown_plugged_state_treated_as_not_charging():
    with mock.patch(PATCH_TARGET, return_value=SBattery(50, 0, None)):
        assert read_battery().is_charging is False


def test_no_battery_returns_none():
    with mock.patch(PATCH_TARGET, return_value=None):
        with pytest.raises(NoBatteryError):
            read_battery()


def test_sensors_battery_missing(monkeypatch):
    monkeypatch.delattr(psutil, "sensors_battery", raising=False)
    with pytest.raises(NoBatteryError):
        read_battery()


def test_format_status():
    text = format_status(30.0, False, datetime(2026, 1, 1, 9, 5, 7))
    assert text == "[09:05:07] Battery:  30.0% | Charging: no"


def test_cli_once_prints_and_exits_zero(capsys):
    with mock.patch(PATCH_TARGET, return_value=SBattery(80, 0, True)):
        assert main(["--once"]) == 0
    assert "80.0%" in capsys.readouterr().out


def test_cli_no_battery_exits_cleanly(capsys):
    with mock.patch(PATCH_TARGET, return_value=None):
        assert main(["--once"]) == 1
    assert "No battery" in capsys.readouterr().err
