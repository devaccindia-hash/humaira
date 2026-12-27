"""A persistent to-do list (humaira_todos.json) — add, list, complete, remove."""

from __future__ import annotations

import datetime as dt
import json
import threading

from ..config import PROJECT_ROOT
from .registry import humaira_tool

TODO_FILE = PROJECT_ROOT / "humaira_todos.json"
_lock = threading.RLock()


def _load() -> list[dict]:
    if TODO_FILE.exists():
        try:
            data = json.loads(TODO_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (json.JSONDecodeError, OSError):
            pass
    return []


def _save(items: list[dict]) -> None:
    TODO_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _find(items: list[dict], which: str) -> list[dict]:
    which = (which or "").strip().lower().lstrip("#")
    if which.isdigit():
        return [t for t in items if t.get("id") == int(which)]
    return [t for t in items if which and which in t.get("text", "").lower()]


def open_items() -> list[dict]:
    return [t for t in _load() if not t.get("done")]


@humaira_tool()
def add_todo(text: str) -> str:
    """Add a task to the user's to-do list.

    Args:
        text: The task, e.g. "renew car insurance".
    """
    with _lock:
        items = _load()
        tid = max((t.get("id", 0) for t in items), default=0) + 1
        items.append({"id": tid, "text": text.strip(), "done": False,
                      "added": dt.datetime.now().isoformat(timespec="minutes")})
        _save(items)
    return f"Added to your to-do list (#{tid}): {text.strip()}"


@humaira_tool()
def list_todos(include_done: bool = False) -> str:
    """Read the to-do list.

    Args:
        include_done: Also show completed tasks.
    """
    items = _load()
    if not include_done:
        items = [t for t in items if not t.get("done")]
    if not items:
        return "Your to-do list is empty." if not include_done else "No tasks at all yet."
    lines = [f"#{t['id']}: {'[done] ' if t.get('done') else ''}{t['text']}" for t in items]
    return f"{len(lines)} task(s):\n" + "\n".join(lines)


@humaira_tool()
def complete_todo(which: str) -> str:
    """Mark a task as done, by number or by words from it.

    Args:
        which: Task number ("2") or part of its text ("insurance").
    """
    with _lock:
        items = _load()
        hit = [t for t in _find(items, which) if not t.get("done")]
        if not hit:
            return f"No open task matches '{which}'."
        if len(hit) > 1:
            return "Several tasks match: " + "; ".join(f"#{t['id']} {t['text']}" for t in hit) + ". Which number?"
        hit[0]["done"] = True
        hit[0]["done_at"] = dt.datetime.now().isoformat(timespec="minutes")
        _save(items)
    return f"Done: {hit[0]['text']}. Nice work."


@humaira_tool()
def remove_todo(which: str) -> str:
    """Delete a task from the list (done or not). Use "done" to clear all
    completed tasks, or "all" to wipe the list.

    Args:
        which: Task number, part of its text, "done", or "all".
    """
    w = (which or "").strip().lower()
    with _lock:
        items = _load()
        if w == "all":
            _save([])
            return f"Cleared the whole list ({len(items)} task(s))."
        if w == "done":
            keep = [t for t in items if not t.get("done")]
            _save(keep)
            return f"Removed {len(items) - len(keep)} completed task(s)."
        hit = _find(items, which)
        if not hit:
            return f"No task matches '{which}'."
        if len(hit) > 1:
            return "Several tasks match: " + "; ".join(f"#{t['id']} {t['text']}" for t in hit) + ". Which number?"
        _save([t for t in items if t is not hit[0]])
    return f"Removed: {hit[0]['text']}."
