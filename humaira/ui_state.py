"""Shared state between the assistant loop and her window (the HUD).

Thread-safe: the assistant (background thread) writes; the UI (main thread) reads.
"""

from __future__ import annotations

import threading
import time

_lock = threading.Lock()

# One of: idle | listening | thinking | speaking
_state = "idle"
_caption = ""          # last transcript / reply shown in the window
_caption_secs = 0.0    # > 0: write the caption out over this many seconds (in step with her voice)
_mic_ok = True         # microphone available / last capture worked
_api_ok = True         # a brain is reachable / the last call succeeded
_tts_ok = True         # voice output working
_running = True        # False asks the assistant loop to stop (UI closed)
_paused_until = 0.0    # > now = not listening (mute); inf = until resumed
_speaking_until = 0.0  # her voice was playing until this time (echo guard)
_level = 0.0           # live audio level 0..1 (mic while listening, voice while speaking)
_brain = ""            # name of the brain that answered last (HUD telemetry)
_feeling = ""          # how she feels right now (shown on her face): happy, loving, sad...
_visemes: list = []    # [(offset_s, viseme)] for the audio chunk now playing
_viseme_start = 0.0    # time.time() when that chunk started
_viseme_end = 0.0
_gaze = None           # (x, y) in -1..1 where the user's face is (webcam), or None
_gaze_source = ""


def set_visemes(timeline: list, duration: float) -> None:
    """Called by TTS right before a chunk plays: mouth shapes over time."""
    global _visemes, _viseme_start, _viseme_end
    with _lock:
        _visemes = list(timeline or [])
        _viseme_start = time.time()
        _viseme_end = _viseme_start + max(0.0, duration)


def current_viseme() -> str:
    with _lock:
        now = time.time()
        if not _visemes or now > _viseme_end:
            return "rest"
        off = now - _viseme_start
        cur = "rest"
        for t, v in _visemes:
            if t <= off:
                cur = v
            else:
                break
        return cur


_face: dict = {}       # live head pose + expressions of the user (see eyes.py)


def set_face(face: dict | None) -> None:
    global _face
    with _lock:
        _face = dict(face) if face else {}


def get_face() -> dict:
    with _lock:
        return dict(_face)


def set_gaze(x, y, source: str = "") -> None:
    global _gaze, _gaze_source
    with _lock:
        _gaze = None if x is None else (float(x), float(y))
        _gaze_source = source


def get_gaze():
    with _lock:
        return _gaze, _gaze_source


def set_level(level: float) -> None:
    global _level
    with _lock:
        _level = max(0.0, min(1.0, float(level)))


def set_feeling(feeling: str) -> None:
    global _feeling
    with _lock:
        _feeling = (feeling or "").lower()


def get_feeling() -> str:
    with _lock:
        return _feeling


def set_brain(name: str) -> None:
    global _brain
    with _lock:
        _brain = name or ""


def set_state(state: str) -> None:
    global _state
    with _lock:
        _state = state


def set_caption(text: str) -> None:
    global _caption, _caption_secs
    with _lock:
        _caption = (text or "").strip()
        _caption_secs = 0.0


def set_spoken(text: str, seconds: float) -> None:
    """Her words, to be written on screen over `seconds` — the time the audio
    of this sentence takes — so what you read keeps step with what you hear."""
    global _caption, _caption_secs
    with _lock:
        _caption = "Humaira: " + (text or "").strip()
        _caption_secs = max(0.2, float(seconds))


def set_mic_ok(ok: bool) -> None:
    global _mic_ok
    with _lock:
        _mic_ok = bool(ok)


def set_api_ok(ok: bool) -> None:
    global _api_ok
    with _lock:
        _api_ok = bool(ok)


def set_tts_ok(ok: bool) -> None:
    global _tts_ok
    with _lock:
        _tts_ok = bool(ok)


def request_stop() -> None:
    global _running
    with _lock:
        _running = False


def is_running() -> bool:
    with _lock:
        return _running


# -- pause / mute -----------------------------------------------------------

def pause(seconds: float | None = None) -> None:
    """Stop listening for `seconds` (None = until resumed)."""
    global _paused_until
    with _lock:
        _paused_until = float("inf") if seconds is None else time.time() + max(0.0, seconds)


def resume() -> None:
    global _paused_until
    with _lock:
        _paused_until = 0.0


def is_paused() -> bool:
    with _lock:
        return time.time() < _paused_until


def toggle_pause() -> bool:
    """Flip the mute state; returns True if now paused."""
    if is_paused():
        resume()
        return False
    pause(None)
    return True


# -- echo guard --------------------------------------------------------------

def mark_speaking(active: bool) -> None:
    """Called by TTS around playback so the listening loop can discard audio it
    captured while her own voice was playing (otherwise she'd hear herself)."""
    global _speaking_until
    with _lock:
        _speaking_until = float("inf") if active else time.time()


def spoke_since(t: float) -> bool:
    with _lock:
        return _speaking_until > t


def snapshot() -> dict:
    """Return a consistent copy of all values for one UI frame."""
    with _lock:
        paused = time.time() < _paused_until
        return {
            "state": _state,
            "caption": _caption,
            "caption_secs": _caption_secs,
            "mic_ok": _mic_ok,
            "api_ok": _api_ok,
            "tts_ok": _tts_ok,
            "paused": paused,
            "paused_until": _paused_until if paused else 0.0,
            "level": _level,
            "brain": _brain,
        }
