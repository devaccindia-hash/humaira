"""Vision-driven computer control — Humaira's "eyes".

Runs a screenshot -> look -> act loop with a vision-capable LLM so she can
operate ANY software on screen: click buttons, choose menu items, type into
fields, scroll, drag, etc.

Her eyes are a chain, like her brains: the cloud vision model first (vision:
in config.yaml), then a second cloud model (vision.backup), then a local
Ollama vision model on this PC (vision.fallback) — so she can still see when
one of them is rate-limited or the internet is down.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import time

SYSTEM_TEMPLATE = """You are controlling a Windows PC by looking at a screenshot and issuing ONE action at a \
time to accomplish a task. The screenshot is {w}x{h} pixels; (0,0) is the top-left corner.

Below the task you get a numbered list of the real controls in the active window (buttons, fields,
links, menu items, tabs) read from Windows itself. To use one of them, give its number as "id" — that
is exact. Give x/y pixels only for something that is not in the list.

Reply with ONLY a single JSON object (no prose, no markdown), choosing one action:
{{"action":"click","id":INT}}                   left-click a listed control (preferred)
{{"action":"click","x":INT,"y":INT}}            left-click at a pixel
{{"action":"double_click","id":INT}}            double-click (or "x","y")
{{"action":"right_click","id":INT}}             right-click (or "x","y")
{{"action":"type","text":"..."}}                type text into the focused field
{{"action":"key","key":"enter"}}                press one key (enter, tab, escape, down, ...)
{{"action":"hotkey","keys":"ctrl+s"}}           press a keyboard shortcut
{{"action":"drag","x":INT,"y":INT,"to_x":INT,"to_y":INT}}   drag from one point to another
{{"action":"scroll","amount":INT}}              scroll (+ up, - down)
{{"action":"wait"}}                             wait ~1s for the screen to update
{{"action":"done","reason":"..."}}              the task is complete OR truly impossible

Look carefully at what is on screen, locate the exact element you need, and output one JSON action.
If your last action changed nothing, do not repeat it — try another way (a different element, the
keyboard, scrolling). Never click Buy/Pay/Send/Delete/Submit-type buttons unless the task says to."""


def _screenshot(scale: float = 1.0) -> tuple[str, int, int]:
    import mss
    from PIL import Image

    with mss.mss() as sct:
        monitor = sct.monitors[1]  # primary display
        raw = sct.grab(monitor)
        img = Image.frombytes("RGB", raw.size, raw.rgb)
    if scale < 1.0:  # downscale for the local model — far faster on CPU
        img = img.resize((max(1, int(img.size[0] * scale)), max(1, int(img.size[1] * scale))))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)  # PNG can blow past the API's image size cap
    return base64.b64encode(buf.getvalue()).decode(), img.size[0], img.size[1]


# Kinds of control worth offering to the model, and how many at most.
_CONTROL_TYPES = {"Button", "Edit", "Hyperlink", "MenuItem", "TabItem", "ListItem", "CheckBox", "ComboBox",
                  "RadioButton", "TreeItem", "SplitButton", "Document", "DataItem", "Text"}
_MAX_CONTROLS = 120


def screen_controls() -> list[dict]:
    """The real controls of the active window, from Windows UI Automation:
    [{id, type, name, x, y}] with x/y the centre in screen pixels. This is what
    lets her click exactly instead of guessing positions from a picture.
    Returns [] if the window exposes nothing (some games and custom UIs)."""
    try:
        import uiautomation as auto

        auto.SetGlobalSearchTimeout(1)
        window = auto.GetForegroundControl().GetTopLevelControl()
    except Exception:
        return []
    found: list[dict] = []
    deadline = time.time() + 2.5   # a huge web page must not stall the loop

    def walk(control, depth: int) -> None:
        if depth > 16 or len(found) >= _MAX_CONTROLS or time.time() > deadline:
            return
        try:
            children = control.GetChildren()
        except Exception:
            return
        for child in children:
            try:
                rect = child.BoundingRectangle
                if rect.width() <= 0 or rect.height() <= 0 or child.IsOffscreen:
                    continue
                kind = child.ControlTypeName.replace("Control", "")
                name = " ".join((child.Name or "").split())[:60]
                # Plain text is only useful when short (a label you might click).
                useful = kind in _CONTROL_TYPES and (name or kind == "Edit") and not (kind == "Text" and len(name) > 30)
                if useful and len(found) < _MAX_CONTROLS:
                    found.append({"id": len(found) + 1, "type": kind, "name": name,
                                  "x": rect.xcenter(), "y": rect.ycenter()})
                walk(child, depth + 1)
            except Exception:
                continue

    walk(window, 0)
    return found


def _controls_text(controls: list[dict]) -> str:
    if not controls:
        return "Controls in the active window: (none readable — use x/y pixels)"
    lines = [f"{c['id']}. {c['type']} \"{c['name']}\"" for c in controls]
    return "Controls in the active window:\n" + "\n".join(lines)


def _parse_action(text: str) -> dict | None:
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return None
    try:
        obj = json.loads(match.group(0))
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _execute(action: dict) -> str:
    import pyautogui

    pyautogui.FAILSAFE = False
    act = (action.get("action") or "").lower()
    if act == "click":
        pyautogui.click(x=action["x"], y=action["y"], duration=0.2)
    elif act == "double_click":
        pyautogui.doubleClick(x=action["x"], y=action["y"], duration=0.2)
    elif act == "right_click":
        pyautogui.click(x=action["x"], y=action["y"], button="right", duration=0.2)
    elif act == "type":
        text = str(action.get("text", ""))
        if all(ord(ch) < 128 for ch in text):
            pyautogui.write(text, interval=0.02)
        else:  # Hindi and other non-ASCII text can only be pasted, not typed
            import pyperclip

            pyperclip.copy(text)
            pyautogui.hotkey("ctrl", "v")
    elif act == "key":
        pyautogui.press(str(action.get("key", "enter")).lower())
    elif act == "drag":
        pyautogui.moveTo(action["x"], action["y"], duration=0.2)
        pyautogui.dragTo(action["to_x"], action["to_y"], duration=0.5, button="left")
    elif act == "hotkey":
        keys = [k.strip().lower() for k in str(action.get("keys", "")).split("+") if k.strip()]
        if len(keys) == 1:
            pyautogui.press(keys[0])
        elif keys:
            pyautogui.hotkey(*keys)
    elif act == "scroll":
        pyautogui.scroll(int(action.get("amount", 0)))
    elif act == "wait":
        time.sleep(1.0)
    return act


def eyes(settings) -> list[dict]:
    """The vision models to try, in order: {name, client, model, scale}."""
    from openai import OpenAI

    found = []
    for name, spec in (("cloud", settings.get("vision") or {}), ("backup", settings.get("vision.backup") or {})):
        key = os.environ.get(spec.get("api_key_env") or "", "")
        if key and spec.get("model"):
            found.append({"name": f"{name} ({spec['model']})", "model": spec["model"], "scale": 1.0,
                          "client": OpenAI(api_key=key, base_url=spec.get("base_url") or None,
                                           timeout=45, max_retries=0)})
    fb = settings.get("vision.fallback") or {}
    if fb.get("enabled"):
        base = fb.get("base_url") or settings.get("llm.ollama_base_url", "http://127.0.0.1:11434/v1")
        found.append({"name": f"local ({fb.get('model', 'gemma3:4b')})", "model": fb.get("model", "gemma3:4b"),
                      "scale": float(fb.get("image_scale", 0.5)),
                      "client": OpenAI(api_key="ollama", base_url=base, timeout=180, max_retries=0)})
    return found


def see(candidates: list[dict], build_messages, max_tokens: int, start: int = 0):
    """Ask the first vision model that answers. `build_messages(scale)` returns
    the messages for a screenshot at that scale. Returns (text, index, error)."""
    last = None
    for i in range(start, len(candidates)):
        eye = candidates[i]
        try:
            resp = eye["client"].chat.completions.create(
                model=eye["model"], max_tokens=max_tokens, messages=build_messages(eye["scale"]))
            return (resp.choices[0].message.content or ""), i, None
        except Exception as e:
            last = e
            if i + 1 < len(candidates):
                print(f"[vision] {eye['name']} unavailable ({type(e).__name__}); trying {candidates[i + 1]['name']}.")
    return "", start, last


def run_computer_task(task: str, settings, dry_run: bool = False) -> str:
    """Drive the screen to accomplish `task`, returning a summary. With
    `dry_run` she only says what her first action would be and touches nothing."""
    from . import interrupt

    candidates = eyes(settings)
    if not candidates:
        return "Screen control needs a vision model: set GROQ_API_KEY in .env, or install Ollama for a local one."

    max_steps = int(settings.get("vision.max_steps", 20))
    history: list[str] = []
    current, misses = 0, 0
    for step in range(max_steps):
        if interrupt.is_cancelled():   # "Humaira" / the Stop button
            return f"Stopped after {step} step(s), as asked."
        shot: dict = {}
        controls = screen_controls()
        listing = _controls_text(controls)

        def build(scale: float) -> list[dict]:
            b64, w, h = _screenshot(scale)
            shot["scale"] = scale
            return [
                {"role": "system", "content": SYSTEM_TEMPLATE.format(w=w, h=h)},
                {"role": "user", "content": [
                    {"type": "text", "text": f"Task: {task}\nActions taken so far: {history[-8:] or 'none'}\n"
                                             f"{listing}\nWhat is the single next action?"},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ]},
            ]

        text, current, error = see(candidates, build, 300, start=current)
        if error is not None:
            return f"I couldn't look at the screen ({type(error).__name__}: {str(error)[:160]})."
        action = _parse_action(text)
        if not action:
            misses += 1
            if misses >= 3:
                return f"I couldn't work out what to do on screen. Steps so far: {history[-4:] or 'none'}"
            history.append("(no clear action)")
            continue
        misses = 0
        if (action.get("action") or "").lower() == "done":
            return f"Done: {action.get('reason', 'task complete')}. (took {step} step(s))"
        # A listed control: use its exact position (already in real pixels).
        chosen = next((c for c in controls if str(c["id"]) == str(action.get("id"))), None)
        if chosen is not None:
            action["x"], action["y"] = chosen["x"], chosen["y"]
            action["target"] = f"{chosen['type']} {chosen['name']}"
        elif "id" in action and "x" not in action:
            history.append(f"(no control numbered {action['id']})")
            continue
        # A model that saw a downscaled image: map its coordinates back to real pixels.
        scale = shot.get("scale", 1.0)
        if scale != 1.0 and chosen is None:
            for k in ("x", "y", "to_x", "to_y"):
                try:
                    if k in action:
                        action[k] = round(float(action[k]) / scale)
                except (TypeError, ValueError):
                    pass
        if dry_run:
            return f"Next action would be: {action}"
        try:
            did = _execute(action)
        except Exception as e:
            history.append(f"FAILED {action}: {e}")
            continue
        print(f"[vision] step {step + 1}: {action}")
        history.append(f"{did} {action}")
        time.sleep(0.8)

    return f"Reached the {max_steps}-step limit. It may be partly done — steps: {history[-4:]}"
