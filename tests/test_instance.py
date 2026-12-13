import os
import subprocess
import sys
import time

import pytest

from battery_alarm import config
from battery_alarm.battery import BatteryStatus
from battery_alarm.instance import (
    AlreadyRunning, InstanceLock, looks_like_battery_alarm, running_monitor_pid,
)
from battery_alarm.monitor import main
from unittest import mock


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


@pytest.fixture
def other_monitor(tmp_path):
    """A live process that looks exactly like another Battery Alarm monitor."""
    script = tmp_path / "run_battery_alarm.py"
    script.write_text("import time\ntime.sleep(60)\n")
    process = subprocess.Popen([sys.executable, str(script), "monitor"])
    time.sleep(0.2)
    yield process
    process.kill()
    process.wait()


@pytest.fixture
def unrelated_process():
    """A live process that is NOT Battery Alarm (stands in for a reused PID)."""
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    time.sleep(0.2)
    yield process
    process.kill()
    process.wait()


def dead_pid():
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


# ----------------------------------------------------------- the matcher
@pytest.mark.parametrize("name,cmdline,expected", [
    ("battery-alarm", ["/opt/battery-alarm", "monitor"], True),          # packaged exe
    ("battery-alarm.exe", ["C:\\x\\battery-alarm.exe"], True),
    ("python", ["python", "-m", "battery_alarm.monitor"], True),
    ("python", ["python", "-m", "battery_alarm"], True),
    ("python3", ["python3", "/x/run_battery_alarm.py", "monitor"], True),
    ("pythonw.exe", ["C:\\Py\\pythonw.exe", "C:\\x\\run_battery_alarm.py", "monitor"], True),
    # NOT ours, even though the project folder is called battery-alarm:
    ("python", ["/home/me/battery-alarm/.venv/bin/python", "-c", "pass"], False),
    ("python", ["/home/me/battery-alarm/.venv/bin/python", "other.py"], False),
    ("python", ["python", "-m", "pytest"], False),
    ("python", ["python", "-m", "battery_alarm_other"], False),
    ("bash", ["bash"], False),
    ("python", [], False),
])
def test_looks_like_battery_alarm(name, cmdline, expected):
    assert looks_like_battery_alarm(name, cmdline) is expected


# ------------------------------------------------------------- the lock
def test_acquire_writes_pid_and_release_removes_file(tmp_path):
    lock = InstanceLock(tmp_path / "sub" / "m.pid")
    lock.acquire()
    assert (tmp_path / "sub" / "m.pid").read_text() == str(os.getpid())
    lock.release()
    assert not (tmp_path / "sub" / "m.pid").exists()


def test_second_instance_is_refused(tmp_path, other_monitor):
    path = tmp_path / "m.pid"
    path.write_text(str(other_monitor.pid))
    with pytest.raises(AlreadyRunning) as exc:
        InstanceLock(path).acquire()
    assert exc.value.pid == other_monitor.pid
    assert str(other_monitor.pid) in str(exc.value)
    assert path.read_text() == str(other_monitor.pid)      # untouched


def test_stale_lock_from_dead_process_is_taken_over(tmp_path):
    path = tmp_path / "m.pid"
    path.write_text(str(dead_pid()))
    InstanceLock(path).acquire()
    assert path.read_text() == str(os.getpid())


def test_reused_pid_of_unrelated_process_is_not_a_conflict(tmp_path, unrelated_process):
    path = tmp_path / "m.pid"
    path.write_text(str(unrelated_process.pid))
    InstanceLock(path).acquire()
    assert path.read_text() == str(os.getpid())


@pytest.mark.parametrize("content", ["", "garbage", "-5x", "1.5"])
def test_unreadable_lock_file_is_stale(tmp_path, content):
    path = tmp_path / "m.pid"
    path.write_text(content)
    InstanceLock(path).acquire()
    assert path.read_text() == str(os.getpid())


def test_release_does_not_delete_someone_elses_lock(tmp_path):
    path = tmp_path / "m.pid"
    lock = InstanceLock(path)
    lock.acquire()
    path.write_text("999999")
    lock.release()
    assert path.read_text() == "999999"


def test_release_without_acquire_is_harmless(tmp_path):
    path = tmp_path / "m.pid"
    path.write_text("123")
    InstanceLock(path).release()
    assert path.exists()


def test_context_manager(tmp_path):
    path = tmp_path / "m.pid"
    with InstanceLock(path):
        assert path.exists()
    assert not path.exists()


def test_can_acquire_again_after_release(tmp_path):
    lock = InstanceLock(tmp_path / "m.pid")
    lock.acquire()
    lock.release()
    lock.acquire()
    lock.release()


# ------------------------------------------------------ through main()
def status(percent=50.0, charging=False):
    return BatteryStatus(percent, charging)


def mock_alarm():
    return mock.Mock(spec=["start", "stop", "is_running", "kind"])


def test_main_refuses_to_start_when_already_running(tmp_path, capsys, other_monitor):
    from pathlib import Path
    Path(config.LOCK_FILE).parent.mkdir(parents=True, exist_ok=True)
    Path(config.LOCK_FILE).write_text(str(other_monitor.pid))
    log, alarm = tmp_path / "m.log", mock_alarm()
    code = main(["--log-file", str(log)], alarm=alarm, read_fn=status)
    assert code == 3
    err = capsys.readouterr().err
    assert "already running" in err and str(other_monitor.pid) in err
    assert alarm.mock_calls == [] and not log.exists()


def test_main_holds_the_lock_while_running_and_releases_it_after(tmp_path):
    from pathlib import Path
    lock_path = Path(config.LOCK_FILE)
    seen = []

    def read_fn():
        seen.append(lock_path.exists() and lock_path.read_text() == str(os.getpid()))
        if len(seen) >= 3:
            raise KeyboardInterrupt        # like Ctrl+C
        return status(50)

    code = main(["--interval", "0.001", "--log-file", str(tmp_path / "m.log")],
                alarm=mock_alarm(), read_fn=read_fn)
    assert code == 0
    assert seen[0] is False                # startup battery check: before the lock
    assert all(seen[1:])                   # held for the whole run
    assert not lock_path.exists()          # released on exit


def test_simulation_does_not_need_or_touch_the_lock(tmp_path, other_monitor):
    from pathlib import Path
    Path(config.LOCK_FILE).parent.mkdir(parents=True, exist_ok=True)
    Path(config.LOCK_FILE).write_text(str(other_monitor.pid))
    code = main(["--simulate", "20", "--interval", "0.001",
                 "--log-file", str(tmp_path / "m.log")], alarm=mock_alarm())
    assert code == 0
    assert Path(config.LOCK_FILE).read_text() == str(other_monitor.pid)


def test_unwritable_lock_location_warns_but_still_runs(tmp_path, monkeypatch, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder")
    monkeypatch.setattr(config, "LOCK_FILE", str(blocker / "sub" / "m.pid"))
    calls = []

    def read_fn():
        calls.append(1)
        if len(calls) >= 3:
            raise KeyboardInterrupt
        return status(50)

    code = main(["--interval", "0.001", "--log-file", str(tmp_path / "m.log")],
                alarm=mock_alarm(), read_fn=read_fn)
    assert code == 0
    assert "cannot write the lock file" in capsys.readouterr().err


# ----------------------------------------- "is a monitor running?" (settings window)
def test_running_monitor_pid_finds_a_live_monitor(tmp_path, other_monitor):
    path = tmp_path / "m.pid"
    path.write_text(str(other_monitor.pid))
    assert running_monitor_pid(path) == other_monitor.pid


def test_running_monitor_pid_ignores_everything_else(tmp_path, unrelated_process):
    path = tmp_path / "m.pid"
    assert running_monitor_pid(path) is None                 # no file
    path.write_text("garbage")
    assert running_monitor_pid(path) is None                 # unreadable
    path.write_text(str(dead_pid()))
    assert running_monitor_pid(path) is None                 # process gone
    path.write_text(str(unrelated_process.pid))
    assert running_monitor_pid(path) is None                 # some other program
    assert path.read_text() == str(unrelated_process.pid)    # and it never touches the file
