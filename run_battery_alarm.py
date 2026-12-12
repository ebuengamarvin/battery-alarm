"""Entry script for background services and the packaged executable.

Run it by its full path from anywhere; the folder it lives in is put on the
import path automatically:

    python /path/to/run_battery_alarm.py monitor
"""
import sys

from battery_alarm.cli import main

if __name__ == "__main__":
    sys.exit(main())
