"""Speak the same line cloned from each reference sample, one at a time,
so you can compare which of your voice samples sounds best.

Usage:
    python scripts/compare_voices.py ["custom line to speak"]
"""

from __future__ import annotations

import sys
from pathlib import Path

# Make the humaira package importable when run as a script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from humaira.config import get_settings  # noqa: E402
from humaira.tts import TextToSpeech  # noqa: E402

LINE = "Hello, this is your cloned voice speaking. How does this one sound?"


def main() -> None:
    line = sys.argv[1] if len(sys.argv) > 1 else LINE
    settings = get_settings()

    refs = settings.get("tts.clone_reference")
    if isinstance(refs, str):
        refs = [refs]
    if not refs:
        print("No samples configured in tts.clone_reference.")
        return

    # One TextToSpeech instance so the XTTS model loads only once.
    tts = TextToSpeech(settings)
    tts.provider = "clone"

    for i, ref in enumerate(refs, start=1):
        print(f"\n=== Sample {i}: {ref} ===")
        tts.clone_reference = [ref]           # clone from just this sample
        tts.speak(f"Sample {i}. {line}")

    print("\nDone. To use one specific sample, set tts.clone_reference in "
          "config.yaml to that single file.")


if __name__ == "__main__":
    main()
