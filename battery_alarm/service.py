"""Phase 6: generate the "start at login, run in the background" files.

(Most people want the one-click version instead: `python -m battery_alarm.startup
enable`, or the Startup tab of the settings window. This module is the advanced
route: systemd, Task Scheduler, and files you can read before installing them.)

    python -m battery_alarm.service show                 # print file + commands
    python -m battery_alarm.service install              # write the file
    python -m battery_alarm.service show --target autostart
    python -m battery_alarm.service install -- --interval 20 --low 25

`install` only writes the file; it prints the commands to run next but never
runs them, so you stay in control. Existing files are not overwritten without
--force. Everything after `--` is passed to the monitor.

Targets:
    systemd    Linux, user service (restarts on crash, logs to the journal)
    autostart  Linux, desktop autostart entry (simplest; runs inside your session)
    launchd    macOS, LaunchAgent
    windows    Windows, Task Scheduler task (XML, so battery power is allowed)
    launcher   Linux, an application-menu entry that opens the settings window
"""
from __future__ import annotations

import argparse
import os
import platform
import plistlib
import subprocess
import sys
from pathlib import Path, PureWindowsPath
from xml.sax.saxutils import escape

TARGETS = ("systemd", "autostart", "launchd", "windows", "launcher")
LABEL = "com.batteryalarm.monitor"
SERVICE_NAME = "battery-alarm"
TASK_NAME = "BatteryAlarm"


# ------------------------------------------------------------ helpers
def default_target(system: str | None = None) -> str:
    system = system or platform.system()
    targets = {"Linux": "systemd", "Darwin": "launchd", "Windows": "windows"}
    if system not in targets:
        raise ValueError(f"no startup support for '{system}'")
    return targets[system]


def windowless(executable: str) -> str:
    """python.exe -> pythonw.exe, so Windows opens no console window."""
    path = PureWindowsPath(executable)
    if path.name.lower() == "python.exe":
        return str(path.with_name("pythonw.exe"))
    return executable


def default_script() -> str:
    return str(Path(__file__).resolve().parent.parent / "run_battery_alarm.py")


def launch_command(target: str, executable: str | None = None,
                   script: str | None = None, frozen: bool | None = None,
                   extra_args: tuple[str, ...] | list[str] = ()) -> list[str]:
    """The command the background job runs."""
    executable = executable or sys.executable
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    if frozen:                       # packaged executable: it IS the program
        base = [executable]
    else:
        if target == "windows":
            executable = windowless(executable)
        base = [executable, script or default_script()]
    action = "settings" if target == "launcher" else "monitor"
    return [*base, action, *extra_args]


# ---------------------------------------------------------- quoting
def _systemd_quote(arg: str) -> str:
    escaped = (arg.replace("\\", "\\\\").replace('"', '\\"')
               .replace("%", "%%").replace("$", "$$"))
    if not arg or any(c.isspace() or c in "\"'" for c in arg):
        return f'"{escaped}"'
    return escaped


_DESKTOP_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`")


def _desktop_quote(arg: str) -> str:
    if arg and not any(c in _DESKTOP_RESERVED for c in arg):
        return arg.replace("%", "%%")
    inner = ""
    for char in arg:
        if char in '"`$\\':
            inner += "\\"
        inner += char
    quoted = '"' + inner.replace("%", "%%") + '"'
    return quoted.replace("\\", "\\\\")      # string-level escape of backslashes


# ----------------------------------------------------------- renderers
def render_systemd_unit(command: list[str]) -> str:
    exec_start = " ".join(_systemd_quote(part) for part in command)
    return f"""[Unit]
Description=Battery Alarm (low and high battery alerts)

[Service]
Type=simple
ExecStart={exec_start}
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=10
# Exit codes 1 (no battery), 2 (bad configuration) and 3 (already running)
# would only repeat, so do not restart on them.
RestartPreventExitStatus=1 2 3

[Install]
WantedBy=default.target
"""


def render_autostart_desktop(command: list[str]) -> str:
    exec_line = " ".join(_desktop_quote(part) for part in command)
    return f"""[Desktop Entry]
Type=Application
Name=Battery Alarm
Comment=Low and high battery alerts
Exec={exec_line}
Terminal=false
X-GNOME-Autostart-enabled=true
"""


def render_launcher_desktop(command: list[str]) -> str:
    """Application-menu entry that opens the settings window."""
    exec_line = " ".join(_desktop_quote(part) for part in command)
    return f"""[Desktop Entry]
Type=Application
Name=Battery Alarm Settings
Comment=Set when the low and full battery alarms ring
Exec={exec_line}
Terminal=false
Icon=battery
Categories=Utility;Settings;
StartupNotify=true
"""


def render_launchd_plist(command: list[str], log_path: str) -> str:
    data = {
        "Label": LABEL,
        "ProgramArguments": command,
        "RunAtLoad": True,
        # restart after a crash, but not after a clean exit
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 30,
        "StandardOutPath": log_path,
        "StandardErrorPath": log_path,
    }
    return plistlib.dumps(data).decode("utf-8")


def render_windows_task_xml(command: list[str], user: str | None = None) -> str:
    """Task Scheduler definition.

    Written as XML (not `schtasks /Create /SC ONLOGON`) because the command-line
    form cannot turn off two defaults that would break this tool: "stop the task
    if the computer switches to battery power" and a 72-hour run-time limit.
    """
    program = escape(command[0])
    arguments = escape(subprocess.list2cmdline(command[1:]))
    user_id = f"\n      <UserId>{escape(user)}</UserId>" if user else ""
    trigger_user = f"\n      <UserId>{escape(user)}</UserId>" if user else ""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Battery Alarm: low and high battery alerts</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>{trigger_user}
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">{user_id}
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{program}</Command>
      <Arguments>{arguments}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def render(target: str, command: list[str], log_path: str = "",
           user: str | None = None) -> str:
    if target == "systemd":
        return render_systemd_unit(command)
    if target == "autostart":
        return render_autostart_desktop(command)
    if target == "launchd":
        return render_launchd_plist(command, log_path)
    if target == "windows":
        return render_windows_task_xml(command, user)
    if target == "launcher":
        return render_launcher_desktop(command)
    raise ValueError(f"unknown target '{target}'")


# ------------------------------------------------------ locations/commands
def default_path(target: str, home: Path | None = None) -> Path:
    home = home or Path.home()
    return {
        "systemd": home / ".config" / "systemd" / "user" / f"{SERVICE_NAME}.service",
        "autostart": home / ".config" / "autostart" / f"{SERVICE_NAME}.desktop",
        "launchd": home / "Library" / "LaunchAgents" / f"{LABEL}.plist",
        "windows": home / ".battery_alarm" / "battery-alarm-task.xml",
        "launcher": home / ".local" / "share" / "applications"
                    / f"{SERVICE_NAME}-settings.desktop",
    }[target]


def next_steps(target: str, path: Path) -> list[str]:
    """Commands to run after the file exists (shown, never executed)."""
    if target == "systemd":
        return [
            "systemctl --user daemon-reload",
            f"systemctl --user enable --now {SERVICE_NAME}.service",
            "# check it:",
            f"systemctl --user status {SERVICE_NAME}.service",
            f"journalctl --user -u {SERVICE_NAME}.service -f",
            "# stop and remove:",
            f"systemctl --user disable --now {SERVICE_NAME}.service",
            f"rm {path}",
        ]
    if target == "launcher":
        return [
            '# "Battery Alarm Settings" now appears in your application menu',
            "# (log out and in if it does not show up). To open it right now:",
            "python -m battery_alarm.gui",
            "# to remove: delete the file",
            f"rm {path}",
        ]
    if target == "autostart":
        return [
            "# It starts at your next login. To start it now:",
            "python -m battery_alarm.cli monitor &",
            "# to remove: delete the file",
            f"rm {path}",
        ]
    if target == "launchd":
        return [
            f'launchctl bootstrap gui/$(id -u) "{path}"',
            "# check it:",
            f"launchctl print gui/$(id -u)/{LABEL}",
            "# stop and remove:",
            f"launchctl bootout gui/$(id -u)/{LABEL}",
            f'rm "{path}"',
        ]
    return [
        f'schtasks /Create /TN "{TASK_NAME}" /XML "{path}" /F',
        f'schtasks /Run /TN "{TASK_NAME}"',
        "# check it:",
        f'schtasks /Query /TN "{TASK_NAME}" /V /FO LIST',
        "# stop and remove:",
        f'schtasks /End /TN "{TASK_NAME}"',
        f'schtasks /Delete /TN "{TASK_NAME}" /F',
    ]


def _windows_user() -> str | None:
    name = os.environ.get("USERNAME")
    domain = os.environ.get("USERDOMAIN")
    if not name:
        return None
    return f"{domain}\\{name}" if domain else name


def _write(path: Path, text: str, target: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # schtasks expects the XML in UTF-16
    path.write_text(text, encoding="utf-16" if target == "windows" else "utf-8")


# ------------------------------------------------------------------ CLI
def main(argv: list[str] | None = None, system: str | None = None,
         home: Path | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="battery_alarm.service",
        description="Show or install the start-at-login file for this OS.")
    parser.add_argument("action", choices=("show", "install"))
    parser.add_argument("--target", choices=TARGETS,
                        help="default: systemd (Linux), launchd (macOS), "
                             "windows (Windows)")
    parser.add_argument("--output", metavar="PATH",
                        help="write here instead of the standard location")
    parser.add_argument("--force", action="store_true",
                        help="overwrite an existing file")
    # Everything after a bare `--` belongs to the monitor. Split it off by hand:
    # argparse's REMAINDER would swallow our own options.
    own = list(sys.argv[1:] if argv is None else argv)
    extra: list[str] = []
    if "--" in own:
        split = own.index("--")
        own, extra = own[:split], own[split + 1:]
    args = parser.parse_args(own)
    try:
        target = args.target or default_target(system)
    except ValueError as exc:
        print(f"error: {exc}; use --target", file=sys.stderr)
        return 2

    command = launch_command(target, extra_args=extra)
    path = Path(args.output) if args.output else default_path(target, home)
    log_path = str(Path(home or Path.home()) / ".battery_alarm" / "launchd.log")
    text = render(target, command, log_path, _windows_user())

    if args.action == "show":
        print(f"# Would be written to: {path}\n")
        print(text)
    else:
        if path.exists() and not args.force:
            print(f"{path} already exists. Use --force to overwrite it.",
                  file=sys.stderr)
            return 1
        try:
            _write(path, text, target)
        except OSError as exc:
            print(f"Cannot write {path}: {exc}", file=sys.stderr)
            return 1
        print(f"Wrote {path}\n")
    print("Next steps (run these yourself):")
    for line in next_steps(target, path):
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
