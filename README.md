# Battery Alarm

A cross-platform (Windows, macOS, Linux) laptop battery alarm built with
Python 3.10+ and `psutil`. It watches the battery and raises a desktop
notification plus a repeating sound when the battery is low, or when it has
charged high enough that you should unplug. Everything runs on the standard
library plus `psutil`.

**Contents:** [What it does](#what-it-does) · [Quick start](#quick-start) ·
[Usage](#usage) · [Settings window](#settings-window) ·
[Configuration](#configuration) · [Snooze](#snooze) ·
[Background and startup](#running-in-the-background-and-at-startup) ·
[Executable](#standalone-executable-optional) · [Tests](#tests) ·
[Final tests on a real laptop](#final-tests-on-a-real-laptop) ·
[Troubleshooting](#troubleshooting) · [Known limitations](#known-limitations-per-os) ·
[Project structure](#project-structure) · [Decisions](#decisions) ·
[Build log](#build-log-by-phase)

---

## What it does

| Alarm | Triggers when | Keeps repeating while | Stops when | Re-arms when |
|---|---|---|---|---|
| **Low battery** | battery <= 30% **and** not charging | still <= 30% and not charging | charger plugged in **or** battery > 30% | Charger stop: at once (unplugging at <= 30% rings again). Battery rose above 30% on its own: only above 32% |
| **High battery** | charging **and** battery >= 80% | still charging | charger unplugged (or battery drops below 80%) | battery < 78% |

The two alarms use different messages and sounds. Only one can be active at a
time (one needs the charger unplugged, the other plugged in).

- **Settings window:** set the low and the full-battery percentages (and
  volume, timing, snooze) with sliders, see the zones, test the alarms, and
  save. A running monitor applies the change within a second.
- **Snooze** silences a ringing alarm for a while (default 5 minutes) and
  resumes it if the problem persists.
- **Sleep-aware:** after the laptop wakes up, the battery is checked straight
  away instead of waiting for the next interval.
- **One instance:** a second monitor refuses to start (it would double every
  alarm).
- **Configurable:** thresholds, volume, intervals and snooze length come from a
  config file or command-line options, and invalid values are rejected with a
  clear message.
- **Logged:** every alarm start/stop is written to a timestamped log with the
  reason.

---

## Quick start

### Ubuntu / Debian, step by step

Open a terminal (Ctrl+Alt+T).

**1. Check Python (3.10 or newer)**

    python3 --version

**2. Install system packages**

    sudo apt update
    sudo apt install -y python3-venv python3-pip python3-tk unzip

**3. Unzip the project**

    cd ~/Downloads
    unzip battery-alarm.zip
    cd battery-alarm

**4. Create and activate a virtual environment**

    python3 -m venv .venv
    source .venv/bin/activate

Run `source .venv/bin/activate` again in every new terminal (from the project
folder). Your prompt starts with `(.venv)` when it is active.

**5. Install dependencies**

    pip install -r requirements.txt

**6. Run the tests**

    pytest -v

Expected: `636 passed` (about 9 seconds). The tests never make a sound and never
touch your real `~/.battery_alarm` folder. The 42 window tests need a desktop
session. Over SSH or on a headless machine 38 of them are skipped instead and
you see `598 passed, 38 skipped` (the other 4 do not need a screen).

**7. Try it without draining the battery** (turn the volume up)

    python -m battery_alarm.monitor --simulate 35 30 28 28c 31c 33c --interval 3

You should see the low alarm start at 30, ring through 28, and stop when the
charger is plugged in (`28c` = 28% and charging).

**8. Open the settings window** and choose your own percentages

    python -m battery_alarm.gui

**9. Run it for real**

    python -m battery_alarm.monitor

Stop it with Ctrl+C. To keep it running in the background and start it at every
login, see [Running in the background](#running-in-the-background-and-at-startup).

### Windows / macOS

    python -m venv .venv
    # Windows:      .venv\Scripts\activate
    # macOS/Linux:  source .venv/bin/activate
    pip install -r requirements.txt
    pytest -v
    python -m battery_alarm.monitor

---

## Usage

Three equivalent ways to run any command:

| Style | Example |
|---|---|
| module | `python -m battery_alarm.monitor --interval 20` |
| entry script (works from any folder, used by services) | `python /path/to/run_battery_alarm.py monitor --interval 20` |
| packaged executable (optional) | `battery-alarm monitor --interval 20` |

The entry script and the executable take the command as the first word
(`monitor` is the default if you give none):

| Command | What it does | Module form |
|---|---|---|
| `monitor` | **The real program.** Watches the battery, rings the alarm | `python -m battery_alarm.monitor` |
| `settings` | **Open the settings window** (alarm levels, volume, timing) | `python -m battery_alarm.gui` |
| `snooze` | Snooze or un-snooze a running monitor | `python -m battery_alarm.snooze` |
| `read` | Print battery percent and charging state (Phase 1 reader) | `python -m battery_alarm` |
| `simulate` | Run fake readings through the decision logic (no sound) | `python -m battery_alarm.simulate 35 30 28c` |
| `trigger` | Ring the real alarm for a fake value | `python -m battery_alarm.trigger --percent 20` |
| `service` | Show/install the start-at-login file for this OS | `python -m battery_alarm.service show` |
| `build` | Build a standalone executable (needs PyInstaller) | `python -m battery_alarm.build_executable` |

Note that `python -m battery_alarm` (no `.monitor`) is the Phase 1 reader, as it
has been since Phase 1.

### Monitor options

    python -m battery_alarm.monitor [options]

| Option | Meaning |
|---|---|
| `--interval SECONDS` | seconds between checks (default 30) |
| `--low N`, `--rearm-above N`, `--high N`, `--rearm-below N` | thresholds, in percent |
| `--repeat SECONDS` | seconds between repeated sounds (default 5) |
| `--snooze-minutes N` | default snooze length (default 5) |
| `--volume N` | 0-100, 0 = silent (default 100) |
| `--config FILE` | settings file (INI) |
| `--log-file PATH` | log file (default `~/.battery_alarm/battery_alarm.log`) |
| `--verbose` | also log every reading |
| `--quiet` | no console output, log file only |
| `--simulate STEP...` | fake readings instead of the battery, e.g. `35 30 28 28c` |

### Exit codes

| Code | Meaning |
|---|---|
| 0 | stopped normally (Ctrl+C or a stop signal) |
| 1 | no battery found (a desktop or VM), or the snooze command found no running monitor |
| 2 | bad command-line arguments or invalid configuration |
| 3 | a monitor is already running |

### Log file

Default: `~/.battery_alarm/battery_alarm.log` (rotates at about 1 MB, keeps 3
old files). The same lines also go to the console unless `--quiet`.

    2026-12-09 14:03:10 INFO    monitor started: checking every 30s (low alarm at or below 30%, ...)
    2026-12-09 14:03:40 INFO    alarm STARTED: low (battery at 30%, at or below 30% and not charging)
    2026-12-09 14:04:40 INFO    alarm STOPPED: low (charger plugged in; battery at 28%)
    2026-12-09 14:20:11 INFO    alarm STARTED: high (battery at 80%, at or above 80% and charging)
    2026-12-09 14:25:02 INFO    alarm STOPPED: high (charger unplugged; battery at 83%)
    2026-12-09 15:10:00 INFO    computer was asleep for about 42 min; checking the battery now
    2026-12-09 15:30:00 INFO    monitor stopped

---

## Settings window

A small window to choose when the alarms ring, instead of editing a file.

![The settings window](docs/settings-window.png)

*(Example with a simulated battery reading of 72%.)*

**Open it** (needs Tkinter: `sudo apt install python3-tk` on Ubuntu/Debian; the
Windows and macOS Python installers include it):

| How | Command |
|---|---|
| module | `python -m battery_alarm.gui` |
| any command style | `python run_battery_alarm.py settings`, `battery-alarm settings` |
| packaged executable | double-click `battery-alarm-settings` |
| Linux application menu | `python -m battery_alarm.service install --target launcher`, then look for **Battery Alarm Settings** in your menu |

**What you can set**

| Section | Setting | Meaning |
|---|---|---|
| Low battery alarm | *Ring when the battery is at or below* | the low level, 0-100% |
| | *Buffer* | after the low alarm stops because the battery rose on its own, it stays quiet until the battery is this many points above the level (default 2, so 30% re-arms above 32%) |
| Full battery alarm | *Ring when the battery reaches* | the full level, 0-100%, only while charging |
| | *Buffer* | after the full alarm stops, it stays quiet until the battery is this many points below the level (default 2: 80% re-arms below 78%) |
| Sound and timing | *Volume* | 0-100%, 0 = silent (the notification still shows) |
| | *Repeat sound every* / *Check battery every* | seconds |
| | *Snooze length* | minutes |

**How it behaves**

- The coloured bar updates as you type or drag: red = low alarm, orange and
  yellow = buffers, green = normal, blue = full alarm. The black line is your
  battery right now (updated every 2 seconds), and the top line says whether a
  monitor is running.
- Impossible values are explained in plain language and **Save stays disabled**
  until they are fixed (for example: "The low alarm (up to 92% with its
  buffer) overlaps the full alarm (from 83% with its buffer)").
- **Test low alarm / Test full alarm** ring the real alarm for 4 seconds with the
  values currently on screen (even unsaved ones), so you can hear the volume.
- **Save** (or Ctrl+S) writes the settings file (`~/.battery_alarm/config.ini`, or
  the file given with `--config`). **Revert** goes back to the saved file;
  **Defaults** loads the built-in values (press Save to keep them). Closing
  with unsaved changes asks first.
- **A running monitor applies a saved change within about a second,** with no
  restart: it watches the file, checks the battery again at once, and logs
  `settings reloaded: low_threshold 30 -> 25, ...`. If the file is invalid the
  monitor logs the problem and keeps its current settings.

**Good to know**

- Options given on the monitor's *command line* always win over the file. If you
  start the monitor with `--low 20`, changing the low level in the window has no
  effect on it. Start the monitor without those options (the files made by
  `service install` have none unless you add them).
- The window and the monitor must use the same file. If your monitor runs with
  `--config FILE`, open the window with the same `--config FILE`.
- `log_file` is read only at start-up; a changed log file needs a restart.
- Saving rewrites the whole file, so any comments you added by hand are lost.
  (A file with mistakes is not used: the window shows the defaults and tells
  you what was wrong; Save replaces the file.)
- The window and the monitor are separate programs. You can leave the window
  closed; the monitor works on its own.

---

## Configuration

Priority, highest first: **command-line options > config file > built-in
defaults.** The config file is optional. It is read from
`~/.battery_alarm/config.ini` if it exists, or from `--config FILE` (which must
exist). Copy `config.example.ini`, which documents every setting:

    mkdir -p ~/.battery_alarm
    cp config.example.ini ~/.battery_alarm/config.ini

    [battery_alarm]
    low_threshold = 30
    volume = 60

| Setting (config file) | Command line | Default | Valid values |
|---|---|---|---|
| `low_threshold` | `--low` | 30 | 0 to 100 |
| `rearm_above` | `--rearm-above` | 32 | 0 to 100 |
| `high_threshold` | `--high` | 80 | 0 to 100 |
| `rearm_below` | `--rearm-below` | 78 | 0 to 100 |
| `check_interval` | `--interval` | 30 | more than 0 (seconds) |
| `repeat_seconds` | `--repeat` | 5 | more than 0 (seconds) |
| `snooze_minutes` | `--snooze-minutes` | 5 | more than 0, at most 1440 |
| `volume` | `--volume` | 100 | 0 to 100 (0 = silent) |
| `log_file` | `--log-file` | `~/.battery_alarm/battery_alarm.log` | a path |

The four thresholds are also checked **together**:
`0 <= low_threshold < rearm_above < rearm_below < high_threshold <= 100`.

**Invalid values are rejected before anything starts**, with a message naming
the setting, exit code 2, and no alarm or log file created:

    Configuration error: command line: 'volume' must be at most 100, got 150
    Configuration error: /home/you/.battery_alarm/config.ini: 'volume' must be a number, got 'loud'
    Configuration error: /home/you/.battery_alarm/config.ini: unknown setting 'low_treshold' (allowed: ...)
    Configuration error: invalid thresholds: low threshold (40) must be >= 0 and below the low re-arm level (32). ...

Typos in the config file are errors, not silently ignored.

### Volume

`volume` is a percentage of the system volume.

| OS | How |
|---|---|
| Linux | `paplay --volume=...` (linear). Not applied if only `canberra-gtk-play` is available |
| macOS | `afplay -v ...` |
| Windows | Beeps cannot be volume-controlled; only `0` (silent) has an effect |

`volume = 0` mutes the sound completely; the notification is still shown. Try a
volume without a battery: `python -m battery_alarm.trigger --percent 20 --volume 30`.

### Other constants (`battery_alarm/config.py`)

These are not exposed as options; change the file if you need to.

| Constant | Default | Meaning |
|---|---|---|
| `NOTIFICATION_REPEAT_SECONDS` | 60 | gap between repeated desktop notifications |
| `COMMAND_TIMEOUT_SECONDS` | 10 | max time for one OS sound/notify command |
| `LOG_MAX_BYTES`, `LOG_BACKUP_COUNT` | 1000000, 3 | log rotation |
| `SHUTDOWN_POLL_SECONDS` | 0.5 | wait slice, so Ctrl+C and snooze requests are handled promptly |
| `WAKE_GAP_SECONDS` | 10 | a stall longer than this (beyond the 0.5 s step) is treated as "the computer slept" |
| `MAX_SNOOZE_SECONDS` | 86400 | longest allowed snooze |
| `CONFIG_FILE`, `CONTROL_FILE`, `LOCK_FILE` | `~/.battery_alarm/...` | config, snooze requests, single-instance lock |

---

## Snooze

Silence a ringing alarm without stopping the monitor:

| How | What it does |
|---|---|
| type `s` then Enter in the monitor's terminal | snooze for the default length (5 min) |
| type `s 10` then Enter | snooze for 10 minutes |
| type `c` then Enter | cancel the snooze, the alarm resumes now |
| `python -m battery_alarm.snooze` (another terminal) | snooze for the default length |
| `python -m battery_alarm.snooze --minutes 10` | snooze for 10 minutes |
| `python -m battery_alarm.snooze --cancel` | cancel the snooze, resume now |

The `snooze` command works for a monitor running in the background too. It
prints whether a running monitor picked the request up (exit code 0) or not
(exit code 1). For a quick "is it running?" check use
`python -m battery_alarm.snooze --cancel --wait 1`: unlike a plain snooze, it
does nothing if no snooze is active, so it cannot silence a ringing alarm.

Rules:

- The monitor keeps checking the battery during a snooze. When the snooze ends
  it takes a fresh reading: if the problem persists the alarm resumes
  (`alarm RESUMED`), otherwise nothing rings.
- A snooze belongs to one alarm. It is **cancelled** when that alarm's condition
  ends (charger plugged in for the low alarm; charger unplugged or battery
  below 80% for the high alarm; battery rising above the low level by itself),
  or when the alarm changes kind. A later alarm rings at once.
- Sleep counts: if the laptop sleeps for longer than the rest of the snooze, the
  alarm resumes right after wake-up.
- Snoozing when nothing rings is ignored; snoozing again restarts the timer;
  if the battery cannot be read when the snooze ends, the alarm resumes.
- Length: more than 0 and at most 24 hours.

---

## Running in the background and at startup

The monitor is an ordinary program that must run **as you, inside your login
session**: notifications and sound need your desktop. So the right place to
start it is "at login", not at boot and not as a system service or root.

`python -m battery_alarm.service` writes the right file for your OS with the
correct absolute paths (to your venv's Python and the project's entry script),
and **prints the commands to run next without running them**. It never
overwrites a file unless you add `--force`.

    python -m battery_alarm.service show                 # preview the file and commands
    python -m battery_alarm.service install              # write the file
    python -m battery_alarm.service install -- --interval 20 --low 25   # options for the monitor go after --

Install while your venv is active, so the file points at the venv's Python.

Common behaviour:

- Only one monitor can run (lock file `~/.battery_alarm/monitor.pid`). A second
  start prints `Battery Alarm is already running (PID n)` and exits with code 3.
  A lock left by a crash or power cut is detected and ignored.
- After a crash the service is restarted. Exit codes 1, 2 and 3 (no battery,
  bad config, already running) cannot be fixed by restarting: the systemd unit
  is told not to restart on them, while launchd (every 30 s) and Task Scheduler
  (a few times) may retry, so read the log for the message and fix the cause.
- Stopping with the OS's stop command is a graceful shutdown: the alarm is
  silenced and `monitor stopped` is logged.
- The log file (default `~/.battery_alarm/battery_alarm.log`) is the first place
  to look.

### Linux: systemd user service (recommended)

    cd ~/Marvin/develop/battery-alarm        # your project folder
    source .venv/bin/activate
    python -m battery_alarm.service install
    systemctl --user daemon-reload
    systemctl --user enable --now battery-alarm.service

Check it:

    systemctl --user status battery-alarm.service
    journalctl --user -u battery-alarm.service -f
    tail -f ~/.battery_alarm/battery_alarm.log
    python -m battery_alarm.snooze --cancel --wait 1 ; echo $?   # 0 = a monitor answered

It starts at every login and restarts after a crash. To stop and remove it:

    systemctl --user disable --now battery-alarm.service
    rm ~/.config/systemd/user/battery-alarm.service

**If the sound plays but no notification appears** when started this way, use
the autostart entry instead, which runs inside your desktop session with its
full environment:

    systemctl --user disable --now battery-alarm.service
    python -m battery_alarm.service install --target autostart

It then starts at your next login (to start it now: `python -m battery_alarm.cli monitor &`).
Remove it by deleting `~/.config/autostart/battery-alarm.desktop`.

### macOS: launchd LaunchAgent

    cd /path/to/battery-alarm
    source .venv/bin/activate
    python -m battery_alarm.service install
    launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.batteryalarm.monitor.plist

Check: `launchctl print gui/$(id -u)/com.batteryalarm.monitor`. Output is also
written to `~/.battery_alarm/launchd.log`. Stop and remove:

    launchctl bootout gui/$(id -u)/com.batteryalarm.monitor
    rm ~/Library/LaunchAgents/com.batteryalarm.monitor.plist

Only install this on a MacBook: on a Mac without a battery the monitor exits
with code 1 and launchd would keep retrying every 30 seconds.

### Windows: Task Scheduler

    cd C:\path\to\battery-alarm
    .venv\Scripts\activate
    python -m battery_alarm.service install
    schtasks /Create /TN "BatteryAlarm" /XML "%USERPROFILE%\.battery_alarm\battery-alarm-task.xml" /F
    schtasks /Run /TN "BatteryAlarm"

The task runs `pythonw.exe` (no console window) at every logon. The log is
`%USERPROFILE%\.battery_alarm\battery_alarm.log`. Check and remove:

    schtasks /Query /TN "BatteryAlarm" /V /FO LIST
    schtasks /End /TN "BatteryAlarm"
    schtasks /Delete /TN "BatteryAlarm" /F

The task is created from an XML file on purpose. A task made with plain
`schtasks /Create /SC ONLOGON` gets two Windows defaults that would silently
break a battery monitor: **"stop the task if the computer switches to battery
power"** and a **72-hour run-time limit**. The generated XML turns both off.

### Quick and temporary (any OS)

Not persistent across reboots or logouts, but fine for a try-out:

    nohup python -m battery_alarm.monitor --quiet > /dev/null 2>&1 &     # Linux/macOS
    pkill -TERM -f battery_alarm.monitor                                 # stop it gracefully

### Sleep, idle and wake-up

- **Idle / screen locked:** the monitor keeps running and checking. Notifications
  appear on the lock screen or when you unlock (depends on the OS); the sound
  plays regardless.
- **Sleep / hibernate:** nothing runs while the computer sleeps. On wake the
  monitor notices that the clock jumped, logs
  `computer was asleep for about N min; checking the battery now`, and checks
  at once. A snooze that would have ended during the sleep ends right away. If
  the OS cannot read the battery for a moment after waking, the next check (at
  most one interval later) catches it.

---

## Standalone executables (optional)

This builds files that run without Python installed. It uses **PyInstaller**, a
third-party tool. It is a build-time tool only: it is **not** in
`requirements.txt`, nothing in the program imports it, and you only need it if
you want the executables. (Your rule was standard library plus `psutil` unless
approved; skip this section if you would rather not use PyInstaller.)

    sudo apt install python3-tk         # Linux only: the window needs Tkinter to be packaged
    pip install pyinstaller
    python -m battery_alarm.build_executable            # builds both
    python -m battery_alarm.build_executable --only settings    # or --only cli

You get two files in `dist/` (`.exe` on Windows):

| File | What it is |
|---|---|
| `battery-alarm` | every command: `monitor`, `settings`, `snooze`, `read`, `simulate`, `trigger`, `service`, `build` |
| `battery-alarm-settings` | opens the settings window directly; double-click it. On Windows it has no console window |

Examples:

    dist/battery-alarm monitor --interval 20
    dist/battery-alarm settings
    dist/battery-alarm-settings --config ~/my.ini
    dist/battery-alarm service install                   # startup file that runs the executable itself
    dist/battery-alarm service install --target launcher # menu entry for the settings window

What was verified (Linux x86-64, built in a clean environment, each about 13 MB):

- both build, and all eight commands of `battery-alarm` start;
- `battery-alarm-settings` opens a real window (found with `xdotool` on a
  virtual screen), renders correctly, and Ctrl+S writes the settings file;
- a packaged `monitor` picked up a settings file saved while it was running in
  under a second (the log shows `settings reloaded` and `alarm STARTED` at the
  same moment).

**Not verified:** double-clicking on a real desktop, and macOS and Windows
builds. An executable only runs on the OS and CPU type it was built on; on
Linux it also needs a glibc at least as new as the build machine's, so build on
the oldest machine you want to support. `build/`, `dist/` and `*.spec` are in
`.gitignore`.

---

## Tests

    pytest -v                                        # everything: 636 tests, about 9 s
    pytest tests/test_decision.py -v                 # one file
    pytest -k "wake or snooze" -v                    # by keyword

The 42 tests in `test_gui.py` open the real settings window (hidden, never
shown) and need a desktop session. Without one (SSH, a server) 38 of them are
skipped automatically and you see `598 passed, 38 skipped` (the other 4 do not
need a screen). On a headless machine you can still run them with
`sudo apt install xvfb` and `xvfb-run -a pytest`.

| File | Tests | What it covers |
|---|---|---|
| `test_battery.py` | 10 | reading psutil: normal, charging, no battery, unknown plug state |
| `test_decision.py` | 71 | the alarm rules: table-driven edge cases (exactly 30, 29, 31, 32, 33, 79/80/81, charger events, flapping) |
| `test_simulate.py` | 13 | the fake-reading helper |
| `test_alarm.py` | 54 | per-OS notification/sound commands, volume, fallbacks, the repeating alarm thread, Ctrl+C during start |
| `test_controller.py` | 18 | decision + mocked alarm: the exact `start`/`stop` calls |
| `test_trigger.py` | 10 | ringing the alarm for a fake value |
| `test_monitor.py` | 40 | the loop step by step (`35 -> 30 -> 28 -> plugged in -> 31 -> 33`), logging, read failures, Ctrl+C and SIGTERM on a real process |
| `test_snooze.py` | 33 | snooze expires and resumes; cancelled by the charger; request files; a real monitor process + the real `snooze` command |
| `test_control.py` | 55 | request file, keyboard parsing, the snooze command |
| `test_settings.py` | 61 | config file/CLI precedence and about 40 invalid-config cases |
| `test_settings_save.py` | 19 | writing the settings file: exact text, round trips, atomic save, failed save keeps the old file |
| `test_settings_form.py` | 44 | the window's logic: buffers to levels, every field's error message, overlapping zones, the zone bar, the summary |
| `test_reload.py` | 24 | live reload: a saved change is applied and checked at once, bad files are ignored, the alarm is reconfigured while ringing, threads end to end |
| `test_gui.py` | 42 | the real window: loading, editing, errors blocking Save, saving, test buttons, drawing, closing with unsaved changes, polling |
| `test_instance.py` | 30 | single-instance lock, stale and reused process ids, "is a monitor running?" |
| `test_wake.py` | 26 | sleep/idle/wake with a simulated suspend: drained while asleep, charger plugged during sleep, snooze across sleep, no false wake-ups |
| `test_scenarios.py` | 8 | a whole drain-and-charge day (exact events), 10,000 idle checks, long unreadable battery |
| `test_service.py` | 40 | generated systemd/autostart/launchd/Windows/launcher files parse and quote correctly |
| `test_packaging.py` | 38 | command dispatcher, entry scripts, the two-executable build, running with no console |

`tests/conftest.py` redirects the config, control, lock and log files to a
temporary folder, so tests never read or change your real `~/.battery_alarm`.

What automated tests cannot do is suspend a real laptop or drain a real battery.
That is covered by the checklist below.

---

## Final tests on a real laptop

These need your hardware. Each shows what to do and what the log must say.
Open the log in a second terminal while you test:

    tail -f ~/.battery_alarm/battery_alarm.log

Pick `X` = your current battery percentage (below about 70% so there is room to
charge). The thresholds below are shifted around `X` so a full cycle takes
minutes, not hours. They must keep the order
`low < rearm_above < rearm_below < high <= 100`.

### Test A: a full drain-and-charge cycle

Start **unplugged**:

    python -m battery_alarm.monitor --interval 5 --low X+3 --rearm-above X+5 --rearm-below X+7 --high X+9

(replace `X+3` etc. with real numbers, e.g. X=60: `--low 63 --rearm-above 65 --rearm-below 67 --high 69`).

| Step | Do | Expect |
|---|---|---|
| A1 | start it, unplugged | within one check: `alarm STARTED: low`, notification and a repeating sound |
| A2 | plug in the charger | within one check: `alarm STOPPED: low (charger plugged in ...)`, sound stops |
| A3 | keep charging until the battery reaches `X+9` | `alarm STARTED: high`, a *different* sound and message |
| A4 | unplug the charger | `alarm STOPPED: high (charger unplugged ...)`, sound stops |
| A5 | (optional) keep using it on battery down to `X+3` | `alarm STARTED: low` again (the drain half of the cycle) |

Pass if: each start/stop appears exactly once (no repeated lines), sound plays
only between a start and its stop, and nothing rings in between.

Optional full-size run: use the default thresholds (`python -m battery_alarm.monitor`),
drain from a full battery to 30%, plug in, charge to 80%, unplug. It takes hours.

### Test B: idle, sleep and wake-up

Use `--interval 10 --verbose` so readings are frequent.

| Step | Do | Expect |
|---|---|---|
| B1 Idle | lock the screen and leave it 10 minutes (do not sleep) | readings keep appearing about every 10 s with no gaps; no `asleep` line |
| B2 Charger plugged in during sleep | unplugged with a low alarm ringing (thresholds above `X`); close the lid for 2 minutes; **plug in the charger while asleep**; open the lid | `computer was asleep for about 2 min; checking the battery now`, then `alarm STOPPED: low (charger plugged in ...)` within a second or two of waking |
| B3 Snooze across sleep | ring the low alarm; type `s 1` (1 minute); sleep for 3 minutes; wake | `computer was asleep ...`, then `alarm RESUMED: low (snooze ended ...)` straight after wake, not up to 10 s later |
| B4 Threshold crossed while asleep | **plug in** at `X` and start with `--low X-5 --rearm-above X-3 --rearm-below X+1 --high X+2`; then sleep 10 minutes while it charges | after waking: `computer was asleep ...` and, if the battery reached `X+2` during the sleep, `alarm STARTED: high` within seconds |
| B5 After wake the alarm is normal | after B2-B4, keep it running 5 more minutes | no duplicate or missing alarms; Ctrl+C still shuts down cleanly (`monitor stopped`) |

Charging while asleep is much faster than draining while asleep, which is why
B4 uses the high alarm. Linux and macOS: the clock stops during sleep; Windows
counts it. The monitor handles both.

### Test C: the settings window

| Step | Do | Expect |
|---|---|---|
| C1 | with the monitor running (`tail -f` the log), open the window: `python -m battery_alarm.gui` | the top line says `Monitor: running (PID ...)` and shows your real battery percentage; the black line on the bar matches it |
| C2 | drag *Ring when the battery is at or below* to just **above** your current percentage, press **Save** | within a second the log shows `settings reloaded: low_threshold ...` and, if you are on battery, `alarm STARTED: low`; sound and notification |
| C3 | set the level back below your percentage, Save | `settings reloaded` again and `alarm STOPPED: low (battery rose above ...)` |
| C4 | type `abc` in a field, then set low above full | red explanation, **Save** and the test buttons greyed out; nothing is written |
| C5 | press **Test low alarm** and **Test full alarm** | each rings for about 4 seconds with a different sound; the volume slider changes how loud |
| C6 | change something, press **Close** | it asks whether to save |
| C7 | stop the monitor, change a value, Save | the message says the monitor is not running and the values are used when it starts |

Also test it as a background service (see the OS section above): reboot or
log out and in, confirm it started on its own (`python -m battery_alarm.snooze --cancel --wait 1`
exits 0), then repeat A1-A2.

**Please send me the log lines of anything that did not match.** A results
table you can fill in:

| Test | Date | OS / laptop | Result | Notes |
|---|---|---|---|---|
| A | | | | |
| B1 | | | | |
| B2 | | | | |
| B3 | | | | |
| B4 | | | | |
| C1-C7 settings window | | | | |
| Service starts at login | | | | |

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `pytest: command not found` | The venv is not active. Run `source .venv/bin/activate` from the project folder. |
| `ensurepip is not available` or venv creation fails | `sudo apt install python3-venv`, then create the venv again. |
| `externally-managed-environment` error from pip | Activate the venv first, then `pip install`. |
| `command not found: python` | Use `python3` outside the venv; `python` works inside it. |
| `No battery detected on this machine` (exit 1) | Desktop, VM or WSL has no battery. Use a physical laptop. |
| Percentage looks wrong or never changes | `upower -i $(upower -e \| grep BAT)` shows what Ubuntu reports. If that is wrong too, it is a driver/hardware issue. |
| `Battery Alarm is already running (PID n)` (exit 3) | A monitor is already running (maybe the service). Use `python -m battery_alarm.snooze` to control it, or stop it first. A stale lock is detected automatically; if in doubt delete `~/.battery_alarm/monitor.pid`. |
| `Configuration error: ...` (exit 2) | The message names the bad setting and where it came from (command line or the config file path). Fix it and run again. |
| Settings in `config.ini` seem ignored | A command-line option overrides the file. Check the section header is exactly `[battery_alarm]`. |
| No notification on Linux | Run `notify-send "test" "hello"`. If nothing appears, install `libnotify-bin`. Notifications cannot appear over SSH or without a desktop session. |
| No sound on Linux | Run `paplay /usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga`. If silent, check volume and output device; if the file is missing install `sound-theme-freedesktop` and `pulseaudio-utils`. |
| You only see `[BATTERY ALARM]` text and hear a beep | The OS notification/sound tools were not found or failed; see the two rows above. |
| Sound but no notification when run by systemd | Use the autostart entry instead: `python -m battery_alarm.service install --target autostart` (after disabling the systemd service). |
| `systemctl --user status` shows `failed` | `journalctl --user -u battery-alarm.service -n 50`. Common causes: the venv was moved or deleted (reinstall with `service install --force`), or exit code 1/2/3 (no battery, bad config, already running). |
| The service does not start after login | `systemctl --user is-enabled battery-alarm.service` must say `enabled`. Run `systemctl --user enable --now battery-alarm.service`. |
| Windows task never runs or stops on battery | It must be created from the generated XML (see the Windows section), not with a plain `schtasks /SC ONLOGON`. Check with `schtasks /Query /TN "BatteryAlarm" /V /FO LIST`. |
| `python -m battery_alarm.snooze` says no running monitor picked up the request | Start the monitor first. The request is discarded when a monitor starts. |
| Typing `s` + Enter does nothing | It only works in the terminal the monitor runs in. For a background monitor use `python -m battery_alarm.snooze`. |
| Nothing in the log file | Check the path on the `logging to ...` line. Default: `~/.battery_alarm/battery_alarm.log`. |
| No `asleep` line after waking | It appears only if the stall was longer than 10 s beyond the normal step. Run with `--verbose` and compare reading timestamps around the sleep. |
| `build` says PyInstaller is not installed | `pip install pyinstaller` (build-time only). |
| `The settings window needs Tkinter` | `sudo apt install python3-tk` (Ubuntu/Debian). Your existing venv picks it up without being recreated. |
| `Cannot open a window` | There is no desktop session (for example over SSH). Run it on the laptop itself. |
| Building says Tkinter is missing | `sudo apt install python3-tk`, or build only the command-line executable with `--only cli`. |
| Saved in the window but the monitor did not change | (1) the monitor is not running (the top line says so); (2) it was started with command-line options, which win over the file; (3) the values were invalid: look for `settings not reloaded` in the log. |
| The window says the settings file has a problem | A hand edit has a mistake; the message names it. Fix the file, or press Save to replace it with the values shown. |
| The test buttons are silent | Volume may be 0, or the OS sound tools are missing; see "No sound on Linux". The notification still appears. |

---

## Known limitations per OS

**All OSes**

- It runs in your login session, not at boot, and not as root or a system service.
- The battery is polled (default every 30 s); the alarm can be up to one
  interval late, except right after waking from sleep.
- Nothing runs while the computer is asleep; the check on wake-up is immediate.
- If the OS reports the plug state as unknown, it is treated as "not charging"
  (so the high alarm can never fire from an unknown state).
- Do Not Disturb / Focus modes may hide the notification; the sound still plays.
- The snooze keyboard shortcut needs the monitor's own terminal; the snooze
  command works for a background monitor of the same user.
- Settings use INI format only.

**Linux**

- Needs `notify-send` and `paplay` (or `canberra-gtk-play`). Ubuntu Desktop has
  them; minimal or headless installs fall back to a console message and the
  terminal bell.
- Volume works with `paplay` only; with just `canberra-gtk-play` it has no effect
  (0 still mutes).
- Battery data comes from the kernel (`/sys/class/power_supply`) through psutil.
  A few laptops expose the charger state oddly; check `upower` if readings look wrong.
- The systemd user service has not been run on a real desktop by me. If
  notifications do not show, use the autostart entry.

**macOS**

- Untested on a real Mac (commands are verified by tests only).
- `osascript` notifications may need permission in System Settings >
  Notifications, and appear as coming from Script Editor.
- Install the LaunchAgent only on a MacBook (see above).

**Windows**

- Untested on a real Windows machine (the generated task XML and commands are
  verified by parsing tests only).
- Beeps have no volume control; only `volume = 0` has an effect.
- Balloon notifications can be suppressed by Focus Assist, and the beep needs
  working sound hardware.
- Stopping the task with `schtasks /End` may end the process abruptly, so no
  `monitor stopped` line is logged; the stale lock file is detected on the next
  start.

**Settings window**

- Built with Tkinter, so it looks like a plain native-style window and, on
  Linux, a bit dated. Only checked on a virtual Linux screen (and its
  screenshots); not yet seen on a real desktop, on macOS or on Windows.
- Linux needs `python3-tk` installed separately.
- It edits one settings file. Options on the monitor's command line win over it,
  and a changed `log_file` needs a restart.
- Saving drops hand-written comments from the settings file.

**Standalone executables**

- Built and checked on Linux only; each OS needs its own build.

---

## Project structure

    battery-alarm/
    ├── .gitignore
    ├── requirements.txt         psutil (and pytest for the tests)
    ├── README.md
    ├── config.example.ini       copy to ~/.battery_alarm/config.ini (or use the window)
    ├── docs/
    │   └── settings-window.png  screenshot used in this README
    ├── run_battery_alarm.py     entry script for services and the command-line executable
    ├── run_settings.py          entry script for the settings-window executable
    ├── battery_alarm/
    │   ├── __init__.py
    │   ├── __main__.py          `python -m battery_alarm`: the Phase 1 reader
    │   ├── reader.py            Phase 1: print battery status
    │   ├── battery.py           Phase 1: read the battery (psutil)
    │   ├── config.py            all default constants
    │   ├── decision.py          Phase 2: pure alarm rules (state machine)
    │   ├── simulate.py          Phase 2: fake readings through decide()
    │   ├── alarm.py             Phase 3: notification + repeating sound, per OS
    │   ├── controller.py        Phase 3: state change -> alarm start/stop
    │   ├── trigger.py           Phase 3: ring the real alarm for a fake value
    │   ├── monitor.py           Phase 4-7: main loop, logging, shutdown, snooze, wake, live reload
    │   ├── settings.py          Phase 5/7: defaults < config file < command line; validate, save
    │   ├── settings_form.py     Phase 7: the settings window's logic (no GUI code)
    │   ├── gui.py               Phase 7: the settings window (Tkinter)
    │   ├── control.py           Phase 5: snooze requests (keyboard + request file)
    │   ├── snooze.py            Phase 5: the snooze command
    │   ├── instance.py          Phase 6: single-instance lock, "is a monitor running?"
    │   ├── cli.py               Phase 6: one entry point with commands
    │   ├── service.py           Phase 6/7: generate start-at-login and menu files
    │   └── build_executable.py  Phase 6/7: optional PyInstaller build (two executables)
    └── tests/                   19 files, 636 tests (see Tests)

Design rule kept throughout: battery reading, alarm output and decision logic
are separate modules, each testable alone, and no threshold is hardcoded in
logic. The settings window follows it too: all its rules live in
`settings_form.py` and `settings.py`; `gui.py` only draws and wires widgets.

---

## Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Is "plugged in" the right meaning of "charging"? | **Confirmed by you:** yes |
| 2 | Is an unknown plug state treated as "not charging"? | **Confirmed by you:** yes; it never triggers the high alarm |
| 3 | High alarm re-arm rule | Re-arm only below 78%. Replugging at 85% stays silent |
| 4 | Does the 80% alarm stop if the battery drops below 80% while plugged in? | Yes |
| 5 | Re-arm after the charger stops the low alarm | **Decided by you:** alarm again as soon as you unplug at <= 30%. The 32% buffer applies only when the battery rose above 30% on its own while unplugged (so plugging in and out at 30% rings again) |
| 6 | What does a snooze cover? | One alarm episode; a later alarm rings at once |
| 7 | Snooze while nothing rings | Ignored (logged) |
| 8 | "Problem persists" at snooze expiry | Judged by a fresh reading; unreadable battery means the alarm resumes |
| 9 | Config file format | INI (TOML needs Python 3.11+, JSON has no comments) |
| 10 | Volume | 0-100% of system volume; 0 = silent but the notification shows; Windows cannot set volume |
| 11 | Snooze limits | More than 0 and at most 24 hours |
| 12 | How to snooze | Keyboard in the monitor's terminal, plus a request-file command for background monitors |
| 13 | Two monitors at once | Refused with exit code 3, using a lock file that survives crashes. `--simulate` skips the lock |
| 14 | Wake-up detection | A stall of more than 10 s beyond the 0.5 s step means "slept": log it and check at once; sleep time the monotonic clock missed is taken off a running snooze |
| 15 | Startup helper | `service` writes the file and prints the commands, but never runs `systemctl`/`launchctl`/`schtasks` for you |
| 16 | Linux startup | systemd user service wanted by `default.target`; XDG autostart as the fallback |
| 17 | Windows startup | Task Scheduler from generated XML, because plain `schtasks /SC ONLOGON` stops on battery power and has a 72-hour limit |
| 18 | Executable | PyInstaller, optional, build-time only, kept out of `requirements.txt` (needs your approval to adopt) |
| 19 | `python -m battery_alarm` | Stays the Phase 1 reader so your earlier steps still work; the program is `python -m battery_alarm.monitor` or the `monitor` command |
| 20 | How to build the settings UI | A desktop window with **Tkinter** (part of Python, so no new dependency). A browser page would need no install but is clumsier to launch and package; third-party toolkits would break the "standard library plus psutil" rule |
| 21 | How a saved change reaches the monitor | The monitor watches the settings file and applies a valid change within about a second. No restart, no extra channel; hand edits work the same way |
| 22 | Invalid or half-written files while running | Logged once and ignored; the monitor keeps its current settings |
| 23 | Buffers in the window | Shown as one "buffer" number per alarm instead of separate re-arm levels (30% + 2 = re-arms above 32%). Stored in the file as the same four levels as before |
| 24 | Command-line options vs the window | Command-line options win; the window cannot change them. Documented, and the generated startup files carry none by default |
| 25 | Executables | Two: `battery-alarm` (all commands) and `battery-alarm-settings` (opens the window; no console on Windows) |
| 26 | Not included | Switches to turn the low or the full alarm off completely. Setting the full level to 100 comes close; say if you want real on/off switches |

---

## Build log by phase

| Phase | Scope | Status |
|---|---|---|
| 1 | Battery reading (psutil), console output, unit tests | Built (manual unplug test on your laptop pending) |
| 2 | Pure decision function, low **and** high alarm, table-driven tests | Approved (with the charger re-arm change) |
| 3 | Desktop notification + repeating sound, non-blocking | Approved |
| 4 | Main monitoring loop, Ctrl+C shutdown, file logging | Approved |
| 5 | Snooze, configurable thresholds/volume, config validation | Approved |
| 6 | Background running, startup per OS, packaging, final tests | Approved (real-laptop final tests pending) |
| 7 | Settings window, live reload, two executables | **Built, awaiting your approval** |

Phase 6 added: single-instance lock, wake-from-sleep handling, safe operation
with no console (Windows `pythonw`), `--quiet`, the `cli` entry point and
`run_battery_alarm.py`, the startup-file generator, the optional executable
build, the sleep/idle/wake and drain-and-charge tests, and this README. Writing
the tests and building the executable found and fixed three bugs: the service
generator swallowing its own options, an over-broad process match in the lock
check, and the `read` command crashing in the packaged build. A fourth came from
your own test run (Python 3.14): Ctrl+C arriving while the alarm thread was
starting made shutdown fail with `cannot join thread before it is started`. The
alarm no longer joins a thread that never started, and the monitor now writes
`alarm STARTED`/`STOPPED` to the log only after the alarm was really started or
stopped (before, the line came first, so a test waiting for it could interrupt
the start). Three new tests reproduce this deterministically and fail on the
old code.

Phase 7 added: the settings window (`gui.py`, `settings_form.py`), saving the
settings file (`save_settings`), live reload in the monitor, a menu launcher for
the window, and a second executable for it. Testing the window on a virtual
screen found and fixed a layout that was too tall for a laptop screen (890 px
down to 666 px), misaligned sliders and a clipped "100%" label; a log-message
number format fixed along the way.

The sections below are the original notes and manual tests for Phases 1 to 5.

### Phase 1: Battery reading

Reads battery percentage and plugged-in state and prints them. No thresholds,
alarms, or UI yet.

#### Usage

    python -m battery_alarm                 # print every 3 s, Ctrl+C to stop
    python -m battery_alarm --interval 2    # custom interval
    python -m battery_alarm --once          # single reading

Example output:

    [14:03:11] Battery:  76.0% | Charging: yes

#### Tests

    pytest -v

Expected: `10 passed`.

#### Manual test

1. Run `python -m battery_alarm --interval 2`.
2. Confirm the percentage and `Charging:` match your OS battery indicator.
3. Unplug the charger: `Charging:` changes to `no` within a few seconds.
4. Plug it back in: it changes to `yes`.
5. Press Ctrl+C: it prints `Stopped.` and exits with no traceback.
6. (Desktop/VM) `python -m battery_alarm --once` prints a "No battery" message
   and exits with code 1.

#### Design decisions

- `is_charging` means "external power connected" (psutil `power_plugged`).
- If the OS reports the plugged state as unknown (None), it is treated as
  "not charging": a false low-battery alarm is safer than a missed one.
  (Side effect to review: for the high alarm this means an unknown state never
  triggers it.)
- No battery / `sensors_battery()` returning None gives a clear message and
  exit code 1.

---

### Phase 2: Decision logic (approved)

A pure function with no sound, UI, clock or I/O (`battery_alarm/decision.py`):

    decide(percent, is_charging, current_state) -> new_state

Thresholds default to `config.py` and can be overridden with keyword arguments
(`low_threshold`, `rearm_above`, `high_threshold`, `rearm_below`), which is
what Phase 5 will use.

#### State machine

| State | Meaning |
|---|---|
| `IDLE` | Armed, nothing ringing |
| `LOW_ALARM` | Ringing: percent <= 30 and not charging |
| `HIGH_ALARM` | Ringing: charging and percent >= 80 |
| `LOW_LOCKOUT` | Low alarm stopped because the battery rose above 30% by itself while unplugged; silent until percent > 32 or the charger is plugged in |
| `HIGH_LOCKOUT` | High alarm stopped; silent until percent < 78 |

`state.is_ringing` is true only for `LOW_ALARM` and `HIGH_ALARM`.

#### Rules as implemented

- `IDLE` -> `LOW_ALARM` when unplugged and percent <= 30.
- `IDLE` -> `HIGH_ALARM` when charging and percent >= 80.
- `LOW_ALARM` keeps ringing while still unplugged and <= 30. It stops when:
  - the **charger is plugged in** -> straight back to `IDLE` (no buffer, so
    unplugging again at <= 30% rings again immediately), or
  - the percent **rises above 30 while unplugged** -> `LOW_LOCKOUT` (the 32%
    buffer that stops 30% <-> 31% flapping).
- `HIGH_ALARM` keeps ringing while still charging and >= 80. It goes to
  `HIGH_LOCKOUT` when the charger is unplugged **or** percent drops below 80.
- `LOW_LOCKOUT` returns to `IDLE` when percent is **above** 32 (exactly 32
  stays locked) or when the charger is plugged in.
- `HIGH_LOCKOUT` returns to `IDLE` only when percent is **below** 78 (exactly
  78 stays locked). Replugging at 85% stays silent.
- A lockout is cleared first, then the new reading is evaluated in the same
  call, so a lockout can clear and an alarm start in a single reading.
- Percent outside 0-100 or NaN raises `ValueError`. Invalid thresholds (they
  must satisfy `0 <= low < low re-arm < high re-arm < high <= 100`) raise
  `ValueError` with a clear message.

#### Run the tests

    pytest tests/test_decision.py -v   # Phase 2 logic only
    pytest -v                          # everything

The decision tests are table-driven: single-step edge cases (exactly 30, 29,
31, 32, 33, charging at 10%, unplugged at 100%, 79/80/81% while charging,
lockout boundaries, charger plugged in during an alarm, ...) and multi-step
sequences (30<->31 flapping, 79<->80 flapping, the spec sequence, a charger
blip at 15%, a full drain/charge cycle).

#### Manual test (no battery needed)

`simulate` feeds fake readings through `decide`. Each argument is a percent;
add a trailing `c` when the charger is plugged in.

1. Spec sequence (35 -> 30 -> 28 -> plugged in -> 31 -> 33):

       python -m battery_alarm.simulate 35 30 28 28c 31c 33c

   Expected states: `idle, low_alarm, low_alarm, idle, idle, idle`. Ringing is
   `YES` only on steps 2 and 3.

2. Low-alarm flapping (must NOT re-trigger at 30 after rising to 31):

       python -m battery_alarm.simulate 30 31 30 31 30

   Expected: `low_alarm`, then `low_lockout` for the rest.

3. Charger plugged in briefly at low battery (must ring again on unplug):

       python -m battery_alarm.simulate 20 20c 21

   Expected: `low_alarm, idle, low_alarm`.

4. High alarm (charge to 80, unplug, drain below 78):

       python -m battery_alarm.simulate 75c 79c 80c 81c 81 77

   Expected: `idle, idle, high_alarm, high_alarm, high_lockout, idle`.

5. High-alarm flapping:

       python -m battery_alarm.simulate 79c 80c 79c 80c

   Expected: `idle, high_alarm, high_lockout, high_lockout`.

6. Bad input: `python -m battery_alarm.simulate abc` prints an error and exits
   with code 2.

### Phase 3: Alarm output (approved)

Desktop notification plus a repeating sound, using only OS built-ins and the
standard library. The alarm runs in a background thread, so the main loop is
never blocked.

#### Modules

| File | Role |
|---|---|
| `alarm.py` | `RepeatingAlarm` (`start(kind)`, `stop()`, `is_running`, `kind`), the per-OS command builders, and the default sound/notification backends |
| `controller.py` | `sync_alarm(alarm, previous_state, current_state)`: starts the alarm when entering `LOW_ALARM`/`HIGH_ALARM`, stops it when leaving, does nothing otherwise |
| `trigger.py` | Manual test tool: rings the real alarm for a fake battery value |

#### How it behaves

- `start(kind)` shows a desktop notification straight away and then plays the
  sound every `ALARM_REPEAT_SECONDS` (5 s) until `stop()`. The notification is
  re-sent every `NOTIFICATION_REPEAT_SECONDS` (60 s) so it is not lost, without
  flooding the screen every 5 s.
- `LOW` (plug in the charger) and `HIGH` (unplug the charger) have different
  messages and different sounds.
- `stop()` is immediate, even in the middle of the wait between repeats.
- `start()` with the kind already running does nothing; `start()` with the
  other kind switches; `stop()` when idle does nothing.
- An error in a sound or notification command is logged once and never stops
  the alarm or crashes the caller.
- If the OS tool is missing or fails, it falls back to a console message
  (`[BATTERY ALARM] ...` on stderr) and the terminal bell, so it is never
  completely silent.

#### What each OS uses

| OS | Notification | Sound |
|---|---|---|
| Linux | `notify-send` | `paplay` with a freedesktop sound file, else `canberra-gtk-play` |
| macOS | `osascript` (`display notification`) | `afplay` with a system sound |
| Windows | PowerShell balloon tip | `winsound.Beep` (standard library) |

On Ubuntu Desktop these tools are normally already installed. Check with:

    which notify-send paplay

If one is missing (these are OS packages, not Python dependencies):

    sudo apt install -y libnotify-bin pulseaudio-utils sound-theme-freedesktop

#### Run the tests

    pytest tests/test_alarm.py tests/test_controller.py tests/test_trigger.py -v
    pytest -v        # everything

The tests cover:

- The exact command built for each OS (with fake "installed tool" lookups, so
  the Windows and macOS commands are checked from any machine), including
  quote-escaping and missing-tool cases.
- Fallback to the terminal bell and to the console message.
- `RepeatingAlarm` with fake sound/notify functions: repeats until stopped,
  nothing plays after `stop()`, notification count, same-kind start is a no-op,
  kind switching, restart after stop, instant stop with a long interval,
  `start()` returns while a sound is still playing, errors do not kill the loop,
  invalid intervals are rejected.
- **Mocked alarm layer:** `decide` + `sync_alarm` driven through sequences with
  a mock alarm, asserting the exact `start(kind)` / `stop()` calls (for example
  `35 -> 30 -> 28 -> plugged -> 31 -> 33` gives one `start(LOW)` and one
  `stop()`; flapping 30/31 gives one of each, not repeated).
- One end-to-end test with the real `RepeatingAlarm` and fake outputs.

#### Manual test (rings the real alarm)

Turn your volume up, then from the project root with the venv active:

1. Low alarm:

       python -m battery_alarm.trigger --percent 20 --duration 15

   Expected: a "Battery low" notification right away, a sound about every 5 s,
   and a line `... main loop alive, Ns` every second (this shows the main loop
   is not frozen). After 15 s it prints `Alarm stopped.` and exits.

2. High alarm (different message and sound):

       python -m battery_alarm.trigger --percent 85 --charging --duration 15

3. No alarm for a normal value:

       python -m battery_alarm.trigger --percent 50

   Expected: `No alarm for 50% (not charging).`

4. Run test 1 again and press **Ctrl+C** while it rings. The sound stops at
   once and it prints `Interrupted.` and `Alarm stopped.` with no traceback.

5. Fallback check (Linux/macOS): hide the OS tools by clearing PATH.

       env PATH=/nonexistent .venv/bin/python -m battery_alarm.trigger --percent 20 --duration 6

   Expected: a `[BATTERY ALARM] Battery low: ...` line and a terminal beep
   instead of a desktop notification and sound.

### Phase 4: Main monitoring loop (approved)

This is the real program: it combines battery reading (Phase 1), the decision
logic (Phase 2) and the alarm (Phase 3).

    python -m battery_alarm.monitor                    # check every 30 s
    python -m battery_alarm.monitor --interval 10      # custom interval
    python -m battery_alarm.monitor --verbose          # also log every reading
    python -m battery_alarm.monitor --log-file ./b.log # custom log file

Stop it with **Ctrl+C** (or `kill <pid>`, which sends SIGTERM). The Phase 1
reader (`python -m battery_alarm`) is unchanged and still available.

#### How it works

- `Monitor` (in `monitor.py`) checks immediately on start, then every
  `CHECK_INTERVAL_SECONDS` (default 30, or `--interval`).
- Each check: read the battery -> `decide()` -> `sync_alarm()` starts or stops
  the alarm only when the state changes (no repeated start calls per tick).
- **Ctrl+C / SIGTERM:** the loop ends, any ringing alarm is stopped, and
  `alarm STOPPED: ... (monitor shutting down)` and `monitor stopped` are
  logged. The wait between checks is sliced into 0.5 s pieces so Ctrl+C is
  prompt even on Windows.
- **No battery (desktop/VM):** prints a clear message, exit code 1, and creates
  no log file.
- **A failed or invalid reading** (battery briefly unreadable, percent outside
  0-100) is logged once and ignored; the previous state, including a ringing
  alarm, is kept. A "battery readings recovered" line is logged when reads work
  again.
- **A failing alarm** (e.g. no sound device) is logged and does not stop the
  monitor.
- **A log file problem** (unwritable path) prints a warning and the monitor
  carries on with console logging.

#### Log file

Default location: `~/.battery_alarm/battery_alarm.log` (created automatically,
works from any directory). It rotates at about 1 MB and keeps 3 old files
(`LOG_MAX_BYTES`, `LOG_BACKUP_COUNT`). The same lines also go to the console.

    2026-12-09 14:03:10 INFO    monitor started: checking every 30s (low alarm at or below 30%, high alarm at or above 80% while charging)
    2026-12-09 14:03:40 INFO    alarm STARTED: low (battery at 30%, at or below 30% and not charging)
    2026-12-09 14:04:40 INFO    alarm STOPPED: low (charger plugged in; battery at 28%)
    2026-12-09 14:20:11 INFO    alarm STARTED: high (battery at 80%, at or above 80% and charging)
    2026-12-09 14:25:02 INFO    alarm STOPPED: high (charger unplugged; battery at 83%)
    2026-12-09 14:30:00 INFO    monitor stopped

Reasons logged for a stop: `charger plugged in`, `battery rose above 30%`,
`charger unplugged`, `battery dropped below 80%`, `monitor shutting down`.

#### Run the tests

    pytest tests/test_monitor.py -v
    pytest -v        # everything

`test_monitor.py` has 37 tests (Phase 5 changes kept them all passing), including:

- **Exact behaviour at each step** of `35 -> 30 -> 28 -> plugged in -> 31 -> 33`:
  state and cumulative alarm calls checked after every step (nothing, start
  low, no change, stop, nothing, nothing).
- More sequences: 30/31 flapping, a charger blip at 20%, the 32% buffer when the
  battery rises by itself, the 80% alarm (charge then unplug, 79/80 flapping),
  a jump from the low alarm to the high alarm, and a normal range that never
  rings.
- The real `RepeatingAlarm` (with fake sound functions) sounds only while the
  state is ringing and is silent after the charger is plugged in.
- Log content: one START and one STOP line (not one per tick), the reason text,
  timestamps in the file, an unwritable log path.
- Failure handling: unreadable battery, invalid percent, an alarm that raises.
- Shutdown: Ctrl+C while ringing, `request_stop()` from another thread, and a
  **real subprocess** that is sent SIGINT and SIGTERM (Linux/macOS only) and
  must exit with code 0 after stopping the alarm.

#### Manual test

Run from the project root with the venv active. Turn the volume up.

1. **Spec sequence with the real alarm** (no battery drain needed). `--simulate`
   replaces the battery with fake readings; a trailing `c` means charging:

       python -m battery_alarm.monitor --simulate 35 30 28 28c 31c 33c --interval 3 --log-file /tmp/ba.log

   Expected over about 15 seconds: nothing at 35; `alarm STARTED: low` at 30
   with a notification and a repeating sound; the alarm keeps ringing at 28;
   `alarm STOPPED: low (charger plugged in; battery at 28%)` and the sound
   stops; nothing at 31 and 33; then `monitor stopped`. Check the file:

       cat /tmp/ba.log

2. **Ctrl+C while ringing:**

       python -m battery_alarm.monitor --simulate 20 20 20 20 20 20 --interval 5 --log-file /tmp/ba.log

   Wait for the sound, then press Ctrl+C. The sound stops at once, no traceback,
   and the log ends with `alarm STOPPED: low (monitor shutting down)` and
   `monitor stopped`.

3. **High alarm:**

       python -m battery_alarm.monitor --simulate 75c 79c 80c 81c 81 77 --interval 3 --log-file /tmp/ba.log

   Expected: `alarm STARTED: high` at 80, still ringing at 81, then
   `alarm STOPPED: high (charger unplugged; battery at 81%)`.

4. **SIGTERM (what systemd will send in Phase 6):**

       python -m battery_alarm.monitor --simulate 20 20 20 20 20 20 --interval 5 --log-file /tmp/ba.log &
       sleep 7; kill -TERM $!

   Expected: the alarm stops and the log shows `stop requested` and
   `monitor stopped`.

5. **Real battery, readings only** (no alarm unless your battery really is at
   or below 30% unplugged, or at or above 80% on the charger):

       python -m battery_alarm.monitor --interval 5 --verbose

   Expected: a `battery N%, charging=...` line every 5 seconds. Unplug and plug
   the charger and watch `charging` change. Stop with Ctrl+C. The log is at
   `~/.battery_alarm/battery_alarm.log` by default.

6. **No battery (desktop/VM):** `python -m battery_alarm.monitor` prints
   "No battery detected on this machine. This tool needs a laptop with a
   battery." and exits with code 1.

A real drain-and-charge test is part of the Phase 6 final tests, because the
thresholds only become configurable in Phase 5 (so a real test now would mean
waiting for the battery to drain to 30%).

### Phase 5: User controls (approved)

Snooze, settings from a config file or the command line, volume, and
validation of all of it.

#### Snooze

Three ways to snooze a ringing alarm (the keyboard needs the monitor's
terminal; the command works from anywhere, and will also work once the monitor
runs in the background in Phase 6):

| How | What it does |
|---|---|
| type `s` then Enter in the monitor's terminal | snooze for the default length (5 min) |
| type `s 10` then Enter | snooze for 10 minutes |
| type `c` then Enter | cancel the snooze, the alarm resumes now |
| `python -m battery_alarm.snooze` (another terminal) | snooze for the default length |
| `python -m battery_alarm.snooze --minutes 10` | snooze for 10 minutes |
| `python -m battery_alarm.snooze --cancel` | cancel the snooze, resume now |

The snooze command prints whether a running monitor picked the request up
(exit code 0) or not (exit code 1). The monitor reacts within about a second.

**Rules:**

- Snooze silences the sound for that length of time. The monitor keeps
  checking the battery the whole time.
- When the snooze ends, the monitor takes a fresh reading. If the problem
  persists the alarm resumes (`alarm RESUMED`); if it is gone, nothing rings.
- A snooze belongs to one alarm. It is **cancelled** when that alarm's condition
  ends: charger plugged in (low alarm), charger unplugged or battery below 80%
  (high alarm), or the battery rising above the low level by itself. If the
  alarm happens again later (for example you unplug at 20% again), it rings at
  once and is not snoozed.
- If the alarm changes kind during a snooze (low to high), the snooze is
  cancelled and the new alarm rings.
- Snoozing when no alarm is ringing is ignored (logged as `snooze ignored`).
- Snoozing again while snoozed restarts the timer from now.
- If the battery cannot be read when the snooze ends, the alarm resumes (a
  possible false alarm is safer than a silent one).
- Length: more than 0 and at most 24 hours (1440 minutes).
- Ctrl+C or `kill` during a snooze shuts down cleanly as usual.

Log lines:

    alarm SNOOZED: low for 5 min (until 14:09:40)
    alarm RESUMED: low (snooze ended and the problem persists; battery at 27%)
    snooze cancelled: charger plugged in
    alarm RESUMED: low (snooze cancelled by user)

#### Settings

Priority, highest first: **command-line options > config file > built-in defaults**.

The config file is optional. It is read from `~/.battery_alarm/config.ini` if it
exists, or from `--config FILE` (which must exist). Copy `config.example.ini`
(it documents every setting) and edit it:

    mkdir -p ~/.battery_alarm
    cp config.example.ini ~/.battery_alarm/config.ini

    [battery_alarm]
    low_threshold = 30
    volume = 60

| Setting (config file) | Command line | Default | Valid values |
|---|---|---|---|
| `low_threshold` | `--low` | 30 | 0 to 100 |
| `rearm_above` | `--rearm-above` | 32 | 0 to 100 |
| `high_threshold` | `--high` | 80 | 0 to 100 |
| `rearm_below` | `--rearm-below` | 78 | 0 to 100 |
| `check_interval` | `--interval` | 30 | more than 0 (seconds) |
| `repeat_seconds` | `--repeat` | 5 | more than 0 (seconds) |
| `snooze_minutes` | `--snooze-minutes` | 5 | more than 0, at most 1440 |
| `volume` | `--volume` | 100 | 0 to 100 (0 = silent) |
| `log_file` | `--log-file` | `~/.battery_alarm/battery_alarm.log` | a path |

The four thresholds are also checked **together**:
`0 <= low_threshold < rearm_above < rearm_below < high_threshold <= 100`. So
raising `--low` above 32 needs a higher `--rearm-above` too.

**Invalid values are rejected before anything starts**, with a message that
names the setting, exit code 2, and no alarm or log file created. Examples:

    Configuration error: command line: 'volume' must be at most 100, got 150
    Configuration error: /home/you/.battery_alarm/config.ini: 'volume' must be a number, got 'loud'
    Configuration error: /home/you/.battery_alarm/config.ini: unknown setting 'low_treshold' (allowed: ...)
    Configuration error: invalid thresholds: low threshold (40) must be >= 0 and below the low re-arm level (32). The four values must satisfy 0 <= low_threshold < rearm_above < rearm_below < high_threshold <= 100

Typos in the config file are errors rather than being silently ignored.

#### Volume

`volume` is a percentage of the system volume, 0 to 100.

| OS | How |
|---|---|
| Linux | `paplay --volume=...` (linear). Not applied if only `canberra-gtk-play` is available |
| macOS | `afplay -v ...` |
| Windows | Beeps cannot be volume-controlled; only `0` (silent) has an effect |

`volume = 0` mutes the sound completely (no beep either); the desktop
notification is still shown. The terminal-bell fallback has no volume control.
Try a volume without a battery: `python -m battery_alarm.trigger --percent 20 --volume 30`.

#### Run the tests

    pytest -v        # everything: 360 tests
    pytest tests/test_snooze.py tests/test_control.py tests/test_settings.py -v

What the 149 Phase 5 tests cover:

- **Snooze expires and the alarm resumes** (fake clock, exact timing): not yet
  at 299 s, resumes at 301 s, no duplicate start afterwards; the same for the
  high alarm; a fresh reading at expiry; an unreadable battery at expiry.
- **Snooze cancelled by the charger:** low alarm (charger plugged in), high
  alarm (charger unplugged), battery rising by itself, switching alarm kind,
  and "a new alarm after a cancelled snooze rings immediately".
- Timer reset, custom and default lengths, cancel, ignored snooze, invalid
  lengths (0, negative, over 24 h, NaN, infinity, wrong type).
- The real alarm layer is silent during a snooze and sounds again after it.
- Request file and keyboard: round trip, atomic claiming, garbage files
  discarded, stale file discarded at startup, key parsing, the snooze command's
  exit codes and bad arguments.
- **A real monitor process and the real `snooze` command** talking through the
  request file, and a running `run()` loop picking up requests.
- **Invalid config rejected with a clear error:** about 40 table-driven cases
  (non-numbers, NaN/infinity, below/above range, unknown keys, bad sections,
  unreadable files, thresholds in the wrong order, values combined from file
  and command line) plus the same through `main()` (exit code 2, no alarm, no
  log file).
- Precedence (command line > file > defaults), thresholds really changing when
  the alarm rings, volume reaching the sound commands for Linux and macOS.

`conftest.py` redirects the config, control and log files to a temporary
folder, so the tests never read or change your real `~/.battery_alarm`.

#### Manual test

Run from the project root with the venv active. `--simulate` uses fake readings
with the **real** alarm; a trailing `c` means charging.

1. **Snooze from the keyboard, then it resumes.** The default snooze is 5
   minutes, so shorten it to 15 seconds:

       python -m battery_alarm.monitor --simulate 20 20 20 20 20 20 20 20 --interval 10 --snooze-minutes 0.25 --log-file /tmp/ba.log

   Wait for the alarm sound, type `s` and Enter. The sound stops and the log
   shows `alarm SNOOZED: low for 15s`. About 15 seconds later it shows
   `alarm RESUMED: low (snooze ended and the problem persists...)` and the sound
   returns. Press Ctrl+C to finish.

2. **Snooze is cancelled when the charger is plugged in:**

       python -m battery_alarm.monitor --simulate 20 20 20 20c 20 20 --interval 8 --log-file /tmp/ba.log

   Type `s` + Enter during the first 20 seconds. At the 4th reading (about 24 s)
   the log shows `snooze cancelled: charger plugged in`. At the 5th reading
   (about 32 s, charger unplugged again) the alarm starts again at once.

3. **Snooze from a second terminal:** in terminal A run
   `python -m battery_alarm.monitor --simulate 20 20 20 20 20 20 --interval 10`.
   In terminal B (venv active) run `python -m battery_alarm.snooze --minutes 1`.
   B prints `The monitor received the request`, A goes quiet. Then
   `python -m battery_alarm.snooze --cancel` resumes it. With no monitor
   running, the command prints `No running monitor picked up the request` and
   exits with code 1.

4. **Config file and command line:**

       mkdir -p ~/.battery_alarm && cp config.example.ini ~/.battery_alarm/config.ini
       # edit it: low_threshold = 20, rearm_above = 25, volume = 30
       python -m battery_alarm.monitor --simulate 25 22 20 --interval 3 --log-file /tmp/ba.log

   The alarm should start only at the 3rd reading (20%), the notification should
   say "at or below 20%", and the sound should be quieter. Then override the
   file: add `--low 30 --rearm-above 32`. Now it rings from the first reading
   (25%). Remove the file afterwards: `rm ~/.battery_alarm/config.ini`.

5. **Volume:**

       python -m battery_alarm.trigger --percent 20 --volume 100 --duration 8
       python -m battery_alarm.trigger --percent 20 --volume 20 --duration 8
       python -m battery_alarm.trigger --percent 20 --volume 0 --duration 8

   Expected: loud, clearly quieter, then silent (the notification still appears).

6. **Invalid settings are rejected:**

       python -m battery_alarm.monitor --simulate 20 --volume 150
       python -m battery_alarm.monitor --simulate 20 --low 40
       python -m battery_alarm.monitor --simulate 20 --config /nonexistent.ini
       echo "volume = loud" | sed '1i [battery_alarm]' > /tmp/bad.ini
       python -m battery_alarm.monitor --simulate 20 --config /tmp/bad.ini

   Each prints `Configuration error: ...` naming the problem and exits with
   code 2 (check with `echo $?`).

7. **Real battery, real drain/charge, without waiting for 30%.** Pick
   thresholds just below your current charge. With the laptop **unplugged** at,
   say, 70%:

       python -m battery_alarm.monitor --interval 5 --low 90 --rearm-above 92 --rearm-below 97 --high 99

   It should ring on the first check (battery is at or below 90% and not
   charging). Type `s` + Enter: it goes quiet. Plug in the charger: within one
   check (5 s) the log shows `snooze cancelled: charger plugged in`. Unplug it:
   the alarm starts again at once. Ctrl+C to finish. (Needs the battery to be
   below 90%. Adjust the numbers if it is higher, keeping
   `low < rearm-above < rearm-below < high <= 100`.)
