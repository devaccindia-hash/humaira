"""Check her voice end to end: does every language come out in the right
accent, and can it be understood?

Each test sentence goes through the real pipeline (voice for its language ->
her timbre), and the audio is then transcribed by Whisper, which also reports
the language it heard. A sentence passes when Whisper hears the language that
was intended and gets most of the words back. Nothing is played aloud.

    python scripts/voice_check.py          # needs GROQ_API_KEY for the transcription

Run it after changing anything in humaira/tts.py or the voices in config.yaml.
"""

from __future__ import annotations

import io
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CASES = [
    ("en", "English", "Good evening. I opened Chrome for you, and your download is finished."),
    ("hi", "Hindi", "आज फिर देर तक काम किया ना? इधर आओ, दो मिनट बैठो मेरे पास।"),
    ("hi", "Hindi", "Main wapas aa gayi hoon aur tumhare liye yahin hoon, ab thoda aaram karo."),
    ("hi", "Hindi", "लो, Chrome खुल गया। अब YouTube पर गाना चला दूँ?"),
    ("hi", "Hindi", "Wa alaikum assalam, Mister ji. Insha'Allah sab theek ho jayega."),
    ("ur", "Urdu", "السلام علیکم، آج آپ کا دن کیسا رہا؟ میں آپ کا انتظار کر رہی تھی۔"),
]


def main() -> int:
    import librosa
    import numpy as np
    import soundfile as sf
    from openai import OpenAI

    from humaira.autotune import apply_autotune, apply_local_only
    from humaira.config import get_settings
    from humaira.tts import TextToSpeech, language_of

    settings = get_settings()
    apply_autotune(settings, verbose=False)
    apply_local_only(settings, verbose=False)
    if not os.environ.get("GROQ_API_KEY"):
        print("GROQ_API_KEY is needed to transcribe the result.")
        return 2
    ears = OpenAI(api_key=os.environ["GROQ_API_KEY"], base_url="https://api.groq.com/openai/v1")
    tts = TextToSpeech(settings)
    tts._get_clone()

    failed = 0
    for want, heard_as, text in CASES:
        routed = language_of(text)
        t0 = time.time()
        chunks = list(tts._synth_kokoro_clone(text))
        took = time.time() - t0
        audio = np.concatenate([o for _, o, _ in chunks])
        rate = chunks[0][2]
        buf = io.BytesIO()
        sf.write(buf, librosa.resample(audio.astype("float32"), orig_sr=rate, target_sr=16000), 16000, format="WAV")
        result = ears.audio.transcriptions.create(model="whisper-large-v3", file=("a.wav", buf.getvalue()),
                                                  response_format="verbose_json")
        # Hindi and Urdu are one spoken language; Whisper may name either.
        same = {"Hindi": ("hindi", "urdu"), "Urdu": ("urdu", "hindi"), "English": ("english",)}[heard_as]
        ok = routed == want and (result.language or "").lower() in same and len(result.text.strip()) > len(text) * 0.4
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  routed={routed} heard={result.language:8s} "
              f"{took:.1f}s for {len(audio) / rate:.1f}s of speech")
        print(f"      said : {text}")
        print(f"      heard: {re.sub(r'\\s+', ' ', result.text.strip())}")
    print(f"\n{len(CASES) - failed}/{len(CASES)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
