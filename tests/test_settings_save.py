import configparser
import os

import pytest

from battery_alarm.settings import (
    ConfigError, Settings, dump_settings, load_settings, save_settings,
    settings_from_values,
)

CUSTOM = Settings(low_threshold=20, rearm_above=25, high_threshold=90,
                  rearm_below=85, check_interval=10, repeat_seconds=2.5,
                  snooze_seconds=600, volume=40)


# ---------------------------------------------------------------- dump
def test_dump_of_defaults_is_exact():
    assert dump_settings(Settings()) == """\
# Battery Alarm settings.
# Written by the Battery Alarm settings window. You can also edit this
# file by hand: a running monitor picks up changes within a second.
# (Comments are not kept when the settings window saves.)

[battery_alarm]
low_threshold = 30
rearm_above = 32
high_threshold = 80
rearm_below = 78
check_interval = 30
repeat_seconds = 5
snooze_minutes = 5
volume = 100
"""


def test_dump_writes_whole_numbers_without_decimals_and_keeps_fractions():
    text = dump_settings(CUSTOM)
    assert "low_threshold = 20\n" in text and "repeat_seconds = 2.5\n" in text
    assert "snooze_minutes = 10\n" in text and ".0" not in text


def test_dump_includes_log_file_only_when_set():
    assert "log_file" not in dump_settings(Settings())
    assert "log_file = /tmp/x.log" in dump_settings(Settings(log_file="/tmp/x.log"))


def test_dump_is_valid_ini():
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(dump_settings(CUSTOM))
    assert parser["battery_alarm"]["high_threshold"] == "90"


# ------------------------------------------------------- save and reload
@pytest.mark.parametrize("settings", [
    Settings(), CUSTOM, Settings(log_file="/var/log/ba.log", volume=0),
    Settings(low_threshold=12.5, rearm_above=14, snooze_seconds=90, repeat_seconds=0.5)])
def test_saved_file_loads_back_identically(tmp_path, settings):
    path = save_settings(tmp_path / "config.ini", settings)
    assert load_settings(path) == settings


def test_save_creates_missing_folders_and_returns_the_path(tmp_path):
    target = tmp_path / "a" / "b" / "config.ini"
    assert save_settings(target, Settings()) == target and target.is_file()


def test_save_leaves_no_temporary_file_behind(tmp_path):
    save_settings(tmp_path / "config.ini", CUSTOM)
    assert [p.name for p in tmp_path.iterdir()] == ["config.ini"]


def test_save_replaces_an_existing_file(tmp_path):
    path = tmp_path / "config.ini"
    path.write_text("[battery_alarm]\nvolume = 1\n")
    save_settings(path, CUSTOM)
    assert load_settings(path) == CUSTOM


def test_save_expands_the_home_folder(tmp_path, monkeypatch):
    # "~" comes from HOME on Linux/macOS but from USERPROFILE on Windows
    # (Python ignores HOME there), so point both at the temporary folder.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    save_settings("~/ba/config.ini", Settings())
    assert (tmp_path / "ba" / "config.ini").is_file()


def test_save_to_an_impossible_place_raises_oserror(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file")
    with pytest.raises(OSError):
        save_settings(blocker / "sub" / "config.ini", Settings())


def test_a_failed_save_does_not_damage_the_old_file(tmp_path, monkeypatch):
    path = save_settings(tmp_path / "config.ini", CUSTOM)

    def boom(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        save_settings(path, Settings())
    assert load_settings(path) == CUSTOM


# ------------------------------------------------- settings_from_values
def test_values_are_validated_like_the_config_file():
    s = settings_from_values({"low_threshold": 20, "rearm_above": 25,
                              "snooze_minutes": 10, "volume": 40})
    assert (s.low_threshold, s.snooze_seconds, s.volume) == (20, 600, 40)


@pytest.mark.parametrize("values,message", [
    ({"volume": 150}, "'volume' must be at most 100"),
    ({"low_threshold": 40}, "invalid thresholds"),
    ({"nonsense": 1}, "unknown setting 'nonsense'"),
    ({"volume": "loud"}, "must be a number"),
])
def test_invalid_values_rejected(values, message):
    with pytest.raises(ConfigError, match=message):
        settings_from_values(values)
