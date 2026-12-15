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
    (["settings"], ("settings", [])),
    (["startup", "enable"], ("startup", ["enable"])),
    (["startup", "enable", "--", "--interval", "9"], ("startup", ["enable", "--", "--interval", "9"])),
    (["settings", "--config", "x.ini"], ("settings", ["--config", "x.ini"])),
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


# ------------------------------------- the settings window and two executables
def test_settings_entry_script_works_from_any_directory(tmp_path):
    for extra in ([], ["settings"]):                       # both spellings
        result = subprocess.run(
            [sys.executable, str(ROOT / "run_settings.py"), *extra, "--help"],
            cwd=tmp_path, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
        assert "--config" in result.stdout


def test_cli_settings_command_without_a_display_fails_politely(monkeypatch, capsys):
    from battery_alarm import gui
    monkeypatch.setattr(gui, "tk", None)
    assert cli.main(["settings"]) == 1
    assert "python3-tk" in capsys.readouterr().err


@pytest.fixture
def builds(monkeypatch):
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    ran = []
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, cwd=None: ran.append(cmd) or mock.Mock(returncode=0))
    return ran


def test_both_executables_are_built_by_default(builds, capsys):
    assert build_executable.main([]) == 0
    assert [c[c.index("--name") + 1] for c in builds] == ["battery-alarm", "battery-alarm-settings"]
    assert builds[0][-1].endswith("run_battery_alarm.py")
    assert builds[1][-1].endswith("run_settings.py")
    out = capsys.readouterr().out
    assert "battery-alarm-settings" in out and out.count("Built:") == 2


def test_each_build_gets_its_own_work_folder(builds):
    build_executable.main([])
    work = [c[c.index("--workpath") + 1] for c in builds]
    assert work[0] != work[1]


@pytest.mark.parametrize("only,names", [("cli", ["battery-alarm"]),
                                        ("settings", ["battery-alarm-settings"])])
def test_only_one_executable(builds, only, names):
    assert build_executable.main(["--only", only]) == 0
    assert [c[c.index("--name") + 1] for c in builds] == names


def test_window_executable_has_no_console_only_on_windows(builds, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    build_executable.main([])
    assert "--noconsole" not in builds[0]                    # the CLI keeps its console
    assert "--noconsole" in builds[1]
    builds.clear()
    monkeypatch.setattr(sys, "platform", "linux")
    build_executable.main([])
    assert "--noconsole" not in builds[0] and "--noconsole" not in builds[1]


def test_no_console_flag_applies_to_the_cli_executable(builds):
    build_executable.main(["--no-console", "--only", "cli"])
    assert "--noconsole" in builds[0]


def test_a_failed_first_build_stops_the_second(monkeypatch):
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    ran = []
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, cwd=None: ran.append(cmd) or mock.Mock(returncode=3))
    assert build_executable.main([]) == 3 and len(ran) == 1


def test_building_the_window_without_tkinter_explains_how_to_fix_it(monkeypatch, capsys):
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name: None if name == "tkinter" else object())
    assert build_executable.main([]) == 2
    err = capsys.readouterr().err
    assert "sudo apt install python3-tk" in err and "--only cli" in err


def test_the_command_line_build_does_not_need_tkinter(monkeypatch, builds):
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name: None if name == "tkinter" else object())
    assert build_executable.main(["--only", "cli"]) == 0


def test_settings_program_can_run_any_command_for_a_window_less_login_job(tmp_path):
    """On Windows battery-alarm-settings.exe has no console; the login entry runs
    `battery-alarm-settings.exe monitor`, so it must accept other commands."""
    result = subprocess.run(
        [sys.executable, str(ROOT / "run_settings.py"), "simulate", "35", "30"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "low_alarm" in result.stdout
    result = subprocess.run(
        [sys.executable, str(ROOT / "run_settings.py"), "startup", "status"],
        cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0 and "Start at login:" in result.stdout


def test_startup_command_is_wired_into_the_cli(capsys):
    assert "startup" in cli.COMMANDS
    from battery_alarm import startup
    assert cli._load("startup") is startup.main
    assert cli.main(["--help"]) == 0 and "startup" in capsys.readouterr().out
