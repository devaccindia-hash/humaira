"""Startup self-check — surface problems before Humaira goes live.

Verifies the mic, internet, the brain chain, the offline brain, speech
recognition and her voice, then prints a clear report. It is ALWAYS non-fatal: nothing here can stop
her from starting (that's the whole point — she must never stop). It just tells
you up front what works and what's degraded, instead of failing at first use.

It also primes the HUD status dots (mic / API / voice) so they're accurate the
moment the window appears.
"""

from __future__ import annotations

import os
import socket

from . import ui_state

OK, WARN, FAIL = "OK", "WARN", "FAIL"
_ICON = {OK: "[ OK ]", WARN: "[WARN]", FAIL: "[FAIL]"}


def _internet_ok(host: str = "api.groq.com", port: int = 443, timeout: float = 3.0) -> bool:
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


def _ollama_tags(base_url: str) -> list[str] | None:
    """Installed model names, or None if the Ollama server isn't reachable."""
    try:
        import json
        import urllib.request

        url = base_url.rstrip("/").replace("/v1", "") + "/api/tags"
        with urllib.request.urlopen(url, timeout=2) as r:
            return [m.get("name", "") for m in json.loads(r.read().decode()).get("models", [])]
    except Exception:
        return None


def _has_model(installed: list[str], want: str) -> bool:
    base = want.split(":")[0]
    return any(n == want or n.split(":")[0] == base for n in installed)


def _reachable(spec: dict) -> str | None:
    """None if the brain's endpoint answers with this key, else why not."""
    try:
        if spec.get("provider") == "anthropic":
            import anthropic

            anthropic.Anthropic(timeout=6, max_retries=0).models.list(limit=1)
        else:
            from openai import OpenAI

            OpenAI(api_key=os.environ.get(spec.get("api_key_env") or "", ""),
                   base_url=spec.get("base_url") or None, timeout=6, max_retries=0).models.list()
        return None
    except Exception as e:
        return f"{type(e).__name__}: {str(e)[:120]}"


def _module(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def run_healthcheck(settings, verbose: bool = True) -> list[tuple[str, str, str]]:
    from .llm.base import OLLAMA_URL, brain_key_env

    results: list[tuple[str, str, str]] = []

    def add(level, name, detail):
        results.append((level, name, detail))

    online = _internet_ok()

    # --- Microphone (only critical in voice modes) -----------------------------
    voice_mode = settings.get("app.mode", "text") in ("wake_word", "push_to_talk")
    try:
        import sounddevice as sd

        info = sd.query_devices(kind="input")
        name = info.get("name", "input device") if isinstance(info, dict) else "input device"
        ui_state.set_mic_ok(True)
        add(OK, "Microphone", f"ready ({name})")
    except Exception:
        ui_state.set_mic_ok(False)
        add(FAIL if voice_mode else WARN, "Microphone",
            "Windows has no recording device — plug in a microphone (she picks it up "
            "without a restart) or enable one in Settings > System > Sound > Input.")

    # --- Internet --------------------------------------------------------------
    add(OK if online else WARN, "Internet",
        "reachable" if online else "offline — only the local brain and voices will work")

    # --- Brain chain -----------------------------------------------------------
    brains = settings.get("llm.brains") or []
    cloud, no_key, has_local = [], [], False
    for b in brains:
        env = brain_key_env(b)
        if env is None:
            has_local = True
        elif os.environ.get(env):
            cloud.append(b)
        else:
            no_key.append(f"{b.get('name')} ({env})")
    if not brains:
        add(FAIL, "Brains", "config.yaml has no llm.brains")
    elif settings.get("local_only", False):
        add(OK, "Brains (cloud)", "not used — local-only mode")
    elif not cloud:
        add(WARN if has_local else FAIL, "Brains (cloud)", "no API key in .env — add GROQ_API_KEY (free)")
    else:
        names = ", ".join(b.get("name", "?") for b in cloud)
        extra = f"; skipped, no key: {', '.join(no_key)}" if no_key else ""
        if not online:
            add(WARN, "Brains (cloud)", f"offline — {names} unreachable{extra}")
        else:
            # Probe the first brain: it answers nearly every turn.
            why = _reachable(cloud[0])
            first = cloud[0].get("name", "?")
            if why is None:
                add(OK, "Brains (cloud)", f"{len(cloud)} with keys: {names} — {first} answers{extra}")
            else:
                add(WARN if len(cloud) > 1 or has_local else FAIL, "Brains (cloud)",
                    f"{first} did not answer ({why}); the others take over: {names}{extra}")
    ui_state.set_api_ok((bool(cloud) and online) or bool(settings.get("local_only", False)))

    # --- Offline brain + vision (Ollama) --------------------------------------
    vfb = settings.get("vision.fallback", {}) or {}
    if has_local or vfb.get("enabled"):
        installed = _ollama_tags(settings.get("llm.ollama_base_url", OLLAMA_URL))
        if installed is None:
            add(WARN, "Brain (offline)", "Ollama is not running, so there is no offline brain "
                                         "(install from ollama.com, then: ollama pull llama3.2:3b)")
        else:
            if has_local:
                want = settings.get("llm.ollama_model", "llama3.2:3b")
                add(OK if _has_model(installed, want) else WARN, "Brain (offline)",
                    f"Ollama up, {want} ready" if _has_model(installed, want)
                    else f"Ollama up but {want} not pulled (ollama pull {want})")
            if vfb.get("enabled"):
                vm = vfb.get("model", "gemma3:4b")
                add(OK if _has_model(installed, vm) else WARN, "Vision (offline)",
                    f"{vm} ready" if _has_model(installed, vm)
                    else f"{vm} not pulled (ollama pull {vm})")

    # --- Speech-to-text engine -------------------------------------------------
    has_local_stt = _module("faster_whisper")
    if settings.get("stt.engine", "groq") == "groq":
        stt_key = os.environ.get(settings.get("stt.api_key_env", "GROQ_API_KEY"), "")
        if stt_key and online:
            add(OK, "Ears (STT)", "Groq cloud Whisper"
                + ("" if has_local_stt else " (no offline fallback: faster-whisper not installed)"))
        else:
            add(WARN if has_local_stt else FAIL, "Ears (STT)",
                "cloud Whisper unavailable — " + ("using local Whisper" if has_local_stt
                                                  else "and faster-whisper is not installed"))
    else:
        add(OK if has_local_stt else FAIL, "Ears (STT)",
            f"local Whisper '{settings.get('stt.model_size')}' on {settings.get('stt.device', 'cpu')}"
            if has_local_stt else "faster-whisper is not installed")

    # --- Voice (TTS) -----------------------------------------------------------
    tts_provider = settings.get("tts.provider", "kokoro_clone")
    needs = {
        "kokoro_clone": ["kokoro", "torch", "openvoice_cli"],
        "kokoro": ["kokoro", "torch"],
        "edge": ["edge_tts"],
        "pyttsx3": ["pyttsx3"],
        "elevenlabs": [],
    }.get(tts_provider, [])
    missing = [m for m in needs if not _module(m)]
    problem = ""
    if missing:
        problem = f"missing packages: {', '.join(missing)}"
    elif tts_provider == "kokoro_clone":
        from .config import PROJECT_ROOT

        sample = settings.get("tts.voice_sample", "assets/voice3.wav")
        samples = [sample] if isinstance(sample, str) else list(sample or [])
        gone = [x for x in samples if not (PROJECT_ROOT / x).exists()]
        if gone or not samples:
            problem = f"voice sample not found: {', '.join(gone) or 'tts.voice_sample is empty'}"
    elif tts_provider == "elevenlabs" and not (
            os.environ.get("ELEVENLABS_API_KEY") and settings.get("tts.elevenlabs_voice_id")):
        problem = "ELEVENLABS_API_KEY or tts.elevenlabs_voice_id not set"
    if problem:
        add(WARN, "Voice (TTS)", f"{tts_provider}: {problem}; she will fall back to another voice")
    else:
        add(OK, "Voice (TTS)", f"{tts_provider} ready")
    ui_state.set_tts_ok(True)  # tts.py falls back by itself, so she is never silent

    # --- Optional integrations (never fatal) -----------------------------------
    if not os.environ.get(settings.get("smtp.password_env", "SMTP_PASSWORD"), ""):
        add(WARN, "Email send", "SMTP password not set — sending disabled (draft mode)")
    if not os.environ.get(settings.get("email.password_env", "EMAIL_PASSWORD"), ""):
        add(WARN, "Email read", "EMAIL_PASSWORD not set — inbox reading disabled")

    if verbose:
        print("\n[health] Startup self-check:")
        for level, name, detail in results:
            print(f"  {_ICON[level]} {name}: {detail}")
        n_fail = sum(1 for r in results if r[0] == FAIL)
        n_warn = sum(1 for r in results if r[0] == WARN)
        n_ok = sum(1 for r in results if r[0] == OK)
        verdict = "all systems go" if (n_fail == 0 and n_warn == 0) else \
                  "degraded but running" if n_fail == 0 else "running with issues"
        print(f"[health] {n_ok} OK, {n_warn} warning(s), {n_fail} failure(s) — {verdict}. "
              "Humaira is going live.\n")

    return results
