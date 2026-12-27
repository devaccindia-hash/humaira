"""OpenAI-compatible provider — works with Groq, Gemini, Cerebras, OpenRouter,
OpenAI, and any service exposing the OpenAI chat-completions + tool-calling
API. One instance per brain in llm.brains (provider, model, base_url,
api_key_env). Runs the tool-calling loop itself.
"""

from __future__ import annotations

import copy
import json
import os
import re

from .base import LLMProvider, run_tool

MAX_TOOL_ROUNDS = 8

_SENTENCE_END = re.compile(r"[.!?…।]['\"')\]]?(?:\s|$)")


def _trim_desc(text: str, max_chars: int = 240) -> str:
    """Shorten a tool description so we don't resend huge schemas every call
    (that's what burns the free daily token quota). Keeps whole sentences up to
    ~max_chars, so the model still understands the tool."""
    text = " ".join((text or "").split())
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if end >= 60:
        return cut[: end + 1]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp >= 60 else cut).rstrip() + "…"


def _compact_schema(node, param_desc_chars: int = 110):
    """Strip schema noise the model doesn't need (pydantic 'title's,
    'additionalProperties') and shorten parameter descriptions. The tool
    list is resent on EVERY request, so this directly stretches the free
    daily token quota. Property NAMES are never touched."""
    if isinstance(node, dict):
        for key in list(node.keys()):
            value = node[key]
            if key == "properties" and isinstance(value, dict):
                for sub in value.values():
                    _compact_schema(sub, param_desc_chars)
            elif key in ("title", "additionalProperties"):
                node.pop(key, None)
            elif key == "description" and isinstance(value, str):
                node[key] = _trim_desc(value, param_desc_chars)
            elif isinstance(value, (dict, list)):
                _compact_schema(value, param_desc_chars)
    elif isinstance(node, list):
        for item in node:
            _compact_schema(item, param_desc_chars)
    return node


def _first_json_object(text: str) -> str:
    """If a stream glued two JSON objects together ("{}{}"), keep the first."""
    text = (text or "").strip()
    if not text:
        return "{}"
    try:
        json.loads(text)
        return text
    except json.JSONDecodeError:
        pass
    depth, start = 0, None
    for i, ch in enumerate(text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                candidate = text[start:i + 1]
                try:
                    json.loads(candidate)
                    return candidate
                except json.JSONDecodeError:
                    return "{}"
    return "{}"


def _relax_numeric_types(schema):
    """Some models (e.g. Groq's llama) emit numbers as strings ("30"), which
    strict schema validation rejects. Allow string alongside integer/number;
    the tool layer (pydantic) coerces the string back to a number."""
    if isinstance(schema, dict):
        t = schema.get("type")
        if t == "integer":
            schema["type"] = ["integer", "string"]
        elif t == "number":
            schema["type"] = ["number", "string"]
        for value in schema.values():
            _relax_numeric_types(value)
    elif isinstance(schema, list):
        for item in schema:
            _relax_numeric_types(item)
    return schema


class OpenAICompatibleProvider(LLMProvider):
    # How much of each tool's description and of each parameter's is sent.
    desc_chars = 240
    param_chars = 110

    def __init__(self, model: str, max_tokens: int, base_url: str | None, api_key_env: str,
                 max_retries: int = 2, timeout: float = 60.0):
        from openai import OpenAI

        api_key = os.environ.get(api_key_env, "")
        if not api_key:
            raise RuntimeError(
                f"{api_key_env} is not set in .env — needed for the "
                f"'{base_url or 'openai'}' backend."
            )
        # max_retries=0 for chain brains: a 429 must surface at once so the chain
        # hops to the next brain instead of the SDK sleeping on Retry-After.
        # Short connect timeout: with no network the chain must move on in
        # seconds, while a reply that is streaming may take its time.
        import httpx

        self.client = OpenAI(api_key=api_key, base_url=base_url or None, max_retries=max_retries,
                             timeout=httpx.Timeout(timeout, connect=min(8.0, timeout)))
        self.model = model
        self.max_tokens = max_tokens
        self.relax_numbers = not (base_url and "generativelanguage.googleapis.com" in base_url)
        # Gemini's OpenAI-compatible endpoint attaches a per-call "thought
        # signature" (tool_calls[i].extra_content) that MUST be echoed back on
        # the next turn or it rejects the request; _run_tools does that.
        self.extra_body = None

    def _conversation(self, system_prompt: str, messages: list[dict]) -> list[dict]:
        """The messages to send. Local models override this (see OllamaProvider)."""
        return [{"role": "system", "content": system_prompt}] + list(messages)

    def _create_kwargs(self) -> dict:
        return {"extra_body": self.extra_body} if self.extra_body else {}

    def _to_openai_tools(self, tools: list) -> tuple[list, dict]:
        specs, dispatch = [], {}
        for t in tools:
            d = t.to_dict()  # {name, description, input_schema}
            params = _compact_schema(
                copy.deepcopy(d.get("input_schema", {"type": "object", "properties": {}})), self.param_chars
            )
            if getattr(self, "relax_numbers", True):
                params = _relax_numeric_types(params)
            specs.append(
                {
                    "type": "function",
                    "function": {
                        "name": d["name"],
                        "description": _trim_desc(d.get("description", ""), self.desc_chars),
                        "parameters": params,
                    },
                }
            )
            dispatch[d["name"]] = t
        return specs, dispatch

    def _create_with_retry(self, convo: list, specs: list):
        """Call the model, retrying a few times if it emits a malformed tool
        call (some models occasionally do; the retry usually succeeds)."""
        from openai import BadRequestError

        from .. import ui_state

        last_error = None
        for _ in range(3):
            try:
                resp = self.client.chat.completions.create(
                    model=self.model,
                    max_tokens=self.max_tokens,
                    messages=convo,
                    tools=specs or None,
                    **self._create_kwargs(),
                )
                ui_state.set_api_ok(True)
                return resp
            except BadRequestError as e:
                if "tool_use_failed" in str(e):
                    last_error = e
                    continue  # transient malformed tool call — retry
                raise
            except Exception:
                ui_state.set_api_ok(False)
                raise
        print(f"[llm] giving up after malformed tool calls: {last_error}")
        return None

    def _run_tools(self, convo: list, calls: list, dispatch: dict, done: list | None = None) -> None:
        """Append the assistant tool-call message + each tool's result to convo.
        `done` collects (name, arguments, result) for the brain chain."""
        convo.append({
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": c["arguments"]},
                 **(c.get("extra") or {})}
                for c in calls
            ],
        })
        for c in calls:
            try:
                args = json.loads(c["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            result, _ = run_tool(dispatch.get(c["name"]), c["name"], args)
            convo.append({"role": "tool", "tool_call_id": c["id"], "content": str(result)})
            if done is not None:
                done.append((c["name"], c["arguments"] or "{}", str(result)))

    def _stream_round(self, convo: list, specs: list, on_sentence):
        """Stream one completion; speak whole sentences as they arrive. Returns
        (final_text, tool_calls|None). tool_calls set => speak nothing, run them."""
        from .. import interrupt, ui_state

        stream = self.client.chat.completions.create(
            model=self.model, max_tokens=self.max_tokens,
            messages=convo, tools=specs or None, stream=True,
            **self._create_kwargs(),
        )
        content, spoken = "", 0
        calls: dict[int, dict] = {}
        for chunk in stream:
            if interrupt.is_cancelled():
                break
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if getattr(delta, "content", None):
                content += delta.content
                spoken = self._flush_sentences(content, spoken, on_sentence)
            if getattr(delta, "tool_calls", None):
                for tc in delta.tool_calls:
                    key = tc.index if tc.index is not None else (max(calls) + 1 if calls else 0)
                    e = calls.get(key)
                    if e is not None and tc.id and e["id"] and tc.id != e["id"]:
                        # Some providers (Gemini) reuse the same index for a NEW
                        # parallel call; a different id means a new call.
                        key = max(calls) + 1
                        e = None
                    if e is None:
                        e = calls[key] = {"id": "", "name": "", "arguments": ""}
                    if tc.id:
                        e["id"] = tc.id
                    if tc.function and tc.function.name:
                        e["name"] = tc.function.name
                    if tc.function and tc.function.arguments:
                        e["arguments"] += tc.function.arguments
                    extra = getattr(tc, "model_extra", None) or {}
                    if extra.get("extra_content"):
                        e.setdefault("extra", {})["extra_content"] = extra["extra_content"]
        ui_state.set_api_ok(True)
        if calls:
            for c in calls.values():
                c["arguments"] = _first_json_object(c["arguments"])
            return content, [calls[k] for k in sorted(calls)]
        tail = content[spoken:].strip()
        if tail and not interrupt.is_cancelled():
            on_sentence(tail)
        return content, None

    @staticmethod
    def _nothing(done: list) -> str:
        """The model ended its turn without a word. After tools ran that means
        "finished"; otherwise it failed, and the next brain should try."""
        if done:
            return "Done."
        raise RuntimeError("the model returned an empty reply")

    @staticmethod
    def _flush_sentences(content: str, spoken: int, on_sentence) -> int:
        """Emit any complete sentences after `spoken`; return the new offset."""
        while True:
            m = _SENTENCE_END.search(content, spoken)
            if not m:
                break
            sentence = content[spoken:m.end()].strip()
            spoken = m.end()
            if sentence:
                on_sentence(sentence)
        return spoken

    def run_turn(self, messages: list[dict], tools: list, system_prompt: str, on_sentence=None) -> str:
        done: list = []
        try:
            return self._run_turn(messages, tools, system_prompt, on_sentence, done)
        except Exception as e:
            e.tools_done = done  # so the next brain doesn't repeat finished actions
            raise

    def _run_turn(self, messages, tools, system_prompt, on_sentence, done: list) -> str:
        from ..tools import routing

        tools = routing.select(tools, messages)
        specs, dispatch = self._to_openai_tools(tools)
        convo = self._conversation(system_prompt, messages)

        from .. import interrupt

        # If a streamed round fails we finish the turn without streaming, but
        # the caller was promised that the reply reaches `speak` — honour it.
        speak = on_sentence

        def finish(text: str) -> str:
            text = (text or "").strip() or self._nothing(done)
            if speak is not None and on_sentence is None and not interrupt.is_cancelled():
                self._flush_sentences(text + " ", 0, speak)
            return text

        for _ in range(MAX_TOOL_ROUNDS):
            if interrupt.is_cancelled():  # "stop Humaira" during thinking
                return ""

            if on_sentence is not None:
                try:
                    content, calls = self._stream_round(convo, specs, on_sentence)
                    if not calls:
                        return content.strip() or self._nothing(done)
                    self._run_tools(convo, calls, dispatch, done)
                    continue
                except Exception as e:
                    from .. import resilience
                    from .chain import is_cloud_unavailable

                    if is_cloud_unavailable(e):
                        raise  # rate limit / outage: let the brain chain hop, don't retry here
                    resilience.log_error("stream_round", e)
                    on_sentence = None  # streaming hiccup — finish non-streamed

            resp = self._create_with_retry(convo, specs)
            if resp is None:
                return finish("I had trouble forming that request — could you rephrase?")
            msg = resp.choices[0].message
            if not msg.tool_calls:
                return finish(msg.content)
            calls = []
            for tc in msg.tool_calls:
                extra = getattr(tc, "model_extra", None) or {}
                calls.append({"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments,
                              "extra": {k: v for k, v in extra.items() if k == "extra_content"}})
            self._run_tools(convo, calls, dispatch, done)

        on_sentence = None  # nothing more will stream; say this line out loud
        return finish("I got stuck taking too many steps on that — could you rephrase?")
