"""System-control tools: volume, brightness, power, screenshots, time."""

from __future__ import annotations

import datetime
import os
from pathlib import Path

from .confirmation import confirm_action
from .registry import humaira_tool

SCREENSHOT_DIR = Path.home() / "Pictures" / "Humaira Screenshots"


def _volume_interface():
    # pycaw uses COM; initialize per-call so it works from any thread.
    import comtypes
    from pycaw.pycaw import AudioUtilities

    try:
        comtypes.CoInitialize()
    except OSError:
        pass  # already initialized on this thread
    return AudioUtilities.GetSpeakers().EndpointVolume


@humaira_tool()
def get_current_time() -> str:
    """Get the current local date and time."""
    now = datetime.datetime.now()
    return now.strftime("It is %I:%M %p on %A, %B %d, %Y.")


@humaira_tool()
def set_volume(level: int) -> str:
    """Set the master system volume.

    Args:
        level: Volume percentage from 0 to 100.
    """
    level = max(0, min(100, level))
    vol = _volume_interface()
    vol.SetMasterVolumeLevelScalar(level / 100.0, None)
    vol.SetMute(0, None)
    return f"Volume set to {level} percent."


@humaira_tool()
def get_volume() -> str:
    """Get the current master system volume."""
    vol = _volume_interface()
    level = round(vol.GetMasterVolumeLevelScalar() * 100)
    muted = bool(vol.GetMute())
    return f"Volume is at {level} percent{' and muted' if muted else ''}."


@humaira_tool()
def set_mute(muted: bool) -> str:
    """Mute or unmute the system audio.

    Args:
        muted: True to mute, False to unmute.
    """
    vol = _volume_interface()
    vol.SetMute(1 if muted else 0, None)
    return "Muted." if muted else "Unmuted."


@humaira_tool()
def set_brightness(level: int) -> str:
    """Set the display brightness.

    Args:
        level: Brightness percentage from 0 to 100.
    """
    import screen_brightness_control as sbc

    level = max(0, min(100, level))
    try:
        sbc.set_brightness(level)
        return f"Brightness set to {level} percent."
    except Exception as e:
        return f"Couldn't change brightness (some external monitors don't support it): {e}"


@humaira_tool()
def take_screenshot() -> str:
    """Take a screenshot of all monitors and save it to the Pictures folder."""
    import mss

    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    filename = SCREENSHOT_DIR / f"screenshot_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
    with mss.mss() as sct:
        sct.shot(mon=-1, output=str(filename))
    return f"Screenshot saved to {filename}."


@humaira_tool()
def lock_pc() -> str:
    """Lock the PC (returns to the Windows lock screen). Non-destructive."""
    import ctypes

    ctypes.windll.user32.LockWorkStation()
    return "Locking the PC."


@humaira_tool(is_risky=True)
def shutdown_pc(delay_seconds: int = 0) -> str:
    """Shut down the Windows PC. Destructive — requires user confirmation.

    Args:
        delay_seconds: Seconds to wait before shutting down (0 = immediate).
    """
    if not confirm_action(f"shut down the PC in {delay_seconds} seconds"):
        return "Shutdown cancelled — the user did not confirm."
    os.system(f"shutdown /s /t {delay_seconds}")
    return "Shutting down now." if delay_seconds == 0 else f"Shutting down in {delay_seconds} seconds."


@humaira_tool(is_risky=True)
def restart_pc(delay_seconds: int = 0) -> str:
    """Restart the Windows PC. Destructive — requires user confirmation.

    Args:
        delay_seconds: Seconds to wait before restarting (0 = immediate).
    """
    if not confirm_action(f"restart the PC in {delay_seconds} seconds"):
        return "Restart cancelled — the user did not confirm."
    os.system(f"shutdown /r /t {delay_seconds}")
    return "Restarting now." if delay_seconds == 0 else f"Restarting in {delay_seconds} seconds."


@humaira_tool(is_risky=True)
def sleep_pc() -> str:
    """Put the PC to sleep. Requires user confirmation."""
    if not confirm_action("put the PC to sleep"):
        return "Sleep cancelled — the user did not confirm."
    os.system("rundll32.exe powrprof.dll,SetSuspendState 0,1,0")
    return "Going to sleep."


@humaira_tool()
def cancel_shutdown() -> str:
    """Cancel a pending scheduled shutdown or restart."""
    result = os.system("shutdown /a")
    if result == 0:
        return "Pending shutdown cancelled."
    return "There was no pending shutdown to cancel."
