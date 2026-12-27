"""The 'do anything on screen' tool — Humaira looks at the screen and operates
any software visually, clicking and typing until the task is done."""

from __future__ import annotations

from ..config import get_settings
from .. import vision
from .registry import humaira_tool


@humaira_tool()
def control_computer(task: str) -> str:
    """Visually operate ANY software on screen to accomplish a task that needs
    looking at the screen and clicking/typing — for example choosing a menu
    item, setting a video's quality to 720p, filling a form, clicking a button,
    or navigating an app that has no command line. Humaira takes screenshots,
    finds the right elements, and acts until the task is complete.

    Use this whenever a request requires seeing and interacting with what's on
    screen. Make the task description specific (which app/window, what to do).

    Args:
        task: A clear, specific description of what to do on screen, e.g.
            "In the open YouTube video, set the playback quality to 720p" or
            "Click the Sign In button on the current page".
    """
    return vision.run_computer_task(task, get_settings())
