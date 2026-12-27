"""Hardware auto-tuning — Humaira adapts to whatever PC she runs on.

At startup she detects the CPU, GPU, RAM, and which local (Ollama) models are
installed, sorts the machine into a tier, and sets every heavy option to what
that machine can actually carry:

  * high — discrete NVIDIA GPU, or lots of RAM + cores: GPU-accelerated local
           STT, her cloned voice, full-res local vision, bigger local models;
  * mid  — a normal laptop/desktop (8-24 GB, no NVIDIA GPU): her cloned voice
           on the CPU, neural VAD, small local models, downscaled local vision;
  * low  — old or small machines (< 8 GB RAM or <= 2 cores): online edge voice
           (offline Windows voice as fallback), energy VAD, tiny local STT, no local
           LLM/vision (the cloud brains still work), smaller 20 fps HUD.

Toggle with `auto_tune: true|false` at the top of config.yaml. When on, these
choices OVERRIDE the matching config values in memory (config.yaml is untouched).
Any value you hard-set in config.yaml that auto-tune doesn't manage is preserved.
"""

from __future__ import annotations

import os
import shutil
import subprocess


# ---------------------------------------------------------------- detection ---

def _detect_gpu() -> dict:
    """Return {name, cuda, accel, vram_gb}. `accel`/`cuda` True only for an
    NVIDIA GPU we can actually accelerate local ML on."""
    smi = shutil.which("nvidia-smi")
    if smi:
        try:
            out = subprocess.run(
                [smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5,
            )
            line = (out.stdout or "").strip().splitlines()
            if out.returncode == 0 and line:
                name, mem = (p.strip() for p in line[0].split(","))
                return {"name": name, "cuda": True, "accel": True, "vram_gb": float(mem) / 1024}
        except Exception:
            pass
    return {"name": _gpu_name(), "cuda": False, "accel": False, "vram_gb": 0.0}


def _gpu_name() -> str:
    """Best-effort primary display-adapter name (Windows registry, instant)."""
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0000",
        )
        try:
            return winreg.QueryValueEx(key, "DriverDesc")[0]
        finally:
            winreg.CloseKey(key)
    except Exception:
        return "integrated GPU / CPU"


def _ram_gb() -> float:
    try:
        import psutil

        return psutil.virtual_memory().total / 1e9
    except Exception:
        return 8.0


def _free_ram_gb() -> float:
    try:
        import psutil

        return psutil.virtual_memory().available / 1e9
    except Exception:
        return 4.0


def _ollama_models(base_url: str) -> list[str]:
    """Names of locally installed Ollama models (empty list if Ollama is off)."""
    try:
        import json
        import urllib.request

        url = base_url.rstrip("/").replace("/v1", "") + "/api/tags"
        with urllib.request.urlopen(url, timeout=2) as r:
            data = json.loads(r.read().decode())
        return [m.get("name", "") for m in data.get("models", [])]
    except Exception:
        return []


def _whisper_cuda() -> bool:
    """True if the local Whisper engine (CTranslate2) can see a CUDA GPU. An
    NVIDIA card alone is not enough — the installed build must support it."""
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _has_module(name: str) -> bool:
    import importlib.util

    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def detect_system(settings) -> dict:
    base = settings.get("llm.ollama_base_url", "http://127.0.0.1:11434/v1")
    return {
        "cpu_count": os.cpu_count() or 4,
        "ram_gb": _ram_gb(),
        "free_ram_gb": _free_ram_gb(),
        "gpu": _detect_gpu(),
        "ollama_models": _ollama_models(base),
        "has_kokoro": _has_module("kokoro"),
        "has_torch": _has_module("torch"),
        "has_silero": _has_module("silero_vad"),
    }


def tier_of(spec: dict) -> str:
    gpu, ram, cpu = spec["gpu"], spec["ram_gb"], spec["cpu_count"]
    if gpu["accel"] or (ram >= 24 and cpu >= 8):
        return "high"
    if ram < 7.5 or cpu <= 2:
        return "low"
    return "mid"


# ------------------------------------------------------------- model picking --

def _pick(installed: list[str], preferences: list[str]) -> str | None:
    """First preference that is installed (prefix match, ignoring the :tag)."""
    for pref in preferences:
        for name in installed:
            if name == pref or name.startswith(pref + ":") or name.split(":")[0] == pref:
                return name
    return None


def _best_llm(spec: dict, tier: str) -> str | None:
    installed = spec["ollama_models"]
    if tier == "high":  # strong machine: prefer larger, higher-quality tool-capable models
        prefs = ["humaira-brain", "qwen3.5:9b", "qwen3:8b", "llama3.1:8b", "qwen2.5:7b", "qwen2.5:14b", "mistral-nemo",
                 "llama3.2:3b", "qwen2.5:3b", "llama3.1", "qwen2.5", "llama3.2",
                 "qwen2.5:1.5b-instruct"]
    else:               # lean machine: prefer smaller, snappier models
        prefs = ["humaira-brain", "qwen3:4b", "llama3.2:3b", "qwen2.5:3b", "qwen2.5:1.5b-instruct", "llama3.2",
                 "qwen2.5", "llama3.1:8b"]
    return _pick(installed, prefs)


def _best_vision(spec: dict, tier: str) -> str | None:
    installed = spec["ollama_models"]
    if tier == "high":
        prefs = ["llama3.2-vision", "llava:13b", "gemma3:12b", "llava", "gemma3:4b", "gemma3"]
    else:
        # CPU: gemma3 actually emits click actions; moondream only describes images.
        prefs = ["gemma3:4b", "gemma3", "llava", "llama3.2-vision"]
    return _pick(installed, prefs)


# --------------------------------------------------------------- local only ---

def apply_local_only(settings, verbose: bool = True) -> bool:
    """`local_only: true` in config.yaml: what she thinks, hears and sees
    never leaves this PC. Her brain is the Ollama model, her ears the local
    Whisper, her eyes the same local model. (Tools
    that are about the internet — web search, weather, YouTube — still use it.)
    Returns True if the mode is on."""
    if not settings.get("local_only", False):
        return False
    brains = [b for b in (settings.get("llm.brains") or []) if b.get("provider") == "ollama"]
    settings.set("llm.brains", brains or [{"name": "local-ollama", "provider": "ollama"}])
    settings.set("stt.engine", "local")
    settings.set("llm.tool_routing", "fixed")   # same tools every turn, so the local model's memory of them is reused
    # Her Hindi and Urdu accents come from online voices (tts.hindi_source: edge):
    # there is no local voice that speaks them well. Set it to "kokoro" in
    # config.yaml to keep even that on this PC.
    if settings.get("tts.provider") in ("elevenlabs", "edge"):
        settings.set("tts.provider", "kokoro_clone")
    settings.set("vision.api_key_env", "")          # no cloud eyes
    settings.set("vision.backup", {})
    settings.set("vision.fallback.enabled", True)
    # Her local brain can read pictures too, so it is also her eyes: one model
    # in the GPU's memory instead of two.
    settings.set("vision.fallback.model", settings.get("llm.ollama_model") or "humaira-brain")
    settings.set("vision.fallback.image_scale", 0.5)
    if verbose:
        print("[local] local-only mode: brain, ears, voice and eyes all run on this PC")
    return True


# ------------------------------------------------------------------- tuning ---

def apply_autotune(settings, verbose: bool = True) -> dict:
    """Detect hardware and override settings for maximum capability. Returns the
    detected spec. Only overrides keys it manages; everything else is untouched."""
    if not settings.get("auto_tune", True):
        return {}

    spec = detect_system(settings)
    gpu, cpu, ram = spec["gpu"], spec["cpu_count"], spec["ram_gb"]
    accel = gpu["accel"]
    tier = tier_of(spec)
    spec["tier"] = tier
    notes: list[str] = []

    def apply(path, value, why):
        if settings.get(path) != value:
            settings.set(path, value)
            notes.append(f"{path} = {value}  ({why})")

    # 1) Local STT: threads to match the CPU; GPU acceleration + bigger model if available.
    apply("stt.cpu_threads", max(1, min(cpu, 8)), f"{cpu} CPU cores")
    if accel and _whisper_cuda():
        apply("stt.device", "cuda", f"{gpu['name']}")
        apply("stt.compute_type", "float16", "GPU accel")
        apply("stt.model_size", "large-v3-turbo" if gpu["vram_gb"] >= 8 else "small",
              "the GPU can run an accurate local model")
    elif tier == "low":
        apply("stt.device", "cpu", "no GPU")
        apply("stt.compute_type", "int8", "CPU")
        apply("stt.model_size", "tiny", "small machine — fastest local fallback")
        apply("stt.cpu_threads", max(1, min(cpu, 4)), "leave CPU for the rest")
    else:
        apply("stt.device", "cpu", "no NVIDIA GPU")
        apply("stt.compute_type", "int8", "CPU")
        apply("stt.model_size", "base", "fast local fallback on CPU")

    # 2) Turn-taking: the neural VAD needs torch; small machines use energy detection.
    if tier == "low" or not (spec["has_torch"] and spec["has_silero"]):
        apply("stt.vad", "energy", "no torch/silero, or small machine")
    else:
        apply("stt.vad", "silero", "neural VAD available")

    # 3) Voice: her cloned voice needs torch + the converter; small machines
    #    use the online edge voice (the Windows voice takes over offline).
    provider = settings.get("tts.provider", "kokoro_clone")
    kokoro_ok = tier != "low" and spec["has_kokoro"] and spec["has_torch"]
    if provider == "kokoro_clone" and not (kokoro_ok and _has_module("openvoice_cli")):
        apply("tts.provider", "kokoro" if kokoro_ok else "edge",
              "her cloned voice needs torch + openvoice on a mid/high machine")
    elif provider == "kokoro" and not kokoro_ok:
        apply("tts.provider", "edge", "Kokoro needs ~1 GB RAM + torch; using the light online voice")

    # 4) Offline brain: pick the best installed Ollama model.
    llm = _best_llm(spec, tier)
    if llm and not _pick(spec["ollama_models"], [str(settings.get("llm.ollama_model") or "")]):
        # Only when the model named in config.yaml is not installed.
        apply("llm.ollama_model", llm, "best installed tool-capable model")

    # 5) Local vision fallback: only mid/high; scale to hardware.
    vis = _best_vision(spec, tier)
    if vis and tier != "low":
        apply("vision.fallback.model", vis, "best installed vision model")
        apply("vision.fallback.image_scale", 1.0 if accel else 0.5,
              "full-res on GPU" if accel else "downscaled for CPU speed")
        apply("vision.fallback.enabled", True, "local vision available")
    else:
        # No usable local vision model — don't grind uselessly.
        apply("vision.fallback.enabled", False,
              "small machine" if tier == "low" else "no local vision model installed")

    # 6) HUD: smooth on capable machines, lighter on small ones (it also
    #    self-adjusts at runtime if frames run long).
    if tier == "low":
        apply("ui.fps", 30, "small machine")
        apply("ui.supersample", "1", "small machine")
        apply("ui.size", min(int(settings.get("ui.size", 420)), 340), "small machine")
    else:
        apply("ui.fps", 60, "smooth animation")
        apply("ui.supersample", "auto", "antialiased, drops to 1x if needed")

    if verbose:
        vram = f", {gpu['vram_gb']:.0f}GB VRAM" if gpu["vram_gb"] else ""
        print(f"[autotune] tier: {tier.upper()} — "
              f"{cpu} cores, {ram:.0f}GB RAM ({spec['free_ram_gb']:.0f}GB free), GPU: {gpu['name']}"
              f"{' (accelerated)' if accel else ' (CPU-only)'}{vram}")
        if spec["ollama_models"]:
            print(f"[autotune] local models: {', '.join(spec['ollama_models'])}")
        for n in notes:
            print(f"[autotune]   -> {n}")

    return spec
