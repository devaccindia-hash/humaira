"""Text-to-speech.

Providers, chosen by tts.provider in config.yaml:
  kokoro_clone — HER voice: Kokoro speech re-voiced into the timbre of the clip
                 in tts.voice_sample by a local OpenVoice converter. Default.
  elevenlabs   — her voice cloned in the cloud (needs ELEVENLABS_API_KEY)
  kokoro       — Kokoro-82M stock neural voice (local, English + Hindi)
  edge         — Microsoft neural voices (online, no key)
  pyttsx3      — Windows SAPI (offline, robotic; last-resort fallback)

speak() tries the chosen provider, then falls through the others, so a voice
failure (or being offline) never leaves her silent. All playback goes through
audio_io.play_samples, so a reminder firing mid-sentence queues politely
instead of crashing the audio device, and "stop Humaira" cuts audio instantly.
"""

from __future__ import annotations

import asyncio
import os
import queue
import re
import tempfile
import threading
import time
from pathlib import Path

from .config import PROJECT_ROOT


class _Utterance:
    """One queued thing to say; `done` is set once it has been played or skipped."""

    __slots__ = ("text", "done")

    def __init__(self, text: str):
        self.text = text
        self.done = threading.Event()

# Devanagari block — presence of these characters means the text is Hindi.
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
# Things that read badly aloud: markdown bullets/emphasis, URLs, emoji.
_MD_NOISE = re.compile(r"(\*\*|__|`|^#+\s*|^\s*[-*•]\s+|^\s*\d+[.)]\s+)", re.MULTILINE)
_URL = re.compile(r"https?://\S+")
_EMOJI = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U00002B00-\U00002BFF"
    "\U0000FE0F\U0000200D\U00002190-\U000021FF\U00002700-\U000027BF]+"
)


def clean_for_speech(text: str) -> str:
    """Strip markdown, URLs and emoji so the voice doesn't read symbols aloud."""
    text = _MD_NOISE.sub("", text or "")
    text = _URL.sub("a link", text)
    text = _EMOJI.sub(" ", text)
    return " ".join(text.split())


_URDU_SCRIPT = re.compile(r"[\u0600-\u06FF]")
# Hindi written in English letters ("tum kaise ho"). Two of these in a short
# sentence, or a fifth of its words, mark it as Hinglish rather than English.
_HINGLISH = set("""hai hain ho hoon hun tha thi the tum tumhe tumhara tumhari aap main mein mai mujhe mera meri mere
    nahi nahin kya kyu kyun kyon kaise kaisa kaisi kab kahan kaun aur bhi toh to hi ko ka ki ke se par ne ye yeh
    wo woh is us ab abhi aaj kal bahut bohot accha acha achha theek thik haan han ji na naa mat bas phir fir chalo aao
    jao karo kar raha rahi rahe gaya gayi gaye liye saath sath baat din raat neend ghar kaam khana pani thoda
    zara zaroor zaroori shukriya dil pyaar yaad lo le lena dena do diya kuch sab ek agar lekin magar kyunki
    hoga hogi hua hui hue apna apni apne itna itni utna jab tab yahan wahan idhar udhar suno dekho baitho""".split())


# Arabic phrases she uses, written in English letters by the brain. A voice
# reads "Wa alaikum" as "W. A. alaikum" unless it is given the sounds, so for
# SPEAKING they are respelled (the caption keeps the original).
_SAY = [(re.compile(p, re.IGNORECASE), hi) for p, hi in (
    (r"\bwa[\s-]*alaikum[\s-]*(us|as)[\s-]*salaa?m\b", "वअलैकुम अस्सलाम"),
    (r"\bas+alaa?m[ou]?[\s-]*alaikum\b", "अस्सलामु अलैकुम"),
    (r"\bsalaa?m[\s-]*alaikum\b", "सलाम अलैकुम"),
    (r"\bin[\s-]*sha[' ’-]*allah\b", "इंशाअल्लाह"), (r"\bma[\s-]*sha[' ’-]*allah\b", "माशाअल्लाह"),
    (r"\bal[\s-]*hamdu?[\s-]*lillah\b", "अल्हम्दुलिल्लाह"), (r"\bsubhan[\s-]*allah\b", "सुब्हानअल्लाह"),
    (r"\bbismillah\b", "बिस्मिल्लाह"), (r"\ballah[\s-]*hafiz\b", "अल्लाह हाफ़िज़"),
    (r"\bkhuda[\s-]*hafiz\b", "ख़ुदा हाफ़िज़"), (r"\bjumm?a[\s-]*mubarak\b", "जुम्मा मुबारक"),
    (r"\beid[\s-]*mubarak\b", "ईद मुबारक"), (r"\bameen\b", "आमीन"), (r"\bmister[\s-]*ji\b", "मिस्टर जी"),
)]
_HAS_ARABIC_PHRASE = re.compile("|".join(p.pattern for p, _ in _SAY[:-1]), re.IGNORECASE)


def for_speaking(text: str, language: str) -> str:
    """`text` as it should be handed to the voice of `language`."""
    if language == "hi":
        for pattern, hindi in _SAY:
            text = pattern.sub(hindi, text)
    return text


def language_of(text: str) -> str:
    """Which language a sentence should be SPOKEN in: "ur" (Urdu script),
    "hi" (Devanagari, or Hindi written in English letters) or "en"."""
    if _URDU_SCRIPT.search(text or ""):
        return "ur"
    if _DEVANAGARI.search(text or ""):
        return "hi"
    if _HAS_ARABIC_PHRASE.search(text or ""):
        return "hi"   # the Hindi voice says salam, insha'Allah... properly, and reads English words too
    words = re.findall(r"[a-z']+", (text or "").lower())
    hits = sum(w in _HINGLISH for w in words)
    return "hi" if hits >= 2 and hits >= len(words) * 0.2 else "en"


# How her feeling colours her voice: (pace, pitch shift in Hz for the Hindi
# voice). Tender and sad lines are slower and lower; happy ones quicker and
# brighter. Kept subtle — a change of a few percent is what a person does.
_DELIVERY = {
    "loving": (0.93, -2), "missing": (0.90, -4), "sad": (0.88, -6), "concerned": (0.94, -3),
    "calm": (0.96, 0), "thoughtful": (0.94, -1), "shy": (0.95, 2), "curious": (1.02, 4),
    "happy": (1.03, 4), "proud": (1.02, 2), "playful": (1.06, 6), "excited": (1.09, 9),
}


def _delivery() -> tuple[float, int]:
    from . import ui_state

    return _DELIVERY.get(ui_state.get_feeling(), (1.0, 0))


class TextToSpeech:
    def __init__(self, settings):
        self.provider = settings.get("tts.provider", "kokoro")
        self.voice = settings.get("tts.voice", "en-US-AriaNeural")
        self.rate = settings.get("tts.rate", "+0%")
        self.voice_sample = settings.get("tts.voice_sample", "assets/voice3.wav")
        self.kokoro_voice = settings.get("tts.kokoro_voice", "af_heart")
        self.kokoro_voice_hi = settings.get("tts.kokoro_voice_hi", "hf_alpha")
        # Hindi: Kokoro's Hindi is stiff and stumbles on English words inside a
        # Hindi sentence. A natural online Hindi voice supplies the words and
        # rhythm instead (her timbre is still applied on top); Kokoro's Hindi
        # voice takes over when offline.
        self.hindi_source = settings.get("tts.hindi_source", "edge")
        self.edge_voice_hi = settings.get("tts.edge_voice_hi", "hi-IN-SwaraNeural")
        self.edge_voice_en = settings.get("tts.edge_voice_en", "en-IN-NeerjaNeural")   # English until Kokoro has loaded
        self.edge_voice_ur = settings.get("tts.edge_voice_ur", "ur-PK-UzmaNeural")     # Urdu, Pakistani accent
        self.english_source = settings.get("tts.english_source", "edge")
        self._last_voice = ""
        self._kokoro_model = None
        self._quick_ready = False
        self._edge_down_until = 0.0
        self.kokoro_speed = float(settings.get("tts.kokoro_speed", 1.0))
        self.clone_strength = float(settings.get("tts.clone_strength", 0.3))
        self._clone = None          # (converter, sample_rate) once loaded
        self._device = "cpu"        # where the converter runs (cuda when torch has it)
        self._clone_se: dict = {}   # "tgt" and "src_<voice>" speaker embeddings
        self.eleven_voice_id = (settings.get("tts.elevenlabs_voice_id") or "").strip()
        self.eleven_model = settings.get("tts.elevenlabs_model", "eleven_flash_v2_5")
        self.eleven_settings = settings.get("tts.elevenlabs_settings") or {}
        self._mixer_ready = False
        self._kokoro = {}  # lang_code -> KPipeline
        self._lock = threading.RLock()  # one utterance at a time, from any thread
        self._load_lock = threading.RLock()  # models load once even if two threads ask
        # Speech pipeline: sentences queue up, one thread synthesizes (Kokoro +
        # her timbre) while another plays — so the NEXT sentence is being made
        # while the current one is heard, instead of a ~2 s pause before each.
        self._synth_q: queue.Queue = queue.Queue()
        self._play_q: queue.Queue = queue.Queue(maxsize=8)
        self._cv = threading.Condition()
        self._pending = 0           # utterances queued but not yet finished
        self._workers_started = False

    # -- public API -------------------------------------------------------------

    def speak(self, text: str) -> None:
        """Say `text` and return when it has been heard (queued behind anything
        already speaking, so voices never overlap)."""
        utt = self.speak_async(text)
        if utt is not None:
            utt.done.wait()

    def speak_async(self, text: str):
        """Queue `text` to be spoken and return at once. Returns the utterance
        (with a `done` event) or None if there was nothing to say."""
        text = clean_for_speech(text)
        if not text:
            return None
        self._ensure_workers()
        utt = _Utterance(text)
        with self._cv:
            self._pending += 1
        self._synth_q.put(utt)
        return utt

    def drain(self, timeout: float | None = None) -> None:
        """Block until everything queued so far has been spoken (or skipped)."""
        with self._cv:
            self._cv.wait_for(lambda: self._pending == 0, timeout=timeout)

    # -- the pipeline -------------------------------------------------------------

    def _ensure_workers(self) -> None:
        with self._load_lock:
            if self._workers_started:
                return
            self._workers_started = True
            threading.Thread(target=self._synth_loop, daemon=True, name="tts-synth").start()
            threading.Thread(target=self._play_loop, daemon=True, name="tts-play").start()

    def _finish(self, utt, spoke_ok: bool) -> None:
        from . import ui_state

        utt.done.set()
        with self._cv:
            self._pending -= 1
            idle = self._pending <= 0
            self._cv.notify_all()
        if spoke_ok:
            ui_state.set_tts_ok(True)
        if idle:
            ui_state.mark_speaking(False)

    def _synth_loop(self) -> None:
        """Turn each queued utterance into audio chunks for the player. The
        local engines (kokoro_clone / kokoro) are synthesized here so the next
        sentence is ready while the previous one plays; any other engine
        (ElevenLabs, edge, pyttsx3) is handed to the player as a unit."""
        from . import interrupt

        while True:
            utt = self._synth_q.get()
            produced = False
            try:
                if interrupt.is_cancelled():
                    continue
                engines = self._provider_order()
                for i, (name, fn) in enumerate(engines):
                    if name in ("kokoro_clone", "kokoro"):
                        try:
                            gen = (self._synth_kokoro_clone(utt.text) if name == "kokoro_clone"
                                   else self._synth_kokoro(utt.text))
                            for phonemes, out, sr in gen:
                                self._play_q.put(("audio", utt, phonemes, out, sr))
                                produced = True
                            break
                        except Exception as e:
                            if produced:
                                break  # part of it was already said; don't repeat in another voice
                            print(f"[tts] {name} voice failed ({e}); trying the next voice.")
                            continue
                    self._play_q.put(("engines", utt, engines[i:]))
                    produced = True
                    break
            except Exception as e:
                print(f"[tts] synthesis error: {e}")
            finally:
                self._play_q.put(("end", utt, produced))

    def _play_loop(self) -> None:
        from . import audio_io, interrupt, ui_state
        from .avatar import phonemes_to_timeline

        shown = None   # the utterance whose words are on screen
        while True:
            item = self._play_q.get()
            kind, utt = item[0], item[1]
            try:
                if kind == "audio":
                    _, _, phonemes, out, sr = item
                    if interrupt.is_cancelled():
                        continue
                    ui_state.mark_speaking(True)
                    duration = float(len(out)) / sr
                    try:
                        ui_state.set_visemes(phonemes_to_timeline(phonemes, duration), duration)
                    except Exception:
                        pass
                    if utt is not shown:
                        # Her words appear as she says them: this sentence is
                        # written out over the time its audio takes to play.
                        shown = utt
                        ui_state.set_spoken(utt.text, duration)
                    if not audio_io.play_samples(out, sr, cancel=interrupt.is_cancelled):
                        interrupt.request_cancel()
                    ui_state.set_visemes([], 0.0)
                elif kind == "engines":
                    _, _, engines = item
                    ui_state.mark_speaking(True)
                    ui_state.set_spoken(utt.text, max(1.5, len(utt.text) / 14.0))
                    ok = False
                    for name, fn in engines:
                        if interrupt.is_cancelled():
                            break
                        try:
                            fn(utt.text)
                            ok = True
                            break
                        except Exception as e:
                            print(f"[tts] {name} voice failed ({e}); trying the next voice.")
                    if not ok and not interrupt.is_cancelled():
                        ui_state.set_tts_ok(False)
                        print("[tts] could not speak with any voice.")
                elif kind == "end":
                    self._finish(utt, bool(item[2]))
            except Exception as e:
                print(f"[tts] playback error: {e}")
                if kind == "end":
                    self._finish(utt, False)

    def _provider_order(self):
        """The provider to use, then sensible fallbacks (so she's never silent)."""
        engines = {
            "kokoro": self._speak_kokoro,
            "elevenlabs": self._speak_elevenlabs,
            "edge": self._speak_edge,
            "pyttsx3": self._speak_pyttsx3,
        }
        engines["kokoro_clone"] = self._speak_kokoro_clone
        if self.provider == "elevenlabs":
            seq = ["elevenlabs", "kokoro_clone", "kokoro", "edge", "pyttsx3"]
        elif self.provider == "kokoro_clone":
            seq = ["kokoro_clone", "kokoro", "edge", "pyttsx3"]
        elif self.provider == "edge":
            seq = ["edge", "kokoro", "pyttsx3"]
        elif self.provider == "pyttsx3":
            seq = ["pyttsx3", "kokoro"]
        else:  # kokoro (default): natural offline first, edge if it can't load
            seq = ["kokoro", "edge", "pyttsx3"]
        return [(s, engines[s]) for s in seq]

    # -- kokoro: natural LOCAL neural voice, English + Hindi, streamed ---------

    def _get_kokoro(self, lang_code: str):
        if lang_code not in self._kokoro:
            with self._load_lock:
                if lang_code not in self._kokoro:
                    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                    from kokoro import KModel, KPipeline

                    repo = "hexgrad/Kokoro-82M"
                    if self._kokoro_model is None:
                        # One copy of the model for both languages; and when
                        # it is already on disk, load it without asking the
                        # internet first (that check costs seconds at start-up).
                        try:
                            self._kokoro_model = self._offline(lambda: KModel(repo_id=repo))
                        except Exception:
                            self._kokoro_model = KModel(repo_id=repo)
                        import torch

                        self._kokoro_model = self._kokoro_model.to("cuda" if torch.cuda.is_available() else "cpu").eval()
                    self._kokoro[lang_code] = KPipeline(lang_code=lang_code, repo_id=repo, model=self._kokoro_model)
        return self._kokoro[lang_code]

    @staticmethod
    def _offline(load):
        """Run `load` with the Hugging Face hub in offline mode (files already cached)."""
        before = os.environ.get("HF_HUB_OFFLINE")
        os.environ["HF_HUB_OFFLINE"] = "1"
        try:
            import huggingface_hub.constants as hub

            was, hub.HF_HUB_OFFLINE = hub.HF_HUB_OFFLINE, True
        except Exception:
            hub = None
        try:
            return load()
        finally:
            if hub is not None:
                hub.HF_HUB_OFFLINE = was
            if before is None:
                os.environ.pop("HF_HUB_OFFLINE", None)
            else:
                os.environ["HF_HUB_OFFLINE"] = before

    def _kokoro_ready(self, lang_code: str = "a") -> bool:
        return lang_code in self._kokoro

    def warmup_kokoro(self) -> None:
        """Preload the model(s) so the first reply doesn't wait. Best effort.
        Both languages are warmed (she answers in Hindi as often as English),
        so the first Hindi line doesn't pay a few seconds of model loading."""
        # Fastest first: her timbre converter and the online voices need only a
        # few seconds, so she can greet you while the local voice (Kokoro,
        # the slow part of start-up) is still loading behind it.
        try:
            if self.provider == "kokoro_clone":
                self._get_clone()
                if self.hindi_source == "edge":
                    self._clone_source_se("edge:" + self.edge_voice_hi, "edge")
                    self._clone_source_se("edge:" + self.edge_voice_en, "edge-en")
                    self._clone_source_se("edge:" + self.edge_voice_ur, "edge-ur")
                    self._quick_ready = True
        except Exception as e:
            print(f"[tts] quick voice preload skipped ({e}).")
        try:
            self._get_kokoro("a")
            if self.provider == "kokoro_clone":
                self._clone_source_se(self.kokoro_voice, "a")
        except Exception as e:
            print(f"[tts] voice preload skipped ({e}).")
            return
        try:
            self._get_kokoro("h")
            if self.provider == "kokoro_clone":
                self._clone_source_se(self.kokoro_voice_hi, "h")
        except Exception as e:
            print(f"[tts] Hindi voice preload skipped ({e}).")

    # -- kokoro_clone: Kokoro speech re-voiced into HER timbre (OpenVoice, local) --

    def _get_clone(self):
        """Load the OpenVoice tone-colour converter + her speaker embedding."""
        if self._clone is not None:
            return self._clone
        with self._load_lock:
            if self._clone is not None:
                return self._clone
            return self._load_clone()

    def _resolve_references(self) -> list[str]:
        refs = self.voice_sample
        if isinstance(refs, str):
            refs = [refs]
        resolved = []
        for r in refs:
            p = Path(r)
            if not p.is_absolute():
                p = PROJECT_ROOT / p
            if not p.exists():
                raise FileNotFoundError(f"voice sample not found at {p} (tts.voice_sample)")
            resolved.append(str(p))
        if not resolved:
            raise FileNotFoundError("no voice sample configured in tts.voice_sample")
        return resolved

    def _load_clone(self):
        import torch

        import openvoice_cli.api as api

        # Leave a couple of cores free so the HUD and the mic stay smooth while she speaks.
        torch.set_num_threads(max(1, min(8, (os.cpu_count() or 4) - 2)))
        ckpt_dir = os.path.join(os.path.dirname(api.__file__), "checkpoints", "converter")
        if not os.path.exists(os.path.join(ckpt_dir, "checkpoint.pth")):
            from openvoice_cli.downloader import download_checkpoint

            print("[tts] downloading the voice converter (one time)...")
            os.makedirs(ckpt_dir, exist_ok=True)
            download_checkpoint(ckpt_dir)
        self._device = "cuda" if torch.cuda.is_available() else "cpu"
        conv = api.ToneColorConverter(os.path.join(ckpt_dir, "config.json"), device=self._device)
        conv.load_ckpt(os.path.join(ckpt_dir, "checkpoint.pth"))
        sr = int(conv.hps.data.sampling_rate)

        refs = self._resolve_references()
        se_path = PROJECT_ROOT / "assets" / "models" / "humaira_voice_se.pt"
        try:
            self._clone_se = dict(torch.load(str(se_path)))
        except Exception:
            self._clone_se = {}
        ref_key = "tgt:" + "|".join(os.path.basename(r) for r in refs)
        if ref_key not in self._clone_se:
            self._clone_se = {k: v for k, v in self._clone_se.items() if not k.startswith("tgt")}
            self._clone_se[ref_key] = conv.extract_se(refs).cpu()
            self._save_se(se_path)
        self._clone_se["tgt"] = self._clone_se[ref_key]
        self._clone = (conv, sr)
        print(f"[tts] her voice is ready on {self._device.upper()} "
              f"(cloned from {', '.join(os.path.basename(r) for r in refs)}).")
        return self._clone

    def _save_se(self, path) -> None:
        import torch

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            torch.save({k: v for k, v in self._clone_se.items() if k != "tgt"}, str(path))
        except Exception:
            pass

    def _clone_source_se(self, voice: str, lang_code: str):
        """Speaker embedding of the Kokoro voice we convert FROM (cached)."""
        key = f"src:{voice}"
        if key in self._clone_se:
            return self._clone_se[key]
        with self._load_lock:
            if key in self._clone_se:
                return self._clone_se[key]
            return self._compute_source_se(voice, lang_code, key)

    def _edge_audio(self, text: str, voice: str | None = None):
        """Speech for `text` from an online voice: float32 mono at 24 kHz."""
        import io

        import edge_tts
        import librosa
        import soundfile as sf

        pace, pitch = _delivery()
        rate = f"{round((pace - 1) * 100):+d}%"

        async def fetch() -> bytes:
            buf = b""
            async for chunk in edge_tts.Communicate(text, voice or self.edge_voice_hi, rate=rate,
                                                    pitch=f"{pitch:+d}Hz").stream():
                if chunk["type"] == "audio":
                    buf += chunk["data"]
            return buf

        mp3 = asyncio.run(asyncio.wait_for(fetch(), timeout=12))
        if not mp3:
            raise RuntimeError("the online Hindi voice returned no audio")
        data, sr = sf.read(io.BytesIO(mp3), dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        return data if sr == 24000 else librosa.resample(data, orig_sr=sr, target_sr=24000)

    def _compute_source_se(self, voice: str, lang_code: str, key: str):
        import numpy as np
        import soundfile as sf

        conv, sr = self._get_clone()
        calib = ("Hello, I'm here with you. The quick brown fox jumps over the lazy dog. "
                 "How was your day today? Let's take a moment and breathe.")
        if lang_code in ("h", "edge"):
            calib = "नमस्ते, मैं यहीं हूँ। आज आपका दिन कैसा रहा? थोड़ा आराम कर लो।"
        if lang_code == "edge-ur":
            calib = "السلام علیکم، میں یہیں ہوں۔ آج آپ کا دن کیسا رہا؟ تھوڑا آرام کر لو۔"
        if lang_code.startswith("edge"):
            audio = self._edge_audio(calib, voice.split(":", 1)[1])
        else:
            chunks = [a for _, _, a in self._get_kokoro(lang_code)(calib, voice=voice)]
            audio = np.concatenate([c.detach().cpu().numpy() if hasattr(c, "detach") else np.asarray(c) for c in chunks])
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            sf.write(tmp_path, audio, 24000)
            self._clone_se[key] = conv.extract_se([tmp_path]).cpu()
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        self._save_se(PROJECT_ROOT / "assets" / "models" / "humaira_voice_se.pt")
        return self._clone_se[key]

    def _convert_to_her(self, audio24k, src_se):
        """In-memory OpenVoice conversion (no temp files, no watermark pass)."""
        import librosa
        import torch
        from openvoice_cli.mel_processing import spectrogram_torch

        conv, sr = self._get_clone()
        hps = conv.hps
        y = librosa.resample(audio24k.astype("float32"), orig_sr=24000, target_sr=sr)
        dev = self._device
        y = torch.from_numpy(y).float().unsqueeze(0).to(dev)
        with torch.no_grad():
            spec = spectrogram_torch(y, hps.data.filter_length, sr, hps.data.hop_length, hps.data.win_length, center=False)
            out = conv.model.voice_conversion(spec, torch.LongTensor([spec.size(-1)]).to(dev),
                                              sid_src=src_se.to(dev), sid_tgt=self._clone_se["tgt"].to(dev),
                                              tau=self.clone_strength)[0][0, 0].float().cpu().numpy()
        return out, sr

    def _synth_kokoro_clone(self, text: str):
        """Yield (phonemes, samples, sample_rate) per chunk: Kokoro speech
        re-voiced into her timbre. Pure synthesis — the player thread plays."""
        import numpy as np

        from . import interrupt

        # Each sentence is spoken in the accent of its own language: Urdu by
        # a Pakistani Urdu voice, Hindi and Hinglish by a Hindi voice, English
        # by the English one — and all of them re-voiced into her timbre.
        spoken = language_of(text)
        hindi = spoken != "en"
        online = self.hindi_source == "edge" and time.time() >= self._edge_down_until
        # English too comes from the South Asian English voice, so that she is
        # one person in every language (tts.english_source: kokoro = the local
        # American-accented voice instead; it is also the offline fallback).
        if online and (hindi or self.english_source == "edge" or not self._kokoro_ready("a")):
            try:
                voice, kind = {"ur": (self.edge_voice_ur, "edge-ur"), "hi": (self.edge_voice_hi, "edge"),
                               "en": (self.edge_voice_en, "edge-en")}[spoken]
                if voice != self._last_voice:
                    self._last_voice = voice
                    print(f"[voice] {spoken}: {voice}")
                audio = self._edge_audio(for_speaking(text, spoken), voice)
                out, sr = self._convert_to_her(audio, self._clone_source_se("edge:" + voice, kind))
                yield self._phonemes(text), out, sr
                return
            except Exception as e:
                # Offline or the service is down: use the local Hindi voice, and
                # don't make every sentence wait on it for the next few minutes.
                self._edge_down_until = time.time() + 300
                print(f"[tts] online Hindi voice unavailable ({type(e).__name__}); using the local one.")
        lang = "h" if hindi else "a"
        voice = self.kokoro_voice_hi if hindi else self.kokoro_voice
        pipeline = self._get_kokoro(lang)
        src_se = self._clone_source_se(voice, lang)
        for _, phonemes, audio in pipeline(text, voice=voice, speed=self.kokoro_speed * _delivery()[0]):
            if interrupt.is_cancelled():
                return
            data = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
            try:
                out, sr = self._convert_to_her(data, src_se)
            except Exception as e:
                print(f"[tts] conversion failed ({e}); using the stock voice for this line.")
                out, sr = data, 24000
            yield str(phonemes or ""), out, sr

    def _synth_kokoro(self, text: str):
        """Yield (phonemes, samples, 24000) per chunk from the stock Kokoro voice."""
        import numpy as np

        from . import interrupt

        hindi = bool(_DEVANAGARI.search(text))
        pipeline = self._get_kokoro("h" if hindi else "a")
        voice = self.kokoro_voice_hi if hindi else self.kokoro_voice
        for _, phonemes, audio in pipeline(text, voice=voice, speed=self.kokoro_speed):
            if interrupt.is_cancelled():
                return
            data = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
            yield str(phonemes or ""), data, 24000

    def _play_chunks(self, chunks) -> None:
        """Play synthesized chunks in this thread (used by the engine fallback
        path; the normal path goes through the pipeline)."""
        from . import audio_io, interrupt, ui_state
        from .avatar import phonemes_to_timeline

        for phonemes, out, sr in chunks:
            if interrupt.is_cancelled():
                break
            duration = float(len(out)) / sr
            try:
                ui_state.set_visemes(phonemes_to_timeline(phonemes, duration), duration)
            except Exception:
                pass
            if not audio_io.play_samples(out, sr, cancel=interrupt.is_cancelled):
                interrupt.request_cancel()
                break
        ui_state.set_visemes([], 0.0)

    def _speak_kokoro_clone(self, text: str) -> None:
        self._play_chunks(self._synth_kokoro_clone(text))

    def _speak_kokoro(self, text: str) -> None:
        self._play_chunks(self._synth_kokoro(text))

    def _phonemes(self, text: str) -> str:
        """Phonemes for lip-sync from Kokoro's G2P (works even when another
        engine produces the audio). Falls back to the raw text."""
        try:
            hindi = bool(_DEVANAGARI.search(text))
            if not self._kokoro_ready("h" if hindi else "a"):
                return text   # still loading: her lips follow the letters instead
            pipeline = self._get_kokoro("h" if hindi else "a")
            ps, _ = pipeline.g2p(text)
            return ps or text
        except Exception:
            return text

    # -- elevenlabs: HER voice, cloned in the cloud (needs ELEVENLABS_API_KEY) --

    def _speak_elevenlabs(self, text: str) -> None:
        import json
        import urllib.request

        import numpy as np

        from . import audio_io, interrupt, ui_state
        from .avatar import phonemes_to_timeline

        key = os.environ.get("ELEVENLABS_API_KEY", "")
        if not key or not self.eleven_voice_id:
            raise RuntimeError("ElevenLabs not set up (ELEVENLABS_API_KEY + tts.elevenlabs_voice_id)")
        settings = {"stability": 0.45, "similarity_boost": 0.85, "style": 0.25, "use_speaker_boost": True}
        settings.update({k: v for k, v in (self.eleven_settings or {}).items() if k in settings})
        body = json.dumps({"text": text, "model_id": self.eleven_model, "voice_settings": settings}).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.eleven_voice_id}?output_format=pcm_24000",
            data=body, method="POST",
            headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "application/octet-stream"},
        )
        with urllib.request.urlopen(req, timeout=40) as resp:
            pcm = resp.read()
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        if audio.size == 0:
            raise RuntimeError("ElevenLabs returned no audio")
        duration = audio.size / 24000.0
        try:
            ui_state.set_visemes(phonemes_to_timeline(self._phonemes(text), duration), duration)
        except Exception:
            pass
        if interrupt.is_cancelled():
            return
        audio_io.play_samples(audio, 24000, cancel=interrupt.is_cancelled)
        ui_state.set_visemes([], 0.0)

    # -- edge-tts (online, natural voice) ------------------------------------

    def _speak_edge(self, text: str) -> None:
        import edge_tts

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            mp3_path = Path(tmp.name)
        try:
            communicate = edge_tts.Communicate(text, self.voice, rate=self.rate)
            asyncio.run(communicate.save(str(mp3_path)))
            self._play_file(mp3_path)
        finally:
            try:
                mp3_path.unlink()
            except OSError:
                pass

    def _play_file(self, path: Path) -> None:
        import pygame

        from . import interrupt

        if not self._mixer_ready:
            pygame.mixer.init()
            self._mixer_ready = True
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            if interrupt.is_cancelled():  # "stop Humaira" — barge-in
                pygame.mixer.music.stop()
                break
            time.sleep(0.05)
        pygame.mixer.music.unload()

    def stop(self) -> None:
        """Cut off any audio currently playing (used by voice abort)."""
        try:
            from . import audio_io

            audio_io.stop_playback()
        except Exception:
            pass
        try:
            import pygame

            if self._mixer_ready:
                pygame.mixer.music.stop()
        except Exception:
            pass

    # -- pyttsx3 / Windows SAPI (offline fallback) ----------------------------

    def _speak_pyttsx3(self, text: str) -> None:
        import pyttsx3

        engine = pyttsx3.init()
        engine.say(text)
        engine.runAndWait()
        engine.stop()
