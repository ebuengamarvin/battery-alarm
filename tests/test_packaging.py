import importlib.util
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

from battery_alarm import alarm as alarm_mod
from battery_alarm import build_executable, cli
from battery_alarm.monitor import main as monitor_main
from battery_alarm.monitor import setup_logging, shutdown_logging

ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------- dispatcher
@pytest.fixture
def routed(monkeypatch):
    calls = []

    def fake_load(name):
        def run(args):
            calls.append((name, list(args)))
            return 0
        return run

    monkeypatch.setattr(cli, "_load", fake_load)
    return calls


@pytest.mark.parametrize("argv,expected", [
    ([], ("monitor", [])),
    (["--interval", "5"], ("monitor", ["--interval", "5"])),        # no command = monitor
    (["monitor", "--low", "25"], ("monitor", ["--low", "25"])),
    (["snooze", "--minutes", "3"], ("snooze", ["--minutes", "3"])),
    (["read", "--once"], ("read", ["--once"])),
    (["simulate", "35", "30"], ("simulate", ["35", "30"])),
    (["trigger", "--percent", "20"], ("trigger", ["--percent", "20"])),
    (["service", "show"], ("service", ["show"])),
    (["build", "--no-console"], ("build", ["--no-console"])),
    (["bogus"], ("monitor", ["bogus"])),                             # left to argparse
])
def test_dispatch(routed, argv, expected):
    assert cli.main(argv) == 0
    assert routed == [expected]


def test_dispatch_returns_the_command_exit_code(monkeypatch):
    monkeypatch.setattr(cli, "_load", lambda name: (lambda args: 7))
    assert cli.main(["monitor"]) == 7


def test_help_lists_every_command(capsys):
    assert cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    for command in cli.COMMANDS:
        assert command in out


def test_commands_really_load_and_run():
    assert cli.main(["simulate", "35", "30", "28c"]) == 0
    assert cli.main(["service", "show", "--target", "systemd"]) == 0
    for command in cli.COMMANDS:
        assert callable(cli._load(command))


def test_entry_script_works_from_any_directory(tmp_path):
    result = subprocess.run(
        [sys.executable, str(ROOT / "run_battery_alarm.py"), "simulate", "35", "30"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "low_alarm" in result.stdout


# ------------------------------------------------------- build script
def test_build_command_flags():
    cmd = build_executable.build_command("py", "run.py", name="x", dist="d", work="w", spec="s")
    assert cmd[:3] == ["py", "-m", "PyInstaller"]
    assert "--onefile" in cmd and "--noconsole" not in cmd
    assert cmd[cmd.index("--name") + 1] == "x"
    assert cmd[cmd.index("--distpath") + 1] == "d"
    assert cmd[-1] == "run.py"


def test_build_command_no_console():
    assert "--noconsole" in build_executable.build_command("py", "run.py", console=False)


def test_build_explains_when_pyinstaller_is_missing(monkeypatch, capsys):
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert build_executable.main([]) == 2
    err = capsys.readouterr().err
    assert "pip install pyinstaller" in err and "build-time" in err


def test_build_runs_pyinstaller_on_the_entry_script(monkeypatch, capsys):
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    ran = []
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, cwd=None: ran.append((cmd, cwd)) or mock.Mock(returncode=0))
    assert build_executable.main(["--no-console"]) == 0
    cmd, cwd = ran[0]
    assert "--noconsole" in cmd and cmd[-1].endswith("run_battery_alarm.py")
    assert cwd == build_executable.ROOT
    assert "Built:" in capsys.readouterr().out


def test_build_passes_on_a_failure_code(monkeypatch):
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(subprocess, "run", lambda cmd, cwd=None: mock.Mock(returncode=1))
    assert build_executable.main([]) == 1


# ----------------------------------------- running with no console at all
def test_alarm_fallbacks_survive_having_no_stdout_or_stderr(monkeypatch):
    """pythonw.exe (Windows background) has sys.stdout = sys.stderr = None."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    alarm_mod._terminal_bell()
    alarm_mod._console_notice("Battery low", "plug in")
    monkeypatch.setattr(alarm_mod, "build_sound_command", lambda *a, **k: None)
    alarm_mod.play_sound(alarm_mod.AlarmKind.LOW, system="Linux")


def test_logging_without_a_console_still_writes_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stderr", None)
    log = tmp_path / "m.log"
    assert setup_logging(log) == log
    import logging
    logging.getLogger("battery_alarm.monitor").info("hello from the background")
    shutdown_logging()
    assert "hello from the background" in log.read_text()


def test_monitor_runs_end_to_end_with_no_console_at_all(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(sys, "stdin", None)
    alarm = mock.Mock(spec=["start", "stop", "is_running", "kind"])
    log = tmp_path / "m.log"
    assert monitor_main(["--simulate", "20", "20", "--interval", "0.001",
                         "--log-file", str(log)], alarm=alarm) == 0
    assert "alarm STARTED: low" in log.read_text()


def test_quiet_flag_silences_the_console_but_not_the_log(tmp_path, capsys):
    log = tmp_path / "m.log"
    alarm = mock.Mock(spec=["start", "stop", "is_running", "kind"])
    assert monitor_main(["--simulate", "20", "--interval", "0.001", "--quiet",
                         "--log-file", str(log)], alarm=alarm) == 0
    assert capsys.readouterr().err == ""
    assert "alarm STARTED: low" in log.read_text()


def test_read_command_does_not_depend_on_the_package_main_module():
    """Regression: the packaged executable cannot import battery_alarm.__main__."""
    assert cli._load("read").__module__ == "battery_alarm.reader"


def test_python_dash_m_battery_alarm_still_runs_the_reader(tmp_path):
    result = subprocess.run([sys.executable, "-m", "battery_alarm", "--help"],
                            cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0 and "--once" in result.stdout
