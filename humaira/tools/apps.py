"""Tools for launching and closing desktop applications — ANY installed app,
not just a fixed list: known names first, then anything on PATH, then Start
Menu shortcuts, then Store/UWP apps (Get-StartApps)."""

from __future__ import annotations

import difflib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .confirmation import confirm_action
from .registry import humaira_tool

# Common spoken names -> executable names / paths. Extend freely.
KNOWN_APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "task manager": "taskmgr.exe",
    "control panel": "control.exe",
    "settings": "ms-settings:",
    "bluetooth settings": "ms-settings:bluetooth",
    "wifi settings": "ms-settings:network-wifi",
    "display settings": "ms-settings:display",
    "sound settings": "ms-settings:sound",
    "camera": "microsoft.windows.camera:",
    "calendar": "outlookcal:",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "firefox": "firefox.exe",
    "word": "winword.exe",
    "excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
    "outlook": "outlook.exe",
    "vs code": "code",
    "vscode": "code",
    "visual studio code": "code",
    "spotify": "spotify.exe",
    "vlc": "vlc.exe",
    "steam": "steam.exe",
    "discord": "discord.exe",
    "whatsapp": "whatsapp.exe",
    "telegram": "telegram.exe",
    "zoom": "zoom.exe",
    "teams": "ms-teams.exe",
    "snipping tool": "snippingtool.exe",
    "snip": "snippingtool.exe",
}

_START_MENU_ROOTS = [
    Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
]
_cache: dict = {"shortcuts": None, "shortcuts_at": 0.0, "store": None, "store_at": 0.0}
_TTL = 600.0


def _shortcuts() -> dict[str, Path]:
    """name (lower) -> .lnk/.url path for everything in the Start Menu."""
    if _cache["shortcuts"] is not None and time.time() - _cache["shortcuts_at"] < _TTL:
        return _cache["shortcuts"]
    found: dict[str, Path] = {}
    for root in _START_MENU_ROOTS:
        if not root.is_dir():
            continue
        for dirpath, _, files in os.walk(root):
            for f in files:
                if f.lower().endswith((".lnk", ".url")):
                    name = f[:-4].lower()
                    if "uninstall" in name:
                        continue
                    found.setdefault(name, Path(dirpath) / f)
    _cache["shortcuts"], _cache["shortcuts_at"] = found, time.time()
    return found


def _store_apps() -> dict[str, str]:
    """name (lower) -> AppID for Store/UWP and other Start-listed apps."""
    if _cache["store"] is not None and time.time() - _cache["store_at"] < _TTL:
        return _cache["store"]
    apps: dict[str, str] = {}
    try:
        raw = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
             "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
            capture_output=True, timeout=25,
        ).stdout
        out = raw.decode("utf-8", "replace").strip().lstrip("﻿")
        data = json.loads(out or "[]")
        if isinstance(data, dict):
            data = [data]
        for item in data:
            if item.get("Name") and item.get("AppID"):
                apps.setdefault(item["Name"].lower(), item["AppID"])
    except Exception:
        pass
    _cache["store"], _cache["store_at"] = apps, time.time()
    return apps


def _best(name: str, candidates: dict):
    """Exact, then starts-with, then contains, then fuzzy."""
    if not candidates:
        return None
    if name in candidates:
        return name
    starts = [k for k in candidates if k.startswith(name)]
    if starts:
        return min(starts, key=len)
    contains = [k for k in candidates if name in k]
    if contains:
        return min(contains, key=len)
    close = difflib.get_close_matches(name, list(candidates), n=1, cutoff=0.78)
    return close[0] if close else None


@humaira_tool()
def open_application(app_name: str) -> str:
    """Open any installed application by name — desktop apps, Microsoft Store
    apps, and Windows settings pages ("bluetooth settings"). If the exact name
    isn't known it searches the Start Menu, so "open zoom" or "open whatsapp"
    just works.

    Args:
        app_name: Common name of the application, e.g. "notepad", "chrome",
            "spotify", "vs code", "settings", "zoom".
    """
    name = app_name.strip().lower()
    target = KNOWN_APPS.get(name, name)

    if ":" in target and not target.endswith(".exe") and " " not in target:
        try:
            os.startfile(target)   # ms-settings:, outlookcal:, etc.
            return f"Opened {app_name}."
        except OSError:
            pass

    resolved = shutil.which(target)
    if resolved:
        subprocess.Popen([resolved])
        return f"Opened {app_name}."

    # Start Menu shortcut (covers most installed desktop apps).
    key = _best(name, _shortcuts())
    if key:
        try:
            os.startfile(str(_shortcuts()[key]))
            return f"Opened {key.title()}."
        except OSError:
            pass

    # Store / UWP apps by AppID.
    key = _best(name, _store_apps())
    if key:
        try:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{_store_apps()[key]}"])
            return f"Opened {key.title()}."
        except OSError:
            pass

    # Last resort: the shell 'start' command consults App Paths in the registry.
    try:
        subprocess.Popen(f'start "" "{target}"', shell=True)
        return (f"Tried to open {app_name} via the Windows shell. If nothing appeared, "
                "it may not be installed — say 'install it' and I'll use winget.")
    except OSError as e:
        return f"I couldn't open {app_name}: {e}"


@humaira_tool()
def list_installed_apps(filter: str = "") -> str:
    """List installed applications (Start Menu + Store apps), optionally
    filtered by a word.

    Args:
        filter: Only show apps whose name contains this text.
    """
    names = set(_shortcuts()) | set(_store_apps())
    f = (filter or "").strip().lower()
    hits = sorted(n for n in names if f in n)
    if not hits:
        return f"No installed apps match '{filter}'." if f else "Couldn't list installed apps."
    shown = hits[:60]
    more = f"\n...and {len(hits) - 60} more" if len(hits) > 60 else ""
    return f"{len(hits)} app(s):\n" + "\n".join(n.title() for n in shown) + more


@humaira_tool(is_risky=True)
def close_application(process_name: str) -> str:
    """Close a running application by process name. May lose unsaved work,
    so this requires user confirmation.

    Args:
        process_name: Name of the process to close, e.g. "notepad" or "chrome".
    """
    import psutil

    name = process_name.strip().lower()
    if not name.endswith(".exe"):
        name += ".exe"

    matches = [p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == name]
    if not matches:
        # Try a looser match ("whatsapp" -> "WhatsApp.Root.exe").
        stem = name[:-4]
        matches = [p for p in psutil.process_iter(["name"]) if stem in (p.info["name"] or "").lower()]
        if matches:
            name = matches[0].info["name"]
    if not matches:
        return f"No running process named {name} was found."

    if not confirm_action(f"close {len(matches)} process(es) of {name}, which may lose unsaved work"):
        return "Cancelled — the user did not confirm closing the application."

    closed = 0
    for p in matches:
        try:
            p.terminate()
            closed += 1
        except psutil.Error:
            pass
    return f"Closed {closed} process(es) of {name}."


@humaira_tool()
def open_website(url: str) -> str:
    """Open a website in the default browser.

    Args:
        url: Full URL, e.g. "https://www.google.com". A bare domain like
            "google.com" is also accepted.
    """
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    import webbrowser

    webbrowser.open(url)
    return f"Opened {url} in the default browser."
