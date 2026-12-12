"""`python -m battery_alarm` runs the Phase 1 battery reader.

The code is in reader.py (a package's __main__ cannot be imported by the
packaged executable). The names below are re-exported so existing imports
keep working.
"""
import sys

from .reader import _positive_float, format_status, main  # noqa: F401

if __name__ == "__main__":
    sys.exit(main())
