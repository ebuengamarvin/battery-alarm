"""Phase 5: user settings.

Precedence (highest first):  command line  >  config file  >  config.py defaults

Config file: INI format, section [battery_alarm]. See config.example.ini.
Every value is validated; a bad value raises ConfigError with a message that
names the setting, so the user can fix it.
"""
from __future__ import annotations

import configparser
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from . import config
from .decision import validate_thresholds

SECTION = "battery_alarm"


class ConfigError(ValueError):
    """Invalid configuration (config file or command line)."""


@dataclass(frozen=True)
class Settings:
    low_threshold: float = config.LOW_THRESHOLD_PERCENT
    rearm_above: float = config.REARM_ABOVE_PERCENT
    high_threshold: float = config.HIGH_THRESHOLD_PERCENT
    rearm_below: float = config.HIGH_REARM_BELOW_PERCENT
    check_interval: float = config.CHECK_INTERVAL_SECONDS
    repeat_seconds: float = config.ALARM_REPEAT_SECONDS
    snooze_seconds: float = config.SNOOZE_SECONDS
    volume: float = config.VOLUME_PERCENT
    log_file: str | None = None      # None -> config.LOG_FILE, looked up at use

    @property
    def snooze_minutes(self) -> float:
        return self.snooze_seconds / 60.0


# name -> (minimum, maximum or None, minimum_is_exclusive)
_NUMBERS: dict[str, tuple[float, float | None, bool]] = {
    "low_threshold": (0.0, 100.0, False),
    "rearm_above": (0.0, 100.0, False),
    "high_threshold": (0.0, 100.0, False),
    "rearm_below": (0.0, 100.0, False),
    "check_interval": (0.0, None, True),
    "repeat_seconds": (0.0, None, True),
    "snooze_minutes": (0.0, config.MAX_SNOOZE_SECONDS / 60.0, True),
    "volume": (0.0, 100.0, False),
}
_TEXT = ("log_file",)
ALLOWED_KEYS = tuple(_NUMBERS) + _TEXT


def _check_number(name: str, value: Any, source: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{source}: '{name}' must be a number, got {value!r}")
    if not math.isfinite(value):
        raise ConfigError(f"{source}: '{name}' must be a finite number, got {value!r}")
    low, high, exclusive = _NUMBERS[name]
    if (value <= low) if exclusive else (value < low):
        word = "greater than" if exclusive else "at least"
        raise ConfigError(f"{source}: '{name}' must be {word} {low:g}, got {value:g}")
    if high is not None and value > high:
        raise ConfigError(f"{source}: '{name}' must be at most {high:g}, got {value:g}")
    return float(value)


def _check_value(name: str, value: Any, source: str) -> Any:
    if name in _NUMBERS:
        return _check_number(name, value, source)
    if name in _TEXT:
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{source}: '{name}' must be a non-empty text value")
        return value.strip()
    raise ConfigError(f"{source}: unknown setting '{name}'")


def _read_file(path: Path) -> dict[str, Any]:
    parser = configparser.ConfigParser(inline_comment_prefixes=("#", ";"),
                                       interpolation=None)
    source = str(path)
    try:
        with open(path, encoding="utf-8") as handle:
            parser.read_file(handle)
    except OSError as exc:
        raise ConfigError(f"cannot read config file {source}: {exc}") from exc
    except (configparser.Error, UnicodeDecodeError) as exc:
        raise ConfigError(f"{source}: {' '.join(str(exc).split())}") from exc

    others = [name for name in parser.sections() if name != SECTION]
    if others:
        raise ConfigError(f"{source}: unknown section [{others[0]}] "
                          f"(only [{SECTION}] is allowed)")
    if not parser.has_section(SECTION):
        raise ConfigError(f"{source}: missing the [{SECTION}] section")

    values: dict[str, Any] = {}
    for key, raw in parser[SECTION].items():
        if key not in ALLOWED_KEYS:
            raise ConfigError(f"{source}: unknown setting '{key}' "
                              f"(allowed: {', '.join(ALLOWED_KEYS)})")
        if key in _NUMBERS:
            try:
                number: Any = float(raw)
            except ValueError:
                raise ConfigError(f"{source}: '{key}' must be a number, "
                                  f"got '{raw}'") from None
            values[key] = _check_number(key, number, source)
        else:
            values[key] = _check_value(key, raw, source)
    return values


def _build(values: Mapping[str, Any]) -> Settings:
    fields = {name: value for name, value in values.items()
              if name != "snooze_minutes"}
    if "snooze_minutes" in values:
        fields["snooze_seconds"] = values["snooze_minutes"] * 60.0
    settings = Settings(**fields)
    try:
        validate_thresholds(settings.low_threshold, settings.rearm_above,
                            settings.high_threshold, settings.rearm_below)
    except ValueError as exc:
        raise ConfigError(
            f"invalid thresholds: {exc}. The four values must satisfy "
            f"0 <= low_threshold < rearm_above < rearm_below < "
            f"high_threshold <= 100") from exc
    return settings


def load_settings(config_path: str | Path | None = None,
                  overrides: Mapping[str, Any] | None = None) -> Settings:
    """Build validated Settings: defaults < config file < overrides.

    config_path: explicit file (must exist). None -> config.CONFIG_FILE, which
        is simply skipped if it does not exist.
    overrides: command-line values keyed by setting name; None means "not given".

    Raises:
        ConfigError: on any invalid value, with a message naming the setting.
    """
    values: dict[str, Any] = {}
    if config_path is not None:
        path = Path(config_path).expanduser()
        if not path.is_file():
            raise ConfigError(f"config file not found: {path}")
        values.update(_read_file(path))
    else:
        default = Path(config.CONFIG_FILE).expanduser()
        if default.is_file():
            values.update(_read_file(default))
    for name, value in (overrides or {}).items():
        if value is not None:
            values[name] = _check_value(name, value, "command line")
    return _build(values)


def settings_from_values(values: Mapping[str, Any],
                         source: str = "settings") -> Settings:
    """Validate a dict of setting names -> values and build Settings.

    Same rules as the config file and command line. Names are the config-file
    names (low_threshold, ..., snooze_minutes). Raises ConfigError.
    """
    return _build({name: _check_value(name, value, source)
                   for name, value in values.items()})


_FILE_ORDER = ("low_threshold", "rearm_above", "high_threshold", "rearm_below",
               "check_interval", "repeat_seconds", "snooze_minutes", "volume")


def _number_text(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def dump_settings(settings: Settings) -> str:
    """The text of a config file holding exactly these settings."""
    values = {
        "low_threshold": settings.low_threshold,
        "rearm_above": settings.rearm_above,
        "high_threshold": settings.high_threshold,
        "rearm_below": settings.rearm_below,
        "check_interval": settings.check_interval,
        "repeat_seconds": settings.repeat_seconds,
        "snooze_minutes": settings.snooze_minutes,
        "volume": settings.volume,
    }
    lines = [
        "# Battery Alarm settings.",
        "# Written by the Battery Alarm settings window. You can also edit this",
        "# file by hand: a running monitor picks up changes within a second.",
        "# (Comments are not kept when the settings window saves.)",
        "",
        f"[{SECTION}]",
    ]
    lines += [f"{key} = {_number_text(values[key])}" for key in _FILE_ORDER]
    if settings.log_file:
        lines.append(f"log_file = {settings.log_file}")
    return "\n".join(lines) + "\n"


def save_settings(path: str | Path, settings: Settings) -> Path:
    """Write the settings file atomically (a running monitor never sees a
    half-written file). Raises OSError if the file cannot be written."""
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(dump_settings(settings), encoding="utf-8")
    os.replace(temp, path)
    return path
