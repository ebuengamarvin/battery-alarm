import logging
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from battery_alarm.alarm import AlarmKind, RepeatingAlarm
from battery_alarm.battery import BatteryStatus, NoBatteryError
from battery_alarm.decision import AlarmState
from battery_alarm.monitor import (
    Monitor, SimulatedBattery, main, setup_logging, shutdown_logging,
    start_reason, stop_reason,
)

IDLE, LOW, HIGH = AlarmState.IDLE, AlarmState.LOW_ALARM, AlarmState.HIGH_ALARM
LOW_LOCK, HIGH_LOCK = AlarmState.LOW_LOCKOUT, AlarmState.HIGH_LOCKOUT
START_LOW = mock.call.start(AlarmKind.LOW)
START_HIGH = mock.call.start(AlarmKind.HIGH)
STOP = mock.call.stop()
PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _clean_logging():
    yield
    shutdown_logging()


def mock_alarm():
    return mock.Mock(spec=["start", "stop", "is_running", "kind"])


def st(percent, charging=False):
    return BatteryStatus(float(percent), charging)


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class Feed:
    """read_fn that returns/raises the queued items one per call."""

    def __init__(self, items):
        self._items = list(items)
        self.calls = 0

    def __call__(self):
        item = self._items[min(self.calls, len(self._items) - 1)]
        self.calls += 1
        if isinstance(item, BaseException):
            raise item
        return item


def run_checks(readings, alarm=None):
    """Drive check_once through (percent, charging) readings."""
    alarm = alarm or mock_alarm()
    feed = Feed([st(p, c) for p, c in readings])
    monitor = Monitor(alarm, read_fn=feed, interval_seconds=1)
    states = [monitor.check_once() for _ in readings]
    return alarm, states


# ---------------------------------------------- exact behaviour at each step
SPEC_STEPS = [
    # (percent, charging, expected state, cumulative alarm calls so far)
    (35, False, IDLE, []),
    (30, False, LOW, [START_LOW]),
    (28, False, LOW, [START_LOW]),
    (28, True, IDLE, [START_LOW, STOP]),
    (31, True, IDLE, [START_LOW, STOP]),
    (33, True, IDLE, [START_LOW, STOP]),
]


def test_spec_sequence_exact_alarm_behaviour_at_each_step():
    alarm = mock_alarm()
    current = []
    monitor = Monitor(alarm, read_fn=lambda: current[0], interval_seconds=1)
    for percent, charging, expected_state, expected_calls in SPEC_STEPS:
        current[:] = [st(percent, charging)]
        assert monitor.check_once() is expected_state, (percent, charging)
        assert alarm.mock_calls == expected_calls, (percent, charging)


SEQUENCES = [
    ("flapping_30_31_rings_once_stays_quiet",
     [(30, False), (31, False), (30, False), (31, False), (30, False)],
     [LOW, LOW_LOCK, LOW_LOCK, LOW_LOCK, LOW_LOCK], [START_LOW, STOP]),
    ("charger_blip_at_low_percent_rings_again",
     [(20, False), (20, True), (21, False)],
     [LOW, IDLE, LOW], [START_LOW, STOP, START_LOW]),
    ("buffer_when_battery_rises_by_itself",
     [(30, False), (31, False), (32, False), (33, False), (30, False)],
     [LOW, LOW_LOCK, LOW_LOCK, IDLE, LOW], [START_LOW, STOP, START_LOW]),
    ("high_alarm_charge_then_unplug",
     [(75, True), (79, True), (80, True), (81, True), (81, False), (77, False)],
     [IDLE, IDLE, HIGH, HIGH, HIGH_LOCK, IDLE], [START_HIGH, STOP]),
    ("high_flapping_79_80",
     [(79, True), (80, True), (79, True), (80, True)],
     [IDLE, HIGH, HIGH_LOCK, HIGH_LOCK], [START_HIGH, STOP]),
    ("low_alarm_jumps_to_high_when_charged_past_80",
     [(20, False), (85, True)],
     [LOW, HIGH], [START_LOW, START_HIGH]),
    ("normal_range_never_rings",
     [(100, False), (60, False), (50, True), (31, False)],
     [IDLE, IDLE, IDLE, IDLE], []),
]


@pytest.mark.parametrize("readings,states,calls", [s[1:] for s in SEQUENCES],
                         ids=[s[0] for s in SEQUENCES])
def test_sequences_through_monitor(readings, states, calls):
    alarm, got_states = run_checks(readings)
    assert got_states == states
    assert alarm.mock_calls == calls


def test_real_repeating_alarm_sounds_only_while_ringing():
    sounds = []
    alarm = RepeatingAlarm(lambda k: sounds.append(k), lambda k: None, 0.005, 60)
    current = []
    monitor = Monitor(alarm, read_fn=lambda: current[0], interval_seconds=1)
    expected_running = [False, True, True, False, False, False]
    try:
        for (percent, charging, _, _), running in zip(SPEC_STEPS, expected_running):
            current[:] = [st(percent, charging)]
            monitor.check_once()
            assert alarm.is_running is running, (percent, charging)
            if percent == 30:
                assert wait_for(lambda: len(sounds) >= 3)
        count = len(sounds)
        time.sleep(0.05)
        assert len(sounds) == count            # silent after the charger
        assert all(k is AlarmKind.LOW for k in sounds)
    finally:
        alarm.stop()


# ------------------------------------------------------------------ logging
def test_log_reasons_for_spec_sequence(caplog):
    caplog.set_level(logging.INFO)
    run_checks([(p, c) for p, c, _, _ in SPEC_STEPS])
    messages = [r.getMessage() for r in caplog.records]
    started = [m for m in messages if "alarm STARTED" in m]
    stopped = [m for m in messages if "alarm STOPPED" in m]
    assert len(started) == 1 and len(stopped) == 1      # not once per tick
    assert "low" in started[0] and "30%" in started[0] and "not charging" in started[0]
    assert "low" in stopped[0] and "charger plugged in" in stopped[0]


@pytest.mark.parametrize("readings,needle", [
    ([(30, False), (31, False)], "battery rose above 30%"),
    ([(80, True), (80, False)], "charger unplugged"),
    ([(80, True), (79, True)], "battery dropped below 80%"),
])
def test_stop_reasons_logged(caplog, readings, needle):
    caplog.set_level(logging.INFO)
    run_checks(readings)
    assert any("alarm STOPPED" in r.getMessage() and needle in r.getMessage()
               for r in caplog.records)


def test_switch_from_low_to_high_logs_both(caplog):
    caplog.set_level(logging.INFO)
    run_checks([(20, False), (85, True)])
    messages = [r.getMessage() for r in caplog.records]
    assert any("alarm STOPPED: low" in m for m in messages)
    assert any("alarm STARTED: high" in m and "85%" in m for m in messages)


def test_reason_helpers():
    assert "at or above 80%" in start_reason(HIGH, st(80, True))
    assert stop_reason(LOW, st(28, True)) == "charger plugged in"
    assert stop_reason(HIGH, st(85, False)) == "charger unplugged"


def test_log_file_has_timestamps(tmp_path):
    log = tmp_path / "sub" / "battery.log"
    assert setup_logging(log, console=False) == log
    run_checks([(p, c) for p, c, _, _ in SPEC_STEPS])
    shutdown_logging()
    lines = log.read_text(encoding="utf-8").splitlines()
    stamp = r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d INFO\s+"
    assert any(re.match(stamp + r"alarm STARTED: low", l) for l in lines)
    assert any(re.match(stamp + r"alarm STOPPED: low \(charger plugged in", l)
               for l in lines)


def test_unwritable_log_file_does_not_stop_monitor(tmp_path, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("i am a file, not a folder")
    assert setup_logging(blocker / "sub" / "x.log", console=False) is None
    assert "Cannot write log file" in capsys.readouterr().err


def test_verbose_logs_every_reading(caplog):
    caplog.set_level(logging.DEBUG)
    run_checks([(50, False), (49, False)])
    assert sum("battery 5" in r.getMessage() or "battery 4" in r.getMessage()
               for r in caplog.records) >= 2


# --------------------------------------------------------- read problems
def test_read_failures_logged_once_then_recovery(caplog):
    caplog.set_level(logging.INFO)
    alarm = mock_alarm()
    feed = Feed([NoBatteryError("gone"), NoBatteryError("gone"),
                 RuntimeError("boom"), st(50)])
    monitor = Monitor(alarm, read_fn=feed, interval_seconds=1)
    for _ in range(4):
        monitor.check_once()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert any("recovered" in r.getMessage() for r in caplog.records)
    assert monitor.state is IDLE and alarm.mock_calls == []


def test_ringing_alarm_survives_a_failed_read():
    alarm = mock_alarm()
    monitor = Monitor(alarm, read_fn=Feed([st(20), NoBatteryError("x")]),
                      interval_seconds=1)
    monitor.check_once()
    assert monitor.check_once() is LOW
    assert alarm.mock_calls == [START_LOW]          # not stopped


def test_invalid_reading_is_ignored_and_logged(caplog):
    caplog.set_level(logging.INFO)
    alarm = mock_alarm()
    monitor = Monitor(alarm, read_fn=Feed([st(20), st(101), st(20)]),
                      interval_seconds=1)
    states = [monitor.check_once() for _ in range(3)]
    assert states == [LOW, LOW, LOW]
    assert any(r.levelno == logging.ERROR for r in caplog.records)
    assert alarm.mock_calls == [START_LOW]


def test_alarm_failure_does_not_crash_monitor(caplog):
    alarm = mock_alarm()
    alarm.start.side_effect = RuntimeError("no sound card")
    monitor = Monitor(alarm, read_fn=Feed([st(20)]), interval_seconds=1)
    assert monitor.check_once() is LOW
    assert any("alarm start/stop failed" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------------------- run()
def test_run_executes_max_checks_then_stops_alarm(caplog):
    caplog.set_level(logging.INFO)
    alarm = mock_alarm()
    readings = [(p, c) for p, c, _, _ in SPEC_STEPS]
    feed = Feed([st(p, c) for p, c in readings])
    Monitor(alarm, read_fn=feed, interval_seconds=0.001).run(max_checks=6)
    assert feed.calls == 6
    assert alarm.mock_calls == [START_LOW, STOP, STOP]   # last stop = shutdown
    assert any("monitor stopped" in r.getMessage() for r in caplog.records)


def test_ctrl_c_while_ringing_stops_alarm_cleanly(caplog):
    caplog.set_level(logging.INFO)
    alarm = mock_alarm()
    feed = Feed([st(30), st(28), KeyboardInterrupt()])
    Monitor(alarm, read_fn=feed, interval_seconds=0.001).run()   # must not raise
    assert alarm.mock_calls == [START_LOW, STOP]
    messages = [r.getMessage() for r in caplog.records]
    assert any("Ctrl+C" in m for m in messages)
    assert any("alarm STOPPED: low (monitor shutting down)" in m for m in messages)


def test_request_stop_from_another_thread_is_prompt():
    sounds = []
    alarm = RepeatingAlarm(lambda k: sounds.append(k), lambda k: None, 0.005, 60)
    monitor = Monitor(alarm, read_fn=Feed([st(20)]), interval_seconds=60)
    thread = threading.Thread(target=monitor.run)
    thread.start()
    assert wait_for(lambda: alarm.is_running)
    began = time.monotonic()
    monitor.request_stop()
    thread.join(timeout=3)
    assert not thread.is_alive()
    assert time.monotonic() - began < 2.0
    assert not alarm.is_running


def test_invalid_interval_rejected():
    with pytest.raises(ValueError):
        Monitor(mock_alarm(), interval_seconds=0)


# ------------------------------------------------------- SimulatedBattery
def test_simulated_battery_repeats_last_value():
    sim = SimulatedBattery([(35.0, False), (30.0, True)])
    assert [sim() for _ in range(3)] == [st(35), st(30, True), st(30, True)]


def test_simulated_battery_needs_steps():
    with pytest.raises(ValueError):
        SimulatedBattery([])


# ------------------------------------------------------------------ main()
def test_main_without_battery_exits_1_and_creates_no_log(tmp_path, capsys):
    def no_battery():
        raise NoBatteryError("No battery detected on this machine.")

    log = tmp_path / "m.log"
    assert main(["--log-file", str(log)], alarm=mock_alarm(), read_fn=no_battery) == 1
    assert "No battery" in capsys.readouterr().err
    assert not log.exists()


def test_main_simulate_spec_sequence(tmp_path):
    alarm, log = mock_alarm(), tmp_path / "m.log"
    code = main(["--simulate", "35", "30", "28", "28c", "31c", "33c",
                 "--interval", "0.001", "--log-file", str(log)], alarm=alarm)
    assert code == 0
    assert alarm.mock_calls == [START_LOW, STOP, STOP]
    text = log.read_text(encoding="utf-8")
    assert "alarm STARTED: low" in text and "charger plugged in" in text
    assert "monitor started" in text and "monitor stopped" in text


def test_main_simulate_ending_in_alarm_stops_it_on_exit(tmp_path):
    alarm, log = mock_alarm(), tmp_path / "m.log"
    main(["--simulate", "20", "20", "--interval", "0.001",
          "--log-file", str(log)], alarm=alarm)
    assert alarm.mock_calls == [START_LOW, STOP]
    assert "monitor shutting down" in log.read_text(encoding="utf-8")


def test_main_bad_simulate_step_exits_2(capsys):
    assert main(["--simulate", "abc"], alarm=mock_alarm()) == 2
    assert "not a valid step" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["0", "-5", "abc"])
def test_main_rejects_bad_interval(bad):
    with pytest.raises(SystemExit) as exc:
        main(["--interval", bad], alarm=mock_alarm())
    assert exc.value.code == 2


# ----------------------------------------- real signals, real subprocess
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM],
                         ids=["ctrl_c", "sigterm"])
def test_real_signal_stops_monitor_and_alarm_cleanly(tmp_path, sig):
    log = tmp_path / "m.log"
    ini = tmp_path / "c.ini"
    ini.write_text("[battery_alarm]\n", encoding="utf-8")   # ignore the user's real config
    # Empty PATH: no notify-send/paplay is found, so the test never makes noise.
    proc = subprocess.Popen(
        [sys.executable, "-m", "battery_alarm.monitor", "--simulate",
         "20", "20", "20", "20", "20", "20", "--interval", "5",
         "--log-file", str(log), "--config", str(ini),
         "--control-file", str(tmp_path / "control.json")],
        cwd=PROJECT_ROOT, env={"PATH": "/nonexistent"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert wait_for(lambda: log.exists()
                        and "alarm STARTED" in log.read_text(encoding="utf-8"))
        proc.send_signal(sig)
        assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
    text = log.read_text(encoding="utf-8")
    assert "alarm STOPPED: low (monitor shutting down)" in text
    assert "monitor stopped" in text


# ------------------- regression: Ctrl+C in the middle of starting the alarm
def test_ctrl_c_while_the_alarm_is_starting_shuts_down_cleanly(caplog):
    caplog.set_level(logging.INFO)
    alarm = mock_alarm()
    alarm.start.side_effect = KeyboardInterrupt
    Monitor(alarm, read_fn=Feed([st(20)]), interval_seconds=0.001).run()   # must not raise
    assert alarm.mock_calls == [START_LOW, STOP]       # shutdown still stopped it
    messages = [r.getMessage() for r in caplog.records]
    assert any("Ctrl+C" in m for m in messages) and any("monitor stopped" in m for m in messages)
    assert not any(r.levelno >= logging.ERROR for r in caplog.records)


def test_started_is_logged_only_after_the_alarm_was_actually_started(caplog):
    """A test (or a person) that waits for the log line must be able to rely on
    the alarm already running. Previously the line came first."""
    caplog.set_level(logging.INFO)
    alarm = mock_alarm()
    logged_before_start = []
    alarm.start.side_effect = lambda kind: logged_before_start.extend(
        r.getMessage() for r in caplog.records)
    Monitor(alarm, read_fn=Feed([st(20)]), interval_seconds=1).check_once()
    assert not any("alarm STARTED" in m for m in logged_before_start)
    assert any("alarm STARTED" in r.getMessage() for r in caplog.records)


def test_stopped_is_logged_only_after_the_alarm_was_actually_stopped(caplog):
    caplog.set_level(logging.INFO)
    alarm = mock_alarm()
    logged_before_stop = []
    alarm.stop.side_effect = lambda: logged_before_stop.extend(
        r.getMessage() for r in caplog.records)
    monitor = Monitor(alarm, read_fn=Feed([st(20), st(20, True)]), interval_seconds=1)
    monitor.check_once()
    monitor.check_once()
    assert not any("alarm STOPPED" in m for m in logged_before_stop)
    assert any("alarm STOPPED" in r.getMessage() for r in caplog.records)
