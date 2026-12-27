"""System-tray wrapper: runs the wake-word loop in the background with a tray
icon offering Mute / Unmute / Quit (no HUD window).

Run:  python -m humaira.tray   (or pythonw for no console window)
For the full experience with the holographic HUD use `python -m humaira.main`
(or Humaira.bat); this is the minimal, HUD-less variant.
"""

from __future__ import annotations

import threading

from . import ui_state
from .config import get_settings
from .main import Assistant, check_api_key, enable_unicode_console, run_wake_word


def _make_icon_image(muted: bool = False):
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (64, 64), (8, 12, 20))
    d = ImageDraw.Draw(img)
    color = (255, 80, 80) if muted else (70, 200, 255)
    d.ellipse((6, 6, 58, 58), outline=color, width=3)
    d.ellipse((20, 20, 44, 44), fill=color)
    return img


def main() -> None:
    import pystray

    enable_unicode_console()
    settings = get_settings()
    from .autotune import apply_autotune

    apply_autotune(settings)
    if not check_api_key(settings):
        return
    assistant = Assistant(settings, speak_replies=True)

    from .stt import SpeechToText

    stt = SpeechToText(settings)
    from . import hotkeys, interrupt

    interrupt.start_listener(stt, on_abort=assistant.tts.stop if assistant.tts else (lambda: None))
    if settings.get("hotkeys.enabled", True):
        hotkeys.start(settings)

    stop_event = threading.Event()

    def worker():
        assistant.greet()
        run_wake_word(assistant, stt, stop_event=stop_event)

    threading.Thread(target=worker, daemon=True).start()

    def on_mute(icon, item):
        paused = ui_state.toggle_pause()
        icon.icon = _make_icon_image(paused)
        icon.title = "Humaira (muted)" if paused else "Humaira"

    def on_quit(icon, item):
        stop_event.set()
        ui_state.request_stop()
        try:
            assistant.farewell()
        except Exception:
            pass
        icon.stop()

    icon = pystray.Icon(
        "Humaira",
        _make_icon_image(),
        "Humaira",
        menu=pystray.Menu(
            pystray.MenuItem(lambda item: "Unmute" if ui_state.is_paused() else "Mute", on_mute),
            pystray.MenuItem("Quit", on_quit),
        ),
    )
    icon.run()


if __name__ == "__main__":
    main()
