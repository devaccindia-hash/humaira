"""Global keyboard shortcuts (work from any app, no extra packages).

  talk  (default Ctrl+Alt+H) — push-to-talk: skip the wake word and listen NOW.
                               Also un-pauses if she was muted.
  mute  (default Ctrl+Alt+M) — toggle listening on/off (e.g. during a call).

Polls GetAsyncKeyState on a daemon thread (~20x per second); edge-triggered so
holding the keys fires once. Combos are set in config.yaml under `hotkeys:`.
"""

from __future__ import annotations

import ctypes
import threading
import time

wake_now = threading.Event()  # set by the talk hotkey; cleared by the wake loop

_VK = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
    "space": 0x20, "enter": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    "pause": 0x13, "scrolllock": 0x91, "insert": 0x2D, "home": 0x24, "end": 0x23,
}


def _parse(combo: str) -> list[int]:
    keys = []
    for part in (combo or "").lower().replace(" ", "").split("+"):
        if not part:
            continue
        if part in _VK:
            keys.append(_VK[part])
        elif len(part) == 1:
            keys.append(ord(part.upper()))  # letters and digits map to their ASCII code
        else:
            raise ValueError(f"unknown key '{part}' in hotkey '{combo}'")
    return keys


def _pressed(vks: list[int]) -> bool:
    if not vks:
        return False
    user32 = ctypes.windll.user32
    return all(user32.GetAsyncKeyState(vk) & 0x8000 for vk in vks)


def start(settings, on_talk=None, on_mute=None) -> threading.Thread | None:
    """Start polling. `on_talk`/`on_mute` are optional extra callbacks."""
    from . import ui_state

    try:
        talk = _parse(settings.get("hotkeys.talk", "ctrl+alt+h"))
        mute = _parse(settings.get("hotkeys.mute", "ctrl+alt+m"))
    except ValueError as e:
        print(f"[hotkeys] disabled: {e}")
        return None
    if not talk and not mute:
        return None

    def _loop():
        was_talk = was_mute = False
        while True:
            try:
                now_talk, now_mute = _pressed(talk), _pressed(mute)
                if now_talk and not was_talk:
                    ui_state.resume()
                    wake_now.set()
                    print("[hotkeys] talk hotkey — listening now")
                    if on_talk:
                        on_talk()
                if now_mute and not was_mute:
                    paused = ui_state.toggle_pause()
                    print(f"[hotkeys] listening {'PAUSED' if paused else 'resumed'}")
                    if on_mute:
                        on_mute(paused)
                was_talk, was_mute = now_talk, now_mute
            except Exception:
                pass
            time.sleep(0.05)

    t = threading.Thread(target=_loop, daemon=True, name="hotkeys")
    t.start()
    desc = []
    if talk:
        desc.append(f"{settings.get('hotkeys.talk', 'ctrl+alt+h')} = talk")
    if mute:
        desc.append(f"{settings.get('hotkeys.mute', 'ctrl+alt+m')} = mute/unmute")
    print(f"[hotkeys] {', '.join(desc)}")
    return t
