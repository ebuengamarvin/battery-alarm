"""The logic behind the settings window, with no GUI code (so it is testable).

The window shows friendlier numbers than the config file: the low alarm level
and a *buffer* (how far the battery must move before the alarm re-arms)
instead of two separate levels. These functions convert between the two and
validate with plain-language messages.
"""
from __future__ import annotations

import math
from typing import Mapping

from . import config
from .settings import ConfigError, Settings, settings_from_values

FIELDS = ("low", "low_buffer", "high", "high_buffer",
          "volume", "repeat", "interval", "snooze")

LABELS = {
    "low": "Low alarm level",
    "low_buffer": "Low alarm buffer",
    "high": "Full alarm level",
    "high_buffer": "Full alarm buffer",
    "volume": "Volume",
    "repeat": "Repeat sound every",
    "interval": "Check battery every",
    "snooze": "Snooze length",
}

# field -> (minimum, maximum or None, minimum_is_exclusive, unit)
_RANGES: dict[str, tuple[float, float | None, bool, str]] = {
    "low": (0, 100, False, "%"),
    "low_buffer": (0, 50, True, "%"),
    "high": (0, 100, False, "%"),
    "high_buffer": (0, 50, True, "%"),
    "volume": (0, 100, False, "%"),
    "repeat": (0, None, True, " seconds"),
    "interval": (0, None, True, " seconds"),
    "snooze": (0, config.MAX_SNOOZE_SECONDS / 60, True, " minutes"),
}


def _text(value: float) -> str:
    value = round(float(value), 6)
    return str(int(value)) if value.is_integer() else f"{value:g}"


def form_from_settings(settings: Settings) -> dict[str, str]:
    """Settings -> the text shown in the window's fields."""
    return {
        "low": _text(settings.low_threshold),
        "low_buffer": _text(settings.rearm_above - settings.low_threshold),
        "high": _text(settings.high_threshold),
        "high_buffer": _text(settings.high_threshold - settings.rearm_below),
        "volume": _text(settings.volume),
        "repeat": _text(settings.repeat_seconds),
        "interval": _text(settings.check_interval),
        "snooze": _text(settings.snooze_minutes),
    }


def _number(field: str, raw: object) -> float:
    label = LABELS[field]
    text = str(raw).strip()
    if not text:
        raise ConfigError(f"{label} is empty")
    try:
        number = float(text)
    except ValueError:
        raise ConfigError(f"{label} must be a number, not '{text}'") from None
    if not math.isfinite(number):
        raise ConfigError(f"{label} must be a finite number")
    low, high, exclusive, unit = _RANGES[field]
    too_low = number <= low if exclusive else number < low
    if too_low or (high is not None and number > high):
        if high is None:
            rule = f"more than {low:g}{unit}"
        elif exclusive:
            rule = f"more than {low:g} and at most {high:g}{unit}"
        else:
            rule = f"between {low:g} and {high:g}{unit}"
        raise ConfigError(f"{label} must be {rule}")
    return number


def settings_from_form(values: Mapping[str, object],
                       base: Settings | None = None) -> Settings:
    """The window's field text -> validated Settings.

    `base` supplies settings the window does not edit (such as log_file).
    Raises ConfigError with a message fit to show the user.
    """
    n = {field: _number(field, values.get(field, "")) for field in FIELDS}
    rearm_above = round(n["low"] + n["low_buffer"], 6)
    rearm_below = round(n["high"] - n["high_buffer"], 6)
    if rearm_above >= rearm_below:
        raise ConfigError(
            f"The low alarm (up to {rearm_above:g}% with its buffer) overlaps "
            f"the full alarm (from {rearm_below:g}% with its buffer). "
            f"Lower the low level or raise the full level.")
    checked = {
        "low_threshold": n["low"], "rearm_above": rearm_above,
        "high_threshold": n["high"], "rearm_below": rearm_below,
        "check_interval": n["interval"], "repeat_seconds": n["repeat"],
        "snooze_minutes": n["snooze"], "volume": n["volume"],
    }
    if base is not None and base.log_file:
        checked["log_file"] = base.log_file
    return settings_from_values(checked, "form")


def zones(settings: Settings) -> list[tuple[float, float, str]]:
    """The 0-100% scale split into coloured zones: (start, end, kind)."""
    s = settings
    return [(0.0, s.low_threshold, "low"),
            (s.low_threshold, s.rearm_above, "low_buffer"),
            (s.rearm_above, s.rearm_below, "normal"),
            (s.rearm_below, s.high_threshold, "high_buffer"),
            (s.high_threshold, 100.0, "high")]


def summary_lines(settings: Settings) -> list[str]:
    """Plain-language description of what the current values mean."""
    s = settings
    return [
        f"Low alarm: rings at or below {s.low_threshold:g}% when not charging; "
        f"plugging in stops it.",
        f"Full alarm: rings at {s.high_threshold:g}% while charging; unplugging "
        f"stops it; re-arms below {s.rearm_below:g}%.",
        f"Volume {s.volume:g}%, sound every {s.repeat_seconds:g} s, battery "
        f"checked every {s.check_interval:g} s, snooze {s.snooze_minutes:g} min.",
    ]
