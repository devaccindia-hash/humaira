"""Make Humaira start automatically when you log in to Windows.

Creates a shortcut in the user's Startup folder that runs the supervisor
(watchdog) with NO console window, working directory set to this project.
No admin rights needed. Output goes to humaira_run.log because there is no
console; crashes go to humaira_crash.log as usual.

Usage:
    python scripts/install_startup.py            # install
    python scripts/install_startup.py --remove   # uninstall
    python scripts/install_startup.py --console  # install WITH a console window
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

SHORTCUT_NAME = "Humaira.lnk"
OLD_TASK_NAME = "Humaira Assistant"  # from the previous Task Scheduler installer
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def startup_dir() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def python_exe(console: bool) -> Path:
    exe = Path(sys.executable)
    if console:
        return exe.with_name("python.exe") if exe.with_name("python.exe").exists() else exe
    w = exe.with_name("pythonw.exe")
    return w if w.exists() else exe


def install(console: bool) -> None:
    lnk = startup_dir() / SHORTCUT_NAME
    target = python_exe(console)
    ps = f"""
$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}')
$s.TargetPath = '{target}'
$s.Arguments = '-m humaira.supervisor'
$s.WorkingDirectory = '{PROJECT_ROOT}'
$s.Description = 'Humaira voice assistant (auto-restarting)'
$s.WindowStyle = {1 if console else 7}
$s.Save()
"""
    result = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    if result.returncode != 0:
        print("Failed to create the Startup shortcut:")
        print(result.stderr or result.stdout)
        return
    print(f"Installed: {lnk}")
    print(f"  runs: {target} -m humaira.supervisor   (in {PROJECT_ROOT})")
    print("Humaira will start at your next login. To start her now without logging out, "
          "double-click that shortcut or Humaira.bat.")
    if not console:
        print("No console window will show; her log is humaira_run.log in the project folder.")
    # Clean up the older Task Scheduler entry if it exists (it had a cwd bug).
    subprocess.run(["schtasks", "/Delete", "/TN", OLD_TASK_NAME, "/F"], capture_output=True, text=True)


def remove() -> None:
    lnk = startup_dir() / SHORTCUT_NAME
    try:
        lnk.unlink()
        print(f"Removed {lnk}")
    except FileNotFoundError:
        print("No Startup shortcut found.")
    r = subprocess.run(["schtasks", "/Delete", "/TN", OLD_TASK_NAME, "/F"], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"Removed old scheduled task '{OLD_TASK_NAME}'.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--remove", action="store_true")
    parser.add_argument("--console", action="store_true", help="keep a console window visible")
    args = parser.parse_args()
    remove() if args.remove else install(args.console)
