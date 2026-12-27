"""Ollama (local model) provider — a free, fully-offline brain.

Ollama exposes an OpenAI-compatible chat-completions API at
http://127.0.0.1:11434/v1, so this reuses the same manual tool-calling loop as
the cloud OpenAI/Groq provider — only the endpoint and (ignored) key differ.

Used as the last brain in the chain, when every cloud brain is unavailable
(rate limit, expired credits, or no internet). Requires Ollama installed + a tool-capable
model pulled, e.g.:  ollama pull llama3.1:8b

Note: local models have weaker tool-calling than the cloud models, and the
Anthropic built-in web_search tool is not available here.
"""

from __future__ import annotations

from .openai_provider import OpenAICompatibleProvider


class OllamaProvider(OpenAICompatibleProvider):
    def __init__(self, model: str, max_tokens: int, base_url: str = "http://127.0.0.1:11434/v1"):
        from openai import OpenAI

        # Ollama ignores the API key, but the OpenAI client requires a non-empty one.
        # Short timeout: if the server isn't running, fail in a moment so the
        # chain moves on instead of hanging the turn.
        import httpx

        # Connecting fails at once when the server is not running (so the chain
        # moves on), but a reply may take a while: the first request after a
        # start has to load several GB into the GPU.
        self.client = OpenAI(api_key="ollama", base_url=base_url, max_retries=0,
                             timeout=httpx.Timeout(180.0, connect=3.0))
        self.base_url = base_url
        self.model = model or "llama3.1:8b"
        self.max_tokens = max_tokens
        # Fields the parent's request path reads (it never ran super().__init__).
        self.relax_numbers = True
        self.extra_body = None
        # Local models that "think" before answering would add seconds of
        # silence to every reply; a spoken companion answers directly.
        self.extra_body = {"reasoning_effort": "none"} if self._thinks(self.model) else None

    # A local model has a small memory (8,192 tokens here) and 41 tools at full
    # length filled 5,000 of them. Shorter descriptions leave room to think.
    desc_chars = 130
    param_chars = 60

    # main.py appends everything that changes from turn to turn (the clock, the
    # occasion, her diary) after this marker.
    _VOLATILE = "\n\nCurrent date and time:"

    def _conversation(self, system_prompt: str, messages: list[dict]) -> list[dict]:
        """A local model keeps in memory what it has already read, but only up
        to the first thing that differs from last time. Its chat template puts
        the tool list after the system text, so a clock in the system text
        made it re-read every tool on every turn (seconds of silence). Here
        the unchanging persona stays as the system text and the changing part
        travels with his latest message instead."""
        static, marker, changing = system_prompt.partition(self._VOLATILE)
        convo = [{"role": "system", "content": static}] + [dict(m) for m in messages]
        if marker and convo[-1].get("role") == "user" and isinstance(convo[-1].get("content"), str):
            convo[-1]["content"] += ("\n\n[Not said by him — what you know at this moment. Current date and time:"
                                     + changing + "]")
        return convo

    @staticmethod
    def _thinks(model: str) -> bool:
        return any(name in (model or "").lower() for name in ("qwen3", "humaira-brain", "deepseek-r1", "gpt-oss"))

    def warmup(self) -> None:
        """Load the model into the GPU now and keep it there, so her first
        reply does not wait for it."""
        import httpx

        try:
            httpx.post(self.base_url.rstrip("/").removesuffix("/v1") + "/api/generate",
                       json={"model": self.model, "keep_alive": "12h"}, timeout=180)
        except Exception:
            pass
