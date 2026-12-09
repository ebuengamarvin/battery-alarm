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
| 1 | Battery reading (psutil), console output, unit tests | Built (manual unplug test on your laptop pending) |
| 2 | Pure decision function, low **and** high alarm, table-driven tests | **Built, awaiting your approval** |
| 3 | Desktop notification + repeating sound, non-blocking | Not started |
| 4 | Main monitoring loop, Ctrl+C shutdown, file logging | Not started |
| 5 | Snooze, configurable thresholds/volume, config validation | Not started |
| 6 | Background running, startup setup per OS, packaging | Not started |

## Project structure

Current (Phases 1-2):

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
    │   └── simulate.py     # Phase 2: feed fake readings through decide()
    └── tests/
        ├── __init__.py
        ├── test_battery.py     # Phase 1
        ├── test_decision.py    # Phase 2
        └── test_simulate.py    # Phase 2

Planned additions: `alarm.py` (Phase 3), `monitor.py` + logging (Phase 4),
snooze/config loading (Phase 5).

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

## Phase 2: Decision logic (built, awaiting approval)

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
| `LOW_LOCKOUT` | Low alarm stopped; silent until percent > 32 |
| `HIGH_LOCKOUT` | High alarm stopped; silent until percent < 78 |

`state.is_ringing` is true only for `LOW_ALARM` and `HIGH_ALARM`; Phase 4 will
use it to start/stop the sound.

### Rules as implemented

- `IDLE` -> `LOW_ALARM` when unplugged and percent <= 30.
- `IDLE` -> `HIGH_ALARM` when charging and percent >= 80.
- `LOW_ALARM` keeps ringing while still unplugged and <= 30. It goes to
  `LOW_LOCKOUT` when the charger is plugged in **or** percent rises above 30.
- `HIGH_ALARM` keeps ringing while still charging and >= 80. It goes to
  `HIGH_LOCKOUT` when the charger is unplugged **or** percent drops below 80.
- `LOW_LOCKOUT` returns to `IDLE` only when percent is **above** 32
  (exactly 32 stays locked). `HIGH_LOCKOUT` returns to `IDLE` only when percent
  is **below** 78 (exactly 78 stays locked).
- A lockout is cleared first, then the new reading is evaluated in the same
  call, so a lockout can clear and an alarm start in a single reading.
- Percent outside 0-100 or NaN raises `ValueError`. Invalid thresholds (they
  must satisfy `0 <= low < low re-arm < high re-arm < high <= 100`) raise
  `ValueError` with a clear message.

### Run the tests

    pytest -v                          # everything
    pytest tests/test_decision.py -v   # Phase 2 logic only

Expected: `86 passed` in total (Phase 1: 10, Phase 2: 76). The decision tests
are table-driven: 37 single-step edge cases (exactly 30, 29, 31, 32, 33,
charging at 10%, unplugged at 100%, 79/80/81% while charging, lockout
boundaries, ...) and 9 multi-step sequences (30<->31 flapping, 79<->80
flapping, the spec sequence, a full drain/charge cycle).

### Manual test (no battery needed)

`simulate` feeds fake readings through `decide`. Each argument is a percent;
add a trailing `c` when the charger is plugged in.

1. Spec sequence (35 -> 30 -> 28 -> plugged in -> 31 -> 33):

       python -m battery_alarm.simulate 35 30 28 28c 31c 33c

   Expected states: `idle, low_alarm, low_alarm, low_lockout, low_lockout, idle`.
   Ringing is `YES` only on steps 2 and 3.

2. Low-alarm flapping (must NOT re-trigger at 30 after dropping to 31):

       python -m battery_alarm.simulate 30 31 30 31 30

   Expected: `low_alarm`, then `low_lockout` for the rest.

3. High alarm (charge to 80, unplug, drain below 78):

       python -m battery_alarm.simulate 75c 79c 80c 81c 81 77

   Expected: `idle, idle, high_alarm, high_alarm, high_lockout, idle`.

4. High-alarm flapping:

       python -m battery_alarm.simulate 79c 80c 79c 80c

   Expected: `idle, high_alarm, high_lockout, high_lockout`.

5. Bad input is rejected: `python -m battery_alarm.simulate abc` prints
   an error and exits with code 2.

### Behaviour to be aware of

Taken literally, rule 4 ("after the alarm stops, re-arm only above 32%")
means: if the charger stops the low alarm at 20% and you unplug again at 21%,
the alarm stays silent until the battery has been above 32% at some point.
This is pinned by a test
(`test_documented_behaviour_replug_at_low_percent_stays_silent`). See open
question 5.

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

## Decisions and open questions

Phase 2 was built using the defaults below (you asked me to proceed without
answering). Tell me if any should change.

| # | Question | Assumed in Phase 2 |
|---|---|---|
| 1 | Is "plugged in" the right meaning of "charging"? | Yes |
| 2 | Is an unknown plug state treated as "not charging"? | Yes (never triggers the high alarm) |
| 3 | High alarm re-arm rule | Option A: re-arm only below 78%. Replugging at 85% stays silent |
| 4 | Does the 80% alarm stop if the battery drops below 80% while plugged in? | Yes |

**Open question 5 (new): re-arm after the charger stops the low alarm.**
As implemented (literal spec): stopping the low alarm, for any reason, locks it
out until the battery is above 32%. Example: alarm at 20%, plug in for a
minute (22%), unplug: no alarm at 22%. Alternative: when the charger is
unplugged and the battery is still <= 30%, alarm again immediately (the
32% buffer would then apply only when the alarm stopped because the battery
rose above 30%). Which do you want? Changing it is a small edit plus tests.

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
