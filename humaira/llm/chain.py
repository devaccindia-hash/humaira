"""The brain chain.

ChainProvider tries a list of "brains" in order (e.g. Gemini, Groq
gpt-oss-120b, Groq gpt-oss-20b, a second Groq key, Cerebras, OpenRouter,
Claude, local Ollama). If one is rate-limited, out of daily quota,
misconfigured or unreachable it hops to the next instantly. A brain that hit
a limit is parked until the time the provider says it resets (parsed from the
429 message), and for longer each time it fails again, so a tired brain never
costs a failed request on every turn. The last brain (local Ollama) works
offline.
"""

from __future__ import annotations

import os
import re
import time

from .. import ui_state
from ..resilience import log_error
from .base import LLMProvider

# Seconds to skip a brain after a generic failure before retrying it.
_COOLDOWN_SECONDS = 60
# Never park a brain longer than this even if the provider says so.
_MAX_COOLDOWN = 6 * 3600


def is_cloud_unavailable(exc: Exception) -> bool:
    """True if the error means the cloud brain can't serve us right now
    (as opposed to a genuine bug we should surface)."""
    try:
        from openai import (
            APIConnectionError,
            APITimeoutError,
            AuthenticationError,
            InternalServerError,
            NotFoundError,
            PermissionDeniedError,
            RateLimitError,
        )
    except Exception:  # openai not importable — treat any error as cloud-down
        return True

    if isinstance(
        exc,
        (
            RateLimitError,        # 429 — out of quota / too many requests
            AuthenticationError,   # 401 — bad/expired key
            PermissionDeniedError, # 403
            NotFoundError,         # 404 — model retired
            APIConnectionError,    # no internet / DNS / refused
            APITimeoutError,       # request timed out
            InternalServerError,   # 5xx on the provider side
        ),
    ):
        return True

    # The Claude brain raises the Anthropic SDK's equivalents of the same errors.
    try:
        import anthropic

        if isinstance(exc, (anthropic.RateLimitError, anthropic.AuthenticationError,
                            anthropic.PermissionDeniedError, anthropic.NotFoundError,
                            anthropic.APIConnectionError, anthropic.InternalServerError)):
            return True
    except Exception:
        pass

    status = getattr(exc, "status_code", None)
    if status in (401, 402, 403, 404, 429, 500, 502, 503, 529):
        return True
    # RuntimeError from a missing API key at construction time, etc.
    return isinstance(exc, RuntimeError)


def _friendly_reason(exc: Exception) -> str:
    """A short, non-alarming explanation of why the cloud brain stepped aside."""
    try:
        from openai import APIConnectionError, AuthenticationError, NotFoundError, RateLimitError

        if isinstance(exc, RateLimitError):
            return "Cloud free quota reached for now."
        if isinstance(exc, AuthenticationError):
            return "Cloud API key not accepted."
        if isinstance(exc, APIConnectionError):
            return "No internet to the cloud brain."
        if isinstance(exc, NotFoundError):
            return "That model is no longer offered."
    except Exception:
        pass
    return "Cloud brain unavailable."


# Groq: "Please try again in 1h23m4.5s"; Gemini: "Please retry in 37.15s" / retryDelay '18s'
_RETRY_RE = re.compile(r"(?:try again in|retry in|retryDelay['\":\s]+)\s*(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?",
                       re.IGNORECASE)


def _cooldown_for(exc: Exception) -> float:
    """How long to park a brain after `exc`. Rate-limit messages such as
    'Please try again in 1h23m4.5s' are honoured (Groq/Cerebras format);
    anything else gets the short default."""
    text = str(exc)
    m = _RETRY_RE.search(text)
    if m and any(m.groups()):
        h, mi, s = (float(x) if x else 0.0 for x in m.groups())
        secs = h * 3600 + mi * 60 + s
        if secs > 0:
            return min(max(secs + 2, 5.0), _MAX_COOLDOWN)
    m = re.search(r"retry.?after[\"':\s]+(\d+)", text, re.IGNORECASE)
    if m:
        return min(max(float(m.group(1)) + 2, 5.0), _MAX_COOLDOWN)
    return _COOLDOWN_SECONDS


class Brain:
    """One link in the brain chain: a named provider built lazily so a missing
    key or offline server just skips it instead of crashing startup."""

    def __init__(self, name: str, builder, api_key_env: str | None = None):
        self.name = name
        self._builder = builder
        self.api_key_env = api_key_env
        self.provider: LLMProvider | None = None
        self.dead = False            # couldn't be built (e.g. no API key)
        self.cooldown_until = 0.0    # skip until this time after a failure
        self.fail_streak = 0         # consecutive failures — each one parks it for longer

    def get(self) -> LLMProvider | None:
        if self.provider is None and not self.dead:
            if self.api_key_env and not os.environ.get(self.api_key_env):
                self.dead = True     # optional brain without a key: skip quietly
                print(f"[llm] brain '{self.name}' skipped (no {self.api_key_env} in .env).")
                return None
            try:
                self.provider = self._builder()
            except Exception as e:
                self.dead = True
                log_error(f"brain.build:{self.name}", e)
                print(f"[llm] brain '{self.name}' not available ({_friendly_reason(e)}) — skipping it.")
        return self.provider


def _with_progress(messages: list[dict], done: list) -> list[dict]:
    """A brain can fail halfway through a turn, after tools have already run
    (a file opened, a search made). The next brain must not do those things a
    second time, so the finished steps and their results are attached to the
    user's request."""
    if not done or not messages:
        return messages
    lines = [f"- {name}({args[:300]}) -> {result[:1500]}" for name, args, result in done[-8:]]
    note = ("\n\n[These steps are ALREADY DONE for this request. Do not repeat them; "
            "use their results and continue or simply answer:\n" + "\n".join(lines) + "]")
    last = dict(messages[-1])
    if not isinstance(last.get("content"), str):
        return messages
    last["content"] += note
    return list(messages[:-1]) + [last]


class ChainProvider(LLMProvider):
    """Tries brains in order. If one is rate-limited / out of quota / offline,
    it instantly moves to the next and parks it until it should be back."""

    def __init__(self, brains: list[Brain]):
        self.brains = brains
        self.last_used: str = ""

    def warmup(self) -> None:
        """If the first brain is a local model, load it into memory now."""
        first = next((b for b in self.brains if not b.dead), None)
        prov = first.get() if first else None
        if prov is not None and hasattr(prov, "warmup"):
            prov.warmup()

    def _next_name(self, i: int) -> str:
        now = time.time()
        for b in self.brains[i + 1:]:
            if not b.dead and now >= b.cooldown_until:
                return f"'{b.name}'"
        return "the offline brain"

    def run_turn(self, messages, tools, system_prompt, on_sentence=None) -> str:
        from .base import begin_turn

        begin_turn()
        now = time.time()
        done: list = []   # tool steps finished by brains that then failed
        for i, brain in enumerate(self.brains):
            if brain.dead or now < brain.cooldown_until:
                continue
            prov = brain.get()
            if prov is None:
                continue
            try:
                reply = prov.run_turn(_with_progress(messages, done), tools, system_prompt,
                                      on_sentence=on_sentence)
                ui_state.set_api_ok(True)
                brain.fail_streak = 0
                if self.last_used != brain.name:
                    print(f"[llm] answering with brain '{brain.name}'")
                    self.last_used = brain.name
                ui_state.set_brain(brain.name)
                return reply
            except Exception as e:
                # Any failure — hop to the next brain so the turn never dies.
                # A brain that keeps failing is parked for longer each time
                # (1m, 2m, 4m ... up to 6h): a tired free brain must not cost a
                # wasted, slow request on every single turn. One success resets it.
                done.extend(getattr(e, "tools_done", None) or [])
                brain.fail_streak += 1
                base = _cooldown_for(e) if is_cloud_unavailable(e) else _COOLDOWN_SECONDS
                wait = min(base * (2 ** (brain.fail_streak - 1)), _MAX_COOLDOWN)
                brain.cooldown_until = time.time() + wait
                if is_cloud_unavailable(e):
                    print(f"[llm] brain '{brain.name}': {_friendly_reason(e)} (resting {int(wait // 60)}m). "
                          f"Switching to {self._next_name(i)}. Humaira keeps working.")
                else:
                    log_error(f"brain:{brain.name}", e)
                    print(f"[llm] brain '{brain.name}' errored ({type(e).__name__}); "
                          f"trying {self._next_name(i)}.")
                continue

        # Every brain was cooling down or dead — try the last usable one anyway
        # (its cooldown may be stale; the offline brain usually still answers).
        for brain in reversed(self.brains):
            if brain.dead:
                continue
            prov = brain.get()
            if prov is None:
                continue
            try:
                reply = prov.run_turn(_with_progress(messages, done), tools, system_prompt,
                                      on_sentence=on_sentence)
                ui_state.set_api_ok(True)
                brain.fail_streak = 0
                return reply
            except Exception as e:
                log_error(f"brain.final:{brain.name}", e)
                break

        ui_state.set_api_ok(False)
        return ("All my brains are unavailable right now. Check your internet, or "
                "start Ollama ('ollama serve') so my offline brain can take over.")
