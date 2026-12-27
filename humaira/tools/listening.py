"""Let the user mute Humaira by voice ("go to sleep for an hour", "stop
listening") and see the state. Un-muting is by the talk/mute hotkey, by the
timer running out, or by the resume tool in text mode."""

from __future__ import annotations

from .. import ui_state
from .registry import humaira_tool


@humaira_tool()
def pause_listening(minutes: float = 0) -> str:
    """Stop listening to the microphone for a while (e.g. during a call or a
    meeting). Humaira wakes up when the time is up, or when the user presses
    the talk hotkey (Ctrl+Alt+H) or the mute hotkey (Ctrl+Alt+M).

    Args:
        minutes: How long to stay quiet; 0 = until the user un-mutes with a hotkey.
    """
    try:
        minutes = float(minutes or 0)
    except (TypeError, ValueError):
        minutes = 0.0
    if minutes > 0:
        ui_state.pause(minutes * 60)
        return f"Okay, I'll stop listening for {minutes:g} minutes. Press Ctrl+Alt+H if you need me sooner."
    ui_state.pause(None)
    return "Okay, I'm muted. Press Ctrl+Alt+M or Ctrl+Alt+H when you want me back."


@humaira_tool()
def resume_listening() -> str:
    """Start listening to the microphone again (undo pause_listening)."""
    ui_state.resume()
    return "I'm listening again."
