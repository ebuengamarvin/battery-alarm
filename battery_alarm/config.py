"""All tunable values live here, never inside logic modules.

Only READ_INTERVAL_SECONDS is used in Phase 1. The rest are declared now
so later phases have one place to read from (and Phase 5 can override them
from a config file or CLI args).
"""

# --- Phase 1 ---
# How often the Phase 1 console reader prints (seconds).
READ_INTERVAL_SECONDS: float = 3.0

# --- Used in later phases ---
LOW_THRESHOLD_PERCENT: float = 30.0   # alarm triggers at or below this
REARM_ABOVE_PERCENT: float = 32.0     # after stopping, re-arm only above this
HIGH_THRESHOLD_PERCENT: float = 80.0  # while charging, high-battery alarm at/above this
HIGH_REARM_BELOW_PERCENT: float = 78.0  # after stopping, re-arm only below this
CHECK_INTERVAL_SECONDS: float = 30.0  # main loop poll interval (Phase 4)
ALARM_REPEAT_SECONDS: float = 5.0     # gap between repeated sounds (Phase 3)
NOTIFICATION_REPEAT_SECONDS: float = 60.0  # re-send the desktop notification (Phase 3)
COMMAND_TIMEOUT_SECONDS: float = 10.0  # max time for an OS sound/notify command (Phase 3)
SNOOZE_SECONDS: float = 300.0         # 5 minutes (Phase 5)
