"""Microphone capture and speaker playback — the ONLY place that touches the
audio device, so every thread goes through the same locks.

Why the locks: PortAudio (behind sounddevice) is not safe to have two threads
opening/closing streams at once, and the old code did exactly that — the
barge-in listener, the wake-word loop, a spoken confirmation and a reminder
chime could all grab the device simultaneously. On Windows that surfaces as
heap-corruption / access-violation crashes (exit codes 0xC0000374 / 0xC0000005)
that Python can't catch. Now:

  * mic_lock      — exactly one recorder at a time (the barge-in listener uses
                    a non-blocking acquire and simply skips if the mic is busy);
  * _device_lock  — stream open/close is serialized across input AND output;
  * play_samples  — all playback (voice, chimes) goes through one persistent
                    output stream per sample rate, written in small chunks so
                    "stop Humaira" cuts it off within ~50 ms.
"""

from __future__ import annotations

import threading

import numpy as np

SAMPLE_RATE = 16000
BLOCK_SECONDS = 0.1

mic_lock = threading.RLock()        # who owns the microphone right now
_device_lock = threading.RLock()    # serializes stream open/close
_playback_lock = threading.RLock()  # one sound at a time (voice vs. chime)
_out_streams: dict[int, object] = {}


def record_until_silence(
    silence_threshold: float = 0.012,
    silence_duration: float = 1.2,
    max_seconds: float = 30.0,
    require_speech: bool = True,
    initial_wait: float = 6.0,
    speech_detector=None,
    stop_event: threading.Event | None = None,
    wait_for_mic: bool = True,
) -> np.ndarray:
    """Record from the default microphone until the speaker goes quiet.

    Returns float32 mono samples at 16 kHz. If `require_speech` and no speech is
    ever heard, returns an empty array after max_seconds (or the initial wait).

    `speech_detector`, if given, is a neural VAD (see vad.SileroVAD) with
    is_speech(block)/reset(); otherwise a simple energy threshold is used.
    `stop_event` ends the recording early (used by the push-to-talk hotkey).
    `wait_for_mic=False` returns immediately (empty) if another thread is
    recording, instead of queueing behind it.
    """
    import sounddevice as sd

    from . import ui_state

    if not mic_lock.acquire(blocking=wait_for_mic, timeout=15 if wait_for_mic else -1):
        return np.array([], dtype="float32")
    try:
        block_size = int(SAMPLE_RATE * BLOCK_SECONDS)
        blocks: list[np.ndarray] = []
        heard_speech = False
        quiet_time = 0.0
        elapsed = 0.0

        if speech_detector is not None:
            try:
                speech_detector.reset()
            except Exception:
                speech_detector = None

        try:
            with _device_lock:
                stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32")
                stream.start()
        except Exception:
            ui_state.set_mic_ok(False)
            return np.array([], dtype="float32")
        ui_state.set_mic_ok(True)

        try:
            while elapsed < max_seconds:
                if stop_event is not None and stop_event.is_set():
                    break
                block, _ = stream.read(block_size)
                block = block.reshape(-1)
                blocks.append(block)
                elapsed += BLOCK_SECONDS

                rms = float(np.sqrt(np.mean(block**2)))
                ui_state.set_level(min(1.0, rms * 9.0))  # feeds the HUD's audio bars
                if speech_detector is not None:
                    try:
                        speaking = speech_detector.is_speech(block)
                    except Exception:
                        speaking = rms >= silence_threshold
                else:
                    speaking = rms >= silence_threshold

                if speaking:
                    heard_speech = True
                    quiet_time = 0.0
                else:
                    quiet_time += BLOCK_SECONDS

                if heard_speech and quiet_time >= silence_duration:
                    break
                if require_speech and not heard_speech and elapsed >= initial_wait:
                    return np.array([], dtype="float32")
        finally:
            with _device_lock:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass

        if require_speech and not heard_speech:
            return np.array([], dtype="float32")
        return np.concatenate(blocks) if blocks else np.array([], dtype="float32")
    finally:
        mic_lock.release()


# ------------------------------------------------------------------- devices --

def input_available() -> bool:
    """True if Windows currently offers a recording device."""
    import sounddevice as sd

    try:
        with _device_lock:
            return bool(sd.query_devices(kind="input"))
    except Exception:
        return False


def refresh_devices() -> None:
    """Make PortAudio look at the hardware again. It reads the device list
    once, when it starts, so a microphone plugged in later stays invisible
    until this runs. Only call it while nothing is recording; it waits for any
    sound that is playing to finish, then reopens the output on demand."""
    import sounddevice as sd

    if not mic_lock.acquire(blocking=False):
        return
    try:
        with _playback_lock, _device_lock:
            for rate in list(_out_streams):
                st = _out_streams.pop(rate)
                try:
                    st.close()
                except Exception:
                    pass
            try:
                sd._terminate()
                sd._initialize()
            except Exception:
                pass
    finally:
        mic_lock.release()


def other_audio_playing(threshold: float = 0.01) -> bool:
    """True if some OTHER program is making sound right now (a song, a video).
    The microphone hears that too, so the listener uses this to tell a lyric
    from a request. False if it cannot be determined."""
    import os

    try:
        import comtypes
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

        comtypes.CoInitialize()
        try:
            me = os.getpid()
            for session in AudioUtilities.GetAllSessions():
                if session.Process is None or session.Process.pid == me:
                    continue
                meter = session._ctl.QueryInterface(IAudioMeterInformation)
                if meter.GetPeakValue() > threshold:
                    return True
        finally:
            comtypes.CoUninitialize()
    except Exception:
        pass
    return False


# ------------------------------------------------------------------ playback --

def _get_out_stream(samplerate: int):
    import sounddevice as sd

    st = _out_streams.get(samplerate)
    if st is not None and getattr(st, "active", False):
        return st
    with _device_lock:
        if st is not None:
            try:
                st.close()
            except Exception:
                pass
        st = sd.OutputStream(samplerate=samplerate, channels=1, dtype="float32")
        st.start()
        _out_streams[samplerate] = st
    return st


def play_samples(samples, samplerate: int, cancel=None, chunk_seconds: float = 0.05) -> bool:
    """Play float32 mono samples. Blocks until done. `cancel` is a zero-arg
    callable checked between chunks; returning True stops playback at once.
    Returns True if it played to the end, False if cancelled."""
    data = np.asarray(samples, dtype=np.float32).reshape(-1)
    if data.size == 0:
        return True
    chunk = max(256, int(samplerate * chunk_seconds))
    with _playback_lock:
        for attempt in range(2):
            try:
                st = _get_out_stream(samplerate)
                for i in range(0, data.size, chunk):
                    if cancel is not None and cancel():
                        try:
                            st.abort()      # drop what's buffered
                            st.start()
                        except Exception:
                            _drop_stream(samplerate)
                        return False
                    piece = data[i:i + chunk]
                    try:
                        from . import ui_state

                        ui_state.set_level(min(1.0, float(np.sqrt(np.mean(piece**2))) * 4.0))
                    except Exception:
                        pass
                    st.write(piece)
                return True
            except Exception:
                _drop_stream(samplerate)  # device changed / stream died — reopen once
                if attempt == 1:
                    raise
    return True


def _drop_stream(samplerate: int) -> None:
    with _device_lock:
        st = _out_streams.pop(samplerate, None)
        if st is not None:
            try:
                st.close()
            except Exception:
                pass


def stop_playback() -> None:
    """Best-effort: abort whatever is currently playing (the chunk loop in
    play_samples also checks its cancel callback, so this is belt-and-braces)."""
    with _device_lock:
        for st in list(_out_streams.values()):
            try:
                st.abort()
                st.start()
            except Exception:
                pass
