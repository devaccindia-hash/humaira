"""Wake-word detection.

Humaira listens with the same Whisper speech model that transcribes commands:
it is the only engine that reliably recognises the name "Humaira", and it only
runs when the voice-activity detector hears speech. It honours the pause/mute
state and the push-to-talk hotkey, and ignores audio captured while Humaira
herself was speaking.

The detector exposes: wait_for_wake() blocks until she is addressed and releases
the mic before returning; take_command() returns a command spoken in the same
breath ("Humaira, open Gmail"); keyword_name describes what she listens for.
"""

from __future__ import annotations

import difflib
import re
import time

# Spellings the speech engine might produce for the spoken name "Humaira".
_HUMAIRA_VARIANTS = (
    "humaira", "humera", "humaria", "hamira", "humair", "homaira",
    "umaira", "humara", "hu mara", "you mara", "who mara", "hoomara", "homera",
    "humaera", "humyra", "hamera",
    # Hindi transcriptions write her name in Devanagari (never "हमारा" = "our").
    "हुमैरा", "हुमेरा", "हुमायरा", "हुमाइरा", "हुमैरो", "उमैरा", "हमैरा", "होमैरा", "हूमैरा", "हुमैर",
)

# Ordinary words that sound close enough to fool the fuzzy match below.
_NOT_HER_NAME = {"human", "humans", "humane", "humanity", "humor", "humour", "humid", "camera", "hammer"}

# How often to look for a microphone again while none is connected.
_MIC_RETRY_SECONDS = 3.0


def _wake_span(text: str):
    """Return (start, end) of the wake word in text, or None."""
    low = text.lower()
    best = None
    for v in _HUMAIRA_VARIANTS:
        p = low.find(v)
        if p != -1 and (best is None or p < best[0]):
            best = (p, p + len(v))
    if best is None:
        for m in re.finditer(r"[a-z']+", low):
            w = m.group()
            if (len(w) >= 4 and w not in _NOT_HER_NAME
                    and difflib.SequenceMatcher(None, w, "humaira").ratio() >= 0.62):
                best = (m.start(), m.end())
                break
    return best


def heard_name_clearly(text: str) -> bool:
    """Her name, spelled one of the known ways — no fuzzy guessing. Used to cut
    her off mid-sentence, where a false alarm is worse than a miss."""
    low = (text or "").lower()
    return any(v in low for v in _HUMAIRA_VARIANTS)


def _heard_wake(text: str) -> bool:
    """True if the text plausibly contains the name 'Humaira'."""
    return _wake_span(text) is not None


def _extract_command(text: str) -> str:
    """If the wake utterance also contains the command ('Humaira, open Gmail'),
    return the part after the wake word; otherwise ''."""
    span = _wake_span(text)
    if span is None:
        return ""
    rest = text[span[1]:]
    return re.sub(r"^[\s,.:;!?\-—]+", "", rest).strip()


# Things Whisper tends to hallucinate on silence/noise — ignore these.
_HALLUCINATIONS = {
    "you", "thank you", "thanks", "bye", "bye.", "the", "yeah", "okay", "ok",
    "uh", "um", "hmm", "so", ".", "...", "thank you.", "you.", "thanks for watching",
    "subtitles by the amara.org community", "thank you for watching", "please subscribe",
    "i'm sorry", "sorry", "hello", "hi", "oh", "yes", "no", "what", "mm", "mhm",
}


# Scripts she is never spoken to in (Cyrillic, Greek, Hebrew, Thai, Japanese,
# Chinese, Korean). Whisper turns background noise into words in these; English,
# Hindi (Devanagari) and Urdu-script transcriptions of Hindi are all kept.
_FOREIGN_SCRIPT = re.compile(r"[Ͱ-ԯ֐-׿฀-๿぀-ヿ一-鿿가-힯]")


def _is_real_command(text: str) -> bool:
    """A genuine spoken command (not a Whisper hallucination or filler)."""
    t = text.strip().lower().strip(".!?")
    if not t or t in _HALLUCINATIONS or _FOREIGN_SCRIPT.search(t):
        return False
    words = t.split()
    # Two+ words, or a single meaningful word like "screenshot".
    return len(words) >= 2 or (len(words) == 1 and len(t) >= 5)


def make_wake_word_detector(settings, stt=None, notify=None):
    """`notify` is an optional callable(str) used to tell the user, out loud,
    when the microphone disappears or comes back."""
    return WhisperWakeWord(settings, stt, notify=notify)


class WhisperWakeWord:
    """Listens with the Whisper model — accurate at the name 'Humaira'.

    Only transcribes when it detects speech, so it stays quiet otherwise. Prints
    what it heard each time, so you can see it working / tune it.
    """

    def __init__(self, settings, stt=None, notify=None):
        if stt is None:
            from .stt import SpeechToText

            stt = SpeechToText(settings)
        self.stt = stt
        self.settings = settings
        self.notify = notify
        self.require_wake = bool(settings.get("wake_word.require_wake", False))
        self.keyword_name = (
            "Humaira" if self.require_wake
            else "any command (say 'Humaira' or just speak)"
        )
        self._pending_command = ""
        self._mic_lost = False

    def _tell(self, text: str) -> None:
        from . import ui_state

        print(f"[wake] {text}")
        ui_state.set_caption(text)
        if self.notify is not None:
            try:
                self.notify(text)
            except Exception:
                pass

    def _handle_missing_mic(self) -> None:
        """No microphone: say so once, then keep looking for one. A mic plugged
        in later is picked up without restarting her."""
        from . import audio_io, hotkeys

        if not self._mic_lost:
            self._mic_lost = True
            self._tell("I can't find a microphone, so I can't hear you. "
                       "Plug one in and I'll pick it up.")
        hotkeys.wake_now.wait(_MIC_RETRY_SECONDS)
        audio_io.refresh_devices()

    def wait_for_wake(self) -> None:
        from . import audio_io, hotkeys, ui_state

        threshold = float(self.settings.get("stt.silence_threshold", 0.012))
        announced_pause = False
        while True:
            # Muted (hotkey or pause_listening tool): don't touch the mic.
            if ui_state.is_paused():
                if not announced_pause:
                    print("[wake] listening paused (Ctrl+Alt+M / Ctrl+Alt+H to resume)")
                    announced_pause = True
                time.sleep(0.2)
                continue
            if announced_pause:
                print("[wake] listening resumed")
                announced_pause = False

            if not audio_io.input_available():
                hotkeys.wake_now.clear()  # nothing to talk into yet
                self._handle_missing_mic()
                continue
            if self._mic_lost:
                self._mic_lost = False
                self._tell("I can hear you again.")

            # She was interrupted with "Humaira, <command>": do that command now.
            from . import interrupt

            carried = interrupt.take_pending_command()
            if carried:
                print(f"[heard while she was talking: {carried}]")
                self._pending_command = carried
                return

            # Push-to-talk hotkey: skip the wake word entirely.
            if hotkeys.wake_now.is_set():
                hotkeys.wake_now.clear()
                self._pending_command = ""
                return

            t0 = time.time()
            # A song or video playing on the PC reaches the mic as well. While
            # one plays, only speech that names her counts as meant for her.
            media_before = audio_io.other_audio_playing()
            audio = audio_io.record_until_silence(
                silence_threshold=threshold,
                silence_duration=0.8,     # let a natural "Humaira, do X" finish
                max_seconds=8,
                require_speech=True,
                speech_detector=self.stt.vad(),
                stop_event=hotkeys.wake_now,
            )
            if hotkeys.wake_now.is_set():
                hotkeys.wake_now.clear()
                self._pending_command = ""
                return
            if audio.size == 0:
                time.sleep(0.2)  # silence, or the mic went away mid-recording
                continue
            if ui_state.spoke_since(t0):
                continue  # that was her own voice (a reply or a reminder), not the user
            if media_before:
                # A song is playing: nearly everything the mic hears is lyrics.
                # Check for her name with the small local model first, so the
                # full speech recognition is not spent on every line of a song.
                try:
                    if not _heard_wake(self.stt.spot(audio[-int(6 * audio_io.SAMPLE_RATE):])):
                        continue
                except Exception:
                    pass
            text = self.stt.transcribe(audio).strip()
            if not text:
                continue
            print(f"[heard: {text}]")
            if _heard_wake(text):
                # Said the command in the same breath ("Humaira, open Gmail").
                self._pending_command = _extract_command(text)
                return
            if media_before or audio_io.other_audio_playing():
                print("[wake] ignored — music or a video is playing; say 'Humaira' first")
                continue
            if not self.require_wake and _is_real_command(text):
                # Wake word optional: act on any clear command.
                self._pending_command = text
                return

    def take_command(self) -> str:
        cmd = self._pending_command
        self._pending_command = ""
        return cmd

    def close(self) -> None:
        pass
