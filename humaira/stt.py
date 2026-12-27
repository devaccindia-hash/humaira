"""Speech-to-text.

Two engines (stt.engine in config.yaml):
  groq   — default. Groq's cloud Whisper (whisper-large-v3): very fast
           and far more accurate than a local CPU model, free with the Groq key.
  local  — faster-whisper on the GPU or CPU (offline; audio never leaves the
           PC), used automatically as a fallback if the cloud call fails.
"""

from __future__ import annotations

import io
import os
import wave

import numpy as np

from . import audio_io


# Whisper reports the language by name; these are the ones worth telling apart.
_LANGUAGE_CODES = {"english": "en", "hindi": "hi", "urdu": "ur", "en": "en", "hi": "hi", "ur": "ur"}


class SpeechToText:
    def __init__(self, settings):
        self.settings = settings
        self.engine = settings.get("stt.engine", "groq")
        # cloud (groq) config
        self.groq_model = settings.get("stt.groq_model", "whisper-large-v3")
        self.groq_base_url = settings.get("stt.groq_base_url", "https://api.groq.com/openai/v1")
        self.groq_key_env = settings.get("stt.api_key_env", "GROQ_API_KEY")
        # Languages the user speaks. Whisper guesses the language of every clip,
        # and on a short or noisy one it guesses wildly (Icelandic, Spanish...).
        self.languages = [str(x).lower() for x in (settings.get("stt.languages") or ["en", "hi"])]
        # local (faster-whisper) config
        self.model_size = settings.get("stt.model_size", "base")
        self.device = settings.get("stt.device", "cpu")
        self.compute_type = settings.get("stt.compute_type", "int8")
        self.cpu_threads = int(settings.get("stt.cpu_threads", 4))
        # recording config
        self.silence_threshold = float(settings.get("stt.silence_threshold", 0.012))
        self.silence_duration = float(settings.get("stt.silence_duration", 0.7))
        self.max_record_seconds = float(settings.get("stt.max_record_seconds", 30))
        self.vad_engine = settings.get("stt.vad", "silero")
        self.vad_threshold = float(settings.get("stt.vad_threshold", 0.5))
        self._model = None
        self._spotter = None   # small local model that listens for her name while she talks
        self.name_confidence = float(settings.get("stt.name_confidence", 0.07))
        self._groq = None

    def vad(self):
        """Shared neural VAD (or None to use energy detection)."""
        if self.vad_engine != "silero":
            return None
        from .vad import get_vad

        return get_vad(self.vad_threshold)

    # -- cloud (Groq Whisper) — fast + accurate --------------------------------

    def _groq_client(self):
        if self._groq is None:
            from openai import OpenAI

            self._groq = OpenAI(
                api_key=os.environ.get(self.groq_key_env, ""),
                base_url=self.groq_base_url,
            )
        return self._groq

    @staticmethod
    def _to_wav_bytes(audio: np.ndarray) -> bytes:
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(pcm.tobytes())
        return buf.getvalue()

    def _transcribe_groq(self, audio: np.ndarray, language: str | None = None) -> str:
        client = self._groq_client()
        wav = self._to_wav_bytes(audio)
        extra = {"language": language} if language else {}
        result = client.audio.transcriptions.create(
            model=self.groq_model, file=("audio.wav", wav), response_format="verbose_json", **extra)
        text = (getattr(result, "text", "") or "").strip()
        if not text or self._is_noise(result):
            return ""
        if language:
            return text
        heard = _LANGUAGE_CODES.get((getattr(result, "language", "") or "").lower(), "")
        if heard in self.languages:
            return text
        # Urdu is Hindi to the ear: ask again for Devanagari. Anything else was
        # a wrong guess: ask again in the user's main language.
        retry = "hi" if heard == "ur" and "hi" in self.languages else self.languages[0]
        return self._transcribe_groq(audio, language=retry)

    @staticmethod
    def _is_noise(result) -> bool:
        """Whisper writes a fluent sentence even for a fan or a keyboard, but
        it also reports how unsure it was. Drop clips it marks as probably not
        speech, or that it could only guess at."""
        segments = getattr(result, "segments", None) or []
        if not segments:
            return False

        def field(seg, name, default):
            value = seg.get(name) if isinstance(seg, dict) else getattr(seg, name, None)
            return default if value is None else float(value)

        no_speech = max(field(s, "no_speech_prob", 0.0) for s in segments)
        confidence = sum(field(s, "avg_logprob", 0.0) for s in segments) / len(segments)
        return (no_speech > 0.6 and confidence < -0.5) or confidence < -1.2

    def warmup(self) -> None:
        """Open the TLS connection ahead of time (send a tiny silent clip) so the
        FIRST real command doesn't pay the ~7s cold-start handshake."""
        if self.engine != "groq":
            return
        try:
            silent = np.zeros(1600, dtype=np.float32)  # 0.1s of silence @16kHz
            self._transcribe_groq(silent)
        except Exception:
            pass  # best-effort; the real call will still work / fall back

    # -- local (faster-whisper) — offline fallback -----------------------------

    @staticmethod
    def _expose_cuda_libs() -> None:
        """The local Whisper engine needs cuBLAS/cuDNN. A CUDA build of torch
        ships them in its own folder; put that folder on the DLL search path."""
        import importlib.util

        try:
            spec = importlib.util.find_spec("torch")
            lib = os.path.join(os.path.dirname(spec.origin), "lib") if spec and spec.origin else ""
            if lib and os.path.isdir(lib) and lib not in os.environ.get("PATH", ""):
                os.environ["PATH"] = lib + os.pathsep + os.environ.get("PATH", "")
                os.add_dll_directory(lib)
        except Exception:
            pass

    @property
    def model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            if self.device != "cpu":
                self._expose_cuda_libs()

            print(f"[stt] loading local whisper model '{self.model_size}' on {self.device}...")
            try:
                self._model = WhisperModel(self.model_size, device=self.device,
                                           compute_type=self.compute_type, cpu_threads=self.cpu_threads)
            except Exception as e:
                if self.device == "cpu":
                    raise
                self._use_cpu(e)
                self._model = WhisperModel(self.model_size, device="cpu", compute_type="int8",
                                           cpu_threads=self.cpu_threads)
        return self._model

    def _use_cpu(self, reason: Exception) -> None:
        print(f"[stt] GPU speech recognition unavailable ({reason}); using the CPU.")
        self.device, self.compute_type, self._model = "cpu", "int8", None

    def spot(self, audio: np.ndarray) -> str:
        """Quick local transcription of a short clip, tuned to catch her name.
        Used while she is talking, to hear "Humaira" over her own voice: it
        must be fast, must not use the internet (dozens of clips a minute),
        and need not get anything but the name right."""
        if self._spotter is None and self.engine == "local" and self._model is not None:
            self._spotter = self._model   # local-only mode: one Whisper model does both jobs
        if self._spotter is None:
            from faster_whisper import WhisperModel

            try:
                if self.device != "cpu":
                    self._expose_cuda_libs()
                self._spotter = WhisperModel("small", device=self.device, compute_type=self.compute_type,
                                             cpu_threads=self.cpu_threads)
                self._spot_once(np.zeros(8000, dtype=np.float32))   # proves the GPU libraries load
            except Exception:
                self._spotter = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)
        return self._spot_once(audio)

    def _spot_once(self, audio: np.ndarray) -> str:
        """Returns what was heard, or "" when her name appears but the model
        was only guessing. Whisper is primed with her name so that it can pick
        it out from under her own voice; the price is that it sometimes writes
        the name when nobody said it — always with a very low word confidence,
        which is how the two are told apart (measured: guesses <= 0.04, real
        ones mostly 0.07-0.35)."""
        from .wake_word import heard_name_clearly

        segments, _ = self._spotter.transcribe(audio, language="en", beam_size=1, initial_prompt="Humaira?",
                                               condition_on_previous_text=False, vad_filter=False,
                                               word_timestamps=True)
        words, best = [], None
        for seg in segments:
            words.append(seg.text.strip())
            for w in (seg.words or []):
                if heard_name_clearly(w.word):
                    best = max(best or 0.0, float(w.probability))
        if best is not None and best < self.name_confidence:
            return ""
        text = " ".join(words).strip()
        # Her name three or more times in under two seconds, and nothing else,
        # is the model echoing its own hint ("Humaira? Humaira? Humaira?") — it
        # showed up in the live log exactly so, twice. A person calling her
        # says it once or twice.
        said = text.replace("?", " ").replace(",", " ").replace(".", " ").replace("!", " ").split()
        if len(said) >= 3 and all(heard_name_clearly(w) for w in said):
            return ""
        return text

    def _transcribe_local(self, audio: np.ndarray) -> str:
        try:
            segments, _ = self._local(audio)
            return " ".join(seg.text.strip() for seg in segments).strip()
        except Exception as e:
            # The GPU libraries (cuBLAS/cuDNN) are only loaded at the first
            # transcription, so a broken GPU setup shows up here, not at load.
            if self.device == "cpu":
                raise
            self._use_cpu(e)
            segments, _ = self._local(audio)
            return " ".join(seg.text.strip() for seg in segments).strip()

    def _local(self, audio: np.ndarray):
        """Local transcription, kept to the user's languages as well."""
        segments, info = self.model.transcribe(audio, vad_filter=True, beam_size=1)
        if getattr(info, "language", None) in self.languages:
            return segments, info
        return self.model.transcribe(audio, vad_filter=True, beam_size=1, language=self.languages[0])

    # -- public ----------------------------------------------------------------

    def transcribe(self, audio: np.ndarray) -> str:
        if audio.size == 0:
            return ""
        if self.engine == "groq":
            try:
                return self._transcribe_groq(audio)
            except Exception as e:
                print(f"[stt] cloud transcription failed ({e}); using local model.")
        try:
            return self._transcribe_local(audio)
        except Exception as e:
            # Never crash the listen loop — return empty so she keeps listening.
            from . import resilience

            resilience.log_error("stt.transcribe", e)
            print(f"[stt] transcription unavailable ({e}); ignoring this utterance.")
            return ""

    def listen(self, max_seconds: float | None = None) -> str:
        """Record from the mic until silence, then transcribe."""
        audio = audio_io.record_until_silence(
            silence_threshold=self.silence_threshold,
            silence_duration=self.silence_duration,
            max_seconds=max_seconds or self.max_record_seconds,
            speech_detector=self.vad(),
        )
        return self.transcribe(audio)
