"""The single choke point every risky tool calls before acting.

confirm_action() speaks + prints what is about to happen, listens for a
yes/no reply, and defaults to CANCEL on silence or an unclear answer.

The interaction functions (how to speak, how to listen) are injected by
main.py depending on the mode: in text mode listening is input(), in voice
modes it is a short microphone capture + transcription.
"""

from __future__ import annotations

import contextlib
import re
import threading
from typing import Callable, Optional

_speak: Optional[Callable[[str], None]] = None
_listen: Optional[Callable[[], str]] = None
_local = threading.local()   # per-thread override: a turn that came from the phone asks on the phone

AFFIRMATIVE = {
    "yes", "yeah", "yep", "yup", "confirm", "confirmed", "affirmative", "ok", "okay",
    "sure", "proceed", "go", "ahead", "do", "it", "haan", "han", "ha", "ji", "theek", "thik",
}
NEGATIVE = {
    "no", "nope", "cancel", "stop", "don't", "dont", "negative", "abort", "nahi", "nahin",
    "mat", "wait", "never",
}
# Only a clear yes counts: "do it"/"go ahead" need both words; a bare "it"/"do" doesn't.
_YES_PHRASES = ("do it", "go ahead", "go for it", "kar do", "karo", "haan kar")


def set_interaction(speak: Optional[Callable[[str], None]], listen: Callable[[], str]) -> None:
    global _speak, _listen
    _speak = speak
    _listen = listen


@contextlib.contextmanager
def through(speak: Callable[[str], None], listen: Callable[[], str]):
    """For the duration of the block, confirmations in THIS thread are asked
    and answered through `speak`/`listen` (e.g. the Telegram chat) instead of
    her voice and the microphone."""
    _local.channel = (speak, listen)
    try:
        yield
    finally:
        _local.channel = None


def interpret_reply(reply: str) -> bool:
    """True only for a clear yes; anything unclear or negative is a no."""
    low = (reply or "").lower()
    words = set(re.findall(r"[a-z']+", low))
    if words & NEGATIVE:
        return False
    if any(p in low for p in _YES_PHRASES):
        return True
    strong_yes = words & (AFFIRMATIVE - {"go", "ahead", "do", "it", "ha"})
    return bool(strong_yes)


def confirm_action(description: str) -> bool:
    from .. import ui_state

    prompt = f"I'm about to {description}. Say yes to confirm, or no to cancel."
    print(f"\n[CONFIRMATION REQUIRED] {prompt}")
    channel = getattr(_local, "channel", None)
    if channel is not None:
        try:
            channel[0](prompt)
            reply = channel[1]() or ""
        except Exception:
            reply = ""
        print(f"[confirmation reply: {reply!r}]")
        return interpret_reply(reply)
    ui_state.set_caption(f"Confirm? {description}")
    if _speak is not None:
        try:
            _speak(prompt)
        except Exception:
            pass  # confirmation must still work if TTS is down

    # Tell the HUD (and the barge-in listener) that the mic is ours now.
    previous = ui_state.snapshot().get("state", "thinking")
    ui_state.set_state("listening")
    try:
        if _listen is not None:
            try:
                reply = _listen() or ""
            except Exception:
                reply = ""
        else:
            reply = input("Confirm? [yes/no]: ")
    finally:
        ui_state.set_state(previous)

    print(f"[confirmation reply: {reply!r}]")
    return interpret_reply(reply)
