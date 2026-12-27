"""Short UI chimes (e.g. the sound played when the wake word is detected).

Generates the tone in code so there's no audio file to ship. Plays through the
shared audio_io output path (so it never fights the voice for the device);
falls back to the built-in Windows beep if that's unavailable.
"""

from __future__ import annotations

SAMPLE_RATE = 44100


def _tone(frequencies, duration=0.12, volume=0.35):
    import numpy as np

    samples = np.zeros(0, dtype="float32")
    for freq in frequencies:
        t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
        wave = np.sin(2 * np.pi * freq * t)
        # Fade in/out so the note doesn't click.
        fade = int(SAMPLE_RATE * 0.01)
        env = np.ones_like(wave)
        env[:fade] = np.linspace(0, 1, fade)
        env[-fade:] = np.linspace(1, 0, fade)
        samples = np.concatenate([samples, (wave * env).astype("float32")])
    return samples * volume


def _play(samples) -> None:
    try:
        from . import audio_io

        audio_io.play_samples(samples, SAMPLE_RATE)
    except Exception:
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_OK)
        except Exception:
            pass  # a missing chime should never break the assistant


def play_listening_chime() -> None:
    """A quick rising two-note chime: she is listening."""
    _play(_tone([660, 880]))


def play_boot_chime() -> None:
    """A rising four-note power-up sequence for startup."""
    _play(_tone([440, 554, 659, 880], duration=0.11, volume=0.30))


def play_reminder_chime() -> None:
    """A three-note attention chime for reminders and alarms."""
    _play(_tone([660, 880, 1100], duration=0.14, volume=0.45))
