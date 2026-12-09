"""Glue between the decision logic and the alarm output.

Kept separate so neither side needs to know about the other: decision.py
returns states, alarm.py makes noise, and this turns state changes into
start/stop calls.
"""
from __future__ import annotations

from .alarm import Alarm, AlarmKind
from .decision import AlarmState

_KIND_FOR_STATE = {
    AlarmState.LOW_ALARM: AlarmKind.LOW,
    AlarmState.HIGH_ALARM: AlarmKind.HIGH,
}


def sync_alarm(alarm: Alarm, previous: AlarmState, current: AlarmState) -> None:
    """Start or stop the alarm based on a state transition.

    - entering (or switching between) a ringing state -> alarm.start(kind)
    - leaving a ringing state                          -> alarm.stop()
    - no change                                        -> nothing
    """
    if current.is_ringing:
        if current is not previous:
            alarm.start(_KIND_FOR_STATE[current])
    elif previous.is_ringing:
        alarm.stop()
