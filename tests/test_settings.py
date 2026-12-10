import functools
from unittest import mock

import pytest

from battery_alarm import config
from battery_alarm import monitor as monitor_mod
from battery_alarm.alarm import AlarmKind
from battery_alarm.monitor import build_alarm, main
from battery_alarm.settings import ConfigError, Settings, load_settings
from battery_alarm.trigger import main as trigger_main

START_LOW = mock.call.start(AlarmKind.LOW)
STOP = mock.call.stop()


def ini(tmp_path, body, name="c.ini"):
    path = tmp_path / name
    path.write_text("[battery_alarm]\n" + body, encoding="utf-8")
    return path


def mock_alarm():
    return mock.Mock(spec=["start", "stop", "is_running", "kind"])


# ------------------------------------------------------------- defaults
def test_defaults_match_config_constants():
    s = Settings()
    assert (s.low_threshold, s.rearm_above, s.high_threshold, s.rearm_below) == (30, 32, 80, 78)
    assert s.check_interval == config.CHECK_INTERVAL_SECONDS == 30
    assert s.repeat_seconds == config.ALARM_REPEAT_SECONDS == 5
    assert s.snooze_seconds == config.SNOOZE_SECONDS == 300 and s.snooze_minutes == 5
    assert s.volume == 100


def test_load_with_no_files_returns_defaults():
    assert load_settings() == Settings()


# ------------------------------------------------------------ file + CLI
def test_load_all_values_from_file(tmp_path):
    path = ini(tmp_path, """
low_threshold = 20
rearm_above = 25
high_threshold = 90
rearm_below = 85
check_interval = 10
repeat_seconds = 2.5
snooze_minutes = 10
volume = 40
log_file = /tmp/x.log
""")
    s = load_settings(path)
    assert (s.low_threshold, s.rearm_above, s.high_threshold, s.rearm_below) == (20, 25, 90, 85)
    assert (s.check_interval, s.repeat_seconds, s.volume) == (10, 2.5, 40)
    assert s.snooze_seconds == 600 and s.log_file == "/tmp/x.log"


def test_file_values_are_optional_and_comments_allowed(tmp_path):
    path = ini(tmp_path, "volume = 50   # quieter at night\n; a comment line\n")
    assert load_settings(path) == Settings(volume=50)


def test_command_line_beats_file_beats_defaults(tmp_path):
    path = ini(tmp_path, "low_threshold = 25\nvolume = 40\n")
    s = load_settings(path, {"low_threshold": 20, "volume": None, "check_interval": 12})
    assert s.low_threshold == 20           # CLI wins
    assert s.volume == 40                  # file wins over default; None = not given
    assert s.check_interval == 12
    assert s.high_threshold == 80          # default


def test_default_config_file_is_used_when_present_and_skipped_when_missing():
    assert load_settings() == Settings()                       # no file: fine
    from pathlib import Path
    path = Path(config.CONFIG_FILE)
    path.parent.mkdir(parents=True)
    path.write_text("[battery_alarm]\nvolume = 10\n", encoding="utf-8")
    assert load_settings().volume == 10


def test_explicit_missing_config_file_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="config file not found"):
        load_settings(tmp_path / "nope.ini")


def test_valid_custom_thresholds_accepted():
    s = load_settings(overrides={"low_threshold": 20, "rearm_above": 25,
                                 "high_threshold": 90, "rearm_below": 85})
    assert s.high_threshold == 90


def test_thresholds_validated_together_across_file_and_command_line(tmp_path):
    path = ini(tmp_path, "low_threshold = 40\n")
    with pytest.raises(ConfigError, match="invalid thresholds"):
        load_settings(path)                              # 40 >= default rearm_above 32
    assert load_settings(path, {"rearm_above": 45}).low_threshold == 40


# --------------------------------------------------- invalid file values
INVALID_FILE_VALUES = [
    ("low_threshold = abc", "'low_threshold' must be a number, got 'abc'"),
    ("low_threshold = 30 31", "'low_threshold' must be a number"),
    ("low_threshold = nan", "finite"),
    ("low_threshold = inf", "finite"),
    ("low_threshold = -1", "'low_threshold' must be at least 0"),
    ("high_threshold = 101", "'high_threshold' must be at most 100"),
    ("rearm_above = -3", "'rearm_above' must be at least 0"),
    ("volume = 150", "'volume' must be at most 100"),
    ("volume = -1", "'volume' must be at least 0"),
    ("check_interval = 0", "'check_interval' must be greater than 0"),
    ("check_interval = -5", "'check_interval' must be greater than 0"),
    ("repeat_seconds = 0", "'repeat_seconds' must be greater than 0"),
    ("snooze_minutes = 0", "'snooze_minutes' must be greater than 0"),
    ("snooze_minutes = 5000", "'snooze_minutes' must be at most 1440"),
    ("low_treshold = 30", "unknown setting 'low_treshold'"),
    ("log_file =", "'log_file' must be a non-empty"),
    ("low_threshold = 40", "invalid thresholds"),
    ("low_threshold = 32", "invalid thresholds"),
    ("rearm_above = 79", "invalid thresholds"),
    ("rearm_below = 80", "invalid thresholds"),
    ("high_threshold = 70\nrearm_below = 75", "invalid thresholds"),
]


@pytest.mark.parametrize("body,message", INVALID_FILE_VALUES,
                         ids=[b.replace("\n", "; ") for b, _ in INVALID_FILE_VALUES])
def test_invalid_file_values_rejected_with_clear_message(tmp_path, body, message):
    with pytest.raises(ConfigError) as exc:
        load_settings(ini(tmp_path, body + "\n"))
    assert message in str(exc.value)
    assert "c.ini" in str(exc.value) or "invalid thresholds" in str(exc.value)


@pytest.mark.parametrize("content,message", [
    ("", "missing the [battery_alarm] section"),
    ("[other]\nvolume = 5\n", "unknown section [other]"),
    ("volume = 5\n", "File contains no section headers"),
    ("[battery_alarm]\nvolume\n", "volume"),
])
def test_bad_file_structure_rejected(tmp_path, content, message):
    path = tmp_path / "bad.ini"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match="bad.ini") as exc:
        load_settings(path)
    assert message in str(exc.value)


def test_unreadable_encoding_rejected(tmp_path):
    path = tmp_path / "bin.ini"
    path.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(ConfigError):
        load_settings(path)


@pytest.mark.parametrize("name,value,message", [
    ("volume", 150, "command line: 'volume' must be at most 100"),
    ("low_threshold", -5, "command line: 'low_threshold' must be at least 0"),
    ("check_interval", 0, "must be greater than 0"),
    ("snooze_minutes", 0, "must be greater than 0"),
    ("volume", float("nan"), "finite"),
    ("volume", "loud", "must be a number"),
    ("low_threshold", 40, "invalid thresholds"),
])
def test_invalid_command_line_values_rejected(name, value, message):
    with pytest.raises(ConfigError, match=message):
        load_settings(overrides={name: value})


# ------------------------------------------------------- main() wiring
def run_main(tmp_path, *args, alarm=None):
    alarm = alarm or mock_alarm()
    log = tmp_path / "m.log"
    code = main(["--simulate", "25", "22", "20", "--interval", "0.001",
                 "--log-file", str(log), *args], alarm=alarm)
    return code, alarm, log


@pytest.mark.parametrize("args,needle", [
    (["--volume", "150"], "'volume' must be at most 100"),
    (["--volume", "-1"], "'volume' must be at least 0"),
    (["--low", "40"], "invalid thresholds"),
    (["--high", "101"], "'high_threshold' must be at most 100"),
    (["--rearm-below", "85"], "invalid thresholds"),
    (["--snooze-minutes", "0"], "'snooze_minutes' must be greater than 0"),
    (["--repeat", "0"], "'repeat_seconds' must be greater than 0"),
])
def test_main_rejects_invalid_settings_with_clear_error(tmp_path, capsys, args, needle):
    code, alarm, log = run_main(tmp_path, *args)
    assert code == 2
    err = capsys.readouterr().err
    assert "Configuration error" in err and needle in err
    assert alarm.mock_calls == [] and not log.exists()


def test_main_rejects_missing_and_bad_config_files(tmp_path, capsys):
    code, _, _ = run_main(tmp_path, "--config", str(tmp_path / "nope.ini"))
    assert code == 2 and "config file not found" in capsys.readouterr().err
    code, _, _ = run_main(tmp_path, "--config", str(ini(tmp_path, "volume = loud\n")))
    assert code == 2 and "'volume' must be a number" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["abc", "nan", "inf"])
def test_non_numeric_command_line_value_exits_2(tmp_path, bad):
    with pytest.raises(SystemExit) as exc:
        run_main(tmp_path, "--volume", bad)
    assert exc.value.code == 2


def test_default_thresholds_ring_from_the_first_reading_at_25(tmp_path):
    code, alarm, log = run_main(tmp_path)
    assert code == 0
    assert alarm.mock_calls == [START_LOW, STOP]
    assert "alarm STARTED: low (battery at 25%" in log.read_text(encoding="utf-8")


def test_configured_threshold_changes_when_the_alarm_rings(tmp_path):
    # readings are 25, 22, 20 (unplugged); with --low 20 only the last one rings
    code, alarm, log = run_main(tmp_path, "--low", "20", "--rearm-above", "25")
    assert code == 0
    assert alarm.mock_calls == [START_LOW, STOP]
    started = [l for l in log.read_text(encoding="utf-8").splitlines()
               if "alarm STARTED" in l]
    assert len(started) == 1
    assert "battery at 20%, at or below 20% and not charging" in started[0]


def test_config_file_settings_are_used_by_main(tmp_path):
    path = ini(tmp_path, "low_threshold = 20\nrearm_above = 25\n")
    code, alarm, log = run_main(tmp_path, "--config", str(path))
    assert code == 0 and alarm.mock_calls == [START_LOW, STOP]
    assert "at or below 20%" in log.read_text(encoding="utf-8")


def test_command_line_beats_config_file_in_main(tmp_path):
    path = ini(tmp_path, "low_threshold = 20\nrearm_above = 25\n")
    # CLI sets low back to 30 / rearm 32 -> the alarm rings from the first reading (25%)
    code, alarm, log = run_main(tmp_path, "--config", str(path), "--low", "30",
                                "--rearm-above", "32")
    assert code == 0
    assert "alarm STARTED: low (battery at 25%" in log.read_text(encoding="utf-8")


def test_startup_log_shows_effective_settings(tmp_path):
    _, _, log = run_main(tmp_path, "--volume", "40", "--snooze-minutes", "10")
    text = log.read_text(encoding="utf-8")
    assert "snooze 10 min" in text and "volume 40%" in text


def test_stale_control_request_is_discarded_at_startup(tmp_path):
    from battery_alarm.control import Command, write_command
    control = tmp_path / "control.json"
    write_command(control, Command("snooze", 300))
    code, alarm, log = run_main(tmp_path, "--control-file", str(control))
    assert code == 0
    assert "SNOOZED" not in log.read_text(encoding="utf-8")
    assert not control.exists()


# ----------------------------------------------------------- build_alarm
def test_build_alarm_applies_volume_thresholds_and_repeat(monkeypatch):
    plays, notes = [], []
    monkeypatch.setattr(monitor_mod, "play_sound",
                        lambda kind, system=None, volume=100.0: plays.append((kind, volume)))
    monkeypatch.setattr(monitor_mod, "send_notification",
                        lambda kind, system=None, low=None, high=None: notes.append((kind, low, high)))
    alarm = build_alarm(Settings(volume=40, low_threshold=20, rearm_above=25,
                                 high_threshold=90, rearm_below=85, repeat_seconds=2))
    assert alarm._repeat == 2
    alarm._sound_fn(AlarmKind.LOW)
    alarm._notify_fn(AlarmKind.HIGH)
    assert plays == [(AlarmKind.LOW, 40)]
    assert notes == [(AlarmKind.HIGH, 20, 90)]


# ------------------------------------------------------------- trigger
def test_trigger_volume_validated_and_accepted():
    with pytest.raises(SystemExit) as exc:
        trigger_main(["--percent", "20", "--volume", "150"], alarm=mock_alarm(),
                     sleep=lambda s: None)
    assert exc.value.code == 2
    alarm = mock_alarm()
    assert trigger_main(["--percent", "20", "--volume", "30", "--duration", "1"],
                        alarm=alarm, sleep=lambda s: None) == 0
    assert alarm.mock_calls == [START_LOW, STOP]
