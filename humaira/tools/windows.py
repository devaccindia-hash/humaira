"""Window management via the Win32 API (pywin32): list open windows, bring one
to the front, minimize/maximize/restore, or clear the desktop."""

from __future__ import annotations

from .registry import humaira_tool


def _visible_windows() -> list[tuple[int, str]]:
    import win32gui

    out: list[tuple[int, str]] = []

    def _cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if title and title not in ("Program Manager", "Humaira"):
                out.append((hwnd, title))
        return True

    win32gui.EnumWindows(_cb, None)
    return out


def _find(title: str) -> list[tuple[int, str]]:
    t = (title or "").strip().lower()
    wins = _visible_windows()
    exact = [w for w in wins if w[1].lower() == t]
    if exact:
        return exact
    return [w for w in wins if t and t in w[1].lower()]


def _bring_to_front(hwnd: int) -> None:
    import win32con
    import win32gui

    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    try:
        # Windows refuses SetForegroundWindow unless our process is "active";
        # sending a harmless Alt keypress first is the standard workaround.
        import win32com.client

        win32com.client.Dispatch("WScript.Shell").SendKeys("%")
    except Exception:
        pass
    win32gui.SetForegroundWindow(hwnd)


@humaira_tool()
def list_open_windows() -> str:
    """List the titles of the windows currently open on the desktop."""
    try:
        wins = _visible_windows()
    except Exception as e:
        return f"Couldn't list windows: {e}"
    if not wins:
        return "No windows are open."
    return "Open windows:\n" + "\n".join(f"- {t}" for _, t in wins[:30])


@humaira_tool()
def focus_window(title: str) -> str:
    """Switch to (bring to the front) a window whose title contains the text.

    Args:
        title: Part of the window title, e.g. "chrome", "notepad", "whatsapp".
    """
    try:
        hits = _find(title)
        if not hits:
            return f"No open window matches '{title}'."
        _bring_to_front(hits[0][0])
        return f"Switched to '{hits[0][1]}'."
    except Exception as e:
        return f"Couldn't switch to '{title}': {e}"


@humaira_tool()
def window_action(title: str, action: str) -> str:
    """Minimize, maximize or restore a window by title.

    Args:
        title: Part of the window title.
        action: "minimize", "maximize" or "restore".
    """
    import win32con
    import win32gui

    cmd = {"minimize": win32con.SW_MINIMIZE, "maximize": win32con.SW_MAXIMIZE,
           "restore": win32con.SW_RESTORE}.get((action or "").strip().lower())
    if cmd is None:
        return "Action must be minimize, maximize or restore."
    try:
        hits = _find(title)
        if not hits:
            return f"No open window matches '{title}'."
        win32gui.ShowWindow(hits[0][0], cmd)
        if cmd != win32con.SW_MINIMIZE:
            _bring_to_front(hits[0][0])
        return f"{action.capitalize()}d '{hits[0][1]}'."
    except Exception as e:
        return f"Couldn't {action} '{title}': {e}"


@humaira_tool()
def minimize_all_windows() -> str:
    """Minimize every window to show the desktop."""
    try:
        import win32com.client

        win32com.client.Dispatch("Shell.Application").MinimizeAll()
        return "Minimized everything — desktop is clear."
    except Exception:
        try:
            import pyautogui

            pyautogui.hotkey("win", "d")
            return "Showed the desktop."
        except Exception as e:
            return f"Couldn't minimize windows: {e}"
