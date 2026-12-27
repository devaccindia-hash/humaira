"""Speak a line using ONE of your voice samples, by number.

Usage:
    python scripts/say_voice.py 1                 # voice 1, default line
    python scripts/say_voice.py 2 "hello there"   # voice 2, custom line
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from humaira.config import get_settings  # noqa: E402
from humaira.tts import TextToSpeech  # noqa: E402

DEFAULT_LINE = "Hello, this is your cloned voice. How does this one sound?"


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python scripts/say_voice.py <voice-number> [\"text\"]")
        return
    number = int(sys.argv[1])
    line = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_LINE

    settings = get_settings()
    refs = settings.get("tts.clone_reference")
    if isinstance(refs, str):
        refs = [refs]
    if not refs or number < 1 or number > len(refs):
        print(f"Voice {number} not available; there are {len(refs or [])} samples.")
        return

    ref = refs[number - 1]
    print(f"Playing voice {number}: {ref}")
    tts = TextToSpeech(settings)
    tts.provider = "clone"
    tts.clone_reference = [ref]
    tts.speak(line)
    print("done")


if __name__ == "__main__":
    main()
