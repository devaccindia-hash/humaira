"""Neural voice-activity detection (Silero VAD).

Replaces the crude "did the volume drop?" energy test with a small neural model
that actually knows speech from noise. Result: she stops listening at the right
moment (fewer cut-offs mid-sentence, fewer false triggers from background noise),
which makes turn-taking faster and more reliable.

Falls back silently to energy detection if the model can't load.
"""

from __future__ import annotations

import numpy as np

_WINDOW = 512  # samples Silero expects per step at 16 kHz


class SileroVAD:
    def __init__(self, threshold: float = 0.5):
        import torch
        from silero_vad import load_silero_vad

        self._torch = torch
        self.model = load_silero_vad()
        self.threshold = float(threshold)
        self._buf = np.array([], dtype=np.float32)

    def reset(self) -> None:
        self._buf = np.array([], dtype=np.float32)
        try:
            self.model.reset_states()
        except Exception:
            pass

    def _prob(self, block: np.ndarray) -> float:
        """Max speech probability across the complete 512-sample windows in the
        buffered stream (blocks arrive at 0.1 s = 1600 samples, so we re-chunk)."""
        self._buf = np.concatenate([self._buf, block.astype(np.float32).reshape(-1)])
        best = 0.0
        while len(self._buf) >= _WINDOW:
            frame = self._buf[:_WINDOW]
            self._buf = self._buf[_WINDOW:]
            p = self.model(self._torch.from_numpy(frame), 16000).item()
            best = max(best, p)
        return best

    def is_speech(self, block: np.ndarray) -> bool:
        return self._prob(block) >= self.threshold


_singleton: SileroVAD | None = None
_failed = False


def get_vad(threshold: float = 0.5) -> SileroVAD | None:
    """Shared Silero VAD instance, or None if it can't be loaded (→ energy VAD)."""
    global _singleton, _failed
    if _failed:
        return None
    if _singleton is None:
        try:
            _singleton = SileroVAD(threshold)
            print("[vad] Silero neural VAD ready.")
        except Exception as e:
            _failed = True
            print(f"[vad] Silero VAD unavailable ({e}); using energy detection.")
            return None
    return _singleton
