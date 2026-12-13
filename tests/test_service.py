import configparser
import plistlib
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from battery_alarm import service
from battery_alarm.service import (
    default_path, default_script, default_target, launch_command, main,
    next_steps, render, render_autostart_desktop, render_launcher_desktop,
    render_launchd_plist, render_systemd_unit, render_windows_task_xml, windowless,
)

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
CMD = ["/usr/bin/python3", "/home/me/battery-alarm/run_battery_alarm.py", "monitor"]
SPACED = ["/home/my name/venv/bin/python", "/home/my name/battery alarm/run_battery_alarm.py",
          "monitor", "--interval", "20"]


# -------------------------------------------------------------- helpers
@pytest.mark.parametrize("system,target", [
    ("Linux", "systemd"), ("Darwin", "launchd"), ("Windows", "windows")])
def test_default_target(system, target):
    assert default_target(system) == target


def test_default_target_unknown_os():
    with pytest.raises(ValueError, match="no startup support"):
        default_target("Plan9")


@pytest.mark.parametrize("given,expected", [
    ("C:\\Python312\\python.exe", "C:\\Python312\\pythonw.exe"),
    ("C:\\Program Files\\Python 3\\PYTHON.EXE", "C:\\Program Files\\Python 3\\pythonw.exe"),
    ("C:\\Python312\\pythonw.exe", "C:\\Python312\\pythonw.exe"),
    ("C:\\tools\\battery-alarm.exe", "C:\\tools\\battery-alarm.exe"),
])
def test_windowless(given, expected):
    assert windowless(given) == expected


def test_launch_command_for_python():
    assert launch_command("systemd", "/v/bin/python", "/p/run_battery_alarm.py", False,
                          ["--interval", "20"]) == [
        "/v/bin/python", "/p/run_battery_alarm.py", "monitor", "--interval", "20"]


def test_launch_command_windows_uses_pythonw():
    cmd = launch_command("windows", "C:\\Py\\python.exe", "C:\\p\\run_battery_alarm.py", False)
    assert cmd == ["C:\\Py\\pythonw.exe", "C:\\p\\run_battery_alarm.py", "monitor"]


def test_launch_command_for_packaged_executable():
    assert launch_command("systemd", "/opt/battery-alarm", None, True, ["--low", "25"]) == [
        "/opt/battery-alarm", "monitor", "--low", "25"]


def test_default_script_exists():
    assert Path(default_script()).is_file()


# ---------------------------------------------------------------- systemd
def parse_unit(text):
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read_string(text)
    return parser


def test_systemd_unit_structure():
    unit = parse_unit(render_systemd_unit(CMD))
    assert unit["Service"]["ExecStart"] == " ".join(CMD)
    assert unit["Service"]["Restart"] == "on-failure"
    assert unit["Service"]["RestartPreventExitStatus"] == "1 2 3"
    assert unit["Install"]["WantedBy"] == "default.target"


def test_systemd_quotes_paths_with_spaces():
    line = parse_unit(render_systemd_unit(SPACED))["Service"]["ExecStart"]
    assert line == ('"/home/my name/venv/bin/python" '
                    '"/home/my name/battery alarm/run_battery_alarm.py" monitor --interval 20')


def test_systemd_escapes_percent_and_dollar():
    line = parse_unit(render_systemd_unit(["/p/100%/py", "a$b", "monitor"]))["Service"]["ExecStart"]
    assert "100%%" in line and "a$$b" in line


# ---------------------------------------------------------------- autostart
def test_autostart_entry():
    entry = parse_unit(render_autostart_desktop(CMD))["Desktop Entry"]
    assert entry["Exec"] == " ".join(CMD)
    assert entry["Terminal"] == "false" and entry["Type"] == "Application"


def test_autostart_quotes_spaces_and_percent():
    entry = parse_unit(render_autostart_desktop(SPACED + ["50%"]))["Desktop Entry"]
    assert entry["Exec"].startswith('"/home/my name/venv/bin/python" ')
    assert entry["Exec"].endswith("50%%")


# ------------------------------------------------------------------ launchd
def test_launchd_plist_roundtrip():
    data = plistlib.loads(render_launchd_plist(CMD, "/Users/me/.battery_alarm/launchd.log").encode())
    assert data["Label"] == "com.batteryalarm.monitor"
    assert data["ProgramArguments"] == CMD
    assert data["RunAtLoad"] is True
    assert data["KeepAlive"] == {"SuccessfulExit": False}
    assert data["StandardOutPath"] == data["StandardErrorPath"] == "/Users/me/.battery_alarm/launchd.log"


def test_launchd_survives_xml_special_characters():
    command = ["/Users/a&b/<py>/python", "/x/run_battery_alarm.py", "monitor"]
    data = plistlib.loads(render_launchd_plist(command, "/l").encode())
    assert data["ProgramArguments"] == command


# ------------------------------------------------------- Windows scheduler
def parse_task(text):
    return ET.fromstring(text.split("?>", 1)[1])


def test_windows_task_keeps_running_on_battery_power():
    """The two defaults that would silently break a battery monitor."""
    root = parse_task(render_windows_task_xml(
        ["C:\\Py\\pythonw.exe", "C:\\p\\run_battery_alarm.py", "monitor"]))
    settings = root.find("t:Settings", NS)
    assert settings.find("t:DisallowStartIfOnBatteries", NS).text == "false"
    assert settings.find("t:StopIfGoingOnBatteries", NS).text == "false"
    assert settings.find("t:ExecutionTimeLimit", NS).text == "PT0S"     # no 72 h kill
    assert settings.find("t:MultipleInstancesPolicy", NS).text == "IgnoreNew"


def test_windows_task_action_and_trigger():
    root = parse_task(render_windows_task_xml(SPACED, user="PC\\me"))
    exe = root.find("t:Actions/t:Exec", NS)
    assert exe.find("t:Command", NS).text == SPACED[0]
    assert exe.find("t:Arguments", NS).text == subprocess.list2cmdline(SPACED[1:])
    assert '"/home/my name/battery alarm/run_battery_alarm.py"' in exe.find("t:Arguments", NS).text
    assert root.find("t:Triggers/t:LogonTrigger", NS) is not None
    assert root.find("t:Triggers/t:LogonTrigger/t:UserId", NS).text == "PC\\me"
    assert root.find("t:Principals/t:Principal/t:UserId", NS).text == "PC\\me"


def test_windows_task_without_user_has_no_userid():
    root = parse_task(render_windows_task_xml(CMD))
    assert root.find("t:Triggers/t:LogonTrigger/t:UserId", NS) is None
    assert root.find("t:Principals/t:Principal/t:UserId", NS) is None


def test_windows_task_escapes_xml_characters():
    command = ["C:\\A&B\\pythonw.exe", "C:\\x<y>\\run_battery_alarm.py", "monitor"]
    root = parse_task(render_windows_task_xml(command, user="D\\o&o"))
    exe = root.find("t:Actions/t:Exec", NS)
    assert exe.find("t:Command", NS).text == command[0]
    assert "x<y>" in exe.find("t:Arguments", NS).text


# ------------------------------------------------------ locations, steps
def test_default_paths(tmp_path):
    assert default_path("systemd", tmp_path) == tmp_path / ".config/systemd/user/battery-alarm.service"
    assert default_path("autostart", tmp_path) == tmp_path / ".config/autostart/battery-alarm.desktop"
    assert default_path("launchd", tmp_path) == tmp_path / "Library/LaunchAgents/com.batteryalarm.monitor.plist"
    assert default_path("windows", tmp_path) == tmp_path / ".battery_alarm/battery-alarm-task.xml"
    assert default_path("launcher", tmp_path) == (
        tmp_path / ".local/share/applications/battery-alarm-settings.desktop")


def test_next_steps_mention_the_right_tools(tmp_path):
    systemd = "\n".join(next_steps("systemd", tmp_path / "x.service"))
    assert "systemctl --user enable --now battery-alarm.service" in systemd
    assert "journalctl --user -u battery-alarm.service" in systemd
    assert "launchctl bootstrap gui/$(id -u)" in "\n".join(next_steps("launchd", tmp_path / "x.plist"))
    windows = "\n".join(next_steps("windows", tmp_path / "x.xml"))
    assert "schtasks /Create" in windows and "/XML" in windows and "/Delete" in windows
    assert "login" in "\n".join(next_steps("autostart", tmp_path / "x.desktop"))


def test_render_rejects_unknown_target():
    with pytest.raises(ValueError):
        render("cron", CMD)


# --------------------------------------------------------------------- CLI
def test_show_prints_file_and_steps_without_writing(tmp_path, capsys):
    assert main(["show", "--target", "systemd"], home=tmp_path) == 0
    out = capsys.readouterr().out
    assert "ExecStart=" in out and "Next steps" in out
    assert not (tmp_path / ".config").exists()


def test_install_writes_standard_location(tmp_path, capsys):
    assert main(["install", "--target", "autostart"], home=tmp_path) == 0
    path = tmp_path / ".config/autostart/battery-alarm.desktop"
    assert "Exec=" in path.read_text()
    assert f"Wrote {path}" in capsys.readouterr().out


def test_extra_arguments_after_double_dash_reach_the_monitor(tmp_path):
    out = tmp_path / "unit.service"
    assert main(["install", "--target", "systemd", "--output", str(out),
                 "--", "--interval", "20", "--low", "25"], home=tmp_path) == 0
    line = parse_unit(out.read_text())["Service"]["ExecStart"]
    assert line.endswith("monitor --interval 20 --low 25")


def test_own_options_are_not_swallowed_by_the_monitor_arguments(tmp_path, capsys):
    """Regression: --target after `show` once ended up inside ExecStart."""
    main(["show", "--target", "systemd", "--", "--interval", "20"], home=tmp_path)
    exec_line = [l for l in capsys.readouterr().out.splitlines() if l.startswith("ExecStart=")][0]
    assert "--target" not in exec_line and exec_line.endswith("monitor --interval 20")


def test_install_refuses_to_overwrite_without_force(tmp_path, capsys):
    out = tmp_path / "x.service"
    out.write_text("mine")
    assert main(["install", "--target", "systemd", "--output", str(out)], home=tmp_path) == 1
    assert out.read_text() == "mine"
    assert "already exists" in capsys.readouterr().err
    assert main(["install", "--target", "systemd", "--output", str(out), "--force"],
                home=tmp_path) == 0
    assert "ExecStart=" in out.read_text()


def test_windows_install_writes_utf16_xml(tmp_path):
    out = tmp_path / "task.xml"
    assert main(["install", "--target", "windows", "--output", str(out)], home=tmp_path) == 0
    raw = out.read_bytes()
    assert raw[:2] in (b"\xff\xfe", b"\xfe\xff")                # UTF-16 byte-order mark
    assert ET.fromstring(raw.decode("utf-16").split("?>", 1)[1]) is not None


def test_target_defaults_to_the_current_os(tmp_path, capsys):
    assert main(["show"], system="Darwin", home=tmp_path) == 0
    assert "com.batteryalarm.monitor" in capsys.readouterr().out


def test_unsupported_os_without_target_is_a_clear_error(tmp_path, capsys):
    assert main(["show"], system="Plan9", home=tmp_path) == 2
    assert "use --target" in capsys.readouterr().err


def test_unwritable_destination_fails_cleanly(tmp_path, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("file")
    code = main(["install", "--target", "systemd", "--output", str(blocker / "sub" / "u.service")],
                home=tmp_path)
    assert code == 1 and "Cannot write" in capsys.readouterr().err


def test_bad_arguments_exit_2():
    with pytest.raises(SystemExit) as exc:
        main(["frobnicate"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit):
        main(["show", "--target", "cron"])


# ------------------------------------------------ settings-window launcher
def test_launcher_runs_the_settings_window_not_the_monitor():
    assert launch_command("launcher", "/v/bin/python", "/p/run_battery_alarm.py", False) == [
        "/v/bin/python", "/p/run_battery_alarm.py", "settings"]
    assert launch_command("launcher", "/opt/battery-alarm", None, True) == [
        "/opt/battery-alarm", "settings"]
    assert launch_command("systemd", "/v/bin/python", "/p/r.py", False)[-1] == "monitor"


def test_launcher_menu_entry():
    entry = parse_unit(render_launcher_desktop(CMD + ["--config", "/x/c.ini"]))["Desktop Entry"]
    assert entry["Name"] == "Battery Alarm Settings"
    assert entry["Terminal"] == "false" and entry["Type"] == "Application"
    assert "Settings" in entry["Categories"] and entry["Icon"] == "battery"
    assert entry["Exec"].endswith("--config /x/c.ini")
    assert render("launcher", CMD) == render_launcher_desktop(CMD)


def test_launcher_quotes_paths_with_spaces():
    entry = parse_unit(render_launcher_desktop(SPACED))["Desktop Entry"]
    assert entry["Exec"].startswith('"/home/my name/venv/bin/python" ')


def test_launcher_install_and_next_steps(tmp_path, capsys):
    assert main(["install", "--target", "launcher"], home=tmp_path) == 0
    path = tmp_path / ".local/share/applications/battery-alarm-settings.desktop"
    text = path.read_text()
    assert "Exec=" in text and text.rstrip().endswith("StartupNotify=true")
    out = capsys.readouterr().out
    assert "application menu" in out and "python -m battery_alarm.gui" in out
    assert "settings" in "\n".join(next_steps("launcher", path))
