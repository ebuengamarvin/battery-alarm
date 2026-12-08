"""Battery reading layer.

This module ONLY reads hardware state. It knows nothing about thresholds,
alarms, or UI, so it can be tested and replaced independently.
"""
from __future__ import annotations

from dataclasses import dataclass

import psutil


class NoBatteryError(RuntimeError):
    """Raised when this machine has no readable battery (e.g. a desktop)."""


@dataclass(frozen=True)
class BatteryStatus:
    """Snapshot of battery state.

    percent:     0.0 - 100.0
    is_charging: True when external power is connected (psutil's
                 `power_plugged`). Note: a full battery on the charger
                 reports True even though no current is flowing; for
                 alarm purposes "plugged in" is what matters.
    """
    percent: float
    is_charging: bool


def read_battery() -> BatteryStatus:
    """Read the current battery state via psutil.

    Raises:
        NoBatteryError: if psutil has no battery support on this platform,
            or `sensors_battery()` returns None (desktop / no battery).
    """
    # Some platforms/psutil builds don't expose sensors_battery at all.
    sensors_battery = getattr(psutil, "sensors_battery", None)
    if sensors_battery is None:
        raise NoBatteryError("psutil cannot read battery info on this platform.")

    raw = sensors_battery()
    if raw is None:
        raise NoBatteryError("No battery detected on this machine.")

    # power_plugged can be None when the OS can't tell. We treat unknown as
    # "not charging" (see README "Design decisions"): a false alarm is a
    # safer failure than a silently missed one.
    return BatteryStatus(
        percent=float(raw.percent),
        is_charging=bool(raw.power_plugged),
    )
