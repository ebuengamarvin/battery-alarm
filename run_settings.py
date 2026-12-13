"""Entry script for the settings window (the `battery-alarm-settings` executable).

    python /path/to/run_settings.py [--config FILE]
"""
import sys

from battery_alarm.cli import main

if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["settings"]:          # tolerate `battery-alarm-settings settings`
        args = args[1:]
    sys.exit(main(["settings", *args]))
