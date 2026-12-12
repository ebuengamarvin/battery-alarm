import sys
import threading
import time
import types
from unittest import mock

import pytest

from battery_alarm import alarm as alarm_mod
from battery_alarm import config
from battery_alarm.alarm import (
    AlarmKind, RepeatingAlarm, alarm_text, build_notify_command,
    build_sound_command, play_sound, send_notification,
)

LOW, HIGH = AlarmKind.LOW, AlarmKind.HIGH


def wait_for(predicate, timeout=3.0):
    """Poll until predicate() is true (avoids fixed sleeps / flaky tests)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def only(*available):
    """Fake shutil.which that 'finds' just the named tools."""
    return lambda name: f"/usr/bin/{name}" if name in available else None


# ---------------------------------------------------------------- text
def test_alarm_text_uses_config_thresholds():
    low_title, low_msg = alarm_text(LOW)
    high_title, high_msg = alarm_text(HIGH)
    assert low_title != high_title
    assert "30%" in low_msg and "not charging" in low_msg
    assert "80%" in high_msg and "Unplug" in high_msg


# ------------------------------------------------- notify command builders
def test_notify_linux():
    cmd = build_notify_command("Linux", LOW, "T", "M", which=only("notify-send"))
    assert cmd[0] == "/usr/bin/notify-send"
    assert cmd[-2:] == ["T", "M"]
    assert cmd[cmd.index("-u") + 1] == "critical"


def test_notify_linux_high_is_normal_urgency():
    cmd = build_notify_command("Linux", HIGH, "T", "M", which=only("notify-send"))
    assert cmd[cmd.index("-u") + 1] == "normal"


def test_notify_macos_quotes_text():
    cmd = build_notify_command("Darwin", LOW, 'Ti"tle', 'a\\b "x"',
                               which=only("osascript"))
    assert cmd[:2] == ["/usr/bin/osascript", "-e"]
    assert 'with title "Ti\\"tle"' in cmd[2]
    assert '"a\\\\b \\"x\\""' in cmd[2]


def test_notify_windows_quotes_text():
    cmd = build_notify_command("Windows", LOW, "It's", "Don't",
                               which=only("powershell"))
    assert cmd[0] == "/usr/bin/powershell"
    assert "'It''s'" in cmd[-1] and "'Don''t'" in cmd[-1]
    assert "ShowBalloonTip" in cmd[-1]


@pytest.mark.parametrize("system", ["Linux", "Darwin", "Windows"])
def test_notify_returns_none_when_tool_missing(system):
    assert build_notify_command(system, LOW, "T", "M", which=only()) is None


def test_notify_unknown_os_returns_none():
    assert build_notify_command("Plan9", LOW, "T", "M") is None


# --------------------------------------------------- sound command builders
def test_sound_linux_prefers_paplay_when_file_exists():
    cmd = build_sound_command("Linux", LOW, which=only("paplay", "canberra-gtk-play"),
                              exists=lambda p: True)
    assert cmd[0] == "/usr/bin/paplay" and cmd[-1].endswith(".oga")
    assert "--volume=65536" in cmd            # default volume = 100%


def test_sound_linux_low_and_high_differ():
    kw = dict(which=only("paplay"), exists=lambda p: True)
    assert build_sound_command("Linux", LOW, **kw) != build_sound_command("Linux", HIGH, **kw)


def test_sound_linux_falls_back_to_canberra():
    cmd = build_sound_command("Linux", LOW, which=only("paplay", "canberra-gtk-play"),
                              exists=lambda p: False)
    assert cmd == ["/usr/bin/canberra-gtk-play", "-i", "alarm-clock-elapsed"]


def test_sound_linux_nothing_available():
    assert build_sound_command("Linux", LOW, which=only(), exists=lambda p: True) is None


def test_sound_macos_afplay():
    cmd = build_sound_command("Darwin", LOW, which=only("afplay"), exists=lambda p: True)
    assert cmd == ["/usr/bin/afplay", "-v", "1", "/System/Library/Sounds/Sosumi.aiff"]
    high = build_sound_command("Darwin", HIGH, which=only("afplay"), exists=lambda p: True)
    assert high != cmd


def test_sound_windows_is_in_process():
    assert build_sound_command("Windows", LOW) is None


# ---------------------------------------------------------------- _run
def test_run_success_and_failures():
    py = sys.executable
    assert alarm_mod._run([py, "-c", "pass"]) is True
    assert alarm_mod._run([py, "-c", "import sys; sys.exit(3)"]) is False
    assert alarm_mod._run(["definitely-not-a-real-command-xyz"]) is False
    assert alarm_mod._run([py, "-c", "import time; time.sleep(5)"], timeout=0.2) is False


# ------------------------------------------------------------ play_sound
def test_play_sound_uses_command_when_it_works(monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(alarm_mod, "build_sound_command", lambda *a, **k: ["snd"])
    monkeypatch.setattr(alarm_mod, "_run", lambda cmd, timeout=None: ran.append(cmd) or True)
    play_sound(LOW, system="Linux")
    assert ran == [["snd"]]
    assert "\a" not in capsys.readouterr().out


@pytest.mark.parametrize("builder_result,run_ok", [(None, True), (["snd"], False)])
def test_play_sound_falls_back_to_bell(monkeypatch, capsys, builder_result, run_ok):
    monkeypatch.setattr(alarm_mod, "build_sound_command", lambda *a, **k: builder_result)
    monkeypatch.setattr(alarm_mod, "_run", lambda cmd, timeout=None: run_ok)
    play_sound(LOW, system="Linux")
    assert "\a" in capsys.readouterr().out


def test_play_sound_windows_uses_winsound(monkeypatch, capsys):
    beeps = []
    fake = types.SimpleNamespace(Beep=lambda freq, ms: beeps.append((freq, ms)))
    monkeypatch.setitem(sys.modules, "winsound", fake)
    play_sound(LOW, system="Windows")
    play_sound(HIGH, system="Windows")
    assert len(beeps) == 3          # LOW = two beeps, HIGH = one
    assert "\a" not in capsys.readouterr().out


def test_play_sound_windows_without_winsound_falls_back(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "winsound", None)  # makes import fail
    play_sound(LOW, system="Windows")
    assert "\a" in capsys.readouterr().out


# ----------------------------------------------------- send_notification
def test_send_notification_runs_command(monkeypatch):
    ran = []
    monkeypatch.setattr(alarm_mod, "build_notify_command", lambda *a, **k: ["notif"])
    monkeypatch.setattr(alarm_mod, "_run", lambda cmd, timeout=None: ran.append(cmd) or True)
    send_notification(LOW, system="Linux")
    assert wait_for(lambda: ran == [["notif"]])


def test_send_notification_falls_back_to_console(monkeypatch, capsys):
    monkeypatch.setattr(alarm_mod, "build_notify_command", lambda *a, **k: None)
    send_notification(HIGH, system="Linux")
    assert wait_for(lambda: "Battery high" in capsys.readouterr().err)


# -------------------------------------------------------- RepeatingAlarm
class Recorder:
    def __init__(self):
        self.sounds, self.notes = [], []

    def sound(self, kind):
        self.sounds.append(kind)

    def notify(self, kind):
        self.notes.append(kind)


def make(rec, repeat=0.01, notify_repeat=60.0):
    return RepeatingAlarm(rec.sound, rec.notify, repeat, notify_repeat)


def test_sound_repeats_until_stopped():
    rec = Recorder()
    alarm = make(rec)
    alarm.start(LOW)
    assert wait_for(lambda: len(rec.sounds) >= 4)
    assert alarm.is_running and alarm.kind is LOW
    alarm.stop()
    count = len(rec.sounds)
    time.sleep(0.1)
    assert len(rec.sounds) == count          # nothing after stop
    assert not alarm.is_running and alarm.kind is None


def test_notification_sent_once_on_start():
    rec = Recorder()
    alarm = make(rec, notify_repeat=60)
    alarm.start(LOW)
    assert wait_for(lambda: len(rec.sounds) >= 3)
    alarm.stop()
    assert rec.notes == [LOW]


def test_notification_repeats_at_its_own_interval():
    rec = Recorder()
    alarm = make(rec, notify_repeat=0.03)
    alarm.start(HIGH)
    assert wait_for(lambda: len(rec.notes) >= 3)
    alarm.stop()


def test_start_same_kind_twice_is_noop():
    rec = Recorder()
    alarm = make(rec)
    alarm.start(LOW)
    thread = alarm._thread
    alarm.start(LOW)
    assert alarm._thread is thread
    assert wait_for(lambda: len(rec.sounds) >= 2)
    alarm.stop()
    assert rec.notes == [LOW]


def test_start_other_kind_switches():
    rec = Recorder()
    alarm = make(rec)
    alarm.start(LOW)
    assert wait_for(lambda: LOW in rec.sounds)
    alarm.start(HIGH)
    assert alarm.kind is HIGH
    assert wait_for(lambda: HIGH in rec.sounds)
    alarm.stop()
    assert rec.notes == [LOW, HIGH]
    # After the switch the LOW thread is gone: no more LOW sounds appear.
    lows = rec.sounds.count(LOW)
    time.sleep(0.05)
    assert rec.sounds.count(LOW) == lows


def test_stop_when_not_running_is_noop():
    alarm = make(Recorder())
    alarm.stop()
    alarm.stop()
    assert not alarm.is_running


def test_can_restart_after_stop():
    rec = Recorder()
    alarm = make(rec)
    alarm.start(LOW)
    assert wait_for(lambda: len(rec.sounds) >= 1)
    alarm.stop()
    before = len(rec.sounds)
    alarm.start(LOW)
    assert wait_for(lambda: len(rec.sounds) > before)
    alarm.stop()


def test_stop_is_immediate_even_with_long_repeat_interval():
    rec = Recorder()
    alarm = make(rec, repeat=60)
    alarm.start(LOW)
    assert wait_for(lambda: len(rec.sounds) >= 1)
    began = time.monotonic()
    alarm.stop()
    assert time.monotonic() - began < 1.0
    assert not alarm.is_running


def test_start_does_not_block_the_caller():
    started = threading.Event()

    def slow_sound(kind):
        started.set()
        time.sleep(0.5)

    alarm = RepeatingAlarm(slow_sound, lambda k: None, 0.01, 60)
    began = time.monotonic()
    alarm.start(LOW)
    assert time.monotonic() - began < 0.2     # returned while sound is playing
    assert started.wait(2)
    alarm.stop()


def test_errors_in_outputs_do_not_kill_the_loop():
    calls = []

    def bad_sound(kind):
        calls.append(kind)
        raise RuntimeError("speaker on fire")

    def bad_notify(kind):
        raise RuntimeError("no desktop")

    alarm = RepeatingAlarm(bad_sound, bad_notify, 0.01, 0.01)
    alarm.start(LOW)
    assert wait_for(lambda: len(calls) >= 3)
    assert alarm.is_running
    alarm.stop()


@pytest.mark.parametrize("repeat,notify_repeat", [(0, 1), (-1, 1), (1, 0), (1, -5)])
def test_invalid_intervals_rejected(repeat, notify_repeat):
    with pytest.raises(ValueError):
        RepeatingAlarm(lambda k: None, lambda k: None, repeat, notify_repeat)


def test_defaults_come_from_config():
    alarm = RepeatingAlarm(lambda k: None, lambda k: None)
    assert alarm._repeat == config.ALARM_REPEAT_SECONDS
    assert alarm._notify_repeat == config.NOTIFICATION_REPEAT_SECONDS


# ------------------------------------------------- Phase 5: thresholds, volume
def test_alarm_text_uses_given_thresholds():
    assert "20%" in alarm_text(LOW, low=20, high=90)[1]
    assert "90%" in alarm_text(HIGH, low=20, high=90)[1]
    assert "12.5%" in alarm_text(LOW, low=12.5)[1]


def test_send_notification_passes_thresholds(monkeypatch):
    seen = []
    monkeypatch.setattr(alarm_mod, "build_notify_command",
                        lambda system, kind, title, message, **k: seen.append(message))
    send_notification(LOW, system="Linux", low=15, high=95)
    assert wait_for(lambda: seen and "15%" in seen[0])


@pytest.mark.parametrize("volume,expected", [
    (100, "--volume=65536"), (50, "--volume=32768"), (25, "--volume=16384"),
    (0, "--volume=0"), (150, "--volume=65536"), (-5, "--volume=0"),
])
def test_linux_volume_argument(volume, expected):
    cmd = build_sound_command("Linux", LOW, which=only("paplay"),
                              exists=lambda p: True, volume=volume)
    assert expected in cmd


@pytest.mark.parametrize("volume,expected", [(100, "1"), (50, "0.5"), (30, "0.3"), (0, "0")])
def test_macos_volume_argument(volume, expected):
    cmd = build_sound_command("Darwin", LOW, which=only("afplay"),
                              exists=lambda p: True, volume=volume)
    assert cmd[1:3] == ["-v", expected]


def test_play_sound_passes_volume_to_command_builder(monkeypatch):
    seen = {}
    def fake_builder(system, kind, **kwargs):
        seen.update(kwargs)
        return ["snd"]
    monkeypatch.setattr(alarm_mod, "build_sound_command", fake_builder)
    monkeypatch.setattr(alarm_mod, "_run", lambda cmd, timeout=None: True)
    play_sound(LOW, system="Linux", volume=40)
    assert seen["volume"] == 40


def test_volume_zero_is_completely_silent(monkeypatch, capsys):
    ran = []
    monkeypatch.setattr(alarm_mod, "build_sound_command", lambda *a, **k: ["snd"])
    monkeypatch.setattr(alarm_mod, "_run", lambda cmd, timeout=None: ran.append(cmd) or True)
    play_sound(LOW, system="Linux", volume=0)
    play_sound(LOW, system="Windows", volume=0)
    assert ran == []
    assert "\a" not in capsys.readouterr().out      # not even the bell


# ----------------------- regression: Ctrl+C while the alarm thread is starting
def test_stop_after_an_interrupted_start_does_not_raise():
    """Found on a real machine: Ctrl+C landed between creating and starting the
    alarm thread, and stop() then died with 'cannot join thread before it is
    started'."""
    alarm = RepeatingAlarm(lambda k: None, lambda k: None, 0.01, 60)
    with mock.patch.object(threading.Thread, "start", side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            alarm.start(LOW)
    alarm.stop()                                   # used to raise RuntimeError
    assert not alarm.is_running and alarm.kind is None


def test_alarm_can_be_started_again_after_an_interrupted_start():
    sounds = []
    alarm = RepeatingAlarm(lambda k: sounds.append(k), lambda k: None, 0.005, 60)
    with mock.patch.object(threading.Thread, "start", side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            alarm.start(LOW)
    alarm.stop()
    alarm.start(HIGH)
    try:
        assert wait_for(lambda: HIGH in sounds)
        assert alarm.kind is HIGH
    finally:
        alarm.stop()
