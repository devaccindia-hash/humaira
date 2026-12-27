"""Create Humaira's voice on ElevenLabs from your recording (instant voice clone).

    python scripts/clone_voice_elevenlabs.py                 # uses assets/voice3.wav
    python scripts/clone_voice_elevenlabs.py path/to/a.wav path/to/b.wav

Needs ELEVENLABS_API_KEY in .env (any paid ElevenLabs plan includes instant
cloning). The clip is normalized first (quiet recordings clone worse). On
success the voice id is written into config.yaml (tts.elevenlabs_voice_id) and
tts.provider is switched to elevenlabs.
"""

from __future__ import annotations

import io
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def normalized_wav(path: Path) -> bytes:
    import numpy as np
    import soundfile as sf

    data, sr = sf.read(str(path))
    if data.ndim > 1:
        data = data.mean(axis=1)
    peak = float(np.abs(data).max() or 1.0)
    data = (data / peak) * 0.9
    buf = io.BytesIO()
    sf.write(buf, data.astype("float32"), sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def main() -> int:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    key = os.environ.get("ELEVENLABS_API_KEY", "")
    if not key:
        print("Add ELEVENLABS_API_KEY to .env first (elevenlabs.io -> Profile -> API keys).")
        return 1
    files = [Path(a) for a in sys.argv[1:]] or [ROOT / "assets" / "voice3.wav"]
    for f in files:
        if not f.exists():
            print(f"Missing: {f}")
            return 1

    import requests

    payload = [("files", (f.name, normalized_wav(f), "audio/wav")) for f in files]
    data = {"name": "Humaira", "description": "Humaira — personal assistant voice",
            "remove_background_noise": "true"}
    print(f"Uploading {len(files)} clip(s) to ElevenLabs...")
    r = requests.post("https://api.elevenlabs.io/v1/voices/add", headers={"xi-api-key": key},
                      data=data, files=payload, timeout=120)
    if r.status_code >= 300:
        print(f"ElevenLabs refused ({r.status_code}): {r.text[:400]}")
        return 1
    voice_id = r.json().get("voice_id", "")
    print(f"Voice created: {voice_id}")

    cfg = ROOT / "config.yaml"
    text = cfg.read_bytes().decode("utf-8").replace("\r\n", "\n")
    text, set_id = re.subn(r'(elevenlabs_voice_id:\s*)"[^"]*"', rf'\1"{voice_id}"', text, count=1)
    # Switch the provider on the first `provider:` line inside the tts: block.
    text, switched = re.subn(r"(?ms)(^tts:\n(?:[ \t]+.*\n|\n)*?[ \t]+provider:[ \t]*)[\w-]+",
                             r"\g<1>elevenlabs", text, count=1)
    if not (set_id and switched):
        print("Could not update config.yaml by itself. Under tts: set\n"
              f'  provider: elevenlabs\n  elevenlabs_voice_id: "{voice_id}"')
        return 1
    cfg.write_bytes(text.encode("utf-8"))
    print("config.yaml updated: tts.provider = elevenlabs. Test with:\n"
          "  python -m humaira.main --say \"Hello, I'm Humaira.\"")
    return 0


if __name__ == "__main__":
    sys.exit(main())
