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

All thresholds, the buffers, the check interval, the repeat interval and the
snooze length are constants in `battery_alarm/config.py` (and become
configurable from a config file / CLI in Phase 5). None are hardcoded in logic.

## Phase status

| Phase | Scope | Status |
|---|---|---|
| 1 | Battery reading (psutil), console output, unit tests | Built (manual unplug test on your laptop pending) |
| 2 | Pure decision function, low **and** high alarm, table-driven tests | **Approved** (with the charger re-arm change applied) |
| 3 | Desktop notification + repeating sound, non-blocking | **Built, awaiting your approval** |
| 4 | Main monitoring loop, Ctrl+C shutdown, file logging | Not started |
| 5 | Snooze, configurable thresholds/volume, config validation | Not started |
| 6 | Background running, startup setup per OS, packaging | Not started |

## Project structure

Current (Phases 1-3):

    battery-alarm/
    ├── .gitignore
    ├── requirements.txt
    ├── README.md
    ├── battery_alarm/
    │   ├── __init__.py
    │   ├── config.py       # all tunable constants
    │   ├── battery.py      # Phase 1: battery reading layer (psutil)
    │   ├── __main__.py     # Phase 1 CLI
    │   ├── decision.py     # Phase 2: pure decision logic (state machine)
    │   ├── simulate.py     # Phase 2: feed fake readings through decide()
    │   ├── alarm.py        # Phase 3: notification + repeating sound
    │   ├── controller.py   # Phase 3: turns state changes into start/stop
    │   └── trigger.py      # Phase 3: ring the real alarm for a fake value
    └── tests/
        ├── __init__.py
        ├── test_battery.py     # Phase 1
        ├── test_decision.py    # Phase 2
        ├── test_simulate.py    # Phase 2
        ├── test_alarm.py       # Phase 3
        ├── test_controller.py  # Phase 3
        └── test_trigger.py     # Phase 3

Planned additions: `monitor.py` + logging (Phase 4), snooze/config loading
(Phase 5).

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

## Phase 3: Alarm output (built, awaiting approval)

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
    pytest -v        # everything: 160 tests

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

## Phase 4: Main monitoring loop (planned)

- Checks the battery every `CHECK_INTERVAL_SECONDS` (default 30), applies the
  decision logic, starts/stops the alarm.
- Ctrl+C shuts down gracefully and stops any running alarm.
- Timestamped log file: alarm started, alarm stopped, and the reason.
- Integration test with a simulated sequence, e.g.
  `35 -> 30 -> 28 -> plugged in -> 31 -> 33`, plus a charging sequence such as
  `75 -> 79 -> 80 -> 81 -> unplugged`.

## Phase 5: User controls (planned)

- Snooze (default 5 minutes): silences the alarm temporarily, resumes if the
  condition persists, cancelled if the condition ends (charger plugged in for
  low, unplugged for high).
- Configurable thresholds (low, high, buffers) and volume via config file or
  CLI arguments.
- Invalid values are rejected with a clear error (for example low >= high, or
  re-arm buffer on the wrong side of its threshold).

## Phase 6: Background running and packaging (planned)

- Run in the background and at startup: systemd (Linux), launchd (macOS), Task
  Scheduler (Windows).
- Optional standalone executable.
- Final tests: full drain-and-charge cycle, and sleep/idle then wake-up.

---

## Configuration (`battery_alarm/config.py`)

| Constant | Default | Meaning | Used from |
|---|---|---|---|
| `READ_INTERVAL_SECONDS` | 3.0 | Console print interval | Phase 1 |
| `LOW_THRESHOLD_PERCENT` | 30.0 | Low alarm at or below this | Phase 2 |
| `REARM_ABOVE_PERCENT` | 32.0 | Low alarm re-arms only above this | Phase 2 |
| `HIGH_THRESHOLD_PERCENT` | 80.0 | High alarm at or above this while charging | Phase 2 |
| `HIGH_REARM_BELOW_PERCENT` | 78.0 | High alarm re-arms only below this | Phase 2 |
| `CHECK_INTERVAL_SECONDS` | 30.0 | Main loop poll interval | Phase 4 |
| `ALARM_REPEAT_SECONDS` | 5.0 | Gap between repeated sounds | Phase 3 |
| `NOTIFICATION_REPEAT_SECONDS` | 60.0 | Gap between repeated desktop notifications | Phase 3 |
| `COMMAND_TIMEOUT_SECONDS` | 10.0 | Max time for one OS sound/notify command | Phase 3 |
| `SNOOZE_SECONDS` | 300.0 | Snooze length | Phase 5 |

## Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Is "plugged in" the right meaning of "charging"? | Yes (assumed, not yet confirmed) |
| 2 | Is an unknown plug state treated as "not charging"? | Yes (assumed, not yet confirmed); it never triggers the high alarm |
| 3 | High alarm re-arm rule | Re-arm only below 78%. Replugging at 85% stays silent |
| 4 | Does the 80% alarm stop if the battery drops below 80% while plugged in? | Yes |
| 5 | Re-arm after the charger stops the low alarm | **Decided by you:** alarm again as soon as you unplug at <= 30%. The 32% buffer applies only when the battery rose above 30% on its own while unplugged |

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
| You only see `[BATTERY ALARM]` text and hear a beep | The OS tools were not found or failed; see the two rows above. |

## Known limitations per OS

Provisional list, completed in Phase 6 after real-device testing.

- **All OSes (Phase 3):** the volume cannot be set yet (it follows the system
  volume) until Phase 5. Do Not Disturb / Focus modes may hide the
  notification; the sound still plays.
- **Linux:** needs `notify-send` and `paplay` (or `canberra-gtk-play`), which
  Ubuntu Desktop normally has. Minimal or headless installs fall back to the
  console message and terminal bell.
- **macOS:** the Phase 3 code is untested on a real Mac. Notifications sent via
  `osascript` may need permission in System Settings > Notifications.
- **Windows:** the Phase 3 code is untested on a real Windows machine. Balloon
  notifications can be suppressed by Focus Assist, and the beep needs working
  sound hardware.
