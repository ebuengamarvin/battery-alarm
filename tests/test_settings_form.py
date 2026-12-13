import math

import pytest

from battery_alarm.settings import ConfigError, Settings
from battery_alarm.settings_form import (
    FIELDS, LABELS, form_from_settings, settings_from_form, summary_lines, zones,
)

DEFAULT_FORM = {"low": "30", "low_buffer": "2", "high": "80", "high_buffer": "2",
                "volume": "100", "repeat": "5", "interval": "30", "snooze": "5"}


def form(**changes):
    return {**DEFAULT_FORM, **changes}


# ------------------------------------------------------------ conversion
def test_defaults_to_form_text():
    assert form_from_settings(Settings()) == DEFAULT_FORM


def test_form_back_to_defaults():
    assert settings_from_form(DEFAULT_FORM) == Settings()


@pytest.mark.parametrize("settings", [
    Settings(),
    Settings(low_threshold=20, rearm_above=25, high_threshold=90, rearm_below=85),
    Settings(low_threshold=12.5, rearm_above=13, high_threshold=99.5, rearm_below=98),
    Settings(volume=0, repeat_seconds=0.5, check_interval=7, snooze_seconds=90),
    Settings(low_threshold=0, rearm_above=1, high_threshold=100, rearm_below=99),
])
def test_roundtrip_settings_form_settings(settings):
    assert settings_from_form(form_from_settings(settings)) == settings


def test_buffers_become_rearm_levels():
    s = settings_from_form(form(low="20", low_buffer="5", high="90", high_buffer="3"))
    assert (s.low_threshold, s.rearm_above) == (20, 25)
    assert (s.high_threshold, s.rearm_below) == (90, 87)


def test_other_fields_are_converted():
    s = settings_from_form(form(volume="40", repeat="2.5", interval="10", snooze="15"))
    assert (s.volume, s.repeat_seconds, s.check_interval) == (40, 2.5, 10)
    assert s.snooze_seconds == 900


def test_surrounding_spaces_and_numbers_are_accepted():
    s = settings_from_form({**DEFAULT_FORM, "low": "  25 ", "volume": 70})
    assert s.low_threshold == 25 and s.volume == 70


def test_settings_the_window_does_not_edit_are_kept():
    base = Settings(log_file="/tmp/my.log")
    assert settings_from_form(DEFAULT_FORM, base).log_file == "/tmp/my.log"
    assert settings_from_form(DEFAULT_FORM).log_file is None


# ------------------------------------------------------- invalid fields
BAD_VALUES = [
    ("low", "", "Low alarm level is empty"),
    ("low", "   ", "Low alarm level is empty"),
    ("low", "abc", "Low alarm level must be a number, not 'abc'"),
    ("low", "30%", "must be a number"),
    ("low", "nan", "finite"),
    ("low", "inf", "finite"),
    ("low", "-1", "Low alarm level must be between 0 and 100%"),
    ("low", "101", "Low alarm level must be between 0 and 100%"),
    ("high", "100.5", "Full alarm level must be between 0 and 100%"),
    ("low_buffer", "0", "Low alarm buffer must be more than 0 and at most 50%"),
    ("low_buffer", "-2", "Low alarm buffer must be more than 0"),
    ("low_buffer", "51", "at most 50%"),
    ("high_buffer", "0", "Full alarm buffer must be more than 0"),
    ("volume", "-1", "Volume must be between 0 and 100%"),
    ("volume", "150", "Volume must be between 0 and 100%"),
    ("repeat", "0", "Repeat sound every must be more than 0 seconds"),
    ("interval", "-5", "Check battery every must be more than 0 seconds"),
    ("snooze", "0", "Snooze length must be more than 0 and at most 1440 minutes"),
    ("snooze", "1441", "at most 1440 minutes"),
]


@pytest.mark.parametrize("field,value,message", BAD_VALUES,
                         ids=[f"{f}={v!r}" for f, v, _ in BAD_VALUES])
def test_invalid_field_gives_a_friendly_message(field, value, message):
    with pytest.raises(ConfigError) as exc:
        settings_from_form(form(**{field: value}))
    assert message in str(exc.value)


def test_missing_field_counts_as_empty():
    values = dict(DEFAULT_FORM)
    del values["volume"]
    with pytest.raises(ConfigError, match="Volume is empty"):
        settings_from_form(values)


def test_every_field_has_a_label():
    assert set(FIELDS) == set(LABELS) == set(DEFAULT_FORM)


# ------------------------------------------------------- overlap rule
@pytest.mark.parametrize("values", [
    dict(low="50", high="52"),                          # 52 >= 50
    dict(low="40", high="44"),                          # 42 >= 42
    dict(low="90", high="85"),                          # low above full
    dict(low="30", high="31", low_buffer="2", high_buffer="2"),
    dict(low="100", high="100"),
])
def test_overlapping_zones_are_rejected_in_plain_language(values):
    with pytest.raises(ConfigError, match="overlaps the full alarm"):
        settings_from_form(form(**values))


@pytest.mark.parametrize("values", [
    dict(low="40", high="45"),                          # 42 < 43: just fits
    dict(low="0", low_buffer="1", high="100", high_buffer="1"),
    dict(low="10", low_buffer="0.5", high="90", high_buffer="0.5"),
    dict(low="49", low_buffer="1", high="52", high_buffer="1"),
])
def test_tight_but_valid_combinations_are_accepted(values):
    settings_from_form(form(**values))


# ----------------------------------------------------------- zones, text
def test_zones_cover_0_to_100_in_order_and_without_gaps():
    for settings in (Settings(), Settings(low_threshold=20, rearm_above=25,
                                          high_threshold=95, rearm_below=90)):
        parts = zones(settings)
        assert parts[0][0] == 0 and parts[-1][1] == 100
        assert [kind for _, _, kind in parts] == [
            "low", "low_buffer", "normal", "high_buffer", "high"]
        for (_, end, _), (start, _, _) in zip(parts, parts[1:]):
            assert end == start
        assert all(start <= end for start, end, _ in parts)


def test_default_zones():
    assert zones(Settings()) == [(0.0, 30, "low"), (30, 32, "low_buffer"),
                                 (32, 78, "normal"), (78, 80, "high_buffer"),
                                 (80, 100.0, "high")]


def test_summary_mentions_the_actual_numbers():
    text = " ".join(summary_lines(Settings(
        low_threshold=20, rearm_above=25, high_threshold=90, rearm_below=85,
        volume=60, snooze_seconds=600)))
    for needle in ("20%", "90%", "85%", "60%", "10 min"):
        assert needle in text
    assert len(summary_lines(Settings())) == 3
