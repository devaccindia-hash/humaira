"""Record a short reference clip of your voice for cloning.

Saves a clean mono WAV to assets/my_voice.wav. Speak naturally for ~15-20
seconds — a varied sentence or two works better than one word. Then set
tts.provider: clone in config.yaml.

Usage:
    python scripts/record_voice.py [seconds] [output_path]
"""

from __future__ import annotations

import sys
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 22050  # XTTS works well at this rate for the reference clip
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 18
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else PROJECT_ROOT / "assets" / "my_voice.wav"
    out.parent.mkdir(parents=True, exist_ok=True)

    print(
        "\nA good sample: speak clearly and naturally in a quiet room.\n"
        "Suggested script (say it in your normal voice):\n"
        '  "Hello, this is my voice. I am recording a short sample so my '
        "assistant can learn how I speak. I like clear mornings, good coffee, "
        'and getting things done."\n'
    )
    input(f"Press Enter to start recording for {seconds} seconds...")
    print("Recording... speak now.")

    audio = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="int16")
    sd.wait()
    print("Done recording.")

    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # int16
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio.tobytes())

    peak = int(np.max(np.abs(audio)))
    print(f"\nSaved to {out}")
    if peak < 3000:
        print("Warning: that recording was quite quiet — move closer to the mic and try again.")
    print("Now set 'tts.provider: clone' in config.yaml, then test with:")
    print('  python -m humaira.main --say "Hello, this is my cloned voice."')


if __name__ == "__main__":
    main()
