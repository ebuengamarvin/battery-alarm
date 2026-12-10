# Battery Alarm

A cross-platform (Windows, macOS, Linux) laptop battery alarm tool built with
Python 3.10+ and `psutil`. It is built in phases; each phase is tested and
approved before the next one starts.

## What it does

| Alarm | Triggers when | Keeps repeating while | Stops when | Re-arms when |
|---|---|---|---|---|
| **Low battery** | battery <= 30% **and** not charging | still <= 30% and not charging | charger plugged in **or** battery > 30% | Charger stop: at once (unplug at <= 30% rings again). Battery rose above 30% on its own: only above 32% |
| **High battery** (new) | charging **and** battery >= 80% | still charging | charger unplugged (or battery drops below 80%) | battery < 78% |

The two alarms use different messages and sounds so you can tell them apart.
Only one alarm can be active at a time (they are mutually exclusive: one needs
the charger unplugged, the other plugged in).

**Snooze:** while an alarm rings you can silence it for a while (default 5
minutes). If the problem is still there when the snooze ends, the alarm
resumes; if the charger was plugged in (or unplugged, for the 80% alarm) in the
meantime, the snooze is cancelled. See Phase 5.

All thresholds, the buffers, the check interval, the repeat interval, the
snooze length and the volume have defaults in `battery_alarm/config.py` and can
be changed with a config file or command-line options (Phase 5). None are
hardcoded in logic.

## Phase status

| Phase | Scope | Status |
|---|---|---|
| 1 | Battery reading (psutil), console output, unit tests | Built (manual unplug test on your laptop pending) |
| 2 | Pure decision function, low **and** high alarm, table-driven tests | **Approved** (with the charger re-arm change applied) |
| 3 | Desktop notification + repeating sound, non-blocking | **Approved** |
| 4 | Main monitoring loop, Ctrl+C shutdown, file logging | **Approved** |
| 5 | Snooze, configurable thresholds/volume, config validation | **Built, awaiting your approval** |
| 6 | Background running, startup setup per OS, packaging | Not started |

## Project structure

Current (Phases 1-5):

    battery-alarm/
    ├── .gitignore
    ├── requirements.txt
    ├── README.md
    ├── config.example.ini  # Phase 5: copy to ~/.battery_alarm/config.ini
    ├── battery_alarm/
    │   ├── __init__.py
    │   ├── config.py       # all tunable constants
    │   ├── battery.py      # Phase 1: battery reading layer (psutil)
    │   ├── __main__.py     # Phase 1 CLI
    │   ├── decision.py     # Phase 2: pure decision logic (state machine)
    │   ├── simulate.py     # Phase 2: feed fake readings through decide()
    │   ├── alarm.py        # Phase 3: notification + repeating sound
    │   ├── controller.py   # Phase 3: turns state changes into start/stop
    │   ├── trigger.py      # Phase 3: ring the real alarm for a fake value
    │   ├── monitor.py      # Phase 4/5: main loop, logging, shutdown, snooze (the real program)
    │   ├── settings.py     # Phase 5: settings = defaults < config file < command line, validated
    │   ├── control.py      # Phase 5: snooze requests (keyboard + request file)
    │   └── snooze.py       # Phase 5: `python -m battery_alarm.snooze` command
    └── tests/
        ├── __init__.py
        ├── test_battery.py     # Phase 1
        ├── test_decision.py    # Phase 2
        ├── test_simulate.py    # Phase 2
        ├── test_alarm.py       # Phase 3
        ├── test_controller.py  # Phase 3
        ├── test_trigger.py     # Phase 3
        ├── test_monitor.py     # Phase 4
        ├── conftest.py         # keeps tests away from your real ~/.battery_alarm
        ├── test_snooze.py      # Phase 5
        ├── test_control.py     # Phase 5
        └── test_settings.py    # Phase 5

Phase 6 adds no new modules; it adds startup/packaging instructions.

---

## Setup (Ubuntu / Debian, step by step)

Open a terminal (Ctrl+Alt+T).

**1. Check Python (3.10 or newer)**

    python3 --version

**2. Install system packages**

    sudo apt update
    sudo apt install -y python3-venv python3-pip unzip

**3. Unzip the project** (zip assumed to be in Downloads)

    cd ~/Downloads
    unzip battery-alarm.zip
    cd battery-alarm

**4. Confirm the files are there**

    ls -a

You should see `README.md`, `requirements.txt`, `.gitignore`,
`battery_alarm/` and `tests/`.

**5. Create and activate a virtual environment**

    python3 -m venv .venv
    source .venv/bin/activate

Re-run `source .venv/bin/activate` in every new terminal.

**6. Install dependencies**

    pip install -r requirements.txt

**7. Run the automated tests**

    pytest -v

### Setup on Windows / macOS

    python -m venv .venv
    # Windows:      .venv\Scripts\activate
    # macOS/Linux:  source .venv/bin/activate
    pip install -r requirements.txt
    pytest -v

---

## Phase 1: Battery reading

Reads battery percentage and plugged-in state and prints them. No thresholds,
alarms, or UI yet.

### Usage

    python -m battery_alarm                 # print every 3 s, Ctrl+C to stop
    python -m battery_alarm --interval 2    # custom interval
    python -m battery_alarm --once          # single reading

Example output:

    [14:03:11] Battery:  76.0% | Charging: yes

### Tests

    pytest -v

Expected: `10 passed`.

### Manual test

1. Run `python -m battery_alarm --interval 2`.
2. Confirm the percentage and `Charging:` match your OS battery indicator.
3. Unplug the charger: `Charging:` changes to `no` within a few seconds.
4. Plug it back in: it changes to `yes`.
5. Press Ctrl+C: it prints `Stopped.` and exits with no traceback.
6. (Desktop/VM) `python -m battery_alarm --once` prints a "No battery" message
   and exits with code 1.

### Design decisions

- `is_charging` means "external power connected" (psutil `power_plugged`).
- If the OS reports the plugged state as unknown (None), it is treated as
  "not charging": a false low-battery alarm is safer than a missed one.
  (Side effect to review: for the high alarm this means an unknown state never
  triggers it.)
- No battery / `sensors_battery()` returning None gives a clear message and
  exit code 1.

---

## Phase 2: Decision logic (approved)

A pure function with no sound, UI, clock or I/O (`battery_alarm/decision.py`):

    decide(percent, is_charging, current_state) -> new_state

Thresholds default to `config.py` and can be overridden with keyword arguments
(`low_threshold`, `rearm_above`, `high_threshold`, `rearm_below`), which is
what Phase 5 will use.

### State machine

| State | Meaning |
|---|---|
| `IDLE` | Armed, nothing ringing |
| `LOW_ALARM` | Ringing: percent <= 30 and not charging |
| `HIGH_ALARM` | Ringing: charging and percent >= 80 |
| `LOW_LOCKOUT` | Low alarm stopped because the battery rose above 30% by itself while unplugged; silent until percent > 32 or the charger is plugged in |
| `HIGH_LOCKOUT` | High alarm stopped; silent until percent < 78 |

`state.is_ringing` is true only for `LOW_ALARM` and `HIGH_ALARM`.

### Rules as implemented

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

### Run the tests

    pytest tests/test_decision.py -v   # Phase 2 logic only
    pytest -v                          # everything

The decision tests are table-driven: single-step edge cases (exactly 30, 29,
31, 32, 33, charging at 10%, unplugged at 100%, 79/80/81% while charging,
lockout boundaries, charger plugged in during an alarm, ...) and multi-step
sequences (30<->31 flapping, 79<->80 flapping, the spec sequence, a charger
blip at 15%, a full drain/charge cycle).

### Manual test (no battery needed)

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

## Phase 3: Alarm output (approved)

Desktop notification plus a repeating sound, using only OS built-ins and the
standard library. The alarm runs in a background thread, so the main loop is
never blocked.

### Modules

| File | Role |
|---|---|
| `alarm.py` | `RepeatingAlarm` (`start(kind)`, `stop()`, `is_running`, `kind`), the per-OS command builders, and the default sound/notification backends |
| `controller.py` | `sync_alarm(alarm, previous_state, current_state)`: starts the alarm when entering `LOW_ALARM`/`HIGH_ALARM`, stops it when leaving, does nothing otherwise |
| `trigger.py` | Manual test tool: rings the real alarm for a fake battery value |

### How it behaves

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

### What each OS uses

| OS | Notification | Sound |
|---|---|---|
| Linux | `notify-send` | `paplay` with a freedesktop sound file, else `canberra-gtk-play` |
| macOS | `osascript` (`display notification`) | `afplay` with a system sound |
| Windows | PowerShell balloon tip | `winsound.Beep` (standard library) |

On Ubuntu Desktop these tools are normally already installed. Check with:

    which notify-send paplay

If one is missing (these are OS packages, not Python dependencies):

    sudo apt install -y libnotify-bin pulseaudio-utils sound-theme-freedesktop

### Run the tests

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

### Manual test (rings the real alarm)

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

## Phase 4: Main monitoring loop (approved)

This is the real program: it combines battery reading (Phase 1), the decision
logic (Phase 2) and the alarm (Phase 3).

    python -m battery_alarm.monitor                    # check every 30 s
    python -m battery_alarm.monitor --interval 10      # custom interval
    python -m battery_alarm.monitor --verbose          # also log every reading
    python -m battery_alarm.monitor --log-file ./b.log # custom log file

Stop it with **Ctrl+C** (or `kill <pid>`, which sends SIGTERM). The Phase 1
reader (`python -m battery_alarm`) is unchanged and still available.

### How it works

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

### Log file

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

### Run the tests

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

### Manual test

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

## Phase 5: User controls (built, awaiting approval)

Snooze, settings from a config file or the command line, volume, and
validation of all of it.

### Snooze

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

### Settings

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

### Volume

`volume` is a percentage of the system volume, 0 to 100.

| OS | How |
|---|---|
| Linux | `paplay --volume=...` (linear). Not applied if only `canberra-gtk-play` is available |
| macOS | `afplay -v ...` |
| Windows | Beeps cannot be volume-controlled; only `0` (silent) has an effect |

`volume = 0` mutes the sound completely (no beep either); the desktop
notification is still shown. The terminal-bell fallback has no volume control.
Try a volume without a battery: `python -m battery_alarm.trigger --percent 20 --volume 30`.

### Run the tests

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

### Manual test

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

## Phase 6: Background running and packaging (planned)

- Run in the background and at startup: systemd (Linux), launchd (macOS), Task
  Scheduler (Windows).
- Optional standalone executable.
- Final tests: full drain-and-charge cycle, and sleep/idle then wake-up.

---

## Configuration (`battery_alarm/config.py`)

These are the built-in defaults. Most can be overridden with a config file or
command-line options (see Phase 5).

| Constant | Default | Meaning | Used from |
|---|---|---|---|
| `READ_INTERVAL_SECONDS` | 3.0 | Console print interval | Phase 1 |
| `LOW_THRESHOLD_PERCENT` | 30.0 | Low alarm at or below this | Phase 2 |
| `REARM_ABOVE_PERCENT` | 32.0 | Low alarm re-arms only above this | Phase 2 |
| `HIGH_THRESHOLD_PERCENT` | 80.0 | High alarm at or above this while charging | Phase 2 |
| `HIGH_REARM_BELOW_PERCENT` | 78.0 | High alarm re-arms only below this | Phase 2 |
| `CHECK_INTERVAL_SECONDS` | 30.0 | Main loop poll interval (`--interval`) | Phase 4 |
| `LOG_FILE` | `~/.battery_alarm/battery_alarm.log` | Default log file (`--log-file`) | Phase 4 |
| `LOG_MAX_BYTES` | 1000000 | Rotate the log file at this size | Phase 4 |
| `LOG_BACKUP_COUNT` | 3 | Rotated log files to keep | Phase 4 |
| `SHUTDOWN_POLL_SECONDS` | 0.5 | Wait slice so Ctrl+C is handled promptly | Phase 4 |
| `ALARM_REPEAT_SECONDS` | 5.0 | Gap between repeated sounds | Phase 3 |
| `NOTIFICATION_REPEAT_SECONDS` | 60.0 | Gap between repeated desktop notifications | Phase 3 |
| `COMMAND_TIMEOUT_SECONDS` | 10.0 | Max time for one OS sound/notify command | Phase 3 |
| `SNOOZE_SECONDS` | 300.0 | Default snooze length (`--snooze-minutes`) | Phase 5 |
| `VOLUME_PERCENT` | 100.0 | Default volume (`--volume`) | Phase 5 |
| `MAX_SNOOZE_SECONDS` | 86400.0 | Longest allowed snooze (24 h) | Phase 5 |
| `CONFIG_FILE` | `~/.battery_alarm/config.ini` | Optional settings file (`--config`) | Phase 5 |
| `CONTROL_FILE` | `~/.battery_alarm/control.json` | Where `battery_alarm.snooze` leaves requests | Phase 5 |

## Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Is "plugged in" the right meaning of "charging"? | **Confirmed by you:** yes |
| 2 | Is an unknown plug state treated as "not charging"? | **Confirmed by you:** yes; it never triggers the high alarm |
| 3 | High alarm re-arm rule | Re-arm only below 78%. Replugging at 85% stays silent |
| 4 | Does the 80% alarm stop if the battery drops below 80% while plugged in? | Yes |
| 5 | Re-arm after the charger stops the low alarm | **Decided by you:** alarm again as soon as you unplug at <= 30%. The 32% buffer applies only when the battery rose above 30% on its own while unplugged |

Phase 5 decisions I made (tell me if you want any changed):

| # | Question | Decision |
|---|---|---|
| 6 | What does a snooze cover? | One alarm episode. It ends when the condition ends or the alarm changes kind; a later alarm rings at once |
| 7 | Snooze while nothing rings | Ignored (logged) |
| 8 | How is "problem persists" judged at expiry? | By a fresh battery reading; if the battery cannot be read, the alarm resumes |
| 9 | Config file format | INI (comments allowed). TOML would need Python 3.11+, JSON has no comments |
| 10 | Volume | 0-100% of system volume; 0 = silent but the notification still shows; Windows cannot set volume |
| 11 | Snooze limits | More than 0 and at most 24 hours |
| 12 | How to snooze | Keyboard in the monitor's terminal, plus a request-file command that also works for a background monitor (Phase 6) |

Side effect of decision 5, worth knowing: plugging the charger in also clears
a low lockout, so plugging in and unplugging at 30% rings again.

## Troubleshooting

| Problem | Fix |
|---|---|
| `ensurepip is not available` or venv creation fails | `sudo apt install python3-venv`, then repeat step 5. |
| `No battery detected on this machine` | Desktop, VM or WSL has no battery. Use a physical laptop. |
| Percentage looks wrong or never changes | `upower -i $(upower -e \| grep BAT)` shows what Ubuntu reports. If that is wrong too, it is a driver/hardware issue. |
| `command not found: python` | Use `python3` outside the venv; `python` works inside it. |
| `externally-managed-environment` error from pip | Activate the venv first, then `pip install`. |
| No notification on Linux | Run `notify-send "test" "hello"`. If nothing appears, install `libnotify-bin`. Notifications cannot appear over SSH or without a desktop session. |
| No sound on Linux | Run `paplay /usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga`. If that is silent, check the volume and the output device; if it is missing, install `sound-theme-freedesktop` and `pulseaudio-utils`. |
| `pytest: command not found` | The venv is not active. Run `source .venv/bin/activate` from the project folder. |
| Nothing in the log file | Check the path printed on the `logging to ...` line. Default: `~/.battery_alarm/battery_alarm.log`. |
| `Configuration error: ...` and exit code 2 | The message names the bad setting and where it came from (command line or the config file path). Fix it and run again. |
| Settings in `~/.battery_alarm/config.ini` seem ignored | A command-line option overrides the file. Also check the section header is exactly `[battery_alarm]`. |
| `python -m battery_alarm.snooze` says no running monitor picked up the request | Start the monitor first. The request is discarded when a monitor starts. |
| Typing `s` + Enter does nothing | It only works in the terminal the monitor runs in (not when started in the background). Use `python -m battery_alarm.snooze` from another terminal instead. |
| You only see `[BATTERY ALARM]` text and hear a beep | The OS tools were not found or failed; see the two rows above. |

## Known limitations per OS

Provisional list, completed in Phase 6 after real-device testing.

- **All OSes:** the volume setting is a percentage of the system volume. Do Not
  Disturb / Focus modes may hide the notification; the sound still plays.
- **Linux:** volume works with `paplay`; with only `canberra-gtk-play` the
  volume setting has no effect (0 still mutes).
- **macOS:** volume is applied through `afplay` (untested on a real Mac).
- **Windows:** beeps have no volume control; only `volume = 0` has an effect.
- **Snooze (Phase 5):** the keyboard shortcut needs the monitor's own terminal.
  The request-file command works from any terminal but only for a monitor
  running as the same user with the same home folder.
- **All OSes (Phase 4):** the monitor is a foreground program for now; keeping
  it running in the background and at startup is Phase 6. While the laptop is
  asleep no checks run; the first check after wake-up is verified in Phase 6.
- **Linux:** needs `notify-send` and `paplay` (or `canberra-gtk-play`), which
  Ubuntu Desktop normally has. Minimal or headless installs fall back to the
  console message and terminal bell.
- **macOS:** the Phase 3 code is untested on a real Mac. Notifications sent via
  `osascript` may need permission in System Settings > Notifications.
- **Windows:** the Phase 3 code is untested on a real Windows machine. Balloon
  notifications can be suppressed by Focus Assist, and the beep needs working
  sound hardware.
