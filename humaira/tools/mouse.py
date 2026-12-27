"""Full mouse and screen control, so Humaira can operate the GUI directly.

Coordinates are screen pixels: (0, 0) is the top-left corner. Use
get_screen_info first to learn the screen size before clicking by coordinate.
"""

from __future__ import annotations

from .registry import humaira_tool


def _pg():
    import pyautogui

    pyautogui.FAILSAFE = False  # don't abort if the cursor hits a corner
    return pyautogui


@humaira_tool()
def get_screen_info() -> str:
    """Get the screen size and current mouse position. Call this before
    clicking by coordinate so you know the valid range."""
    pg = _pg()
    w, h = pg.size()
    x, y = pg.position()
    return f"Screen is {w}x{h} pixels. Mouse is currently at ({x}, {y})."


@humaira_tool()
def move_mouse(x: int, y: int) -> str:
    """Move the mouse cursor to a screen coordinate.

    Args:
        x: Horizontal pixel (0 = left edge).
        y: Vertical pixel (0 = top edge).
    """
    pg = _pg()
    pg.moveTo(x, y, duration=0.2)
    return f"Moved mouse to ({x}, {y})."


@humaira_tool()
def click(x: int = -1, y: int = -1, button: str = "left", clicks: int = 1) -> str:
    """Click the mouse. If x and y are given, click there; otherwise click at
    the current cursor position.

    Args:
        x: Horizontal pixel, or -1 to click at the current position.
        y: Vertical pixel, or -1 to click at the current position.
        button: "left", "right", or "middle".
        clicks: Number of clicks (2 = double-click).
    """
    pg = _pg()
    btn = button if button in ("left", "right", "middle") else "left"
    if x >= 0 and y >= 0:
        pg.click(x=x, y=y, clicks=clicks, interval=0.1, button=btn, duration=0.2)
        where = f"({x}, {y})"
    else:
        pg.click(clicks=clicks, interval=0.1, button=btn)
        where = "the current position"
    return f"{btn.capitalize()}-clicked {clicks} time(s) at {where}."


@humaira_tool()
def double_click(x: int = -1, y: int = -1) -> str:
    """Double-click the left mouse button, at (x, y) or the current position.

    Args:
        x: Horizontal pixel, or -1 for the current position.
        y: Vertical pixel, or -1 for the current position.
    """
    return click.call({"x": x, "y": y, "button": "left", "clicks": 2})


@humaira_tool()
def scroll(amount: int) -> str:
    """Scroll the mouse wheel.

    Args:
        amount: Positive scrolls up, negative scrolls down (e.g. 500 or -500).
    """
    pg = _pg()
    pg.scroll(amount)
    return f"Scrolled {'up' if amount >= 0 else 'down'} by {abs(amount)}."


@humaira_tool()
def drag(start_x: int, start_y: int, end_x: int, end_y: int) -> str:
    """Drag the mouse from one point to another with the left button held.

    Args:
        start_x: Starting horizontal pixel.
        start_y: Starting vertical pixel.
        end_x: Ending horizontal pixel.
        end_y: Ending vertical pixel.
    """
    pg = _pg()
    pg.moveTo(start_x, start_y, duration=0.2)
    pg.dragTo(end_x, end_y, duration=0.4, button="left")
    return f"Dragged from ({start_x}, {start_y}) to ({end_x}, {end_y})."
