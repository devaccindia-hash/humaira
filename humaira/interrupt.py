"""Voice abort — say "Humaira" while she is talking and she stops at once.

How it works: a shared cancel flag plus a background listener that watches the
mic ONLY while Humaira is THINKING or SPEAKING (the phases where the main loop
isn't itself recording). When it hears her name, it trips the flag and cuts
off her voice instantly (barge-in). Thinking is abandoned at the next safe
checkpoint (between tool steps). If a command follows her name ("Humaira,
open Notepad"), it is kept and carried out next.

The listener never fights another recorder for the microphone: it asks for the
mic without waiting (audio_io.mic_lock) and simply skips the round if a spoken
confirmation or the wake loop already holds it.

Her name must be heard clearly (a known spelling). A fuzzier match also counts
when it comes with a stop word: "stop Humaira", "Humaira ruko". A bare "stop
the music" stays a normal command.
"""

from __future__ import annotations

import threading
import time

_cancel = threading.Event()
_pending_lock = threading.Lock()
_pending_command = ""   # what the user said after her name when cutting in

# Stop words in English + Hindi (romanised). Must be paired with her name.
_STOP_WORDS = (
    "stop", "abort", "cancel", "shut up", "shutup", "quiet", "enough",
    "never mind", "nevermind", "ruko", "ruk", "band karo", "chup", "bas",
)


def request_cancel() -> None:
    _cancel.set()


def is_cancelled() -> bool:
    return _cancel.is_set()


def clear() -> None:
    _cancel.clear()


def take_pending_command() -> str:
    global _pending_command
    with _pending_lock:
        cmd, _pending_command = _pending_command, ""
    return cmd


def is_barge_in(text: str) -> bool:
    """True if this, heard while she is busy, should stop her."""
    from .wake_word import heard_name_clearly

    return heard_name_clearly(text) or is_abort_phrase(text)


def command_after_name(text: str) -> str:
    """The request that came with the interruption, if there was a real one
    ("Humaira, open Notepad" -> "open Notepad"; "Humaira stop" -> "")."""
    from .wake_word import _extract_command, _is_real_command

    from .wake_word import heard_name_clearly

    rest = _extract_command(text)
    low = rest.lower().strip(" .!?,।")
    if heard_name_clearly(low) and len(low.split()) <= 3:
        return ""   # just her name again, not a request
    if not rest or low in _STOP_WORDS or any(low == w + " karo" for w in _STOP_WORDS):
        return ""
    return rest if _is_real_command(rest) else ""


def is_abort_phrase(text: str) -> bool:
    """True only if the text names Humaira AND contains a stop word."""
    from .wake_word import _heard_wake

    t = (text or "").lower()
    if not t or not _heard_wake(t):
        return False
    return any(w in t for w in _STOP_WORDS)


def start_listener(stt, on_abort, stop_event: threading.Event | None = None):
    """Run the abort listener on a daemon thread. `on_abort` is called when a
    stop phrase is heard. Returns the thread."""

    def _loop():
        import numpy as np

        from . import audio_io, ui_state

        tail = np.zeros(0, dtype=np.float32)   # end of the previous slice, so a name cut in two is still heard
        while stop_event is None or not stop_event.is_set():
            state = ui_state.snapshot().get("state")
            # Only listen when the main loop isn't using the mic itself.
            if state not in ("thinking", "speaking"):
                tail = tail[:0]
                time.sleep(0.1)
                continue
            try:
                # Short slices, back to back: her own voice from the speakers
                # never goes quiet, so waiting for a pause would mean waiting
                # for her to finish.
                clip = audio_io.record_until_silence(
                    silence_duration=0.35, max_seconds=1.1, require_speech=False, wait_for_mic=False)
            except Exception:
                time.sleep(0.2)
                continue
            if clip.size == 0:
                time.sleep(0.1)
                continue
            audio = np.concatenate([tail, clip])
            tail = clip[-int(0.6 * audio_io.SAMPLE_RATE):]
            if float(np.sqrt(np.mean(audio ** 2))) < 0.004:
                continue   # silence: nothing to check
            try:
                text = stt.spot(audio)
            except Exception:
                continue
            if ui_state.snapshot().get("state") not in ("thinking", "speaking"):
                continue   # she finished while we were checking
            if is_barge_in(text):
                print(f"[interrupt] she was cut off by: {text!r}")
                global _pending_command
                with _pending_lock:
                    _pending_command = command_after_name(text)
                request_cancel()
                try:
                    on_abort()
                except Exception:
                    pass
                tail = tail[:0]

    thread = threading.Thread(target=_loop, daemon=True)
    thread.start()
    return thread
