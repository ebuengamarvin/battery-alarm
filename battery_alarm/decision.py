"""Phase 2: pure decision logic.

No I/O, no sound, no UI, no clock. Given the latest reading and the previous
state, `decide` returns the next state. Same inputs always give the same
output, so every edge case can be tested with a plain table.

State machine
-------------
    IDLE          armed, nothing ringing
    LOW_ALARM     ringing: battery <= low threshold and not charging
    HIGH_ALARM    ringing: charging and battery >= high threshold
    LOW_LOCKOUT   low alarm stopped because the battery rose above the low
                  threshold while still unplugged; silent until
                  percent > REARM_ABOVE (or the charger is plugged in)
    HIGH_LOCKOUT  high alarm stopped; silent until percent < REARM_BELOW

The LOCKOUT states are the "buffer" that prevents flapping around a threshold
(e.g. 30% <-> 31%, or 79% <-> 80%).

Charger rule for the low alarm (decided in Phase 2 review): plugging the
charger in is a deliberate action, so it takes LOW_ALARM straight back to
IDLE with no buffer. Unplugging again at <= 30% therefore alarms immediately.
The 32% buffer applies only when the battery rises above 30% on its own while
unplugged. Plugging the charger in also clears LOW_LOCKOUT.
"""
from __future__ import annotations

import math
from enum import Enum

from . import config


class AlarmState(Enum):
    IDLE = "idle"
    LOW_ALARM = "low_alarm"
    HIGH_ALARM = "high_alarm"
    LOW_LOCKOUT = "low_lockout"
    HIGH_LOCKOUT = "high_lockout"

    @property
    def is_ringing(self) -> bool:
        """True when the alarm layer should be sounding."""
        return self in (AlarmState.LOW_ALARM, AlarmState.HIGH_ALARM)


def validate_thresholds(low: float, rearm_above: float,
                        high: float, rearm_below: float) -> None:
    """Raise ValueError if the thresholds make no sense together.

    Required ordering:  0 <= low < rearm_above < rearm_below < high <= 100
    (the low alarm's whole buffer zone must sit below the high alarm's).
    """
    if not (0 <= low < rearm_above):
        raise ValueError(
            f"low threshold ({low}) must be >= 0 and below the low re-arm "
            f"level ({rearm_above})")
    if not (rearm_above < rearm_below):
        raise ValueError(
            f"low re-arm level ({rearm_above}) must be below the high "
            f"re-arm level ({rearm_below})")
    if not (rearm_below < high <= 100):
        raise ValueError(
            f"high re-arm level ({rearm_below}) must be below the high "
            f"threshold ({high}), which must be <= 100")


def decide(
    percent: float,
    is_charging: bool,
    current_state: AlarmState,
    *,
    low_threshold: float | None = None,
    rearm_above: float | None = None,
    high_threshold: float | None = None,
    rearm_below: float | None = None,
) -> AlarmState:
    """Return the next AlarmState.

    Threshold arguments default to the constants in config.py.

    Raises:
        ValueError: percent is NaN or outside 0-100, or thresholds are invalid.
    """
    low = config.LOW_THRESHOLD_PERCENT if low_threshold is None else low_threshold
    rearm_hi = config.REARM_ABOVE_PERCENT if rearm_above is None else rearm_above
    high = config.HIGH_THRESHOLD_PERCENT if high_threshold is None else high_threshold
    rearm_lo = config.HIGH_REARM_BELOW_PERCENT if rearm_below is None else rearm_below

    validate_thresholds(low, rearm_hi, high, rearm_lo)
    if math.isnan(percent) or not (0 <= percent <= 100):
        raise ValueError(f"percent must be between 0 and 100, got {percent}")

    state = current_state

    # 1. Buffers: a lockout ends only when the battery has moved far enough
    #    away from the threshold that was crossed. For the low alarm, plugging
    #    in the charger also ends the lockout.
    if state is AlarmState.LOW_LOCKOUT and (percent > rearm_hi or is_charging):
        state = AlarmState.IDLE
    elif state is AlarmState.HIGH_LOCKOUT and percent < rearm_lo:
        state = AlarmState.IDLE

    # 2. The two alarm conditions (mutually exclusive by construction).
    low_condition = (not is_charging) and percent <= low
    high_condition = is_charging and percent >= high

    # 3. A ringing alarm either continues or stops.
    if state is AlarmState.LOW_ALARM:
        if low_condition:
            return AlarmState.LOW_ALARM
        # Stopped. Charger plugged in -> re-arm at once (no buffer).
        # Otherwise the battery rose above the threshold by itself -> buffer.
        state = AlarmState.IDLE if is_charging else AlarmState.LOW_LOCKOUT
    elif state is AlarmState.HIGH_ALARM:
        if high_condition:
            return AlarmState.HIGH_ALARM
        state = AlarmState.HIGH_LOCKOUT

    # 4. Armed: check for a new alarm. Locked-out states fall through unchanged.
    if state is AlarmState.IDLE:
        if low_condition:
            return AlarmState.LOW_ALARM
        if high_condition:
            return AlarmState.HIGH_ALARM
    return state
