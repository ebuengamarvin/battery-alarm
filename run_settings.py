"""Entry script for the settings window (the `battery-alarm-settings` executable).

    python /path/to/run_settings.py [--config FILE]

On Windows this program has no console window, which makes it the right one to
start the monitor at login without a black window:
    battery-alarm-settings.exe monitor
Any other command name works the same way.
"""
import sys

from battery_alarm.cli import COMMANDS, main

if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] and args[0] in COMMANDS:      # `monitor`, `settings`, `simulate`, ...
        sys.exit(main(args))
    sys.exit(main(["settings", *args]))
