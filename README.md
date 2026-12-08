# Battery Alarm

## Phase 1: Battery reading

Reads battery percentage and plugged-in state with psutil and prints them.

### Setup
    python -m venv .venv
    # Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
    pip install -r requirements.txt

### Usage
    python -m battery_alarm                 # print every 3 s, Ctrl+C to stop
    python -m battery_alarm --interval 1    # custom interval
    python -m battery_alarm --once          # single reading

### Tests
    pytest -v

### Design decisions
- `is_charging` means "external power connected" (psutil `power_plugged`).
- If the OS reports the plugged state as unknown (None), it is treated as
  "not charging", so a false alarm is preferred over a missed one.
- On machines with no battery, a clear message is printed and the exit code is 1.
