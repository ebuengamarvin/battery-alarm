# Battery Alarm

A cross-platform (Windows, macOS, Linux) laptop battery alarm tool built with
Python 3.10+ and `psutil`. It is built in phases; each phase is tested and
approved before the next one starts.

## What it does

| Alarm | Triggers when | Keeps repeating while | Stops when | Re-arms when |
|---|---|---|---|---|
| **Low battery** | battery <= 30% **and** not charging | still <= 30% and not charging | charger plugged in **or** battery > 30% | battery > 32% |
| **High battery** (new) | charging **and** battery >= 80% | still charging | charger unplugged (or battery drops below 80%) | battery < 78% (proposed, see open questions) |

The two alarms use different messages and sounds so you can tell them apart.
Only one alarm can be active at a time (they are mutually exclusive: one needs
the charger unplugged, the other plugged in).

All thresholds, the buffers, the check interval, the repeat interval and the
snooze length are constants in `battery_alarm/config.py` (and become
configurable from a config file / CLI in Phase 5). None are hardcoded in logic.

## Phase status

| Phase | Scope | Status |
|---|---|---|
| 1 | Battery reading (psutil), console output, unit tests | Built, awaiting your approval |
| 2 | Pure decision function, low **and** high alarm, table-driven tests | Not started |
| 3 | Desktop notification + repeating sound, non-blocking | Not started |
| 4 | Main monitoring loop, Ctrl+C shutdown, file logging | Not started |
| 5 | Snooze, configurable thresholds/volume, config validation | Not started |
| 6 | Background running, startup setup per OS, packaging | Not started |

## Project structure

Current (Phase 1):

    battery-alarm/
    ├── .gitignore
    ├── requirements.txt
    ├── README.md
    ├── battery_alarm/
    │   ├── __init__.py
    │   ├── config.py       # all tunable constants
    │   ├── battery.py      # battery reading layer (psutil)
    │   └── __main__.py     # Phase 1 CLI
    └── tests/
        ├── __init__.py
        └── test_battery.py

Planned additions: `decision.py` (Phase 2), `alarm.py` (Phase 3),
`monitor.py` + logging (Phase 4), snooze/config loading (Phase 5).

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

## Phase 2: Decision logic (planned)

A pure function, no sound or UI:

    decide(percent, is_charging, current_state) -> new_state

States: `OFF`, `LOW_ALARM`, `HIGH_ALARM`, plus whatever internal "armed"
information is needed for the re-arm buffers.

Rules:

- Low alarm ON when percent <= 30 and not charging.
- Low alarm OFF when charging or percent > 30; it then re-arms only once
  percent > 32.
- High alarm ON when charging and percent >= 80.
- High alarm OFF when unplugged (or percent < 80); it then re-arms only once
  percent < 78.

Planned table-driven tests: exactly 30%, 29%, 31%, 32%, 33%; charging at 10%;
unplugged at 100%; flapping between 30% and 31%; charging at 79/80/81%;
unplugging during the high alarm; flapping between 79% and 80% while
charging; plugging in during the low alarm.

## Phase 3: Alarm output (planned)

- Desktop notification plus a repeating sound using built-in OS options where
  possible, on Windows, macOS and Linux.
- Repeats every `ALARM_REPEAT_SECONDS` until stopped, in a background thread
  so the main loop never freezes.
- Separate message and sound for the low and high alarm.
- Tests mock the alarm layer and verify start/stop calls. Manual test: trigger
  with a fake battery value.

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
| `ALARM_REPEAT_SECONDS` | 5.0 | Gap between repeated alerts | Phase 3 |
| `SNOOZE_SECONDS` | 300.0 | Snooze length | Phase 5 |

## Open questions (need your decision before Phase 2)

1. Is "plugged in" the right meaning of "charging"?
2. Is treating an unknown plug state as "not charging" acceptable?
3. **High alarm re-arm rule.** I proposed re-arming below 78% (a 2% buffer,
   mirroring the low alarm). Catch: if you unplug at 85% and plug back in at
   85%, it will not alarm again until the battery has dropped below 78%. The
   alternative is to re-arm as soon as the charger is unplugged, so replugging
   at 85% alarms again immediately. Which do you prefer?
4. Should the 80% alarm also stop on its own if the battery drops below 80%
   while still plugged in (heavy load), or only when unplugged? I assumed it
   stops in both cases.

## Troubleshooting

| Problem | Fix |
|---|---|
| `ensurepip is not available` or venv creation fails | `sudo apt install python3-venv`, then repeat step 5. |
| `No battery detected on this machine` | Desktop, VM or WSL has no battery. Use a physical laptop. |
| Percentage looks wrong or never changes | `upower -i $(upower -e \| grep BAT)` shows what Ubuntu reports. If that is wrong too, it is a driver/hardware issue. |
| `command not found: python` | Use `python3` outside the venv; `python` works inside it. |
| `externally-managed-environment` error from pip | Activate the venv first, then `pip install`. |

## Known limitations per OS

To be completed in Phase 6, after real-device testing on each OS.
