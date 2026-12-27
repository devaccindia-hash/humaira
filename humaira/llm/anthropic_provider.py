"""Anthropic (Claude) provider — streaming, tool-calling, prompt-cached.

Runs the tool loop itself (rather than the SDK's Tool Runner) so that:
  * the reply is spoken sentence-by-sentence as it streams (on_sentence),
    instead of after the whole answer has been generated;
  * "stop Humaira" cuts the turn short between tokens;
  * the stable part of every request — the tool definitions and the fixed
    part of the system prompt — is cached on Anthropic's side, so each turn
    after the first starts faster and costs a fraction of the input price.

The built-in web_search server tool is added alongside the local tools so
web lookups need no extra API key.
"""

from __future__ import annotations

import os
import re

import anthropic

from .base import LLMProvider, run_tool

# HUMAIRA_LLM_DEBUG=1 prints token usage per request (shows whether the cache hits).
_DEBUG = bool(os.environ.get("HUMAIRA_LLM_DEBUG"))

WEB_SEARCH_TOOL = {"type": "web_search_20260209", "name": "web_search"}

MAX_TOOL_ROUNDS = 8
# Server-side tools (web search) can pause a long turn with
# stop_reason == "pause_turn"; resume it a few times, capped to avoid loops.
MAX_PAUSE_RESTARTS = 3

# main.py appends the clock to the system prompt on every turn. Everything
# before this marker is identical from turn to turn, so that part is cached.
_VOLATILE_MARKER = "\n\nCurrent date and time:"

_SENTENCE_END = re.compile(r"[.!?…।]['\"')\]]?(?:\s|$)")


class AnthropicProvider(LLMProvider):
    def __init__(self, model: str, max_tokens: int, enable_web_search: bool = True,
                 effort: str | None = "low", timeout: float = 60.0):
        # max_retries=0: a 429 / 5xx must surface at once so the brain chain
        # hops to the next brain instead of the SDK sleeping on Retry-After.
        import httpx

        self.client = anthropic.Anthropic(  # reads ANTHROPIC_API_KEY
            max_retries=0, timeout=httpx.Timeout(timeout, connect=min(8.0, timeout)))
        self.model = model
        self.max_tokens = max_tokens
        self.enable_web_search = enable_web_search
        # Effort: low = quick, terse, fewer tool steps — right for a voice
        # assistant. Empty/None sends the model's default.
        self.effort = (effort or "").strip() or None

    # -- request building ------------------------------------------------------

    def _to_api_tools(self, tools: list) -> tuple[list, dict]:
        """Tool definitions for the API + name -> callable. Schemas are
        compacted the same way as for the other brains (a third of the tokens,
        same tool names and parameters), and the web search tool goes first so
        the local tools end the cached prefix."""
        import copy

        from .openai_provider import _compact_schema, _trim_desc

        specs, dispatch = [], {}
        if self.enable_web_search:
            specs.append(dict(WEB_SEARCH_TOOL))
        for t in tools:
            d = t.to_dict()  # {name, description, input_schema}
            schema = _compact_schema(copy.deepcopy(d.get("input_schema") or {"type": "object", "properties": {}}))
            specs.append({
                "name": d["name"],
                "description": _trim_desc(d.get("description", "")),
                "input_schema": schema,
            })
            dispatch[d["name"]] = t
        if specs:
            specs[-1]["cache_control"] = {"type": "ephemeral"}
        return specs, dispatch

    @staticmethod
    def _system_blocks(system_prompt: str) -> list[dict]:
        head, sep, tail = system_prompt.rpartition(_VOLATILE_MARKER)
        if not sep:
            return [{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}]
        return [
            {"type": "text", "text": head, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": sep + tail},
        ]

    def _request_kwargs(self, specs: list, system_prompt: str) -> dict:
        kw: dict = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": self._system_blocks(system_prompt),
        }
        if specs:
            kw["tools"] = specs
        if self.effort:
            kw["output_config"] = {"effort": self.effort}
        return kw

    # -- helpers ----------------------------------------------------------------

    @staticmethod
    def _flush_sentences(content: str, spoken: int, on_sentence) -> int:
        """Emit any complete sentences after `spoken`; return the new offset."""
        while True:
            m = _SENTENCE_END.search(content, spoken)
            if not m:
                return spoken
            sentence = content[spoken:m.end()].strip()
            spoken = m.end()
            if sentence:
                on_sentence(sentence)

    @staticmethod
    def _run_tools(tool_uses: list, dispatch: dict) -> list[dict]:
        """Execute each requested tool; a failing tool never kills the turn."""
        results = []
        for block in tool_uses:
            result, is_error = run_tool(dispatch.get(block.name), block.name, block.input)
            item = {"type": "tool_result", "tool_use_id": block.id, "content": str(result)}
            if is_error:
                item["is_error"] = True
            results.append(item)
        return results

    # -- the turn ---------------------------------------------------------------

    def run_turn(self, messages: list[dict], tools: list, system_prompt: str, on_sentence=None) -> str:
        done: list = []
        try:
            return self._run_turn(messages, tools, system_prompt, on_sentence, done)
        except Exception as e:
            e.tools_done = done  # so the next brain doesn't repeat finished actions
            raise

    def _run_turn(self, messages, tools, system_prompt, on_sentence, done: list) -> str:
        import json

        from .. import interrupt, ui_state

        specs, dispatch = self._to_api_tools(tools)
        kwargs = self._request_kwargs(specs, system_prompt)
        convo = list(messages)
        restarts = 0

        for _ in range(MAX_TOOL_ROUNDS + MAX_PAUSE_RESTARTS):
            if interrupt.is_cancelled():  # "stop Humaira" while thinking
                return ""

            text, spoken = "", 0
            with self.client.messages.stream(messages=convo, **kwargs) as stream:
                for event in stream:
                    if interrupt.is_cancelled():
                        return ""  # leaving the block closes the stream
                    if event.type == "text":
                        text += event.text
                        if on_sentence is not None:
                            spoken = self._flush_sentences(text, spoken, on_sentence)
                response = stream.get_final_message()
            ui_state.set_api_ok(True)
            if _DEBUG:
                u = response.usage
                print(f"[claude] {response.stop_reason}: input={u.input_tokens} "
                      f"cache_read={getattr(u, 'cache_read_input_tokens', 0) or 0} "
                      f"cache_write={getattr(u, 'cache_creation_input_tokens', 0) or 0} "
                      f"output={u.output_tokens}")

            if response.stop_reason == "pause_turn":
                restarts += 1
                if restarts > MAX_PAUSE_RESTARTS:
                    break
                convo.append({"role": "assistant", "content": response.content})
                continue

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason == "refusal" or response.stop_reason == "max_tokens" or not tool_uses:
                final = text.strip()
                if not final:
                    if response.stop_reason == "refusal":
                        final = "I'd rather not do that one."
                    elif response.stop_reason == "max_tokens":
                        final = "I got cut off there — could you say that again?"
                    else:
                        final = "(no reply)"
                tail = text[spoken:].strip()
                if on_sentence is not None and tail and not interrupt.is_cancelled():
                    on_sentence(tail)
                return final

            convo.append({"role": "assistant", "content": response.content})
            results = self._run_tools(tool_uses, dispatch)
            convo.append({"role": "user", "content": results})
            done.extend((b.name, json.dumps(b.input, ensure_ascii=False), r["content"])
                        for b, r in zip(tool_uses, results))

        return "I got stuck taking too many steps on that — could you rephrase?"
