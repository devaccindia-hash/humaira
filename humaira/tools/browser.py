"""Browser control: launch a specific browser (Chrome by name) and play media
on YouTube reliably by opening the actual video (which autoplays)."""

from __future__ import annotations

import os
import shutil
import subprocess
import urllib.parse

from .registry import humaira_tool

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]


def _chrome_path() -> str | None:
    found = shutil.which("chrome")
    if found:
        return found
    for path in CHROME_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


@humaira_tool()
def open_in_chrome(url: str) -> str:
    """Open a URL specifically in Google Chrome (not the default browser).

    Args:
        url: The URL to open. A bare domain like "youtube.com" is accepted.
    """
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    chrome = _chrome_path()
    if chrome:
        subprocess.Popen([chrome, url])
        return f"Opened {url} in Chrome."
    # Fall back to the shell, which may still resolve Chrome via App Paths.
    try:
        subprocess.Popen(f'start chrome "{url}"', shell=True)
        return f"Tried to open {url} in Chrome via the shell."
    except OSError as e:
        return f"Chrome wasn't found and the fallback failed: {e}"


def find_youtube_video(query: str) -> str | None:
    """The watch URL of the first video YouTube itself returns for `query`."""
    import re

    import httpx

    try:
        page = httpx.get("https://www.youtube.com/results", params={"search_query": query, "hl": "en"},
                         headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"},
                         timeout=httpx.Timeout(10.0, connect=5.0), follow_redirects=True).text
    except Exception:
        return None
    # Results are embedded as JSON; the first videoRenderer is the top result
    # (ads and channel cards use other renderers).
    match = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})"', page) or re.search(r'"videoId":"([\w-]{11})"', page)
    return f"https://www.youtube.com/watch?v={match.group(1)}" if match else None


@humaira_tool()
def play_on_youtube(query: str) -> str:
    """Find a song or video on YouTube and play it in Chrome. This opens the
    actual video page, which starts playing automatically.

    Args:
        query: What to play, e.g. "Saiyaara title song".
    """
    video_url = find_youtube_video(query)
    if not video_url:   # YouTube unreachable: try a general web search for a video link
        try:
            from ddgs import DDGS

            with DDGS() as ddgs:
                for r in ddgs.text(f"{query} youtube", max_results=8):
                    href = r.get("href", "")
                    if "youtube.com/watch" in href or "youtu.be/" in href:
                        video_url = href.replace("m.youtube.com", "www.youtube.com")
                        break
        except Exception:
            pass

    if not video_url:
        q = urllib.parse.quote(query)
        return open_in_chrome.call(
            {"url": f"https://www.youtube.com/results?search_query={q}"}
        ) + (" I could NOT start a video: only the search results page is open, nothing is playing. "
             "Tell him that honestly.")

    result = open_in_chrome.call({"url": video_url})
    return f"Playing '{query}' on YouTube. {result}"


# ---------------------------------------------------------------------------
# Controlling the YouTube player
# ---------------------------------------------------------------------------
# YouTube's own buttons are read from the browser window (Windows UI
# Automation) and pressed directly, so this works whether or not the window is
# in front, and without guessing positions from a screenshot.

def _youtube_window():
    import uiautomation as auto

    auto.SetGlobalSearchTimeout(2)
    for win in auto.GetRootControl().GetChildren():
        try:
            if "YouTube" in (win.Name or ""):
                return win
        except Exception:
            continue
    return None


def _controls(win, kinds=("Button", "MenuItem", "CheckBox", "RadioButton", "Group")) -> list:
    """Every named control of the given kinds inside the window: [(kind, name, control)]."""
    import time

    found, deadline = [], time.time() + 6

    def walk(control, depth):
        if depth > 30 or len(found) > 4000 or time.time() > deadline:
            return
        try:
            children = control.GetChildren()
        except Exception:
            return
        for child in children:
            try:
                kind = child.ControlTypeName.replace("Control", "")
                name = (child.Name or "").strip()
                if name and kind in kinds:
                    found.append((kind, name, child))
                walk(child, depth + 1)
            except Exception:
                continue

    walk(win, 0)
    return found


def _first(controls, *starts, kinds=None):
    for kind, name, control in controls:
        if (kinds is None or kind in kinds) and any(name.lower().startswith(x.lower()) for x in starts):
            return name, control
    return None, None


def _press(control) -> None:
    try:
        control.GetInvokePattern().Invoke()
    except Exception:
        control.Click(simulateMove=False)


_MENU_KINDS = ("MenuItem", "RadioButton", "ListItem", "CheckBox", "Button", "Text", "Custom")


def _click(control) -> None:
    """A real mouse click in the middle of a control (menus that only open for the mouse)."""
    import uiautomation as auto

    rect = control.BoundingRectangle
    auto.Click(rect.xcenter(), rect.ycenter(), waitTime=0.1)


def _menu_choice(win, menu: str, wanted: str) -> str:
    """Settings (gear) -> `menu` -> the option that starts with `wanted`.
    The gear menu only opens for a real click with the player's controls
    showing, so this one brings the window forward and uses the mouse."""
    import time

    import uiautomation as auto

    controls = _controls(win)
    _, gear = _first(controls, "Settings", kinds=("Button",))
    _, player = _first(controls, "YouTube Video Player", kinds=("Group",))
    if gear is None or player is None:
        return "I couldn't find the player's settings button (is a video open?)."
    try:
        win.SetActive()
        time.sleep(0.3)
        box = player.BoundingRectangle
        auto.SetCursorPos(box.xcenter(), box.ycenter())      # make the player show its controls
        time.sleep(0.4)
        before = {name for _, name, _ in _controls(win, _MENU_KINDS)}
        _click(gear)
        time.sleep(0.7)
        opened = [(n, c) for _, n, c in _controls(win, _MENU_KINDS) if n not in before]
        entry = next(((n, c) for n, c in opened if n.lower().startswith(menu.lower())), None)
        if entry is None:
            auto.SendKeys("{Esc}")
            return f"I opened the settings but found no '{menu}' entry for this video."
        seen = before | {n for n, _ in opened}
        _click(entry[1])
        time.sleep(0.7)
        options = [(n, c) for _, n, c in _controls(win, _MENU_KINDS) if n not in seen]
        pick = next(((n, c) for n, c in options if n.lower().startswith(wanted.lower()) and "premium" not in n.lower()), None)
        if pick is None:
            auto.SendKeys("{Esc}")
            offered = ", ".join(n for n, _ in options if n[:1].isdigit() or n.lower().startswith(("auto", "normal")))
            return f"'{wanted}' is not offered for this video. Available: {offered or 'nothing I can read'}."
        _click(pick[1])
        return f"Set {menu.lower()} to {pick[0]}."
    except Exception as e:
        return f"I couldn't change the {menu.lower()} ({type(e).__name__})."


@humaira_tool()
def youtube_control(action: str, value: str = "") -> str:
    """Control the YouTube video that is open in the browser. ALWAYS use this
    (never control_computer) for anything about a playing YouTube video.

    Args:
        action: One of: "fullscreen", "exit_fullscreen", "theater", "pause",
            "play", "mute", "unmute", "forward", "rewind", "next", "previous",
            "captions_on", "captions_off", "autoplay_on", "autoplay_off",
            "quality", "speed", "restart".
        value: For "forward"/"rewind": seconds (default 10). For "quality":
            e.g. "1080p", "720p", "Auto". For "speed": e.g. "1.5", "Normal".
    """
    import time

    import uiautomation as auto

    win = _youtube_window()
    if win is None:
        return "No YouTube video is open in the browser. Play something first with play_on_youtube."
    action = (action or "").strip().lower().replace(" ", "_").replace("theatre", "theater")
    controls = _controls(win)

    def press(*starts) -> bool:
        _, control = _first(controls, *starts, kinds=("Button",))
        if control is None:
            return False
        _press(control)
        return True

    def keys(text: str) -> bool:
        """Type player shortcuts with the video itself focused."""
        _, player = _first(controls, "YouTube Video Player", kinds=("Group",))
        if player is None:
            return False
        try:
            win.SetActive()
            player.SetFocus()
            time.sleep(0.15)
            auto.SendKeys(text, waitTime=0.05)
            return True
        except Exception:
            return False

    if action == "fullscreen":
        if _first(controls, "Exit full screen")[1] is not None:
            return "It is already full screen."
        return "Full screen." if press("Full screen") else "I couldn't find the full-screen button."
    if action == "exit_fullscreen":
        return "Left full screen." if press("Exit full screen") else "It was not full screen."
    if action == "theater":
        want_on = (value or "").strip().lower() not in ("off", "normal", "default", "exit")
        if _first(controls, "Default view")[1] is not None:          # theatre mode is on now
            if want_on and value:
                return "Theatre mode is already on."
            return "Back to the normal view." if press("Default view") else "I couldn't leave theatre mode."
        return "Theatre mode on." if press("Theater mode") else "I couldn't find the theatre-mode button."
    if action in ("pause", "play"):
        if press("Pause" if action == "pause" else "Play"):
            return "Paused." if action == "pause" else "Playing."
        return f"It is already {'paused' if action == 'pause' else 'playing'}."
    if action in ("mute", "unmute"):
        if press("Mute (" if action == "mute" else "Unmute"):
            return "Muted." if action == "mute" else "Sound is back."
        return f"It is already {'muted' if action == 'mute' else 'unmuted'}."
    if action in ("forward", "rewind"):
        try:
            seconds = max(5, int(float(value or 10)))
        except ValueError:
            seconds = 10
        tens, fives = divmod(seconds, 10)
        text = ("l" if action == "forward" else "j") * tens + ("{Right}" if action == "forward" else "{Left}") * (fives // 5)
        return (f"Skipped {'ahead' if action == 'forward' else 'back'} {tens * 10 + (fives // 5) * 5} seconds."
                if keys(text) else "I couldn't reach the video player.")
    if action == "restart":
        return "Back to the start." if keys("0") else "I couldn't reach the video player."
    if action == "next":
        return "Next video." if press("Next") or keys("{Shift}n") else "I couldn't find the next button."
    if action == "previous":
        return "Previous video." if keys("{Shift}p") else "I couldn't reach the video player."
    if action in ("captions_on", "captions_off"):
        name, control = _first(controls, "Subtitles/closed captions", kinds=("Button",))
        if control is None:
            return "This video has no subtitles button."
        try:
            on = bool(control.GetTogglePattern().ToggleState)
        except Exception:
            try:
                on = bool(control.GetLegacyIAccessiblePattern().State & 0x8)   # "pressed"
            except Exception:
                on = action == "captions_off"    # unknown: assume it needs changing
        if on == (action == "captions_on"):
            return f"Subtitles are already {'on' if on else 'off'}."
        _press(control)
        return "Subtitles on." if action == "captions_on" else "Subtitles off."
    if action in ("autoplay_on", "autoplay_off"):
        name, control = _first(controls, "Autoplay is", kinds=("Button",))
        if control is None:
            return "I couldn't find the autoplay switch."
        if name.lower().endswith("on") == (action == "autoplay_on"):
            return f"Autoplay is already {'on' if action == 'autoplay_on' else 'off'}."
        _press(control)
        return "Autoplay on." if action == "autoplay_on" else "Autoplay off."
    if action == "quality":
        return _menu_choice(win, "Quality", (value or "1080p").strip())
    if action == "speed":
        return _menu_choice(win, "Playback speed", (value or "Normal").strip())
    return ("I don't know that YouTube action. Use: fullscreen, exit_fullscreen, theater, pause, play, mute, "
            "unmute, forward, rewind, next, previous, captions_on, captions_off, autoplay_on, autoplay_off, "
            "quality, speed, restart.")
