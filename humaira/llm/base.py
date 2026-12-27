"""LLM provider abstraction.

Humaira's brain is a chain (llm.brains in config.yaml): each entry is one
provider + model, tried in order. make_provider() builds that chain.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

OLLAMA_URL = "http://127.0.0.1:11434/v1"
OPENAI_STYLE = ("openai", "groq", "openrouter", "openai_compatible")


class LLMProvider(ABC):
    @abstractmethod
    def run_turn(self, messages: list[dict], tools: list, system_prompt: str, on_sentence=None) -> str:
        """Run one full user turn, including any tool calls, and return the
        final assistant text.

        Args:
            messages: Conversation history ending with the latest user message.
                Entries are {"role": "user"|"assistant", "content": str}.
            tools: Tool objects understood by this provider.
            system_prompt: The assistant's system prompt.
            on_sentence: Optional callback(str) invoked with each complete
                sentence of the final reply as it streams, so it can be spoken
                before generation finishes. None = no streaming.
        """


# ---- running tools --------------------------------------------------------
# One request can pass through several brains (the first runs out of quota,
# the next takes over). Whatever a brain already did must not be done again,
# so every tool call of the current turn is remembered here.
_turn_calls: dict[tuple[str, str], str] = {}
# The same page or app can be opened through different tools (open_website,
# open_in_chrome, play_on_youtube...). What was opened this turn is kept too,
# so "open YouTube" never ends in two tabs.
_OPENERS = {"open_website", "open_in_chrome", "open_application", "open_path", "play_on_youtube"}
_turn_opened: list[str] = []


def begin_turn() -> None:
    _turn_calls.clear()
    _turn_opened.clear()


def _open_target(args: dict) -> str:
    text = " ".join(str(v) for v in args.values()).lower()
    for junk in ("https://", "http://", "www.", ".com", ".in", ".org", "/"):
        text = text.replace(junk, " ")
    return " ".join(text.split())


def run_tool(handler, name: str, args) -> tuple[str, bool]:
    """Run one tool call for the model. Returns (result, is_error). A failing
    tool never raises; a call identical to one already made in this turn is
    answered from memory instead of being carried out a second time."""
    import json

    if handler is None:
        return f"Unknown tool: {name}", True
    if not isinstance(args, dict):
        args = {}
    try:  # models sometimes invent parameters; keep only the real ones
        known = handler.to_dict().get("input_schema", {}).get("properties", {})
        args = {k: v for k, v in args.items() if k in known}
    except Exception:
        pass
    key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
    if key in _turn_calls:
        print(f"[tool] {name} — already done in this request, not repeated")
        return _turn_calls[key] + " (This was already done a moment ago; it was not repeated.)", False
    target = _open_target(args) if name in _OPENERS else ""
    if target and any(t in target or target in t for t in _turn_opened):
        print(f"[tool] {name}({target}) — already open from this request, not opened again")
        return "That is already open from a moment ago; it was not opened a second time.", False
    try:
        result = str(handler.call(args))
    except Exception as e:
        from .. import resilience

        resilience.log_error(f"tool:{name}", e)
        return f"Tool '{name}' failed: {e}. Tell the user briefly, or try another approach.", True
    _turn_calls[key] = result
    if target:
        _turn_opened.append(target)
    print(f"[tool] {name}({key[1][:120]}) -> {result[:100]!r}")
    return result, False


def _spec_builder(spec: dict, default_max_tokens: int, settings):
    """Return a zero-arg callable that builds a provider from one brain spec."""
    provider = spec.get("provider")
    model = spec.get("model")
    base_url = spec.get("base_url")
    max_tokens = int(spec.get("max_tokens", default_max_tokens))

    def build() -> LLMProvider:
        if provider in OPENAI_STYLE:
            from .openai_provider import OpenAICompatibleProvider

            return OpenAICompatibleProvider(
                model=model, max_tokens=max_tokens,
                base_url=base_url, api_key_env=spec.get("api_key_env") or "OPENAI_API_KEY",
                max_retries=0, timeout=float(spec.get("timeout", 45)),
            )
        if provider == "ollama":
            from .ollama_provider import OllamaProvider

            # If the spec doesn't pin a model, use the auto-tuned local one.
            return OllamaProvider(
                model=model or settings.get("llm.ollama_model") or "llama3.2:3b",
                max_tokens=max_tokens,
                base_url=base_url or settings.get("llm.ollama_base_url", OLLAMA_URL),
            )
        if provider == "anthropic":
            from .anthropic_provider import AnthropicProvider

            return AnthropicProvider(
                model=model or "claude-sonnet-5", max_tokens=max_tokens,
                enable_web_search=bool(settings.get("llm.enable_web_search", True)),
                effort=spec.get("effort", "low"), timeout=float(spec.get("timeout", 60)),
            )
        raise ValueError(f"Unknown brain provider: {provider}")

    return build


def brain_key_env(spec: dict) -> str | None:
    """The environment variable a brain needs, or None if it needs no key."""
    if spec.get("provider") == "ollama":
        return None
    if spec.get("provider") == "anthropic":
        return spec.get("api_key_env") or "ANTHROPIC_API_KEY"
    return spec.get("api_key_env") or "OPENAI_API_KEY"


def make_provider(settings) -> LLMProvider:
    from .chain import Brain, ChainProvider

    specs = settings.get("llm.brains") or []
    if not specs:
        raise RuntimeError("config.yaml has no llm.brains — add at least one brain.")
    max_tokens = int(settings.get("llm.max_tokens", 1024))
    return ChainProvider([
        Brain(spec.get("name") or spec.get("provider", "brain"),
              _spec_builder(spec, max_tokens, settings), api_key_env=brain_key_env(spec))
        for spec in specs
    ])
