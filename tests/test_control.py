import io
import json
import threading
import time

import pytest

from battery_alarm import config
from battery_alarm.control import (
    Command, clear_command, parse_key_command, read_command,
    start_keyboard_thread, write_command,
)
from battery_alarm.snooze import main as snooze_main


# ------------------------------------------------------------- Command
@pytest.mark.parametrize("args", [
    ("snooze",), ("snooze", 60), ("snooze", 0.5), ("snooze", 86400), ("cancel",)])
def test_valid_commands(args):
    Command(*args)


@pytest.mark.parametrize("args", [
    ("dance",), ("snooze", 0), ("snooze", -1), ("snooze", 86401),
    ("snooze", float("nan")), ("snooze", float("inf")), ("snooze", "5"),
    ("snooze", True), ("cancel", 60)])
def test_invalid_commands_rejected(args):
    with pytest.raises(ValueError):
        Command(*args)


# ------------------------------------------------------- request file
def test_write_then_read_roundtrip_consumes_file(tmp_path):
    path = tmp_path / "sub" / "control.json"
    write_command(path, Command("snooze", 600))
    assert read_command(path) == Command("snooze", 600)
    assert not path.exists()
    assert not list(path.parent.glob("*.claimed")) and not list(path.parent.glob("*.tmp"))
    assert read_command(path) is None               # nothing left


def test_read_missing_file_returns_none(tmp_path):
    assert read_command(tmp_path / "nope.json") is None


@pytest.mark.parametrize("content", [
    "{not json", "[]", '{"seconds": 5}', '{"action": "dance"}',
    '{"action": "snooze", "seconds": 999999}', '{"action": "snooze", "seconds": "x"}', ""])
def test_unreadable_requests_are_discarded(tmp_path, content):
    path = tmp_path / "control.json"
    path.write_text(content, encoding="utf-8")
    assert read_command(path) is None
    assert not path.exists()


def test_clear_command_removes_stale_files(tmp_path):
    path = tmp_path / "control.json"
    write_command(path, Command("cancel"))
    (tmp_path / "control.json.claimed").write_text("x")
    clear_command(path)
    assert list(tmp_path.iterdir()) == []
    clear_command(path)                              # idempotent


# ------------------------------------------------------------ keyboard
@pytest.mark.parametrize("line,expected", [
    ("s", Command("snooze")), ("S\n", Command("snooze")),
    ("snooze", Command("snooze")), ("s 10", Command("snooze", 600.0)),
    ("s 0.5", Command("snooze", 30.0)), ("  s   2  ", Command("snooze", 120.0)),
    ("c", Command("cancel")), ("cancel", Command("cancel")),
    ("", None), ("   \n", None),
])
def test_parse_key_command(line, expected):
    assert parse_key_command(line) == expected


@pytest.mark.parametrize("line", ["x", "s abc", "s -5", "s 0", "s 5000", "s 1 2",
                                  "c now", "snooze nan"])
def test_parse_key_command_rejects_bad_input(line):
    with pytest.raises(ValueError):
        parse_key_command(line)


def test_keyboard_thread_submits_valid_commands_and_reports_bad_ones(capsys):
    submitted = []
    thread = start_keyboard_thread(submitted.append,
                                   stream=io.StringIO("s\ns 10\nbogus\n\nc\n"))
    thread.join(timeout=3)
    assert not thread.is_alive()
    assert submitted == [Command("snooze"), Command("snooze", 600.0), Command("cancel")]
    assert "unknown input 'bogus'" in capsys.readouterr().err


# --------------------------------------------------------- snooze CLI
def run_cli(tmp_path, *args):
    return snooze_main(["--control-file", str(tmp_path / "control.json"), *args])


def test_cli_writes_snooze_with_minutes(tmp_path, capsys):
    assert run_cli(tmp_path, "--minutes", "10", "--wait", "0") == 1   # no monitor
    data = json.loads((tmp_path / "control.json").read_text())
    assert data == {"action": "snooze", "seconds": 600.0}
    assert "No running monitor" in capsys.readouterr().err


def test_cli_default_length_leaves_seconds_to_the_monitor(tmp_path):
    run_cli(tmp_path, "--wait", "0")
    data = json.loads((tmp_path / "control.json").read_text())
    assert data == {"action": "snooze", "seconds": None}


def test_cli_cancel(tmp_path):
    run_cli(tmp_path, "--cancel", "--wait", "0")
    assert json.loads((tmp_path / "control.json").read_text())["action"] == "cancel"


def test_cli_reports_success_when_a_monitor_picks_it_up(tmp_path, capsys):
    path = tmp_path / "control.json"
    received = []

    def fake_monitor():
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            command = read_command(path)
            if command:
                received.append(command)
                return
            time.sleep(0.02)

    thread = threading.Thread(target=fake_monitor)
    thread.start()
    assert run_cli(tmp_path, "--minutes", "2") == 0
    thread.join()
    assert received == [Command("snooze", 120.0)]
    assert "received the request" in capsys.readouterr().out


@pytest.mark.parametrize("args", [
    ["--minutes", "0"], ["--minutes", "-1"], ["--minutes", "abc"],
    ["--minutes", "5000"], ["--minutes", "nan"], ["--cancel", "--minutes", "5"]])
def test_cli_rejects_bad_arguments(tmp_path, args):
    with pytest.raises(SystemExit) as exc:
        run_cli(tmp_path, *args)
    assert exc.value.code == 2
    assert not (tmp_path / "control.json").exists()


def test_cli_unwritable_location_fails_cleanly(tmp_path, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder")
    code = snooze_main(["--control-file", str(blocker / "sub" / "c.json"), "--wait", "0"])
    assert code == 1
    assert "Cannot write the request file" in capsys.readouterr().err


def test_cli_default_path_comes_from_config(monkeypatch, tmp_path):
    target = tmp_path / "elsewhere" / "ctl.json"
    monkeypatch.setattr(config, "CONTROL_FILE", str(target))
    snooze_main(["--wait", "0"])
    assert target.exists()
