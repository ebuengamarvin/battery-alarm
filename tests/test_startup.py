"""Start-at-login registration. macOS and Windows are tested through fakes (a fake
launchctl and a fake Windows registry), so every system's logic runs on any machine."""
import json
import os
import plistlib
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from battery_alarm import config, startup
from battery_alarm.alarm import RepeatingAlarm
from battery_alarm.battery import BatteryStatus
from battery_alarm.control import Command, read_command, write_command
from battery_alarm.monitor import Monitor
from battery_alarm.service import LABEL, default_path
from battery_alarm.startup import (
    APPROVED_KEY, RUN_KEY, VALUE_NAME, StartupManager, StartupResult, StartupStatus,
    stop_monitor,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REGISTERED = "Registered: Battery Alarm will start every time you log in."


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# ------------------------------------------------------------------ fakes
class FakeRunner:
    def __init__(self, returncode=0, stderr="", error=None):
        self.calls, self.returncode, self.stderr, self.error = [], returncode, stderr, error

    def __call__(self, command):
        self.calls.append(list(command))
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(command, self.returncode, "", self.stderr)


class FakeProcess:
    def __init__(self, codes=(None,)):
        self._codes, self._i = list(codes), 0

    def poll(self):
        code = self._codes[min(self._i, len(self._codes) - 1)]
        self._i += 1
        return code


class FakeSpawn:
    def __init__(self, codes=(None,), error=None):
        self.calls, self.codes, self.error = [], codes, error

    def __call__(self, command):
        self.calls.append(list(command))
        if self.error:
            raise self.error
        return FakeProcess(self.codes)


class FakeKey:
    def __init__(self, reg, path):
        self.reg, self.path = reg, path

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_SZ = "HKCU", 1, 2, 1

    def __init__(self, approved=None, deny=False):
        self.keys = {RUN_KEY: {}}
        if approved is not None:
            self.keys[APPROVED_KEY] = {VALUE_NAME: approved}
        self.deny = deny

    def OpenKey(self, root, path, reserved, access):
        if self.deny:
            raise PermissionError("access denied")
        if path not in self.keys:
            raise FileNotFoundError(path)
        return FakeKey(self, path)

    def QueryValueEx(self, key, name):
        values = self.keys[key.path]
        if name not in values:
            raise FileNotFoundError(name)
        return values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        self.keys[key.path][name] = value

    def DeleteValue(self, key, name):
        if name not in self.keys[key.path]:
            raise FileNotFoundError(name)
        del self.keys[key.path][name]


def make(tmp_path, system="Linux", **overrides):
    options = dict(system=system, home=tmp_path, executable="/v/bin/python",
                   script="/p/run_battery_alarm.py", frozen=False, uid=501,
                   runner=FakeRunner(), spawn=FakeSpawn(), running_pid=lambda: None,
                   stop_fn=mock.Mock(return_value=StartupResult(True, "stopped")),
                   exists=lambda p: True, settle=lambda s: None)
    options.update(overrides)
    return StartupManager(**options)


# ===================================================================== Linux
def test_linux_enable_writes_the_autostart_entry_and_starts_it(tmp_path):
    spawn = FakeSpawn()
    result = make(tmp_path, spawn=spawn).enable()
    path = default_path("autostart", tmp_path)
    assert result.ok and result.message == f"{REGISTERED} It is running now."
    text = path.read_text()
    assert "Exec=/v/bin/python /p/run_battery_alarm.py monitor" in text
    assert "Terminal=false" in text and "X-GNOME-Autostart-enabled=true" in text
    assert spawn.calls == [["/v/bin/python", "/p/run_battery_alarm.py", "monitor"]]
    assert [p.name for p in path.parent.iterdir()] == ["battery-alarm.desktop"]   # no temp file


def test_linux_enable_passes_monitor_options(tmp_path):
    spawn = FakeSpawn()
    make(tmp_path, spawn=spawn).enable(["--config", "/x/c.ini", "--interval", "20"])
    assert "monitor --config /x/c.ini --interval 20" in default_path("autostart", tmp_path).read_text()
    assert spawn.calls[0][-4:] == ["--config", "/x/c.ini", "--interval", "20"]


def test_linux_enable_can_register_without_starting(tmp_path):
    spawn = FakeSpawn()
    result = make(tmp_path, spawn=spawn).enable(start_now=False)
    assert result.message == REGISTERED and spawn.calls == []


def test_linux_enable_does_not_start_a_second_monitor(tmp_path):
    spawn = FakeSpawn()
    result = make(tmp_path, spawn=spawn, running_pid=lambda: 4321).enable()
    assert "already running (PID 4321)" in result.message and spawn.calls == []
    assert default_path("autostart", tmp_path).exists()


def test_linux_enable_twice_is_harmless(tmp_path):
    manager = make(tmp_path)
    assert manager.enable().ok and manager.enable().ok
    assert manager.status().registered


def test_linux_quotes_paths_with_spaces(tmp_path):
    manager = make(tmp_path, executable="/home/my name/venv/bin/python")
    manager.enable(start_now=False)
    assert 'Exec="/home/my name/venv/bin/python"' in default_path("autostart", tmp_path).read_text()
    assert manager.status().stale is False              # the quoted path is read back correctly


@pytest.mark.parametrize("codes,ok,needle", [
    ((1,), False, "no battery was found"),
    ((2,), False, "settings are not valid"),
    ((3,), True, "Another monitor is already running"),
    ((0,), True, "finished straight away"),
    ((7,), False, "exited with code 7"),
    ((None, None, 1), False, "no battery was found"),       # dies a moment later
])
def test_start_reports_honestly_when_the_monitor_quits_at_once(tmp_path, codes, ok, needle):
    result = make(tmp_path, spawn=FakeSpawn(codes)).start_now()
    assert result.ok is ok and needle in result.message


def test_enable_still_succeeds_when_the_started_monitor_quits(tmp_path):
    result = make(tmp_path, spawn=FakeSpawn((1,))).enable()
    assert result.ok and result.message.startswith(REGISTERED)
    assert "no battery was found" in result.message


def test_enable_survives_a_failed_start(tmp_path):
    result = make(tmp_path, spawn=FakeSpawn(error=OSError("no such program"))).enable()
    assert result.ok and "Could not start it now (no such program)" in result.message
    assert default_path("autostart", tmp_path).exists()


def test_linux_enable_reports_a_file_it_cannot_write(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder")
    result = make(blocker).enable()
    assert not result.ok and "Could not register it" in result.message


def test_linux_disable_removes_only_our_entry(tmp_path):
    other = default_path("autostart", tmp_path).with_name("other.desktop")
    other.parent.mkdir(parents=True)
    other.write_text("keep me")
    manager = make(tmp_path)
    manager.enable(start_now=False)
    result = manager.disable()
    assert result.ok and "no longer start" in result.message
    assert "already running keeps running" in result.message
    assert other.read_text() == "keep me" and not default_path("autostart", tmp_path).exists()


def test_disable_when_not_registered_says_so(tmp_path):
    result = make(tmp_path).disable()
    assert result.ok and "not registered" in result.message


def test_linux_status_not_registered_then_registered(tmp_path):
    manager = make(tmp_path, running_pid=lambda: 77)
    status = manager.status()
    assert status.supported and not status.registered and status.monitor_pid == 77
    manager.enable(start_now=False)
    status = manager.status()
    assert status.registered and not status.stale
    assert status.location.endswith("battery-alarm.desktop")
    assert status.mechanism == "Linux autostart entry"


def test_linux_status_detects_a_program_that_has_moved(tmp_path):
    make(tmp_path).enable(start_now=False)
    assert make(tmp_path, exists=lambda p: False).status().stale is True


def test_linux_status_mentions_a_systemd_service(tmp_path):
    unit = default_path("systemd", tmp_path)
    unit.parent.mkdir(parents=True)
    unit.write_text("[Unit]")
    status = make(tmp_path).status()
    assert any("systemd" in note for note in status.notes) and not status.registered


def test_linux_status_survives_a_garbled_entry(tmp_path):
    path = default_path("autostart", tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text('[Desktop Entry]\nExec="unterminated\n')
    assert make(tmp_path).status().registered is True


# ===================================================================== macOS
def test_macos_enable_writes_the_agent_and_loads_it(tmp_path):
    runner = FakeRunner()
    result = make(tmp_path, "Darwin", runner=runner).enable()
    plist = default_path("launchd", tmp_path)
    data = plistlib.loads(plist.read_bytes())
    assert data["ProgramArguments"] == ["/v/bin/python", "/p/run_battery_alarm.py", "monitor"]
    assert data["Label"] == LABEL and data["RunAtLoad"] is True
    assert runner.calls == [["launchctl", "bootout", f"gui/501/{LABEL}"],
                            ["launchctl", "bootstrap", "gui/501", str(plist)]]
    assert result.ok and result.message == f"{REGISTERED} It is running now."
    assert (tmp_path / ".battery_alarm").is_dir()


def test_macos_enable_hands_a_running_monitor_over_to_launchd(tmp_path):
    stop = mock.Mock(return_value=StartupResult(True, "stopped"))
    runner = FakeRunner()
    make(tmp_path, "Darwin", runner=runner, running_pid=lambda: 99, stop_fn=stop).enable()
    stop.assert_called_once()
    assert runner.calls[-1][1] == "bootstrap"


def test_macos_enable_without_starting_never_touches_launchctl(tmp_path):
    runner = FakeRunner()
    result = make(tmp_path, "Darwin", runner=runner).enable(start_now=False)
    assert runner.calls == [] and result.message == REGISTERED
    assert default_path("launchd", tmp_path).exists()


def test_macos_enable_explains_a_launchctl_failure_but_stays_registered(tmp_path):
    runner = FakeRunner(returncode=5, stderr="Bootstrap failed: 5: Input/output error")
    result = make(tmp_path, "Darwin", runner=runner).enable()
    assert result.ok and "Could not start it now (launchctl: Bootstrap failed" in result.message
    assert default_path("launchd", tmp_path).exists()


def test_macos_enable_survives_a_missing_launchctl(tmp_path):
    runner = FakeRunner(error=FileNotFoundError("launchctl"))
    result = make(tmp_path, "Darwin", runner=runner).enable()
    assert result.ok and "Could not start it now" in result.message


def test_macos_disable_unloads_and_removes(tmp_path):
    runner = FakeRunner()
    manager = make(tmp_path, "Darwin", runner=runner)
    manager.enable(start_now=False)
    runner.calls.clear()
    result = manager.disable()
    assert runner.calls == [["launchctl", "bootout", f"gui/501/{LABEL}"]]
    assert result.ok and "no longer start" in result.message
    assert "keeps running" not in result.message               # bootout also stopped it
    assert not default_path("launchd", tmp_path).exists()


def test_macos_disable_when_launchctl_fails_still_removes_the_file(tmp_path):
    manager = make(tmp_path, "Darwin", runner=FakeRunner(error=OSError("gone")))
    manager.enable(start_now=False)
    result = manager.disable()
    assert result.ok and "keeps running" in result.message
    assert not default_path("launchd", tmp_path).exists()


def test_macos_disable_when_not_registered(tmp_path):
    assert "not registered" in make(tmp_path, "Darwin").disable().message


@pytest.mark.parametrize("code,note", [(0, "Loaded in launchd."),
                                       (113, "starts at your next login")])
def test_macos_status(tmp_path, code, note):
    make(tmp_path, "Darwin").enable(start_now=False)
    runner = FakeRunner(returncode=code)
    status = make(tmp_path, "Darwin", runner=runner).status()
    assert status.registered and not status.stale and any(note in n for n in status.notes)
    assert runner.calls == [["launchctl", "print", f"gui/501/{LABEL}"]]


def test_macos_status_when_not_registered_does_not_run_anything(tmp_path):
    runner = FakeRunner()
    assert not make(tmp_path, "Darwin", runner=runner).status().registered
    assert runner.calls == []


def test_macos_status_detects_a_program_that_has_moved(tmp_path):
    make(tmp_path, "Darwin").enable(start_now=False)
    assert make(tmp_path, "Darwin", exists=lambda p: False).status().stale is True


def test_macos_status_survives_a_broken_plist(tmp_path):
    plist = default_path("launchd", tmp_path)
    plist.parent.mkdir(parents=True)
    plist.write_text("not a plist")
    status = make(tmp_path, "Darwin").status()
    assert status.registered and status.stale


# =================================================================== Windows
def windows(tmp_path, registry=None, **kw):
    registry = registry or FakeWinreg()
    options = dict(executable="C:\\Py\\python.exe", script="C:\\p\\run_battery_alarm.py",
                   winreg=registry)
    options.update(kw)
    return make(tmp_path, "Windows", **options), registry


def test_windows_enable_adds_the_run_value_and_starts_it(tmp_path):
    spawn = FakeSpawn()
    manager, reg = windows(tmp_path, spawn=spawn)
    result = manager.enable()
    assert reg.keys[RUN_KEY][VALUE_NAME] == "C:\\Py\\pythonw.exe C:\\p\\run_battery_alarm.py monitor"
    assert result.ok and result.message == f"{REGISTERED} It is running now."
    assert spawn.calls == [["C:\\Py\\pythonw.exe", "C:\\p\\run_battery_alarm.py", "monitor"]]


def test_windows_run_value_is_quoted_when_paths_have_spaces(tmp_path):
    manager, reg = windows(tmp_path, executable="C:\\Program Files\\Py 3\\python.exe",
                           script="C:\\My Apps\\run_battery_alarm.py")
    manager.enable(["--config", "C:\\My Settings\\c.ini"], start_now=False)
    value = reg.keys[RUN_KEY][VALUE_NAME]
    assert value.startswith('"C:\\Program Files\\Py 3\\pythonw.exe" "C:\\My Apps\\run_battery_alarm.py" monitor')
    assert value.endswith('"C:\\My Settings\\c.ini"')


def test_windows_refuses_a_command_too_long_for_the_run_key(tmp_path):
    long_script = "C:\\" + "very_long_folder_name\\" * 15 + "run_battery_alarm.py"
    manager, reg = windows(tmp_path, script=long_script)
    result = manager.enable(start_now=False)
    assert not result.ok and "characters long" in result.message and "C:\\BatteryAlarm" in result.message
    assert VALUE_NAME not in reg.keys[RUN_KEY]


def test_windows_enable_turns_a_task_manager_disable_back_on(tmp_path):
    manager, reg = windows(tmp_path, FakeWinreg(approved=b"\x03\x00\x00\x00"))
    assert any("Task Manager" in n for n in manager.status().notes) is False   # not registered yet
    manager.enable(start_now=False)
    assert VALUE_NAME not in reg.keys[APPROVED_KEY]


def test_windows_enable_reports_a_registry_it_cannot_write(tmp_path):
    manager, _ = windows(tmp_path, FakeWinreg(deny=True))
    result = manager.enable()
    assert not result.ok and "Could not register it" in result.message


def test_windows_console_build_warns_about_the_black_window(tmp_path):
    manager, reg = windows(tmp_path, executable="C:\\Apps\\battery-alarm.exe", frozen=True,
                           exists=lambda p: False)
    result = manager.enable(start_now=False)
    assert reg.keys[RUN_KEY][VALUE_NAME] == "C:\\Apps\\battery-alarm.exe monitor"
    assert "console window" in result.message


def test_windows_prefers_the_windowless_program_for_login(tmp_path):
    manager, reg = windows(tmp_path, executable="C:\\Apps\\battery-alarm.exe", frozen=True,
                           exists=lambda p: p == "C:\\Apps\\battery-alarm-settings.exe")
    result = manager.enable(start_now=False)
    assert reg.keys[RUN_KEY][VALUE_NAME] == "C:\\Apps\\battery-alarm-settings.exe monitor"
    assert "console window" not in result.message


def test_windows_settings_program_runs_the_monitor_itself(tmp_path):
    manager, reg = windows(tmp_path, executable="C:\\Apps\\battery-alarm-settings.exe", frozen=True)
    manager.enable(start_now=False)
    assert reg.keys[RUN_KEY][VALUE_NAME] == "C:\\Apps\\battery-alarm-settings.exe monitor"


def test_windows_disable_removes_only_our_value(tmp_path):
    manager, reg = windows(tmp_path)
    reg.keys[RUN_KEY]["OtherApp"] = "other.exe"
    manager.enable(start_now=False)
    result = manager.disable()
    assert result.ok and "no longer start" in result.message
    assert reg.keys[RUN_KEY] == {"OtherApp": "other.exe"}
    assert "not registered" in manager.disable().message


def test_windows_status(tmp_path):
    manager, reg = windows(tmp_path, running_pid=lambda: 12)
    status = manager.status()
    assert status.supported and not status.registered and status.monitor_pid == 12
    manager.enable(start_now=False)
    status = manager.status()
    assert status.registered and not status.stale and VALUE_NAME in status.location


def test_windows_status_notices_task_manager_turning_it_off(tmp_path):
    manager, reg = windows(tmp_path)
    manager.enable(start_now=False)
    reg.keys[APPROVED_KEY] = {VALUE_NAME: b"\x03\x00\x00\x00"}      # odd first byte = off
    assert any("Task Manager" in n for n in manager.status().notes)
    reg.keys[APPROVED_KEY] = {VALUE_NAME: b"\x02\x00\x00\x00"}      # even = on
    assert manager.status().notes == ()


def test_windows_status_detects_a_program_that_has_moved(tmp_path):
    manager, _ = windows(tmp_path)
    manager.enable(start_now=False)
    stale_manager = StartupManager(system="Windows", winreg=manager._winreg, home=tmp_path,
                                   running_pid=lambda: None, exists=lambda p: False)
    assert stale_manager.status().stale is True


@pytest.mark.parametrize("line,expected", [
    ('"C:\\Program Files\\a b\\x.exe" monitor', "C:\\Program Files\\a b\\x.exe"),
    ("C:\\Py\\pythonw.exe C:\\p\\r.py monitor", "C:\\Py\\pythonw.exe"),
    ("  C:\\x.exe  ", "C:\\x.exe"),
    ('"unterminated C:\\x.exe', "unterminated C:\\x.exe"),
])
def test_first_word_of_a_windows_command_line(line, expected):
    assert startup._first_word(line) == expected


# ============================================================= other systems
def test_unsupported_systems_are_refused_politely(tmp_path):
    manager = make(tmp_path, "Plan9")
    assert not manager.supported and not manager.status().supported
    for result in (manager.enable(), manager.disable(), manager.start_now()):
        assert not result.ok and "not supported" in result.message.lower()
    assert "not supported" in manager.status().lines()[0].lower()


# ================================================================ start / stop
def test_start_now_starts_the_monitor_without_registering(tmp_path):
    spawn = FakeSpawn()
    result = make(tmp_path, spawn=spawn).start_now(["--interval", "9"])
    assert result.ok and spawn.calls[0][-3:] == ["monitor", "--interval", "9"]
    assert not default_path("autostart", tmp_path).exists()


def test_start_now_does_nothing_when_a_monitor_is_running(tmp_path):
    spawn = FakeSpawn()
    result = make(tmp_path, spawn=spawn, running_pid=lambda: 5).start_now()
    assert result.ok and "already running (PID 5)" in result.message and spawn.calls == []


def test_stop_monitor_goes_through_the_stop_function(tmp_path):
    stop = mock.Mock(return_value=StartupResult(True, "bye"))
    assert make(tmp_path, stop_fn=stop).stop_monitor() == StartupResult(True, "bye")


# ----------------------------------------------------------- stop_monitor()
def test_stop_monitor_with_nothing_running(tmp_path, monkeypatch):
    monkeypatch.setattr(startup, "running_monitor_pid", lambda path: None)
    result = stop_monitor(tmp_path / "c.json", tmp_path / "m.pid")
    assert result == StartupResult(True, "No monitor is running.")
    assert not (tmp_path / "c.json").exists()


def test_stop_monitor_sends_the_request_and_waits_until_it_is_gone(tmp_path, monkeypatch):
    pids = iter([123, 123, 123, None])
    monkeypatch.setattr(startup, "running_monitor_pid", lambda path: next(pids))
    control = tmp_path / "c.json"
    result = stop_monitor(control, tmp_path / "m.pid", sleep=lambda s: None)
    assert result.ok and "PID 123" in result.message and "stopped" in result.message
    assert json.loads(control.read_text()) == {"action": "stop", "seconds": None}


def test_stop_monitor_gives_up_after_the_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(startup, "running_monitor_pid", lambda path: 123)
    now = [0.0]

    def clock():
        now[0] += 0.5
        return now[0]
    result = stop_monitor(tmp_path / "c.json", tmp_path / "m.pid", timeout=2,
                          sleep=lambda s: None, clock=clock)
    assert not result.ok and "did not stop within 2 seconds" in result.message


def test_stop_monitor_reports_an_unwritable_control_file(tmp_path, monkeypatch):
    monkeypatch.setattr(startup, "running_monitor_pid", lambda path: 123)
    blocker = tmp_path / "blocker"
    blocker.write_text("file")
    result = stop_monitor(blocker / "sub" / "c.json", tmp_path / "m.pid")
    assert not result.ok and "Could not send the stop request" in result.message


# ----------------------------------------------- the monitor obeys "stop"
@pytest.mark.parametrize("args,valid", [(("stop",), True), (("stop", 5), False)])
def test_stop_command_validation(args, valid):
    if valid:
        Command(*args)
    else:
        with pytest.raises(ValueError):
            Command(*args)


def test_stop_command_round_trips_through_the_request_file(tmp_path):
    write_command(tmp_path / "c.json", Command("stop"))
    assert read_command(tmp_path / "c.json") == Command("stop")


def test_a_stop_request_ends_the_running_monitor_and_silences_the_alarm(tmp_path, monkeypatch, caplog):
    import logging
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(config, "SHUTDOWN_POLL_SECONDS", 0.01)
    sounds, control = [], tmp_path / "c.json"
    alarm = RepeatingAlarm(lambda k: sounds.append(k), lambda k: None, 0.005, 60)
    monitor = Monitor(alarm, read_fn=lambda: BatteryStatus(20.0, False),
                      interval_seconds=60, control_file=control)
    thread = threading.Thread(target=monitor.run)
    thread.start()
    try:
        assert wait_for(lambda: alarm.is_running)
        write_command(control, Command("stop"))
        thread.join(timeout=5)
        assert not thread.is_alive() and not alarm.is_running
    finally:
        monitor.request_stop()
        thread.join(timeout=5)
    messages = [r.getMessage() for r in caplog.records]
    assert any("stop requested" in m for m in messages) and any("monitor stopped" in m for m in messages)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX test setup")
def test_a_real_monitor_process_quits_when_asked(tmp_path):
    control, log, ini = tmp_path / "c.json", tmp_path / "m.log", tmp_path / "c.ini"
    ini.write_text("[battery_alarm]\n")
    proc = subprocess.Popen(
        [sys.executable, "-m", "battery_alarm.monitor", "--simulate", *["20"] * 30,
         "--interval", "5", "--log-file", str(log), "--config", str(ini),
         "--control-file", str(control)],
        cwd=PROJECT_ROOT, env={"PATH": "/nonexistent"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert wait_for(lambda: log.exists() and "alarm STARTED" in log.read_text())
        write_command(control, Command("stop"))
        assert proc.wait(timeout=8) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
    text = log.read_text()
    assert "stop requested" in text and "monitor stopped" in text


# ------------------------------------------------------------- real spawning
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX session check")
def test_a_spawned_program_is_detached_from_this_one():
    process = startup._spawn([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert os.getpgid(process.pid) != os.getpgid(0)        # its own session
    finally:
        process.kill()
        process.wait()


def test_spawn_runs_the_program():
    process = startup._spawn([sys.executable, "-c", "pass"])
    assert process.wait(timeout=10) == 0


# ----------------------------------------------------------------- status text
def test_status_lines():
    status = StartupStatus(True, True, "Linux autostart entry", "/x/y.desktop",
                           stale=True, monitor_pid=9, notes=("a note",))
    lines = status.lines()
    assert lines[0] == "Start at login: ON  (Linux autostart entry: /x/y.desktop)"
    assert any("program it points at is gone" in l for l in lines)
    assert "Monitor: running (PID 9)" in lines and "  a note" in lines
    off = StartupStatus(True, False, "m", "loc").lines()
    assert off[0].startswith("Start at login: OFF") and off[-1] == "Monitor: not running"


# ------------------------------------------------------------------------ CLI
class FakeManager:
    def __init__(self, ok=True):
        self.calls, self.ok = [], ok

    def status(self):
        return StartupStatus(True, True, "mech", "where", monitor_pid=3)

    def enable(self, extra_args=(), start_now=True):
        self.calls.append(("enable", list(extra_args), start_now))
        return StartupResult(self.ok, "enabled" if self.ok else "could not")

    def disable(self):
        self.calls.append(("disable",))
        return StartupResult(self.ok, "disabled")

    def start_now(self, extra_args=()):
        self.calls.append(("start", list(extra_args)))
        return StartupResult(self.ok, "started")

    def stop_monitor(self):
        self.calls.append(("stop",))
        return StartupResult(self.ok, "stopped")


def test_cli_status(capsys):
    assert startup.main(["status"], manager=FakeManager()) == 0
    out = capsys.readouterr().out
    assert "Start at login: ON" in out and "Monitor: running (PID 3)" in out


def test_cli_enable_passes_options_after_double_dash(capsys):
    manager = FakeManager()
    assert startup.main(["enable", "--", "--interval", "20", "--low", "25"], manager=manager) == 0
    assert manager.calls == [("enable", ["--interval", "20", "--low", "25"], True)]
    assert "enabled" in capsys.readouterr().out


def test_cli_enable_no_start():
    manager = FakeManager()
    startup.main(["enable", "--no-start"], manager=manager)
    assert manager.calls == [("enable", [], False)]


@pytest.mark.parametrize("action,call", [("disable", ("disable",)), ("start", ("start", [])),
                                         ("stop", ("stop",))])
def test_cli_other_actions(action, call):
    manager = FakeManager()
    assert startup.main([action], manager=manager) == 0
    assert manager.calls == [call]


def test_cli_failure_exits_1_and_writes_to_stderr(capsys):
    assert startup.main(["enable"], manager=FakeManager(ok=False)) == 1
    captured = capsys.readouterr()
    assert "could not" in captured.err and captured.out == ""


def test_cli_rejects_unknown_actions():
    with pytest.raises(SystemExit) as exc:
        startup.main(["frobnicate"], manager=FakeManager())
    assert exc.value.code == 2


def test_cli_works_on_this_machine_end_to_end(tmp_path, monkeypatch, capsys):
    """Real manager, real files (in a temp home), real command line."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    if sys.platform == "win32" or sys.platform == "darwin":
        pytest.skip("this check writes the Linux autostart entry")
    assert startup.main(["enable", "--no-start"]) == 0
    assert (tmp_path / ".config/autostart/battery-alarm.desktop").is_file()
    assert startup.main(["status"]) == 0 and "Start at login: ON" in capsys.readouterr().out
    assert startup.main(["disable"]) == 0
    assert not (tmp_path / ".config/autostart/battery-alarm.desktop").exists()
