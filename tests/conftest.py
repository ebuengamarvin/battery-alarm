"""Keep every test away from the real ~/.battery_alarm folder.

Without this, a config.ini, control file or log on the developer's own
machine could change test results (or be modified by them).
"""
import pytest

from battery_alarm import config


@pytest.fixture(autouse=True)
def _isolated_user_files(tmp_path, monkeypatch):
    home = tmp_path / "battery_alarm_home"
    monkeypatch.setattr(config, "CONFIG_FILE", str(home / "config.ini"))
    monkeypatch.setattr(config, "CONTROL_FILE", str(home / "control.json"))
    monkeypatch.setattr(config, "LOG_FILE", str(home / "battery_alarm.log"))
    monkeypatch.setattr(config, "LOCK_FILE", str(home / "monitor.pid"))
